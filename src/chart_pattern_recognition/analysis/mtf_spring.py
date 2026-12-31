"""1h 失败下破 × 5m 结构确认的执行层（方案 B）。

流程（`mtf-spring-v1`）：

1. 1h 上下文：`HIGH -> LOW(LL, >=8 ATR) -> HIGH(LH, 4-8 ATR)`，P2 确认后武装；
2. 1h 扫单：P2 确认后 50 根内，首个收盘跌破 P1 的 1h 为 sweep；
   若先收盘站上 P2，则上下文作废；
3. 5m 入场：sweep 收盘后，等 5m 结构确认：
   - `choch`：收盘突破 sweep 前最后一个已确认 5m 摆动高点；
   - `hl`：sweep 后首个已确认 5m `LOW` 且标签 `HL`，在其确认根收盘入场；
4. 止损 = 5m 扫单低点 − 0.25 ATR；风险 0.5–3 ATR；目标 2R；200 根 5m 屏障。

所有判断只用 `confirm_index` 已到的折点/摆动点；不读取未来。
该模块只做执行层事实与成交模拟，不写 evidence。
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike
from pandas import DataFrame

from ..core.zigzag import PivotKind, ZigzagPivot
from .barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from .labels import PivotLabel, pivot_label
from .swings import Swing

__all__ = [
    "DEFAULT_MTF_SPRING_SPEC",
    "HtfContext",
    "MtfEntry",
    "MtfSpringSpec",
    "MtfTrade",
    "SweepEvent",
    "detect_htf_contexts",
    "find_choch_entry",
    "find_hl_entry",
    "find_post_sweep_choch_entry",
    "find_sweep",
    "simulate_entry",
]


@dataclass(frozen=True, slots=True)
class MtfSpringSpec:
    """执行层参数；`mtf-spring-v1` 之后不得原地调参。"""

    version: str = "mtf-spring-v1"
    htf_ll_min_atr: float = 8.0
    htf_lh_min_atr: float = 4.0
    htf_lh_max_atr: float = 8.0
    htf_max_wait_bars: int = 50
    ltf_max_wait_bars: int = 200
    ltf_max_hold_bars: int = 200
    stop_buffer_atr: float = 0.25
    min_risk_atr: float = 0.5
    max_risk_atr: float = 3.0
    label_epsilon_atr: float = 0.1
    reward_r: float = 2.0
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.htf_ll_min_atr <= 0.0:
            raise ValueError("htf_ll_min_atr 必须 > 0")
        if not 0.0 < self.htf_lh_min_atr < self.htf_lh_max_atr:
            raise ValueError("htf_lh_min_atr / htf_lh_max_atr 非法")
        if self.htf_max_wait_bars < 1 or self.ltf_max_wait_bars < 1:
            raise ValueError("等待窗口必须 >= 1")
        if self.ltf_max_hold_bars < 1:
            raise ValueError("ltf_max_hold_bars 必须 >= 1")
        if self.stop_buffer_atr < 0.0:
            raise ValueError("stop_buffer_atr 不能为负")
        if not 0.0 <= self.min_risk_atr < self.max_risk_atr:
            raise ValueError("风险区间非法")
        if self.reward_r <= 0.0:
            raise ValueError("reward_r 必须 > 0")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("成本不能为负")


DEFAULT_MTF_SPRING_SPEC = MtfSpringSpec()


@dataclass(frozen=True, slots=True)
class HtfContext:
    """1h 上下文：P0 HIGH → P1 LOW(LL) → P2 HIGH(LH)。"""

    symbol: str
    p0_high: ZigzagPivot
    p1_low: ZigzagPivot
    p2_high: ZigzagPivot
    arm_index: int
    arm_time: int


@dataclass(frozen=True, slots=True)
class SweepEvent:
    """1h 首次收盘跌破 P1 的事件。"""

    context: HtfContext
    sweep_index: int
    sweep_time: int
    sweep_close: float
    ready_time: int


@dataclass(frozen=True, slots=True)
class MtfEntry:
    """5m 结构确认后的入场。"""

    sweep: SweepEvent
    trigger: str
    entry_index: int
    entry_time: int
    entry_price: float
    stop_price: float
    risk: float
    risk_atr: float
    level: float | None
    ltf_low: float


@dataclass(frozen=True, slots=True)
class MtfTrade:
    """一次执行层成交与屏障结果。"""

    symbol: str
    context_arm_time: int
    sweep_time: int
    entry: MtfEntry
    reward_r: float
    outcome: BarrierKind
    exit_index: int
    exit_time: int
    exit_price: float
    r_gross: float | None
    r_net: float | None
    cost_r: float
    bars_held: int


def detect_htf_contexts(
    symbol: str,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    times: ArrayLike,
    *,
    settled_index: int,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> tuple[HtfContext, ...]:
    """扫描 1h 已确认折点，产出 `HIGH→LL→LH` 上下文。"""
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    time_arr = np.asarray(times, dtype=np.int64).reshape(-1)
    visible = tuple(
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= settled_index
    )
    if len(visible) < 3:
        return ()
    labels = _labels(visible, atr_arr, spec.label_epsilon_atr)
    contexts: list[HtfContext] = []
    for index in range(len(visible) - 2):
        p0 = visible[index]
        p1 = visible[index + 1]
        p2 = visible[index + 2]
        if (
            p0.kind is not PivotKind.HIGH
            or p1.kind is not PivotKind.LOW
            or p2.kind is not PivotKind.HIGH
        ):
            continue
        if labels[index + 1] is not PivotLabel.LL:
            continue
        if labels[index + 2] is not PivotLabel.LH:
            continue
        ll_atr = abs(p1.price - p0.price) / _safe_atr(atr_arr, p1.index)
        lh_atr = abs(p2.price - p1.price) / _safe_atr(atr_arr, p2.index)
        if ll_atr < spec.htf_ll_min_atr:
            continue
        if not spec.htf_lh_min_atr <= lh_atr <= spec.htf_lh_max_atr:
            continue
        arm_index = p2.confirm_index
        if arm_index is None or arm_index >= time_arr.shape[0]:
            continue
        contexts.append(
            HtfContext(
                symbol=symbol,
                p0_high=p0,
                p1_low=p1,
                p2_high=p2,
                arm_index=arm_index,
                arm_time=int(time_arr[arm_index]),
            )
        )
    return tuple(contexts)


def find_sweep(
    context: HtfContext,
    close: ArrayLike,
    times: ArrayLike,
    *,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> SweepEvent | None:
    """在 P2 确认后找首个收盘跌破 P1 的 1h；先站上 P2 则作废。"""
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    time_arr = np.asarray(times, dtype=np.int64).reshape(-1)
    if close_arr.shape != time_arr.shape:
        raise ValueError("close 与 times 长度必须一致")
    start = context.arm_index
    end = min(close_arr.shape[0] - 1, context.arm_index + spec.htf_max_wait_bars)
    for index in range(start, end + 1):
        value = float(close_arr[index])
        if not isfinite(value):
            continue
        if value > context.p2_high.price:
            return None
        if value < context.p1_low.price:
            return SweepEvent(
                context=context,
                sweep_index=index,
                sweep_time=int(time_arr[index]),
                sweep_close=value,
                ready_time=int(time_arr[index]) + 3600,
            )
    return None


def find_choch_entry(
    sweep: SweepEvent,
    bars: DataFrame,
    swings: Sequence[Swing],
    atr: ArrayLike,
    *,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> MtfEntry | None:
    """sweep 后首个收盘突破 5m 前高，入场；止损放扫单低点下方。"""
    times = _column(bars, "time")
    low = _column(bars, "low")
    close = _column(bars, "close")
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    sweep_ltf = int(bisect_left(times, sweep.ready_time))
    if sweep_ltf >= close.shape[0]:
        return None
    level = _last_confirmed_swing_high(swings, sweep_ltf)
    if level is None:
        return None
    end = min(close.shape[0] - 1, sweep_ltf + spec.ltf_max_wait_bars)
    for index in range(sweep_ltf, end + 1):
        if close[index] <= level.price:
            continue
        ltf_low = float(np.min(low[sweep_ltf : index + 1]))
        entry_price = float(close[index])
        scale = _safe_atr(atr_arr, index)
        stop_price = ltf_low - spec.stop_buffer_atr * scale
        risk = entry_price - stop_price
        risk_atr = risk / scale
        if not isfinite(risk) or not (
            spec.min_risk_atr <= risk_atr <= spec.max_risk_atr
        ):
            return None
        return MtfEntry(
            sweep=sweep,
            trigger="choch",
            entry_index=index,
            entry_time=int(times[index]),
            entry_price=entry_price,
            stop_price=stop_price,
            risk=risk,
            risk_atr=risk_atr,
            level=level.price,
            ltf_low=ltf_low,
        )
    return None


def find_post_sweep_choch_entry(
    sweep: SweepEvent,
    bars: DataFrame,
    swings: Sequence[Swing],
    atr: ArrayLike,
    *,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> MtfEntry | None:
    """sweep 后第一个已确认 5m 摆动高点；收盘突破它入场。

    与 `find_choch_entry` 的唯一区别：level 取 sweep **之后**第一个已确认
    摆动高点，而不是 sweep 前的最后一个高点。
    """
    times = _column(bars, "time")
    low = _column(bars, "low")
    close = _column(bars, "close")
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    sweep_ltf = int(bisect_left(times, sweep.ready_time))
    if sweep_ltf >= close.shape[0]:
        return None
    end = min(close.shape[0] - 1, sweep_ltf + spec.ltf_max_wait_bars)
    candidates = [
        swing
        for swing in swings
        if swing.kind is PivotKind.HIGH
        and swing.index >= sweep_ltf
        and swing.confirm_index <= end
    ]
    if not candidates:
        return None
    level = min(candidates, key=lambda swing: swing.index)
    start = max(sweep_ltf, level.confirm_index + 1)
    for index in range(start, end + 1):
        if close[index] <= level.price:
            continue
        ltf_low = float(np.min(low[sweep_ltf : index + 1]))
        entry_price = float(close[index])
        scale = _safe_atr(atr_arr, index)
        stop_price = ltf_low - spec.stop_buffer_atr * scale
        risk = entry_price - stop_price
        risk_atr = risk / scale
        if not isfinite(risk) or not (
            spec.min_risk_atr <= risk_atr <= spec.max_risk_atr
        ):
            return None
        return MtfEntry(
            sweep=sweep,
            trigger="post_choch",
            entry_index=index,
            entry_time=int(times[index]),
            entry_price=entry_price,
            stop_price=stop_price,
            risk=risk,
            risk_atr=risk_atr,
            level=level.price,
            ltf_low=ltf_low,
        )
    return None


def find_hl_entry(
    sweep: SweepEvent,
    bars: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> MtfEntry | None:
    """sweep 后首个已确认 5m HL，在确认根收盘入场。"""
    times = _column(bars, "time")
    low = _column(bars, "low")
    close = _column(bars, "close")
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    sweep_ltf = int(bisect_left(times, sweep.ready_time))
    if sweep_ltf >= close.shape[0]:
        return None
    visible = tuple(
        pivot
        for pivot in pivots
        if pivot.confirmed and pivot.confirm_index is not None
    )
    labels = _labels(visible, atr_arr, spec.label_epsilon_atr)
    for position, pivot in enumerate(visible):
        if pivot.kind is not PivotKind.LOW:
            continue
        if pivot.index < sweep_ltf:
            continue
        if labels[position] is not PivotLabel.HL:
            continue
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            continue
        if confirm_index > sweep_ltf + spec.ltf_max_wait_bars:
            return None
        entry_price = float(close[confirm_index])
        scale = _safe_atr(atr_arr, confirm_index)
        stop_price = pivot.price - spec.stop_buffer_atr * scale
        risk = entry_price - stop_price
        risk_atr = risk / scale
        if not isfinite(risk) or not (
            spec.min_risk_atr <= risk_atr <= spec.max_risk_atr
        ):
            return None
        ltf_low = float(np.min(low[sweep_ltf : confirm_index + 1]))
        return MtfEntry(
            sweep=sweep,
            trigger="hl",
            entry_index=confirm_index,
            entry_time=int(times[confirm_index]),
            entry_price=entry_price,
            stop_price=stop_price,
            risk=risk,
            risk_atr=risk_atr,
            level=pivot.price,
            ltf_low=ltf_low,
        )
    return None


def simulate_entry(
    entry: MtfEntry,
    bars: DataFrame,
    times: ArrayLike,
    *,
    reward_r: float | None = None,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> MtfTrade:
    """按 2R（默认）模拟成交；同根双触按止损。"""
    high = _column(bars, "high")
    low = _column(bars, "low")
    close = _column(bars, "close")
    time_arr = np.asarray(times, dtype=np.int64).reshape(-1)
    target_r = spec.reward_r if reward_r is None else reward_r
    if not isfinite(target_r) or target_r <= 0.0:
        raise ValueError("reward_r 必须 > 0")
    barrier = BarrierSpec(
        max_hold_bars=spec.ltf_max_hold_bars,
        fee=spec.fee,
        slippage=spec.slippage,
    )
    outcome = simulate_barrier_arrays(
        high,
        low,
        close,
        trigger_index=entry.entry_index,
        direction=1,
        entry=entry.entry_price,
        stop=entry.stop_price,
        target=entry.entry_price + target_r * entry.risk,
        spec=barrier,
    )
    return MtfTrade(
        symbol=entry.sweep.context.symbol,
        context_arm_time=entry.sweep.context.arm_time,
        sweep_time=entry.sweep.sweep_time,
        entry=entry,
        reward_r=target_r,
        outcome=outcome.kind,
        exit_index=outcome.exit_index,
        exit_time=int(time_arr[outcome.exit_index]),
        exit_price=outcome.exit_price,
        r_gross=outcome.r_gross,
        r_net=outcome.r_net,
        cost_r=outcome.cost_r,
        bars_held=outcome.bars_held,
    )


def _labels(
    pivots: Sequence[ZigzagPivot],
    atr: np.ndarray,
    epsilon_atr: float,
) -> tuple[PivotLabel, ...]:
    labels: list[PivotLabel] = []
    previous_high: ZigzagPivot | None = None
    previous_low: ZigzagPivot | None = None
    for pivot in pivots:
        if pivot.kind is PivotKind.HIGH:
            label = (
                pivot_label(
                    pivot.price,
                    previous_high.price,
                    _safe_atr(atr, pivot.index),
                    "high",
                    epsilon_atr,
                )
                if previous_high is not None
                else PivotLabel.NA
            )
            previous_high = pivot
        else:
            label = (
                pivot_label(
                    pivot.price,
                    previous_low.price,
                    _safe_atr(atr, pivot.index),
                    "low",
                    epsilon_atr,
                )
                if previous_low is not None
                else PivotLabel.NA
            )
            previous_low = pivot
        labels.append(label)
    return tuple(labels)


def _last_confirmed_swing_high(
    swings: Sequence[Swing],
    visible_index: int,
) -> Swing | None:
    highs = [
        swing
        for swing in swings
        if swing.kind is PivotKind.HIGH and swing.confirm_index <= visible_index
    ]
    if not highs:
        return None
    return max(highs, key=lambda swing: swing.index)


def _safe_atr(atr: np.ndarray, index: int) -> float:
    if index < 0 or index >= atr.shape[0]:
        return float("nan")
    return float(atr[index])


def _column(bars: DataFrame, name: str) -> np.ndarray:
    return np.asarray(bars[name], dtype=np.float64).reshape(-1)
