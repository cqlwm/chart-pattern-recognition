"""L4.7 回测展示派生层：账户模拟（初始资金、每笔名义、多空杠杆与保证金）。

研究口径（1 单位名义、小数收益、算术加总）是唯一事实来源；本模块只把已平仓成交
换算成账户口径（USDT），不参与 `spec_hash`、台账与证据。
口径见 `.memory/57-tradingview-backtest-alignment-design.md` 第四节。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from .contracts import ExitKind, OpenPosition, StrategyTrade

_MAX_CURVE_POINTS = 300
_MAX_LEVERAGE = 100.0


class AccountSizing(StrEnum):
    """每笔成交名义的来源。"""

    FIXED_NOTIONAL = "fixed_notional"
    STRATEGY_NOTIONAL = "strategy_notional"


@dataclass(frozen=True, slots=True)
class AccountConfig:
    """账户模拟展示参数；不进入 `spec_hash`，不影响研究口径。"""

    initial_capital: float = 100_000.0
    sizing: AccountSizing = AccountSizing.FIXED_NOTIONAL
    order_notional: float = 100_000.0
    leverage_long: float = 1.0
    leverage_short: float = 1.0

    def __post_init__(self) -> None:
        if not isfinite(self.initial_capital) or self.initial_capital <= 0.0:
            raise ValueError(
                f"initial_capital 必须为正的有限数，实际 {self.initial_capital}"
            )
        if not isfinite(self.order_notional) or self.order_notional <= 0.0:
            raise ValueError(
                f"order_notional 必须为正的有限数，实际 {self.order_notional}"
            )
        _validate_leverage(self.leverage_long, "leverage_long")
        _validate_leverage(self.leverage_short, "leverage_short")


def _validate_leverage(value: float, name: str) -> None:
    if not isfinite(value) or value < 1.0 or value > _MAX_LEVERAGE:
        raise ValueError(
            f"{name} 必须在 [1, {_MAX_LEVERAGE:g}] 内，实际 {value}"
        )


DEFAULT_ACCOUNT = AccountConfig()


@dataclass(frozen=True, slots=True)
class PnLBreakdown:
    """账户口径的已实现 / 未实现浮动 / 含浮动总损益（U）。

    `realized_pnl` 只统计真正平仓的成交（排除 `ExitKind.OPEN` 估值成交）；
    `unrealized_pnl` 为帧末未平仓持仓按最后收盘估值并扣往返成本后的浮动盈亏；
    `total_pnl = realized_pnl + unrealized_pnl`，`MARK_OPEN` 下与全部成交的账户盈亏一致。
    """

    realized_pnl: float
    unrealized_pnl: float
    total_pnl: float
    realized_count: int
    open_count: int


@dataclass(frozen=True, slots=True)
class CurvePoint:
    """曲线上的一个点；`value=None` 表示该点无定义（如权益非正时的保证金利用率）。"""

    time: int
    value: float | None


@dataclass(frozen=True, slots=True)
class AccountCurve:
    """一次回测的账户口径派生结果。"""

    config: AccountConfig
    final_equity: float
    total_pnl: float
    total_return: float
    max_drawdown: float
    max_drawdown_pct: float
    avg_margin_used: float
    margin_efficiency: float | None
    margin_calls: int
    margin_call_bars: int
    total_liquidations: int
    equity_curve: tuple[CurvePoint, ...]
    drawdown_curve: tuple[CurvePoint, ...]
    margin_curve: tuple[CurvePoint, ...]
    margin_utilization_curve: tuple[CurvePoint, ...]


def trade_pnl_u(trade: StrategyTrade, config: AccountConfig) -> float:
    """单笔账户口径净盈亏（U）。"""
    if config.sizing is AccountSizing.FIXED_NOTIONAL:
        return config.order_notional * trade.net
    return trade.pnl


def trade_notional_u(trade: StrategyTrade, config: AccountConfig) -> float:
    """单笔账户口径名义（U），用于保证金占用。"""
    if config.sizing is AccountSizing.FIXED_NOTIONAL:
        return config.order_notional
    return trade.notional


def open_position_pnl_u(position: OpenPosition, config: AccountConfig) -> float:
    """帧末未平仓持仓的账户口径浮动净盈亏（U），与 `trade_pnl_u` 同一换算规则。"""
    if config.sizing is AccountSizing.FIXED_NOTIONAL:
        return config.order_notional * position.net
    return position.notional * position.net


def build_pnl_breakdown(
    trades: Sequence[StrategyTrade],
    open_positions: Sequence[OpenPosition],
    config: AccountConfig = DEFAULT_ACCOUNT,
) -> PnLBreakdown:
    """拆分已实现损益与未实现浮动损益（U）；`exit_kind=open` 的估值成交归入浮动。

    `open_positions` 始终包含帧末持仓（`DROP` 与 `MARK_OPEN` 都有），因此浮动
    只从 `open_positions` 计算一次，避免与 `MARK_OPEN` 的估值成交重复。
    """
    realized_trades = [trade for trade in trades if trade.exit_kind is not ExitKind.OPEN]
    realized_pnl = sum(trade_pnl_u(trade, config) for trade in realized_trades)
    unrealized_pnl = sum(open_position_pnl_u(position, config) for position in open_positions)
    return PnLBreakdown(
        realized_pnl=realized_pnl,
        unrealized_pnl=unrealized_pnl,
        total_pnl=realized_pnl + unrealized_pnl,
        realized_count=len(realized_trades),
        open_count=len(open_positions),
    )


def bar_equity(
    trades: Sequence[StrategyTrade],
    frame: DataFrame,
    config: AccountConfig = DEFAULT_ACCOUNT,
) -> NDArray[np.float64]:
    """逐根已实现权益（U）：第 i 根 = 初始资金 + Σ_{exit_index <= i} pnl_u。"""
    times = frame["time"].to_numpy(dtype=np.int64)
    length = int(times.shape[0])
    if length == 0:
        return np.empty(0, dtype=np.float64)
    pnl_by_exit = np.zeros(length, dtype=np.float64)
    for trade in trades:
        exit_index = int(trade.exit_index)
        if 0 <= exit_index < length:
            pnl_by_exit[exit_index] += trade_pnl_u(trade, config)
    return config.initial_capital + np.cumsum(pnl_by_exit)


def build_account_curve(
    trades: Sequence[StrategyTrade],
    frame: DataFrame,
    config: AccountConfig = DEFAULT_ACCOUNT,
) -> AccountCurve:
    """把已平仓成交换算成逐根已实现账户权益、回撤与保证金。

    只吃已平仓成交；帧末 `open_positions` 不进入本曲线。权益按 K 线收盘累计：
    第 i 根权益 = 初始资金 + 所有 `exit_index <= i` 的成交 U 盈亏。
    """
    times = frame["time"].to_numpy(dtype=np.int64)
    length = int(times.shape[0])
    if length == 0:
        return _empty_curve(config)

    equity = bar_equity(trades, frame, config)
    margin_diff = np.zeros(length + 1, dtype=np.float64)
    for trade in trades:
        start = max(0, int(trade.entry_index))
        end = min(length, int(trade.exit_index))
        if end > start:
            margin = trade_notional_u(trade, config) / _leverage(
                trade.direction, config
            )
            margin_diff[start] += margin
            margin_diff[end] -= margin

    initial = config.initial_capital
    peak = np.maximum.accumulate(np.maximum(equity, initial))
    drawdown = equity - peak
    margin_used = np.cumsum(margin_diff[:length])

    max_drawdown = float(drawdown.min())
    total_pnl = float(equity[-1] - initial)
    avg_margin_used = float(margin_used.mean())
    margin_efficiency = (
        float(total_pnl / avg_margin_used) if avg_margin_used > 0.0 else None
    )
    in_call = (margin_used > 0.0) & (equity < margin_used)
    margin_call_bars = int(in_call.sum())
    margin_calls = _count_runs(in_call)

    indices = sample_indices(length, _MAX_CURVE_POINTS)
    equity_curve = tuple(
        CurvePoint(time=int(times[i]), value=float(equity[i])) for i in indices
    )
    drawdown_curve = tuple(
        CurvePoint(time=int(times[i]), value=float(drawdown[i])) for i in indices
    )
    margin_curve = tuple(
        CurvePoint(time=int(times[i]), value=float(margin_used[i])) for i in indices
    )
    utilization_curve = tuple(
        CurvePoint(
            time=int(times[i]),
            value=(float(margin_used[i] / equity[i]) if equity[i] > 0.0 else None),
        )
        for i in indices
    )
    return AccountCurve(
        config=config,
        final_equity=float(equity[-1]),
        total_pnl=total_pnl,
        total_return=float(total_pnl / initial),
        max_drawdown=max_drawdown,
        max_drawdown_pct=float(max_drawdown / initial),
        avg_margin_used=avg_margin_used,
        margin_efficiency=margin_efficiency,
        margin_calls=margin_calls,
        margin_call_bars=margin_call_bars,
        total_liquidations=0,
        equity_curve=equity_curve,
        drawdown_curve=drawdown_curve,
        margin_curve=margin_curve,
        margin_utilization_curve=utilization_curve,
    )


def _leverage(direction: int, config: AccountConfig) -> float:
    if direction > 0:
        return config.leverage_long
    if direction < 0:
        return config.leverage_short
    raise ValueError(f"成交方向只能是 +1/-1，实际 {direction}")


def _count_runs(mask: NDArray[np.bool_]) -> int:
    count = 0
    previous = False
    for value in mask:
        current = bool(value)
        if current and not previous:
            count += 1
        previous = current
    return count


def sample_indices(
    length: int, max_points: int = _MAX_CURVE_POINTS
) -> list[int]:
    """按等距抽稀取下标，保留首尾；`length <= max_points` 时全取。"""
    if length <= max_points:
        return list(range(length))
    step = length / max_points
    indices = [min(length - 1, int(index * step)) for index in range(max_points)]
    indices[-1] = length - 1
    return indices


def _empty_curve(config: AccountConfig) -> AccountCurve:
    return AccountCurve(
        config=config,
        final_equity=config.initial_capital,
        total_pnl=0.0,
        total_return=0.0,
        max_drawdown=0.0,
        max_drawdown_pct=0.0,
        avg_margin_used=0.0,
        margin_efficiency=None,
        margin_calls=0,
        margin_call_bars=0,
        total_liquidations=0,
        equity_curve=(),
        drawdown_curve=(),
        margin_curve=(),
        margin_utilization_curve=(),
    )
