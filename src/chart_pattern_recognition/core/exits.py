"""L4c 交易计划：结构止损、分层止盈与跟踪退出。

形态层只描述结构；本模块把形态翻译成价位，并按 K 线逐根模拟成交。
纯函数：不碰网络、不读盘，AlphaTrend 数组由调用方传入。

口径见 `.memory/02-domain-model.md` 与 `.memory/04-evaluation.md`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from .patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    neckline_price,
)
from .zigzag import PivotKind, ZigzagPivot

_high = "high"
_low = "low"
_close = "close"


class ExitMode(StrEnum):
    """出场模式。"""

    FIXED_ATR = "fixed_atr"
    STRUCTURE_LADDER = "structure_ladder"


class TrailMode(StrEnum):
    """runner 的跟踪退出方式。"""

    NONE = "none"
    ALPHA_BREAKOUT = "alpha_breakout"
    ALPHA_CLOSE = "alpha_close"
    CHANDELIER = "chandelier"


class FillReason(StrEnum):
    """单笔成交原因。"""

    STOP = "stop"
    BREAKEVEN = "breakeven"
    TP1 = "tp1"
    TP2 = "tp2"
    TRAIL = "trail"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class ExitSpec:
    """结构出场参数。

    Attributes
    ----------
    stop_atr_floor : float
        结构止损之外的最小 ATR 距离。
    stop_buffer_atr : float
        AlphaTrend 止损线的缓冲，防止贴线噪音。
    max_stop_atr : float
        结构止损的最大风险距离；超过时按该 ATR 距离截断，避免宽止损吞掉 R。
    min_tp1_atr : float
        TP1 的最小 ATR 距离，避免目标被成本吃掉。
    tp2_atr : float
        TP2 的 ATR 目标。
    tp1_fraction / tp2_fraction / runner_fraction : float
        分层仓位，三者之和必须为 1。
    move_stop_to_breakeven : bool
        TP1 成交后是否把止损移到入场价。
    trail_mode : TrailMode
        runner 的退出方式。
    chandelier_atr : float
        Chandelier 跟踪距离。
    max_hold_bars : int
        最长持仓；与下一个折点确认取较早者。
    fee / slippage : float
        单边成本，与 Episode 同一口径。
    """

    stop_atr_floor: float = 1.0
    stop_buffer_atr: float = 0.1
    max_stop_atr: float = 2.0
    min_tp1_atr: float = 1.0
    tp2_atr: float = 1.8
    tp1_fraction: float = 0.5
    tp2_fraction: float = 0.3
    runner_fraction: float = 0.2
    move_stop_to_breakeven: bool = True
    trail_mode: TrailMode = TrailMode.ALPHA_BREAKOUT
    chandelier_atr: float = 3.0
    max_hold_bars: int = 60
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if self.stop_atr_floor <= 0.0:
            raise ValueError("stop_atr_floor 必须为正")
        if self.stop_buffer_atr < 0.0:
            raise ValueError("stop_buffer_atr 不能为负")
        if self.max_stop_atr <= 0.0:
            raise ValueError("max_stop_atr 必须为正")
        if self.min_tp1_atr <= 0.0:
            raise ValueError("min_tp1_atr 必须为正")
        if self.tp2_atr <= 0.0:
            raise ValueError("tp2_atr 必须为正")
        total = self.tp1_fraction + self.tp2_fraction + self.runner_fraction
        if any(
            fraction < 0.0 or fraction > 1.0
            for fraction in (
                self.tp1_fraction,
                self.tp2_fraction,
                self.runner_fraction,
            )
        ):
            raise ValueError("分层份额必须在 0~1 之间")
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"分层份额之和必须为 1，实际 {total}")
        if self.chandelier_atr <= 0.0:
            raise ValueError("chandelier_atr 必须为正")
        if self.max_hold_bars <= 0:
            raise ValueError("max_hold_bars 必须为正")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")


DEFAULT_EXIT_SPEC = ExitSpec()


@dataclass(frozen=True, slots=True)
class ExitPlan:
    """入场时确定的出场价位与时间边界。"""

    mode: ExitMode
    pattern_id: str
    kind: PatternKind
    direction: int
    entry_index: int
    entry_price: float
    atr: float
    stop_price: float
    tp1_price: float
    tp2_price: float | None
    neckline_price: float | None
    tp1_fraction: float
    tp2_fraction: float
    runner_fraction: float
    trail_mode: TrailMode
    boundary_index: int


@dataclass(frozen=True, slots=True)
class ExitFill:
    """一笔分层成交。"""

    fraction: float
    index: int
    price: float
    reason: FillReason


@dataclass(frozen=True, slots=True)
class TradeResult:
    """一次交易计划的模拟结果。"""

    plan: ExitPlan
    fills: tuple[ExitFill, ...]
    r_gross: float
    r_net: float
    mfe_atr: float
    mae_atr: float
    exit_index: int
    final_reason: FillReason


def build_exit_plan(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
    pivots: Sequence[ZigzagPivot],
    alpha_value: ArrayLike,
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
    *,
    entry_index: int | None = None,
) -> ExitPlan | None:
    """把已确认形态翻译成结构止损 + 分层止盈计划。

    Returns
    -------
    ExitPlan | None
        forming、无 entry、无有效目标或边界非法时返回 None。
    """
    setup = _setup(pattern, bars, atr, entry_index)
    if setup is None:
        return None
    entry_index, entry_price, atr_value, direction = setup

    alpha_arr = _as_array(alpha_value, "alpha_value")
    if alpha_arr.shape[0] != _length(bars):
        raise ValueError("alpha_value 与行情长度不一致")

    neckline = _neckline_price(pattern, entry_index, direction)
    stop = _stop_price(
        direction=direction,
        entry_price=entry_price,
        atr=atr_value,
        neckline=neckline,
        alpha_value=float(alpha_arr[entry_index]),
        spec=spec,
    )
    levels = _prior_levels(
        pivots=pivots,
        entry_index=entry_index,
        entry_price=entry_price,
        direction=direction,
    )
    tp1, tp2 = _targets(
        direction=direction,
        entry_price=entry_price,
        atr=atr_value,
        levels=levels,
        spec=spec,
    )
    if tp1 is None:
        return None

    if tp2 is None:
        tp2_fraction = 0.0
        runner_fraction = 1.0 - spec.tp1_fraction
    else:
        tp2_fraction = spec.tp2_fraction
        runner_fraction = spec.runner_fraction

    boundary = _boundary(
        entry_index=entry_index,
        length=_length(bars),
        pivots=pivots,
        max_hold_bars=spec.max_hold_bars,
    )
    if boundary is None:
        return None

    return ExitPlan(
        mode=ExitMode.STRUCTURE_LADDER,
        pattern_id=pattern.id,
        kind=pattern.kind,
        direction=direction,
        entry_index=entry_index,
        entry_price=entry_price,
        atr=atr_value,
        stop_price=stop,
        tp1_price=tp1,
        tp2_price=tp2,
        neckline_price=neckline,
        tp1_fraction=spec.tp1_fraction,
        tp2_fraction=tp2_fraction,
        runner_fraction=runner_fraction,
        trail_mode=spec.trail_mode,
        boundary_index=boundary,
    )


def build_fixed_atr_plan(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
    pivots: Sequence[ZigzagPivot],
    *,
    tp_atr: float = 2.0,
    sl_atr: float = 1.0,
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
    entry_index: int | None = None,
) -> ExitPlan | None:
    """同入场的固定 ATR 单屏障计划，作为结构出场的对照。"""
    if tp_atr <= 0.0 or sl_atr <= 0.0:
        raise ValueError("tp_atr / sl_atr 必须为正")
    setup = _setup(pattern, bars, atr, entry_index)
    if setup is None:
        return None
    entry_index, entry_price, atr_value, direction = setup

    stop = entry_price - direction * sl_atr * atr_value
    tp1 = entry_price + direction * tp_atr * atr_value
    boundary = _boundary(
        entry_index=entry_index,
        length=_length(bars),
        pivots=pivots,
        max_hold_bars=spec.max_hold_bars,
    )
    if boundary is None:
        return None

    return ExitPlan(
        mode=ExitMode.FIXED_ATR,
        pattern_id=pattern.id,
        kind=pattern.kind,
        direction=direction,
        entry_index=entry_index,
        entry_price=entry_price,
        atr=atr_value,
        stop_price=stop,
        tp1_price=tp1,
        tp2_price=None,
        neckline_price=None,
        tp1_fraction=1.0,
        tp2_fraction=0.0,
        runner_fraction=0.0,
        trail_mode=TrailMode.NONE,
        boundary_index=boundary,
    )


def simulate_exit(
    plan: ExitPlan,
    bars: DataFrame,
    atr: ArrayLike,
    alpha_value: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
) -> TradeResult:
    """按 K 线逐根模拟分层成交。

    Raises
    ------
    ValueError
        数组长度不一致、entry/boundary 非法，或成交份额无法收敛。
    """
    high = _column(bars, _high)
    low = _column(bars, _low)
    close = _column(bars, _close)
    atr_arr = _as_array(atr, "atr")
    alpha_arr = _as_array(alpha_value, "alpha_value")
    trend_arr = _as_array(trend, "trend")
    breakout_arr = np.asarray(is_breakout, dtype=np.bool_)
    length = int(close.shape[0])
    for name, arr in (
        ("high", high),
        ("low", low),
        ("atr", atr_arr),
        ("alpha_value", alpha_arr),
        ("trend", trend_arr),
        ("is_breakout", breakout_arr),
    ):
        if arr.shape[0] != length:
            raise ValueError(f"{name} 与行情长度不一致")

    entry = plan.entry_index
    boundary = min(plan.boundary_index, length - 1)
    if not 0 <= entry < boundary:
        raise ValueError(f"entry={entry} 或 boundary={boundary} 非法")

    entry_price = plan.entry_price
    direction = plan.direction
    atr_value = plan.atr
    remaining = 1.0
    stop = plan.stop_price
    tp1_done = False
    tp2_done = False
    fills: list[ExitFill] = []

    for j in range(entry + 1, boundary + 1):
        if _hit_stop(direction, stop, float(high[j]), float(low[j])):
            reason = (
                FillReason.BREAKEVEN
                if tp1_done and abs(stop - entry_price) <= 1e-9
                else FillReason.STOP
            )
            _append_fill(fills, remaining, j, stop, reason)
            remaining = 0.0
            break

        if (
            not tp1_done
            and plan.tp1_fraction > 0.0
            and _hit_target(direction, plan.tp1_price, float(high[j]), float(low[j]))
        ):
            _append_fill(fills, plan.tp1_fraction, j, plan.tp1_price, FillReason.TP1)
            remaining -= plan.tp1_fraction
            tp1_done = True
            if spec.move_stop_to_breakeven:
                stop = (
                    min(stop, entry_price)
                    if direction < 0
                    else max(stop, entry_price)
                )

        if (
            tp1_done
            and not tp2_done
            and plan.tp2_price is not None
            and plan.tp2_fraction > 0.0
            and _hit_target(
                direction, plan.tp2_price, float(high[j]), float(low[j])
            )
        ):
            _append_fill(fills, plan.tp2_fraction, j, plan.tp2_price, FillReason.TP2)
            remaining -= plan.tp2_fraction
            tp2_done = True

        if remaining <= 1e-12:
            break

        if tp1_done and remaining > 1e-12:
            if plan.trail_mode is TrailMode.ALPHA_BREAKOUT:
                if bool(breakout_arr[j]) and int(trend_arr[j]) * direction < 0:
                    _append_fill(
                        fills, remaining, j, float(close[j]), FillReason.TRAIL
                    )
                    remaining = 0.0
                    break
            elif plan.trail_mode is TrailMode.ALPHA_CLOSE:
                alpha_j = float(alpha_arr[j])
                if isfinite(alpha_j) and (
                    (direction < 0 and float(close[j]) > alpha_j)
                    or (direction > 0 and float(close[j]) < alpha_j)
                ):
                    _append_fill(
                        fills, remaining, j, float(close[j]), FillReason.TRAIL
                    )
                    remaining = 0.0
                    break
            elif plan.trail_mode is TrailMode.CHANDELIER:
                if direction < 0:
                    extreme = float(np.min(low[entry:j]))
                    stop = min(stop, extreme + spec.chandelier_atr * atr_value)
                else:
                    extreme = float(np.max(high[entry:j]))
                    stop = max(stop, extreme - spec.chandelier_atr * atr_value)
                if _hit_stop(direction, stop, float(high[j]), float(low[j])):
                    _append_fill(
                        fills, remaining, j, stop, FillReason.TRAIL
                    )
                    remaining = 0.0
                    break

    if remaining > 1e-12:
        _append_fill(
            fills, remaining, boundary, float(close[boundary]), FillReason.TIMEOUT
        )

    if not fills:
        raise ValueError("模拟未产生任何成交")
    total = sum(fill.fraction for fill in fills)
    if abs(total - 1.0) > 1e-9:
        raise ValueError(f"成交份额之和必须为 1，实际 {total}")

    r_gross = sum(
        fill.fraction * direction * (fill.price - entry_price) / atr_value
        for fill in fills
    )
    cost = entry_price * (2 * spec.fee + 2 * spec.slippage) / atr_value
    mfe_atr, mae_atr = _excursions(
        entry=entry,
        exit_index=fills[-1].index,
        entry_price=entry_price,
        direction=direction,
        high=high,
        low=low,
        atr=atr_value,
    )

    return TradeResult(
        plan=plan,
        fills=tuple(fills),
        r_gross=r_gross,
        r_net=r_gross - cost,
        mfe_atr=mfe_atr,
        mae_atr=mae_atr,
        exit_index=fills[-1].index,
        final_reason=fills[-1].reason,
    )


def _setup(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
    requested_entry: int | None = None,
) -> tuple[int, float, float, int] | None:
    if pattern.status is not PatternStatus.CONFIRMED:
        return None
    confirmed = pattern.confirmed_at_index
    if confirmed is None:
        return None
    entry_index = confirmed if requested_entry is None else requested_entry
    if entry_index < confirmed:
        return None
    if pattern.direction is PatternDirection.BULLISH:
        direction = 1
    elif pattern.direction is PatternDirection.BEARISH:
        direction = -1
    else:
        return None

    close = _column(bars, _close)
    atr_arr = _as_array(atr, "atr")
    length = int(close.shape[0])
    if atr_arr.shape[0] != length:
        raise ValueError("atr 与行情长度不一致")
    if not 0 <= entry_index < length:
        return None
    entry_price = float(close[entry_index])
    atr_value = float(atr_arr[entry_index])
    if not isfinite(atr_value) or atr_value <= 0.0:
        return None
    return entry_index, entry_price, atr_value, direction


def _neckline_price(
    pattern: PatternMatch,
    entry_index: int,
    direction: int,
) -> float | None:
    value = neckline_price(pattern, entry_index)
    if value is not None:
        return value
    if direction < 0:
        highs = [
            point.price
            for point in pattern.points
            if point.kind is PivotKind.HIGH
        ]
        return max(highs) if highs else None
    lows = [point.price for point in pattern.points if point.kind is PivotKind.LOW]
    return min(lows) if lows else None


def _stop_price(
    *,
    direction: int,
    entry_price: float,
    atr: float,
    neckline: float | None,
    alpha_value: float,
    spec: ExitSpec,
) -> float:
    structural = neckline if neckline is not None else entry_price
    if direction < 0:
        structural_stop = structural + spec.stop_atr_floor * atr
        alpha_stop = (
            alpha_value + spec.stop_buffer_atr * atr
            if isfinite(alpha_value)
            else structural_stop
        )
        stop = max(structural_stop, alpha_stop)
        stop = min(stop, entry_price + spec.max_stop_atr * atr)
        if stop <= entry_price:
            stop = entry_price + spec.stop_atr_floor * atr
        return stop
    structural_stop = structural - spec.stop_atr_floor * atr
    alpha_stop = (
        alpha_value - spec.stop_buffer_atr * atr
        if isfinite(alpha_value)
        else structural_stop
    )
    stop = min(structural_stop, alpha_stop)
    stop = max(stop, entry_price - spec.max_stop_atr * atr)
    if stop >= entry_price:
        stop = entry_price - spec.stop_atr_floor * atr
    return stop


def _prior_levels(
    *,
    pivots: Sequence[ZigzagPivot],
    entry_index: int,
    entry_price: float,
    direction: int,
) -> list[float]:
    known = [
        pivot
        for pivot in pivots
        if pivot.index < entry_index
        and pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= entry_index
    ]
    if direction < 0:
        prices = {
            float(pivot.price)
            for pivot in known
            if pivot.kind is PivotKind.LOW and pivot.price < entry_price
        }
        return sorted(prices, reverse=True)
    prices = {
        float(pivot.price)
        for pivot in known
        if pivot.kind is PivotKind.HIGH and pivot.price > entry_price
    }
    return sorted(prices)


def _targets(
    *,
    direction: int,
    entry_price: float,
    atr: float,
    levels: Sequence[float],
    spec: ExitSpec,
) -> tuple[float | None, float | None]:
    if direction < 0:
        tp1_atr = entry_price - spec.min_tp1_atr * atr
        tp1 = min(levels[0], tp1_atr) if levels else tp1_atr
        if tp1 >= entry_price:
            tp1 = tp1_atr
        tp2_atr = entry_price - spec.tp2_atr * atr
        next_levels = [price for price in levels if price < tp1 - 1e-12]
        candidates = [tp2_atr]
        if next_levels:
            candidates.append(next_levels[0])
        candidates = [price for price in candidates if price < tp1 - 1e-12]
        tp2 = max(candidates) if candidates else None
        return tp1, tp2

    tp1_atr = entry_price + spec.min_tp1_atr * atr
    tp1 = max(levels[0], tp1_atr) if levels else tp1_atr
    if tp1 <= entry_price:
        tp1 = tp1_atr
    tp2_atr = entry_price + spec.tp2_atr * atr
    next_levels = [price for price in levels if price > tp1 + 1e-12]
    candidates = [tp2_atr]
    if next_levels:
        candidates.append(next_levels[0])
    candidates = [price for price in candidates if price > tp1 + 1e-12]
    tp2 = min(candidates) if candidates else None
    return tp1, tp2


def _boundary(
    *,
    entry_index: int,
    length: int,
    pivots: Sequence[ZigzagPivot],
    max_hold_bars: int,
) -> int | None:
    future = [
        int(pivot.confirm_index)
        for pivot in pivots
        if pivot.index > entry_index
        and pivot.confirm_index is not None
        and int(pivot.confirm_index) > entry_index
    ]
    candidate = min(future) if future else entry_index + max_hold_bars
    boundary = min(candidate, entry_index + max_hold_bars, length - 1)
    if boundary <= entry_index:
        return None
    return boundary


def _hit_target(
    direction: int,
    target: float,
    high: float,
    low: float,
) -> bool:
    return high >= target if direction > 0 else low <= target


def _hit_stop(
    direction: int,
    stop: float,
    high: float,
    low: float,
) -> bool:
    return high >= stop if direction < 0 else low <= stop


def _append_fill(
    fills: list[ExitFill],
    fraction: float,
    index: int,
    price: float,
    reason: FillReason,
) -> None:
    if fraction <= 1e-12:
        return
    fills.append(
        ExitFill(
            fraction=float(fraction),
            index=int(index),
            price=float(price),
            reason=reason,
        )
    )


def _excursions(
    *,
    entry: int,
    exit_index: int,
    entry_price: float,
    direction: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    atr: float,
) -> tuple[float, float]:
    window_high = float(np.max(high[entry : exit_index + 1]))
    window_low = float(np.min(low[entry : exit_index + 1]))
    if direction > 0:
        mfe = window_high - entry_price
        mae = entry_price - window_low
    else:
        mfe = entry_price - window_low
        mae = window_high - entry_price
    return max(mfe, 0.0) / atr, max(mae, 0.0) / atr


def _column(bars: DataFrame, name: str) -> NDArray[np.float64]:
    return bars[name].to_numpy(dtype=np.float64)


def _as_array(values: ArrayLike, name: str) -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 必须是一维数组")
    return arr


def _length(bars: DataFrame) -> int:
    return int(bars.shape[0])
