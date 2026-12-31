"""L4.10 逐根回放·持仓视图：推进到某一根之后账户怎么样。

`ReplayTrader` 是 `BacktestStepper` 外面的一层薄壳：撮合、止损止盈、反向翻转全部沿用
引擎规则，这里只负责三件事——模式约束（手动 / 策略二选一）、把引擎的「单位名义」换算成 U、
以及把每根的 `StepResult` 整理成前端需要的账户状态。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from pandas import DataFrame

from ..core.instruments import Instrument
from ..strategy.contracts import (
    DEFAULT_COST,
    CostModel,
    ExitKind,
    ManualAction,
    OpenPosition,
    SignalFrame,
    Strategy,
    StrategyTrade,
)
from ..strategy.engine import BacktestStepper, StepResult


class ReplayMode(StrEnum):
    """回放会话的推进方式；一个会话只能是其中一种。"""

    MANUAL = "manual"
    STRATEGY = "strategy"


@dataclass(frozen=True, slots=True)
class ReplayPosition:
    """在场持仓（U 口径），按游标收盘估值。"""

    direction: int
    entry_index: int
    entry_time: int
    entry_price: float
    notional: float
    stop: float | None
    target: float | None
    #: 浮动盈亏（U），已扣往返成本。
    pnl: float
    #: 浮动盈亏（小数），已扣往返成本；``pnl = notional * pnl_pct``。
    pnl_pct: float


@dataclass(frozen=True, slots=True)
class ReplayFill:
    """一笔已平仓成交（U 口径）。"""

    direction: int
    entry_index: int
    entry_time: int
    exit_index: int
    exit_time: int
    entry_price: float
    exit_price: float
    pnl: float
    exit_kind: ExitKind


@dataclass(frozen=True, slots=True)
class ReplayAccount:
    """一次推进结束后的账户状态；``index = -1`` 表示尚未推进。"""

    index: int
    realized: float
    unrealized: float
    equity: float
    positions: tuple[ReplayPosition, ...]
    opened: tuple[ReplayPosition, ...]
    closed: tuple[ReplayFill, ...]


class ReplayTrader:
    """持仓视图：`step` 推进一根，`step_to` 跨多根，`account` 只读不推进。

    行情先裁到 ``length`` 根（最后一根未收盘 K 线不可交易）。策略模式下成交固定 1 单位
    名义，金额按 ``unit_notional`` 换算成 U；手动模式下 `ManualAction.notional` 本身就是 U，
    ``unit_notional`` 应保持 1。期初权益为 0，不复利、不模拟保证金。
    """

    __slots__ = ("_last", "_mode", "_stepper", "_unit")

    def __init__(
        self,
        frame: DataFrame,
        instrument: Instrument,
        *,
        mode: ReplayMode,
        length: int,
        strategy: Strategy | None = None,
        params: Mapping[str, float] | None = None,
        htf: DataFrame | None = None,
        unit_notional: float = 1.0,
        cost: CostModel = DEFAULT_COST,
    ) -> None:
        """
        Raises
        ------
        ValueError
            ``length`` 不在 ``(0, len(frame)]``、``unit_notional`` 非正、或模式与参数不匹配
            （手动模式传了策略 / 策略模式缺策略）。
        """
        n = len(frame)
        if not 0 < length <= n:
            raise ValueError(f"length={length} 必须在 (0, {n}] 内（行情 {n} 根）")
        if not isfinite(unit_notional) or unit_notional <= 0.0:
            raise ValueError(f"unit_notional={unit_notional} 必须为正数")
        if mode is ReplayMode.MANUAL and strategy is not None:
            raise ValueError("手动模式不接受策略；要做策略回放请用 ReplayMode.STRATEGY")
        if mode is ReplayMode.STRATEGY and strategy is None:
            raise ValueError("策略模式必须提供策略")

        segment = frame.iloc[:length].reset_index(drop=True)
        signals = (
            SignalFrame.empty(length)
            if strategy is None
            else strategy.signals(segment, params or {}, htf=htf)
        )
        self._stepper = BacktestStepper(segment, signals, instrument, cost=cost)
        self._mode = mode
        self._unit = float(unit_notional)
        self._last: StepResult | None = None

    @property
    def finished(self) -> bool:
        """是否已推进到最后一根可回放 K 线。"""
        return self._stepper.finished

    def step(self, manual: Sequence[ManualAction] = ()) -> ReplayAccount:
        """推进一根；``manual`` 在本根收盘生效（策略模式下必须为空）。"""
        if manual and self._mode is ReplayMode.STRATEGY:
            raise ValueError("策略模式不接受手动动作；要手动交易请新建手动模式会话")
        self._last = self._stepper.step(manual=manual)
        return self._account(self._last)

    def step_to(self, index: int) -> ReplayAccount:
        """连续推进到 ``index``（含），返回跨越区间内的全部开平仓；只能前进。"""
        result = self._stepper.step_to(index)
        if result is None:
            return self.account()
        self._last = result
        return self._account(result)

    def account(self) -> ReplayAccount:
        """当前游标下的账户状态，不推进。"""
        if self._last is None:
            return ReplayAccount(-1, 0.0, 0.0, 0.0, (), (), ())
        return self._account(self._last)

    def _account(self, result: StepResult) -> ReplayAccount:
        realized = result.realized_net * self._unit
        unrealized = result.unrealized_net * self._unit
        return ReplayAccount(
            index=result.index,
            realized=realized,
            unrealized=unrealized,
            equity=realized + unrealized,
            positions=tuple(self._position(p) for p in result.open_positions),
            opened=tuple(self._position(p) for p in result.opened),
            closed=tuple(self._fill(t) for t in result.closed),
        )

    def _position(self, position: OpenPosition) -> ReplayPosition:
        return ReplayPosition(
            direction=position.direction,
            entry_index=position.entry_index,
            entry_time=position.entry_time,
            entry_price=position.entry_price,
            notional=position.notional * self._unit,
            stop=position.stop,
            target=position.target,
            pnl=position.notional * position.net * self._unit,
            pnl_pct=position.net,
        )

    def _fill(self, trade: StrategyTrade) -> ReplayFill:
        return ReplayFill(
            direction=trade.direction,
            entry_index=trade.entry_index,
            entry_time=trade.entry_time,
            exit_index=trade.exit_index,
            exit_time=trade.exit_time,
            entry_price=trade.entry_price,
            exit_price=trade.exit_price,
            pnl=trade.pnl * self._unit,
            exit_kind=trade.exit_kind,
        )

