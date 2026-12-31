"""L4.7 撮合引擎：唯一一份持仓状态机。

逐根收盘处理，顺序固定：

1. 已持仓：按上一根推进移动止损（结构下限与 R 追踪，均只收紧）→ 判止损；
   金字塔组合止损 `max_loss_net` 在收盘确认，先于逻辑离场。
2. 剩余持仓：收到本方向 `exit_*` 时按收盘平仓；`exit_requires_profit=True`
   时只有在该方向处于毛浮盈（收盘价优于入场价）时才平仓，浮亏/打平忽略。
3. 剩余持仓：到期根按收盘超时；未到期的才判止盈。金字塔组合止盈 `target_net`
   同样在收盘确认，排在止盈之后。
4. 限价成交：`LimitFills` 中标记的根按限价开仓（成交根必须空仓，且该根
   low/high 必须触及限价）；成交根本身不判屏障。
5. 空仓/可加仓：按 `entry_*` 在当根收盘开仓（入场根本身不判屏障）；若该方向
   仍在 `cooldown_bars` 冷却窗口内则忽略。

两种持仓模型：

- `SINGLE`：单仓翻转，反向入场在同一根先平旧仓再开新仓，同向重复入场忽略。
- `INDEPENDENT`：每笔入场独立持仓，各自带止损/止盈/到期根，允许并发、重叠与多空
  同时在场；`SignalFrame.max_concurrent > 0` 时最多同时持有该总笔数，
  `max_per_direction > 0` 时同一方向最多同时持有该笔数；屏障先于入场处理，
  当根释放的名额可被同一根收盘的新入场使用。

逐层加仓（`SignalFrame.pyramid` 非空）时，引擎独占一轮内的方向、层数、最后成交价
与已实现盈亏：首层/加仓按 `PyramidPlan` 名义开仓，同向候选按 `price_mode` 过滤
（任意 / 更有利 / 更不利），`max_layers` 可按累计开仓（`total`）或同时持有
（`concurrent`）计数；每层可按 `stop_pct` 与 `take_profit_pct` 设置固定价格
止损/止盈，反向候选忽略；本轮已实现 + 在场合计扣成本净盈亏在收盘 ≤ -`max_loss_net`
时全平（组合止损，先于逻辑离场）、≥ `target_net` 时全平（组合止盈，后于止盈）；
全部层离场后重置，下一次候选重新按首层开仓。

帧末仍有持仓：`DROP` 只丢弃已实现统计但仍返回 `open_positions` 供图表显示；
`MARK_OPEN` 额外按最后收盘结算并标记 `ExitKind.OPEN`。

`BacktestStepper` 是同一套状态机的逐根形态：每步返回 `StepResult`（本根开/平仓、在场
持仓按收盘估值、已实现/未实现/权益），并接受回放里的 `ManualAction`（手动开平仓、改
止损/止盈，同样按当根收盘成交）。`run_backtest` 就是把它跑到底，二者必须逐笔一致。

记账同时给两种口径：

- 百分比：`gross = direction*(exit/entry - 1)`，`net = gross - 2*(fee+slippage)`；
- R 倍数：`risk = direction*(entry - stop)`，`r_net = r_gross - cost*entry/risk`（无止损时为空）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Instrument
from .contracts import (
    DEFAULT_COST,
    BacktestOutcome,
    Barriers,
    CloseAll,
    CloseLong,
    CloseShort,
    CostModel,
    ExitKind,
    FrameEnd,
    LayerSlotMode,
    LimitFills,
    ManualAction,
    OpenLong,
    OpenPosition,
    OpenShort,
    PositionPolicy,
    PyramidPlan,
    RiskSizingPlan,
    SetStop,
    SetTarget,
    SignalFrame,
    StrategyTrade,
    frame_close,
    frame_high,
    frame_low,
    frame_times,
)
from .path import measure_path

_LONG = 1
_SHORT = -1


class _Open:
    """引擎内部的持仓；`stop/target` 为 NaN 表示没有该屏障。"""

    __slots__ = (
        "best",
        "deadline",
        "direction",
        "entry_index",
        "entry_price",
        "initial_stop",
        "notional",
        "risk_basis",
        "stop",
        "target",
    )

    def __init__(
        self,
        direction: int,
        entry_index: int,
        entry_price: float,
        stop: float,
        target: float,
        deadline: int,
        notional: float,
        risk_basis: float = float("nan"),
    ) -> None:
        self.direction = direction
        self.entry_index = entry_index
        self.entry_price = entry_price
        self.stop = stop
        self.initial_stop = stop
        self.target = target
        self.deadline = deadline
        self.notional = notional
        #: 风险定仓下的含成本 R 口径；NaN 表示沿用 |entry − initial_stop|。
        self.risk_basis = risk_basis
        self.best = entry_price


@dataclass(slots=True)
class _PyramidState:
    """引擎内部的逐层加仓状态；只在 PyramidPlan 非空时使用。"""

    direction: int = 0
    layers: int = 0
    last_price: float = float("nan")
    realized: float = 0.0

    def reset(self) -> None:
        self.direction = 0
        self.layers = 0
        self.last_price = float("nan")
        self.realized = 0.0


_Finish = Callable[[_Open, int, float, ExitKind], None]


@dataclass(frozen=True, slots=True)
class StepResult:
    """推进一根后的事实；估值一律以该根收盘价为基准。

    ``opened`` / ``closed`` 只含本根发生的开平仓；``open_positions`` 是本根结束后仍在场的
    持仓，已按收盘价估值（``net`` 是扣除往返成本后的收益率，``notional * net`` 得 U）。
    ``realized_net`` 是累计已实现净盈亏，``unrealized_net`` 是在场估值，
    ``equity = realized_net + unrealized_net``。
    """

    index: int
    opened: tuple[OpenPosition, ...]
    closed: tuple[StrategyTrade, ...]
    open_positions: tuple[OpenPosition, ...]
    realized_net: float
    unrealized_net: float
    equity: float


class BacktestStepper:
    """逐根推进的回测状态机；`run_backtest` 是把它跑到底的便利封装。

    每根的处理顺序与整段回测完全一致（模块 docstring 的 1~4 步与逐层加仓），最后才
    应用本根的 ``manual`` 动作：回放里的手动开平仓与改止损/止盈同样按当根收盘成交，
    手动平仓记为 ``ExitKind.MANUAL``。因此同一组信号下，逐根推进与整段回测逐笔相同。

    手动动作在推进前先按该根收盘价校验，校验失败时不消耗这一根。只能前进不能回退；
    要重来就新建一个步进器。
    """

    __slots__ = (
        "_barriers",
        "_close",
        "_high",
        "_instrument",
        "_last_exit",
        "_low",
        "_n",
        "_no_barriers",
        "_open",
        "_pyramid",
        "_pyramid_state",
        "_realized",
        "_round_trip",
        "_signals",
        "_sizing",
        "_times",
        "_trades",
        "cursor",
    )

    def __init__(
        self,
        frame: DataFrame,
        signals: SignalFrame,
        instrument: Instrument,
        *,
        cost: CostModel = DEFAULT_COST,
    ) -> None:
        if len(frame) != signals.length:
            raise ValueError(f"信号长度 {signals.length} 与行情长度 {len(frame)} 不一致")

        self._times = frame_times(frame)
        self._close = frame_close(frame)
        self._high = frame_high(frame)
        self._low = frame_low(frame)
        self._n = len(self._close)
        self._signals = signals
        self._barriers = signals.barriers or Barriers.empty(self._n)
        self._no_barriers = Barriers.empty(self._n)
        self._instrument = instrument
        self._round_trip = cost.round_trip
        self._pyramid = signals.pyramid
        self._pyramid_state = _PyramidState()
        self._sizing = signals.sizing
        self._open: list[_Open] = []
        self._trades: list[StrategyTrade] = []
        self._last_exit: dict[int, int] = {}
        #: 累计已实现净盈亏（U）；随每笔平仓增量累加，避免每步遍历全部成交。
        self._realized = 0.0
        #: 已推进到的最后一根下标；-1 表示尚未开始。
        self.cursor = -1

    @property
    def finished(self) -> bool:
        return self.cursor == self._n - 1

    def step(self, *, manual: Sequence[ManualAction] = ()) -> StepResult:
        """推进一根并返回本根事实；``manual`` 在本根收盘生效。"""
        index = self.cursor + 1
        if index >= self._n:
            raise RuntimeError(
                f"行情只有 {self._n} 根，已推进到第 {self.cursor} 根，不能再前进"
            )
        self._validate_manual(index, manual)

        first_trade = len(self._trades)
        self.cursor = index
        self._advance(index)
        self._apply_manual(index, manual)
        return self._result(index, first_trade)

    def step_to(self, index: int) -> StepResult | None:
        """连续推进到 ``index``（含）；返回跨越区间内发生的全部开平仓。"""
        if index < self.cursor:
            raise ValueError(f"步进器只能前进：cursor={self.cursor}，请求 {index}")
        if index >= self._n:
            raise ValueError(f"index={index} 越界（行情长度 {self._n}）")

        first_trade = len(self._trades)
        while self.cursor < index:
            self.cursor += 1
            self._advance(self.cursor)
        if index < 0:
            return None
        return self._result(index, first_trade)

    def positions(self) -> tuple[OpenPosition, ...]:
        """当前游标下仍在场的持仓，按游标那根收盘估值。"""
        return self._mark_all(self.cursor) if self.cursor >= 0 else ()

    def outcome(self) -> BacktestOutcome:
        """当前游标下的成交与持仓；`MARK_OPEN` 时额外按游标收盘结算在场持仓。"""
        last = self.cursor
        open_positions = self.positions()
        trades = list(self._trades)
        if self._signals.frame_end is FrameEnd.MARK_OPEN:
            for position in self._open:
                trades.append(
                    self._trade(position, last, float(self._close[last]), ExitKind.OPEN)
                )
        return BacktestOutcome(trades=tuple(trades), open_positions=open_positions)

    # ---- 每根处理：与原 run_backtest 循环体逐行对应 ----

    def _advance(self, i: int) -> None:
        signals = self._signals
        close = self._close
        high = self._high
        low = self._low
        long_in = bool(signals.entry_long[i])
        short_in = bool(signals.entry_short[i])
        if long_in and short_in:
            raise ValueError(f"第 {i} 根同时触发多空入场信号，策略输出非法")

        # 1) 止损（含移动/结构止损）：风控优先于一切其他离场
        for position in self._open:
            if position.entry_index < i and self._pyramid is None:
                _advance_stop(position, i - 1, high, low, self._barriers)
        self._exit_stage(
            i, lambda position, index: _stop_exit(position, index, high, low)
        )

        # 2) 金字塔组合止损：收盘确认，先于逻辑离场
        basket_stopped = self._close_pyramid_basket(i, target=False)

        # 3) 逻辑离场：行情条件不再支持持仓，先于到期与止盈
        if signals.exit_long[i] and any(p.direction > 0 for p in self._open):
            _close_direction(
                self._open,
                _LONG,
                i,
                close[i],
                ExitKind.SIGNAL,
                self._finish,
                require_profit=signals.exit_requires_profit,
            )
        if signals.exit_short[i] and any(p.direction < 0 for p in self._open):
            _close_direction(
                self._open,
                _SHORT,
                i,
                close[i],
                ExitKind.SIGNAL,
                self._finish,
                require_profit=signals.exit_requires_profit,
            )

        # 4) 到期：收盘超时，先于止盈
        self._exit_stage(
            i, lambda position, index: _timeout_exit(position, index, close)
        )

        # 5) 止盈：盘中触及目标价
        self._exit_stage(
            i, lambda position, index: _target_exit(position, index, high, low)
        )

        # 6) 金字塔组合止盈：收盘确认，排在止盈之后
        basket_closed = basket_stopped or self._close_pyramid_basket(i, target=True)

        if self._pyramid is not None and not self._open:
            self._pyramid_state.reset()

        # 7) 限价首触成交：成交根必须空仓，价格必须被该根 low/high 触及
        available = 0.0
        if self._sizing is not None:
            available = self._sizing.initial_capital + self._realized
        _fill_limits(
            self._open,
            signals.limits,
            i,
            low,
            high,
            self._barriers,
            signals.position,
            self._finish,
            cooldown_bars=signals.cooldown_bars,
            max_concurrent=signals.max_concurrent,
            max_per_direction=signals.max_per_direction,
            last_exit=self._last_exit,
            sizing=self._sizing,
            available=available,
            round_trip=self._round_trip,
        )

        # 8) 市价入场
        if long_in:
            if self._pyramid is None:
                _enter(
                    self._open, _LONG, i, close[i], self._barriers, signals.position, self._finish,
                    cooldown_bars=signals.cooldown_bars,
                    max_concurrent=signals.max_concurrent,
                    max_per_direction=signals.max_per_direction,
                    last_exit=self._last_exit,
                    sizing=self._sizing,
                    available=available,
                    round_trip=self._round_trip,
                )
            elif not basket_closed:
                _enter_pyramid(
                    self._open, _LONG, i, float(close[i]), self._pyramid, self._pyramid_state
                )
        elif short_in:
            if self._pyramid is None:
                _enter(
                    self._open, _SHORT, i, close[i], self._barriers, signals.position, self._finish,
                    cooldown_bars=signals.cooldown_bars,
                    max_concurrent=signals.max_concurrent,
                    max_per_direction=signals.max_per_direction,
                    last_exit=self._last_exit,
                    sizing=self._sizing,
                    available=available,
                    round_trip=self._round_trip,
                )
            elif not basket_closed:
                _enter_pyramid(
                    self._open, _SHORT, i, float(close[i]), self._pyramid, self._pyramid_state
                )

    def _exit_stage(
        self,
        i: int,
        hit_of: Callable[[_Open, int], tuple[ExitKind, int, float] | None],
    ) -> None:
        """执行一个离场阶段；入场根本身不判，命中者按命中价平仓。"""
        survivors: list[_Open] = []
        for position in self._open:
            if position.entry_index >= i:
                survivors.append(position)
                continue
            hit = hit_of(position, i)
            if hit is None:
                survivors.append(position)
                continue
            kind, exit_index, exit_price = hit
            self._finish(position, exit_index, exit_price, kind)
        self._open = survivors

    def _close_pyramid_basket(self, i: int, *, target: bool) -> bool:
        """收盘检查金字塔组合净止损/净止盈；触发时全平并重置本轮。"""
        plan = self._pyramid
        if plan is None or not self._open:
            return False
        price = float(self._close[i])
        total = _pyramid_basket_pnl(
            self._pyramid_state.realized, self._open, price, self._round_trip
        )
        if target:
            hit = plan.target_net is not None and total >= plan.target_net
            kind = ExitKind.TARGET
        else:
            hit = plan.max_loss_net is not None and total <= -plan.max_loss_net
            kind = ExitKind.STOP
        if not hit:
            return False
        _close_all(self._open, i, price, kind, self._finish)
        self._pyramid_state.reset()
        return True

    def _finish(self, position: _Open, exit_index: int, exit_price: float, kind: ExitKind) -> None:
        self._last_exit[position.direction] = exit_index
        trade = self._trade(position, exit_index, exit_price, kind)
        self._trades.append(trade)
        self._realized += trade.pnl
        if self._pyramid is not None:
            self._pyramid_state.realized += trade.pnl

    def _trade(
        self, position: _Open, exit_index: int, exit_price: float, kind: ExitKind
    ) -> StrategyTrade:
        return _make_trade(
            self._instrument,
            position,
            exit_index,
            exit_price,
            kind,
            self._times,
            self._close,
            self._high,
            self._low,
            self._round_trip,
        )

    def _mark_all(self, index: int) -> tuple[OpenPosition, ...]:
        return tuple(
            _make_open_position(
                self._instrument,
                position,
                index,
                self._times,
                self._close,
                self._high,
                self._low,
                self._round_trip,
            )
            for position in self._open
        )

    def _result(self, index: int, first_trade: int) -> StepResult:
        marked = self._mark_all(index)
        unrealized = sum(position.notional * position.net for position in marked)
        return StepResult(
            index=index,
            opened=tuple(p for p in marked if p.entry_index == index),
            closed=tuple(self._trades[first_trade:]),
            open_positions=marked,
            realized_net=self._realized,
            unrealized_net=unrealized,
            equity=self._realized + unrealized,
        )

    # ---- 手动动作：先校验再推进，失败不消耗这一根 ----

    def _validate_manual(self, index: int, manual: Sequence[ManualAction]) -> None:
        reference = float(self._close[index])
        for action in manual:
            match action:
                case OpenLong(stop=stop, target=target):
                    self._check_level(1, index, reference, stop, is_stop=True)
                    self._check_level(1, index, reference, target, is_stop=False)
                case OpenShort(stop=stop, target=target):
                    self._check_level(-1, index, reference, stop, is_stop=True)
                    self._check_level(-1, index, reference, target, is_stop=False)
                case SetStop(price=price) if self._open:
                    for position in self._open:
                        self._check_level(position.direction, index, reference, price, is_stop=True)
                case SetTarget(price=price) if self._open:
                    for position in self._open:
                        self._check_level(position.direction, index, reference, price, is_stop=False)
                case CloseLong() | CloseShort() | CloseAll():
                    pass
                case _:
                    pass  # 空仓时的 SetStop / SetTarget 无事可做

    @staticmethod
    def _check_level(
        direction: int, index: int, reference: float, level: float | None, *, is_stop: bool
    ) -> None:
        if level is None:
            return
        if not np.isfinite(level):
            raise ValueError(f"第 {index} 根止损/止盈价必须有限，实际 {level}")
        side = "多头" if direction > 0 else "空头"
        label = "止损" if is_stop else "止盈"
        if direction > 0:
            ok = level < reference if is_stop else level > reference
        else:
            ok = level > reference if is_stop else level < reference
        if not ok:
            where = "下方" if (is_stop == (direction > 0)) else "上方"
            raise ValueError(
                f"第 {index} 根{side}{label}必须在当前价{where}，当前价 {reference}，实际 {level}"
            )

    def _apply_manual(self, index: int, manual: Sequence[ManualAction]) -> None:
        if not manual:
            return
        price = float(self._close[index])
        for action in manual:
            match action:
                case OpenLong():
                    self._manual_enter(index, _LONG, action.notional, action.stop, action.target)
                case OpenShort():
                    self._manual_enter(index, _SHORT, action.notional, action.stop, action.target)
                case CloseLong():
                    _close_direction(self._open, _LONG, index, price, ExitKind.MANUAL, self._finish)
                case CloseShort():
                    _close_direction(self._open, _SHORT, index, price, ExitKind.MANUAL, self._finish)
                case CloseAll():
                    for direction in (_LONG, _SHORT):
                        _close_direction(
                            self._open, direction, index, price, ExitKind.MANUAL, self._finish
                        )
                case SetStop(price=price_level):
                    self._set_level(price_level, is_stop=True)
                case SetTarget(price=price_level):
                    self._set_level(price_level, is_stop=False)

    def _manual_enter(
        self,
        index: int,
        direction: int,
        notional: float,
        stop: float | None,
        target: float | None,
    ) -> None:
        """手动开仓走与策略相同的入场路径（单仓策略下反向即翻转），再补名义与挂单。"""
        _enter(
            self._open,
            direction,
            index,
            float(self._close[index]),
            self._no_barriers,
            self._signals.position,
            self._finish,
            cooldown_bars=0,
            max_concurrent=0,
            max_per_direction=0,
            last_exit=self._last_exit,
        )
        for position in self._open:
            if position.entry_index != index or position.direction != direction:
                continue
            position.notional = notional
            if stop is not None:
                position.stop = stop
                position.initial_stop = stop
            if target is not None:
                position.target = target

    def _set_level(self, price: float | None, *, is_stop: bool) -> None:
        for position in self._open:
            if price is None:
                level = float("nan")
            else:
                level = price
            if is_stop:
                position.stop = level
                if price is not None and not np.isfinite(position.initial_stop):
                    position.initial_stop = price
            else:
                position.target = level


def run_backtest(
    frame: DataFrame,
    signals: SignalFrame,
    instrument: Instrument,
    *,
    cost: CostModel = DEFAULT_COST,
) -> BacktestOutcome:
    """把信号序列翻译成已平仓成交与帧末未平仓持仓（整段跑完 `BacktestStepper`）。

    Raises
    ------
    ValueError
        信号长度与行情不一致、同根同时触发多空入场、或屏障方向与入场方向矛盾。
    """
    stepper = BacktestStepper(frame, signals, instrument, cost=cost)
    stepper.step_to(len(frame) - 1)
    return stepper.outcome()


def _advance_stop(
    position: _Open,
    previous: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    barriers: Barriers,
) -> None:
    """用上一根已知的信息推进止损；入场根本身不计入浮盈。

    结构下限（`trail_stop`）与 R 追踪都只收紧，不放松。
    """
    if previous <= position.entry_index:
        return

    if barriers.trail_stop is not None:
        level = float(barriers.trail_stop[previous])
        if np.isfinite(level):
            if position.direction > 0:
                position.stop = max(position.stop, level)
            else:
                position.stop = min(position.stop, level)

    trail = barriers.trail
    if trail is None:
        return
    risk = (
        float(position.risk_basis)
        if np.isfinite(position.risk_basis) and position.risk_basis > 0.0
        else abs(position.entry_price - position.initial_stop)
    )
    if not np.isfinite(risk) or risk <= 0.0:
        return

    if position.direction > 0:
        position.best = max(position.best, float(high[previous]))
        progress = (position.best - position.entry_price) / risk
    else:
        position.best = min(position.best, float(low[previous]))
        progress = (position.entry_price - position.best) / risk
    if progress < trail.breakeven_r:
        return

    if position.direction > 0:
        position.stop = max(position.stop, position.entry_price)
        if trail.trail_r is not None:
            position.stop = max(position.stop, position.best - trail.trail_r * risk)
    else:
        position.stop = min(position.stop, position.entry_price)
        if trail.trail_r is not None:
            position.stop = min(position.stop, position.best + trail.trail_r * risk)


def _stop_exit(
    position: _Open,
    i: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
) -> tuple[ExitKind, int, float] | None:
    """止损：多头 low 触及、空头 high 触及，按止损价成交。"""
    if not np.isfinite(position.stop):
        return None
    if position.direction > 0:
        if low[i] <= position.stop:
            return ExitKind.STOP, i, position.stop
    elif high[i] >= position.stop:
        return ExitKind.STOP, i, position.stop
    return None


def _timeout_exit(
    position: _Open,
    i: int,
    close: NDArray[np.float64],
) -> tuple[ExitKind, int, float] | None:
    """到期根按收盘超时；先于止盈判定。"""
    if position.deadline >= 0 and i >= position.deadline:
        return ExitKind.TIMEOUT, i, float(close[i])
    return None


def _target_exit(
    position: _Open,
    i: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
) -> tuple[ExitKind, int, float] | None:
    """止盈：多头 high 触及、空头 low 触及，按目标价成交。"""
    if not np.isfinite(position.target):
        return None
    if position.direction > 0:
        if high[i] >= position.target:
            return ExitKind.TARGET, i, position.target
    elif low[i] <= position.target:
        return ExitKind.TARGET, i, position.target
    return None


def _close_direction(
    open_positions: list[_Open],
    direction: int,
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    finish: _Finish,
    *,
    require_profit: bool = False,
) -> None:
    keeper: list[_Open] = []
    for position in open_positions:
        if position.direction != direction:
            keeper.append(position)
            continue
        if require_profit and not _in_profit(position, exit_price):
            keeper.append(position)
            continue
        finish(position, exit_index, exit_price, kind)
    open_positions[:] = keeper


def _in_profit(position: _Open, price: float) -> bool:
    """按退出价判断毛浮盈；打平视为非浮盈。"""
    if position.direction > 0:
        return price > position.entry_price
    return price < position.entry_price


def _close_all(
    open_positions: list[_Open],
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    finish: _Finish,
) -> None:
    """收盘一次平掉全部层。"""
    for position in open_positions:
        finish(position, exit_index, exit_price, kind)
    open_positions.clear()


def _pyramid_basket_pnl(
    realized: float,
    open_positions: list[_Open],
    price: float,
    round_trip: float,
) -> float:
    """本轮已实现 + 在场按收盘估值的合计净盈亏（U）。"""
    total = realized
    for position in open_positions:
        gross = position.direction * (price / position.entry_price - 1.0)
        total += position.notional * (gross - round_trip)
    return total


def _enter_pyramid(
    open_positions: list[_Open],
    direction: int,
    index: int,
    price: float,
    plan: PyramidPlan,
    state: _PyramidState,
) -> None:
    """按 `PyramidPlan` 开首层或加仓；反向候选直接忽略。"""
    if state.direction == 0:
        notional = plan.first_notional
    elif direction != state.direction:
        return
    else:
        active = (
            len(open_positions)
            if plan.slot_mode is LayerSlotMode.CONCURRENT
            else state.layers
        )
        if active >= plan.max_layers:
            return
        if not plan.allows_add(direction, price, state.last_price):
            return
        notional = plan.add_notional

    stop = plan.stop_for(direction, price)
    target = plan.target_for(direction, price)
    open_positions.append(
        _Open(direction, index, price, stop, target, -1, notional)
    )
    state.direction = direction
    state.layers += 1
    state.last_price = price


def _fill_limits(
    open_positions: list[_Open],
    limits: LimitFills | None,
    index: int,
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    barriers: Barriers,
    policy: PositionPolicy,
    finish: _Finish,
    *,
    cooldown_bars: int,
    max_concurrent: int,
    max_per_direction: int,
    last_exit: dict[int, int],
    sizing: RiskSizingPlan | None = None,
    available: float = 0.0,
    round_trip: float = 0.0,
) -> None:
    """处理首触限价成交：成交根必须空仓，且价格必须被该根 low/high 触及。

    成交价固定为限价，不读 open、不模拟跳空改善。信号与成交事件的互斥已在
    `SignalFrame` 构造时校验；这里只校验仓位与几何。
    """
    if limits is None:
        return

    if bool(limits.long[index]):
        price = float(limits.long_price[index])
        if open_positions:
            raise ValueError(f"第 {index} 根 long 限价成交要求空仓")
        if low[index] > price:
            raise ValueError(f"第 {index} 根 long 限价成交未被最低价触及")
        _enter(
            open_positions,
            _LONG,
            index,
            price,
            barriers,
            policy,
            finish,
            cooldown_bars=cooldown_bars,
            max_concurrent=max_concurrent,
            max_per_direction=max_per_direction,
            last_exit=last_exit,
            sizing=sizing,
            available=available,
            round_trip=round_trip,
        )

    if bool(limits.short[index]):
        price = float(limits.short_price[index])
        if open_positions:
            raise ValueError(f"第 {index} 根 short 限价成交要求空仓")
        if high[index] < price:
            raise ValueError(f"第 {index} 根 short 限价成交未被最高价触及")
        _enter(
            open_positions,
            _SHORT,
            index,
            price,
            barriers,
            policy,
            finish,
            cooldown_bars=cooldown_bars,
            max_concurrent=max_concurrent,
            max_per_direction=max_per_direction,
            last_exit=last_exit,
            sizing=sizing,
            available=available,
            round_trip=round_trip,
        )


def _enter(
    open_positions: list[_Open],
    direction: int,
    index: int,
    price: float,
    barriers: Barriers,
    policy: PositionPolicy,
    finish: _Finish,
    *,
    cooldown_bars: int,
    max_concurrent: int,
    max_per_direction: int,
    last_exit: dict[int, int],
    sizing: RiskSizingPlan | None = None,
    available: float = 0.0,
    round_trip: float = 0.0,
) -> None:
    if cooldown_bars > 0:
        last = last_exit.get(direction)
        if last is not None and index < last + cooldown_bars:
            return
    if (
        policy is PositionPolicy.INDEPENDENT
        and max_concurrent > 0
        and len(open_positions) >= max_concurrent
    ):
        return
    if policy is PositionPolicy.INDEPENDENT and max_per_direction > 0:
        same_direction = sum(
            1 for position in open_positions if position.direction == direction
        )
        if same_direction >= max_per_direction:
            return

    stop = float(barriers.stop[index])
    target = float(barriers.target[index])
    deadline = int(barriers.deadline[index])
    _validate_barriers(direction, price, stop, target, index)

    notional = 1.0
    risk_basis = float("nan")
    if sizing is not None:
        notional = sizing.notional(available, price, stop, round_trip)
        if notional <= 0.0:
            return
        risk_basis = sizing.risk_distance(price, stop, round_trip)
        if sizing.reward_multiple is not None:
            target = sizing.target_price(direction, price, stop, round_trip)
            _validate_barriers(direction, price, stop, target, index)

    if policy is PositionPolicy.SINGLE and open_positions:
        existing = open_positions[0]
        if existing.direction == direction:
            return
        finish(existing, index, price, ExitKind.REVERSE)
        open_positions.clear()
    open_positions.append(
        _Open(direction, index, price, stop, target, deadline, notional, risk_basis)
    )


def _validate_barriers(
    direction: int, price: float, stop: float, target: float, index: int
) -> None:
    if np.isfinite(stop):
        if direction > 0 and stop >= price:
            raise ValueError(f"第 {index} 根多头止损必须在入场价下方")
        if direction < 0 and stop <= price:
            raise ValueError(f"第 {index} 根空头止损必须在入场价上方")
    if np.isfinite(target):
        if direction > 0 and target <= price:
            raise ValueError(f"第 {index} 根多头止盈必须在入场价上方")
        if direction < 0 and target >= price:
            raise ValueError(f"第 {index} 根空头止盈必须在入场价下方")


def _make_open_position(
    instrument: Instrument,
    position: _Open,
    last_index: int,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    round_trip: float,
) -> OpenPosition:
    entry_price = position.entry_price
    last_price = float(close[last_index])
    gross = position.direction * (last_price / entry_price - 1.0)
    window_high = float(high[position.entry_index : last_index + 1].max())
    window_low = float(low[position.entry_index : last_index + 1].min())
    if position.direction > 0:
        mfe = max(0.0, (window_high - entry_price) / entry_price)
        mae = min(0.0, (window_low - entry_price) / entry_price)
    else:
        mfe = max(0.0, (entry_price - window_low) / entry_price)
        mae = min(0.0, (entry_price - window_high) / entry_price)

    return OpenPosition(
        symbol=instrument.symbol,
        market=instrument.market,
        direction=position.direction,
        entry_index=position.entry_index,
        entry_time=int(times[position.entry_index]),
        entry_price=entry_price,
        last_index=last_index,
        last_time=int(times[last_index]),
        last_price=last_price,
        bars=last_index - position.entry_index,
        mfe=mfe,
        mae=mae,
        net=gross - round_trip,
        notional=position.notional,
        stop=_level_or_none(position.stop),
        target=_level_or_none(position.target),
    )


def _level_or_none(price: float) -> float | None:
    """引擎内部用 NaN 表示「没有该屏障」，对外统一成 None。"""
    return float(price) if isfinite(price) else None


def _make_trade(
    instrument: Instrument,
    position: _Open,
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    round_trip: float,
) -> StrategyTrade:
    entry_price = position.entry_price
    direction = position.direction
    gross = direction * (exit_price / entry_price - 1.0)

    risk: float | None = None
    if np.isfinite(position.risk_basis) and position.risk_basis > 0.0:
        risk = float(position.risk_basis)
    elif np.isfinite(position.initial_stop):
        candidate = direction * (entry_price - position.initial_stop)
        if candidate > 0.0:
            risk = candidate

    path = measure_path(
        high=high,
        low=low,
        entry_index=position.entry_index,
        exit_index=exit_index,
        entry_price=entry_price,
        exit_price=exit_price,
        direction=direction,
        risk=risk,
        exit_kind=kind,
    )

    r_gross: float | None = None
    r_net: float | None = None
    if risk is not None:
        r_gross = direction * (exit_price - entry_price) / risk
        r_net = r_gross - entry_price * round_trip / risk

    return StrategyTrade(
        symbol=instrument.symbol,
        market=instrument.market,
        direction=direction,
        entry_index=position.entry_index,
        exit_index=exit_index,
        entry_time=int(times[position.entry_index]),
        exit_time=int(times[exit_index]),
        entry_price=entry_price,
        exit_price=exit_price,
        bars=exit_index - position.entry_index,
        gross=gross,
        net=gross - round_trip,
        notional=position.notional,
        mfe=path.mfe,
        mae=path.mae,
        mfe_pct=path.mfe_pct,
        mae_pct=path.mae_pct,
        risk=risk,
        r_gross=r_gross,
        r_net=r_net,
        exit_kind=kind,
        mfe_r=path.mfe_r,
        mae_r=path.mae_r,
        bars_to_mfe=path.bars_to_mfe,
        bars_to_mae=path.bars_to_mae,
        path_shape=path.path_shape,
    )
