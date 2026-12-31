"""无重叠确认后的中间腿水平位：触及、突破、趋势持续与幅度。

规则（详见 `.memory/21-alpha-breakout-no-overlap-levels.md`，待写）：

- 三腿 `P0→P1→P2→P3`；中间腿 `P1→P2`，水平位取 `P1`；
- 做空（`P3=HIGH`）看上方压力：收盘 `> P1` 为突破；
- 做多（`P3=LOW`）看下方支撑：收盘 `< P1` 为突破；
- 从确认根 `B=P3.confirm_index` 的下一根开始检测，避免用信号根收盘前的 high/low；
- 触及（盘中 high/low）与突破（收盘）分开；突破/趋势均可右删失。

这是描述性研究，不是策略/证据：不写 evidence、不写台账、不计算成本。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import inf
from pathlib import Path
from typing import Literal

import numpy as np
from pandas import DataFrame

from ..core.atr import atr_series
from ..core.instruments import Instrument, Market
from ..core.intervals import interval_seconds
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..strategy.builtins.alpha_breakout_no_overlap import has_no_common_overlap
from ..strategy.data import load_corpus

Side = Literal["long", "short"]


@dataclass(frozen=True, slots=True)
class LevelEvent:
    """一次无重叠确认后的水平位事件。"""

    side: Side
    symbol: str
    no_overlap: bool
    signal_index: int
    signal_time: int
    signal_close: float
    level: float
    level_index: int
    level_time: int
    atr: float
    level_dist_atr: float
    level_dist_pct: float
    level_side_ok: bool
    touch_index: int | None
    touch_time: int | None
    touch_bars: int | None
    break_index: int | None
    break_time: int | None
    break_bars: int | None
    break_censored: bool
    bars_signal_to_break: int
    bars_touch_to_break: int | None
    break_before_reverse: bool
    reverse_index: int | None
    reverse_time: int | None
    trend_end_index: int
    trend_end_time: int
    trend_bars: int
    trend_censored: bool
    trend_return: float
    favorable_return: float
    mfe_pct: float
    mfe_atr: float
    bars_to_mfe: int
    mae_pct: float
    mae_atr: float
    bars_to_mae: int


@dataclass(frozen=True, slots=True)
class KaplanMeier:
    """简单右删失 Kaplan-Meier 曲线；`survival` 是仍未突破的概率。"""

    times: tuple[int, ...]
    survival: tuple[float, ...]
    median: float | None

    def at(self, horizon: int) -> float:
        """在 `horizon` 根处的生存率（最后一个 <= horizon 的台阶）。"""
        value = 1.0
        for time, survival in zip(self.times, self.survival, strict=True):
            if time > horizon:
                break
            value = survival
        return value


@dataclass(frozen=True, slots=True)
class CohortSummary:
    """按 cohort / side 汇总的水平位统计。"""

    cohort: str
    side: Side
    n_total: int
    n: int
    n_touch: int
    touch_rate: float
    n_break: int
    break_rate: float
    break_given_touch: float
    median_bars_to_touch: float | None
    signal_km: KaplanMeier
    touch_km: KaplanMeier
    median_trend_bars: float
    mean_trend_bars: float
    trend_censored_rate: float
    median_mfe_pct: float
    median_mfe_atr: float
    median_mae_pct: float
    median_mae_atr: float
    median_favorable_return: float
    median_level_dist_atr: float
    breaks_before_reverse: int
    break_before_reverse_rate: float
    horizons: tuple[int, ...]
    signal_survival: tuple[float, ...]
    touch_survival: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class DistanceBin:
    """按水平位距离分层的描述性汇总。"""

    cohort: str
    side: Side
    low: float
    high: float
    n: int
    touch_rate: float
    break_given_touch: float
    median_bars_signal_to_break: float | None
    median_bars_touch_to_break: float | None
    median_mfe_atr: float
    insufficient: bool


@dataclass(frozen=True, slots=True)
class PrebreakExcursion:
    """从信号到水平位被收盘突破之间，顺势方向的最远位移。"""

    cohort: str
    side: Side
    symbol: str
    signal_index: int
    break_index: int | None
    entry: float
    level: float
    atr: float
    mfe_pct: float
    mfe_atr: float
    level_mfe_pct: float
    level_mfe_atr: float
    bars_to_mfe: int
    censored: bool


@dataclass(frozen=True, slots=True)
class PrebreakSummary:
    """按 cohort/side 汇总突破前最远顺势位移。"""

    cohort: str
    side: Side
    n: int
    median_mfe_atr: float
    p90_mfe_atr: float
    max_mfe_atr: float
    median_mfe_pct: float
    max_mfe_pct: float
    median_level_mfe_atr: float
    p90_level_mfe_atr: float
    max_level_mfe_atr: float
    median_level_mfe_pct: float
    max_level_mfe_pct: float
    median_bars_to_mfe: float | None
    censored_rate: float


def build_level_events(
    frame: DataFrame,
    pivots: Sequence[ZigzagPivot],
    *,
    symbol: str,
    require_no_overlap: bool,
    atr_period: int = 8,
) -> list[LevelEvent]:
    """把折点序列转成水平位事件。

    只使用 `confirm_index` 已确认折点；信号根 `B` 的下一根才开始检测触及/突破。
    信号根是最后一根、ATR 未就绪或没有后续 K 线的折点会被跳过。
    """
    times = frame["time"].to_numpy(dtype=np.int64)
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    if not (
        times.size == high.size == low.size == close.size
    ):
        raise ValueError("OHLC 序列长度不一致")
    atr = atr_series(high, low, close, period=atr_period)
    last = int(times.size) - 1
    if last < 1:
        return []

    events: list[LevelEvent] = []
    for pivot_index, pivot in enumerate(pivots):
        confirm = pivot.confirm_index
        if confirm is None:
            continue
        if confirm < 0 or confirm >= int(times.size):
            raise ValueError(
                f"第 {pivot_index} 个折点的确认根 {confirm} 超出帧长 {times.size}"
            )
        if pivot_index < 3 or confirm >= last:
            continue
        no_overlap = has_no_common_overlap(pivots, pivot_index)
        if require_no_overlap and not no_overlap:
            continue

        middle = pivots[pivot_index - 2]
        level_index = int(middle.index)
        if level_index < 0 or level_index >= int(times.size):
            raise ValueError(f"水平位下标 {level_index} 超出帧长 {times.size}")
        level = float(middle.price)
        entry = float(close[confirm])
        atr_value = float(atr[confirm])
        if (
            not np.isfinite(entry)
            or entry <= 0.0
            or not np.isfinite(atr_value)
            or atr_value <= 0.0
        ):
            continue

        side: Side = (
            "long" if pivot.kind is PivotKind.LOW else "short"
        )
        level_dist_price = (
            level - entry if side == "short" else entry - level
        )
        level_dist_atr = level_dist_price / atr_value
        level_dist_pct = level_dist_price / entry
        level_side_ok = level_dist_price > 0.0

        next_pivot = (
            pivots[pivot_index + 1]
            if pivot_index + 1 < len(pivots)
            else None
        )
        reverse = (
            next_pivot.confirm_index if next_pivot is not None else None
        )
        if reverse is not None and reverse <= confirm:
            raise ValueError(
                f"反向确认根 {reverse} 不大于信号根 {confirm}"
            )
        if reverse is not None and reverse > last:
            reverse = None
        trend_end = reverse if reverse is not None else last
        if trend_end <= confirm:
            continue

        touch: int | None = None
        break_index: int | None = None
        for index in range(confirm + 1, last + 1):
            if touch is None and (
                (side == "short" and float(high[index]) >= level)
                or (side == "long" and float(low[index]) <= level)
            ):
                touch = index
            if break_index is None and (
                (side == "short" and float(close[index]) > level)
                or (side == "long" and float(close[index]) < level)
            ):
                break_index = index
            if touch is not None and break_index is not None:
                break

        window_high = high[confirm + 1 : trend_end + 1]
        window_low = low[confirm + 1 : trend_end + 1]
        if window_high.size == 0:
            continue
        if side == "short":
            mfe_move = max(0.0, entry - float(window_low.min()))
            mae_move = max(0.0, float(window_high.max()) - entry)
            mfe_offset = int(np.argmin(window_low))
            mae_offset = int(np.argmax(window_high))
        else:
            mfe_move = max(0.0, float(window_high.max()) - entry)
            mae_move = max(0.0, entry - float(window_low.min()))
            mfe_offset = int(np.argmax(window_high))
            mae_offset = int(np.argmin(window_low))

        trend_return = float(close[trend_end]) / entry - 1.0
        favorable_return = (
            -trend_return if side == "short" else trend_return
        )
        bars_signal_to_break = (
            break_index - confirm
            if break_index is not None
            else last - confirm
        )
        if touch is None:
            bars_touch_to_break: int | None = None
        elif break_index is not None:
            bars_touch_to_break = break_index - touch
        else:
            bars_touch_to_break = last - touch

        events.append(
            LevelEvent(
                side=side,
                symbol=symbol,
                no_overlap=no_overlap,
                signal_index=confirm,
                signal_time=int(times[confirm]),
                signal_close=entry,
                level=level,
                level_index=level_index,
                level_time=int(times[level_index]),
                atr=atr_value,
                level_dist_atr=level_dist_atr,
                level_dist_pct=level_dist_pct,
                level_side_ok=level_side_ok,
                touch_index=touch,
                touch_time=int(times[touch]) if touch is not None else None,
                touch_bars=touch - confirm if touch is not None else None,
                break_index=break_index,
                break_time=(
                    int(times[break_index])
                    if break_index is not None
                    else None
                ),
                break_bars=(
                    break_index - confirm
                    if break_index is not None
                    else None
                ),
                break_censored=break_index is None,
                bars_signal_to_break=bars_signal_to_break,
                bars_touch_to_break=bars_touch_to_break,
                break_before_reverse=(
                    break_index is not None
                    and reverse is not None
                    and break_index < reverse
                ),
                reverse_index=reverse,
                reverse_time=(
                    int(times[reverse]) if reverse is not None else None
                ),
                trend_end_index=trend_end,
                trend_end_time=int(times[trend_end]),
                trend_bars=trend_end - confirm,
                trend_censored=reverse is None,
                trend_return=trend_return,
                favorable_return=favorable_return,
                mfe_pct=mfe_move / entry,
                mfe_atr=mfe_move / atr_value,
                bars_to_mfe=mfe_offset + 1,
                mae_pct=mae_move / entry,
                mae_atr=mae_move / atr_value,
                bars_to_mae=mae_offset + 1,
            )
        )
    return events


def kaplan_meier(
    durations: Sequence[int],
    events: Sequence[bool],
) -> KaplanMeier:
    """右删失 Kaplan-Meier；`events=True` 表示观察到突破。"""
    if len(durations) != len(events):
        raise ValueError(
            f"duration/event 长度不一致：{len(durations)} vs {len(events)}"
        )
    duration_array = np.asarray(durations, dtype=np.int64)
    event_array = np.asarray(events, dtype=np.bool_)
    if duration_array.size == 0:
        return KaplanMeier(times=(), survival=(), median=None)
    if bool(np.any(duration_array < 0)):
        raise ValueError("duration 不能为负")

    unique_times = np.unique(duration_array)
    survival = 1.0
    times: list[int] = []
    survivals: list[float] = []
    for time in unique_times:
        at_risk = int(np.count_nonzero(duration_array >= time))
        deaths = int(
            np.count_nonzero(
                (duration_array == time) & event_array
            )
        )
        if at_risk <= 0:
            continue
        if deaths > 0:
            survival *= 1.0 - deaths / at_risk
        times.append(int(time))
        survivals.append(float(survival))
    median = next(
        (
            float(time)
            for time, value in zip(times, survivals, strict=True)
            if value <= 0.5
        ),
        None,
    )
    return KaplanMeier(
        times=tuple(times),
        survival=tuple(survivals),
        median=median,
    )


def summarize_cohort(
    events: Sequence[LevelEvent],
    *,
    cohort: str,
    side: Side,
    horizons: Sequence[int],
) -> CohortSummary:
    """按 side 汇总；默认只分析水平位在入场正确一侧的事件。"""
    if side not in ("long", "short"):
        raise ValueError(f"未知 side：{side}")
    horizon_tuple = tuple(int(value) for value in horizons)
    total = [event for event in events if event.side == side]
    analyzed = [event for event in total if event.level_side_ok]
    n = len(analyzed)
    if n == 0:
        empty = KaplanMeier(times=(), survival=(), median=None)
        return CohortSummary(
            cohort=cohort,
            side=side,
            n_total=len(total),
            n=0,
            n_touch=0,
            touch_rate=0.0,
            n_break=0,
            break_rate=0.0,
            break_given_touch=0.0,
            median_bars_to_touch=None,
            signal_km=empty,
            touch_km=empty,
            median_trend_bars=0.0,
            mean_trend_bars=0.0,
            trend_censored_rate=0.0,
            median_mfe_pct=0.0,
            median_mfe_atr=0.0,
            median_mae_pct=0.0,
            median_mae_atr=0.0,
            median_favorable_return=0.0,
            median_level_dist_atr=0.0,
            breaks_before_reverse=0,
            break_before_reverse_rate=0.0,
            horizons=horizon_tuple,
            signal_survival=tuple(1.0 for _ in horizon_tuple),
            touch_survival=tuple(1.0 for _ in horizon_tuple),
        )

    touched = [
        event for event in analyzed if event.touch_index is not None
    ]
    broken = [
        event for event in analyzed if event.break_index is not None
    ]
    touched_broken = [
        event for event in touched if event.break_index is not None
    ]
    touch_durations = [
        event.bars_touch_to_break
        for event in touched
        if event.bars_touch_to_break is not None
    ]
    touch_events = [
        event.break_index is not None
        for event in touched
        if event.bars_touch_to_break is not None
    ]
    signal_km = kaplan_meier(
        [event.bars_signal_to_break for event in analyzed],
        [event.break_index is not None for event in analyzed],
    )
    touch_km = kaplan_meier(touch_durations, touch_events)
    bars_to_touch = [
        event.touch_bars
        for event in touched
        if event.touch_bars is not None
    ]
    breaks_before_reverse = sum(
        1 for event in analyzed if event.break_before_reverse
    )

    return CohortSummary(
        cohort=cohort,
        side=side,
        n_total=len(total),
        n=n,
        n_touch=len(touched),
        touch_rate=len(touched) / n,
        n_break=len(broken),
        break_rate=len(broken) / n,
        break_given_touch=(
            len(touched_broken) / len(touched) if touched else 0.0
        ),
        median_bars_to_touch=(
            _median_optional([float(value) for value in bars_to_touch])
        ),
        signal_km=signal_km,
        touch_km=touch_km,
        median_trend_bars=_median_required(
            [float(event.trend_bars) for event in analyzed]
        ),
        mean_trend_bars=_mean_required(
            [float(event.trend_bars) for event in analyzed]
        ),
        trend_censored_rate=(
            sum(1 for event in analyzed if event.trend_censored) / n
        ),
        median_mfe_pct=_median_required(
            [event.mfe_pct for event in analyzed]
        ),
        median_mfe_atr=_median_required(
            [event.mfe_atr for event in analyzed]
        ),
        median_mae_pct=_median_required(
            [event.mae_pct for event in analyzed]
        ),
        median_mae_atr=_median_required(
            [event.mae_atr for event in analyzed]
        ),
        median_favorable_return=_median_required(
            [event.favorable_return for event in analyzed]
        ),
        median_level_dist_atr=_median_required(
            [event.level_dist_atr for event in analyzed]
        ),
        breaks_before_reverse=breaks_before_reverse,
        break_before_reverse_rate=(
            breaks_before_reverse / len(broken) if broken else 0.0
        ),
        horizons=horizon_tuple,
        signal_survival=tuple(
            signal_km.at(horizon) for horizon in horizon_tuple
        ),
        touch_survival=tuple(
            touch_km.at(horizon) for horizon in horizon_tuple
        ),
    )


def distance_bins(
    events: Sequence[LevelEvent],
    *,
    cohort: str,
    side: Side,
    edges: Sequence[float] = (0.0, 1.0, 2.0, 4.0, 6.0, 10.0, inf),
) -> list[DistanceBin]:
    """按 `level_dist_atr` 分层；最后一层用 inf 表示无上界。"""
    if len(edges) < 2:
        raise ValueError("edges 至少需要两个值")
    if any(left >= right for left, right in pairwise(edges)):
        raise ValueError("edges 必须严格递增")

    result: list[DistanceBin] = []
    for low, high in pairwise(edges):
        bucket = [
            event
            for event in events
            if event.side == side
            and event.level_side_ok
            and low <= event.level_dist_atr < high
        ]
        touched = [
            event for event in bucket if event.touch_index is not None
        ]
        touched_broken = [
            event
            for event in touched
            if event.break_index is not None
        ]
        touch_durations = [
            event.bars_touch_to_break
            for event in touched
            if event.bars_touch_to_break is not None
        ]
        touch_events = [
            event.break_index is not None
            for event in touched
            if event.bars_touch_to_break is not None
        ]
        curve = kaplan_meier(touch_durations, touch_events)
        signal_curve = kaplan_meier(
            [event.bars_signal_to_break for event in bucket],
            [event.break_index is not None for event in bucket],
        )
        result.append(
            DistanceBin(
                cohort=cohort,
                side=side,
                low=low,
                high=high,
                n=len(bucket),
                touch_rate=len(touched) / len(bucket) if bucket else 0.0,
                break_given_touch=(
                    len(touched_broken) / len(touched) if touched else 0.0
                ),
                median_bars_signal_to_break=signal_curve.median,
                median_bars_touch_to_break=curve.median,
                median_mfe_atr=(
                    _median_required([event.mfe_atr for event in bucket])
                    if bucket
                    else 0.0
                ),
                insufficient=len(bucket) < 10,
            )
        )
    return result


def prebreak_excursions(
    frame: DataFrame,
    events: Sequence[LevelEvent],
    *,
    cohort: str,
) -> list[PrebreakExcursion]:
    """从信号根下一根到水平位收盘突破（含突破根）的顺势最远位移。

    突破是收盘事件，突破根的盘中 high/low 仍发生在收盘前，因此计入；
    若水平位一直未突破，则观测到数据末端并标记 `censored=True`。
    """
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    if high.size != low.size:
        raise ValueError("high/low 长度不一致")
    last = int(high.size) - 1
    result: list[PrebreakExcursion] = []
    for event in events:
        if not event.level_side_ok:
            continue
        end = (
            event.break_index
            if event.break_index is not None
            else last
        )
        if end <= event.signal_index or event.signal_index + 1 > last:
            continue
        window_high = high[event.signal_index + 1 : end + 1]
        window_low = low[event.signal_index + 1 : end + 1]
        if window_high.size == 0:
            continue
        if event.side == "short":
            extreme = float(window_low.min())
            mfe_price = max(0.0, event.signal_close - extreme)
            level_mfe_price = max(0.0, event.level - extreme)
            offset = int(np.argmin(window_low))
        else:
            extreme = float(window_high.max())
            mfe_price = max(0.0, extreme - event.signal_close)
            level_mfe_price = max(0.0, extreme - event.level)
            offset = int(np.argmax(window_high))
        result.append(
            PrebreakExcursion(
                cohort=cohort,
                side=event.side,
                symbol=event.symbol,
                signal_index=event.signal_index,
                break_index=event.break_index,
                entry=event.signal_close,
                level=event.level,
                atr=event.atr,
                mfe_pct=mfe_price / event.signal_close,
                mfe_atr=mfe_price / event.atr,
                level_mfe_pct=level_mfe_price / event.signal_close,
                level_mfe_atr=level_mfe_price / event.atr,
                bars_to_mfe=offset + 1,
                censored=event.break_index is None,
            )
        )
    return result


def summarize_prebreak(
    excursions: Sequence[PrebreakExcursion],
    *,
    cohort: str,
    side: Side,
) -> PrebreakSummary:
    """汇总突破前最远顺势位移；`max` 是跨事件的最大值。"""
    selected = [
        item
        for item in excursions
        if item.cohort == cohort and item.side == side
    ]
    if not selected:
        return PrebreakSummary(
            cohort=cohort,
            side=side,
            n=0,
            median_mfe_atr=0.0,
            p90_mfe_atr=0.0,
            max_mfe_atr=0.0,
            median_mfe_pct=0.0,
            max_mfe_pct=0.0,
            median_level_mfe_atr=0.0,
            p90_level_mfe_atr=0.0,
            max_level_mfe_atr=0.0,
            median_level_mfe_pct=0.0,
            max_level_mfe_pct=0.0,
            median_bars_to_mfe=None,
            censored_rate=0.0,
        )
    mfe_atr = np.asarray(
        [item.mfe_atr for item in selected], dtype=np.float64
    )
    level_mfe_atr = np.asarray(
        [item.level_mfe_atr for item in selected], dtype=np.float64
    )
    return PrebreakSummary(
        cohort=cohort,
        side=side,
        n=len(selected),
        median_mfe_atr=float(np.median(mfe_atr)),
        p90_mfe_atr=float(np.percentile(mfe_atr, 90)),
        max_mfe_atr=float(mfe_atr.max()),
        median_mfe_pct=_median_required(
            [item.mfe_pct for item in selected]
        ),
        max_mfe_pct=max(item.mfe_pct for item in selected),
        median_level_mfe_atr=float(np.median(level_mfe_atr)),
        p90_level_mfe_atr=float(np.percentile(level_mfe_atr, 90)),
        max_level_mfe_atr=float(level_mfe_atr.max()),
        median_level_mfe_pct=_median_required(
            [item.level_mfe_pct for item in selected]
        ),
        max_level_mfe_pct=max(item.level_mfe_pct for item in selected),
        median_bars_to_mfe=_median_required(
            [float(item.bars_to_mfe) for item in selected]
        ),
        censored_rate=(
            sum(1 for item in selected if item.censored) / len(selected)
        ),
    )


def _median_required(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return float(np.median(np.asarray(values, dtype=np.float64)))


def _median_optional(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return float(np.median(np.asarray(values, dtype=np.float64)))


def _mean_required(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return float(np.mean(np.asarray(values, dtype=np.float64)))


SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
START = "2024-11-01"
END = "2026-11-01"
INTERVAL = "1h"
WARMUP_DAYS = 150
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_NAME = "ALPHA_BREAKOUT_NO_OVERLAP_LEVELS"


@dataclass(frozen=True, slots=True)
class LevelStudy:
    """一次水平位描述性研究的全部汇总。"""

    start: str
    end: str
    interval: str
    warmup_days: int
    atr_period: int
    atr_multiple: float
    symbols: tuple[str, ...]
    loaded_symbols: tuple[str, ...]
    skipped_symbols: tuple[str, ...]
    horizons: tuple[int, ...]
    horizon_labels: tuple[str, ...]
    summaries: tuple[CohortSummary, ...]
    bins: tuple[DistanceBin, ...]
    prebreak_summaries: tuple[PrebreakSummary, ...]


def run_study(
    *,
    start: str = START,
    end: str = END,
    interval: str = INTERVAL,
    symbols: Sequence[str] = SYMBOLS,
    atr_period: int = 8,
    atr_multiple: float = 1.0,
    warmup_days: int = WARMUP_DAYS,
    data_dir: Path = _DATA_DIR,
) -> LevelStudy:
    """加载 8 品种，生成 f1（无重叠）与 f0（全部确认）水平位事件并汇总。"""
    start_dt = _parse_day(start)
    end_dt = _parse_day(end)
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    warmup = start_dt - timedelta(days=warmup_days)
    horizons, horizon_labels = _horizon_config(interval)
    f1_events: list[LevelEvent] = []
    f0_events: list[LevelEvent] = []
    prebreak: dict[str, list[PrebreakExcursion]] = {
        "f1": [],
        "f0": [],
    }
    loaded: list[str] = []
    skipped: list[str] = []

    for symbol in symbols:
        frame = load_corpus(
            Instrument(Market.SPOT, symbol),
            interval,
            start=warmup,
            end=end_dt,
            data_dir=data_dir,
        )
        if len(frame) < 300:
            skipped.append(symbol)
            print(f"{symbol:<10} 跳过：bars={len(frame)}（需要 >=300）")
            continue
        loaded.append(symbol)
        result = zigzag_indicator(
            frame,
            atr_multiple=atr_multiple,
            period=atr_period,
        )
        for target, require_no_overlap, cohort in (
            (f1_events, True, "f1"),
            (f0_events, False, "f0"),
        ):
            events = [
                event
                for event in build_level_events(
                    frame,
                    result.pivots,
                    symbol=symbol,
                    require_no_overlap=require_no_overlap,
                    atr_period=atr_period,
                )
                if start_ts <= event.signal_time <= end_ts
            ]
            target.extend(events)
            prebreak[cohort].extend(
                prebreak_excursions(frame, events, cohort=cohort)
            )
        f1_here = sum(
            1 for event in f1_events if event.symbol == symbol
        )
        f0_here = sum(
            1 for event in f0_events if event.symbol == symbol
        )
        print(
            f"{symbol:<10} bars={len(frame):>7} "
            f"f1={f1_here} f0={f0_here}"
        )

    summaries: list[CohortSummary] = []
    bins: list[DistanceBin] = []
    prebreak_summaries: list[PrebreakSummary] = []
    for cohort, cohort_events in (("f1", f1_events), ("f0", f0_events)):
        for side in ("long", "short"):
            summaries.append(
                summarize_cohort(
                    cohort_events,
                    cohort=cohort,
                    side=side,
                    horizons=horizons,
                )
            )
            bins.extend(
                distance_bins(
                    cohort_events,
                    cohort=cohort,
                    side=side,
                )
            )
            prebreak_summaries.append(
                summarize_prebreak(
                    prebreak[cohort],
                    cohort=cohort,
                    side=side,
                )
            )
    return LevelStudy(
        start=start,
        end=end,
        interval=interval,
        warmup_days=warmup_days,
        atr_period=atr_period,
        atr_multiple=atr_multiple,
        symbols=tuple(symbols),
        loaded_symbols=tuple(loaded),
        skipped_symbols=tuple(skipped),
        horizons=horizons,
        horizon_labels=horizon_labels,
        summaries=tuple(summaries),
        bins=tuple(bins),
        prebreak_summaries=tuple(prebreak_summaries),
    )


def render_markdown(study: LevelStudy) -> str:
    """渲染人类可读的水平位描述性报告。"""
    lines = [
        "# AlphaTrend 突破翻转 × 三线无重叠：中间腿水平位",
        "",
        (f"- 窗口：{study.start} → {study.end}（{study.interval}，预热 "
        f"{study.warmup_days} 天）"),
        f"- 品种：{', '.join(study.loaded_symbols) or '无'}",
        (f"- 折点：`zigzag_indicator(period={study.atr_period}, "
        f"atr_multiple={study.atr_multiple:g})` 的已确认折点"),
        ("- 水平位：三条腿 `P0→P1→P2→P3` 的中间腿 `P1→P2`，取 `P1`；"
        "做空看上方压力，做多看下方支撑"),
        ("- 检测：从确认根 `B` 的下一根开始；触及 = 盘中 high/low 到达水平位，"
        "突破 = 收盘越过水平位；两者分开"),
        ("- 趋势段：从 `B` 到下一次反向确认根；价格幅度为收盘到收盘，"
        "MFE/MAE 为段内 high/low；突破/趋势均可右删失"),
        "- 主口径：f1 = 无重叠确认；f0 = 全部确认（含重叠）作为距离分层对照",
        "- 成本：无；这是结构描述，不是策略或证据；不写 evidence/ledger",
        "",
        "## 汇总",
        "",
        ("| cohort | side | n_total | n | 距离中位 | 触及率 | 突破率 | 突破/触及 | "
        "触及→突破中位 | 信号→突破中位 | 趋势根数 | MFE ATR | MAE ATR | "
        "顺势收益 | 破前反向 |"),
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for summary in study.summaries:
        lines.append(
            f"| {summary.cohort} | {summary.side} | "
            f"{summary.n_total} | {summary.n} | "
            f"{summary.median_level_dist_atr:.1f} | "
            f"{_rate(summary.touch_rate)} | {_rate(summary.break_rate)} | "
            f"{_rate(summary.break_given_touch)} | "
            f"{_median_text(summary.touch_km.median)} | "
            f"{_median_text(summary.signal_km.median)} | "
            f"{summary.median_trend_bars:.1f} | "
            f"{summary.median_mfe_atr:.2f} | "
            f"{summary.median_mae_atr:.2f} | "
            f"{_signed_pct(summary.median_favorable_return)} | "
            f"{_break_before_text(summary)} |"
        )

    lines += [
        "",
        "## 信号→突破生存率",
        "",
        "| cohort | side | n | " + " | ".join(study.horizon_labels) + " |",
        "| --- | --- | ---: | " + " | ".join("---:" for _ in study.horizons) + " |",
    ]
    for summary in study.summaries:
        values = " | ".join(
            _rate(value) for value in summary.signal_survival
        )
        lines.append(
            f"| {summary.cohort} | {summary.side} | {summary.n} | {values} |"
        )

    lines += [
        "",
        "## 触及→突破生存率（仅触及过的样本）",
        "",
        "| cohort | side | n_touch | " + " | ".join(study.horizon_labels) + " |",
        "| --- | --- | ---: | " + " | ".join("---:" for _ in study.horizons) + " |",
    ]
    for summary in study.summaries:
        values = " | ".join(
            _rate(value) for value in summary.touch_survival
        )
        lines.append(
            f"| {summary.cohort} | {summary.side} | "
            f"{summary.n_touch} | {values} |"
        )

    lines += [
        "",
        "## 按水平位距离分层（ATR）",
        "",
        ("| cohort | side | 距离 | n | 触及率 | 突破/触及 | 信号→突破中位 | "
        "触及→突破中位 | MFE ATR |"),
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in study.bins:
        label = (
            f"[{row.low:g}, {row.high:g})"
            if row.high != inf
            else f">={row.low:g}"
        )
        mark = " (样本不足)" if row.insufficient else ""
        lines.append(
            f"| {row.cohort} | {row.side} | {label} | {row.n}{mark} | "
            f"{_rate(row.touch_rate)} | {_rate(row.break_given_touch)} | "
            f"{_median_text(row.median_bars_signal_to_break)} | "
            f"{_median_text(row.median_bars_touch_to_break)} | "
            f"{row.median_mfe_atr:.2f} |"
        )

    lines += [
        "",
        "## 突破前最远顺势距离",
        "",
        ("| cohort | side | n | MFE 中位 ATR | MFE p90 ATR | MFE 中位% | MFE 最大% | "
        "P1→极值 中位 ATR | P1→极值 中位% | P1→极值 最大% | bars_to_MFE 中位 | 未突破 |"),
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for summary in study.prebreak_summaries:
        lines.append(
            f"| {summary.cohort} | {summary.side} | {summary.n} | "
            f"{summary.median_mfe_atr:.2f} | {summary.p90_mfe_atr:.2f} | "
            f"{_rate(summary.median_mfe_pct)} | {_rate(summary.max_mfe_pct)} | "
            f"{summary.median_level_mfe_atr:.2f} | "
            f"{_rate(summary.median_level_mfe_pct)} | "
            f"{_rate(summary.max_level_mfe_pct)} | "
            f"{_median_text(summary.median_bars_to_mfe)} | "
            f"{_rate(summary.censored_rate)} |"
        )

    lines += [
        "",
        "## 读法",
        "",
        ("- **先看触及率，再看突破率**：大多数事件根本没回踩到水平位时，"
        "“很久没破”可能只是距离远，不是位置强。"),
        "- `触及→突破` 是位置质量的更直接证据；`信号→突破` 还包含价格走向水平位的时间。",
        ("- 无重叠事件的水平位通常很远（看 f1 的距离中位与分层）；"
        "必须在同一距离层比较 f1 与 f0，不能把“远”误读成“硬”。"),
        ("- `MFE` 是从信号收盘到水平位突破前的最大顺势位移；"
        "`P1→极值` 从中间腿极值算起，包含信号价已经离 P1 的距离。"),
        ("- 突破根的盘中 high/low 计入（突破是收盘事件）；未突破事件右删失，"
        "`max` 是观测到的下界。"),
        ("- `顺势收益` 是收盘到收盘；MFE 可能更大，但到反向确认时已回吐；"
        "不要把 MFE 当成可实现收益。"),
        ("- f0 是同窗口的全部确认信号，按同一水平位距离分层后与 f1 对比；"
        "若 f1 在各距离层都不优于 f0，才说明“无重叠”本身有增量。"),
        ("- 1h 主窗口（2024-11 → 2026-11）此前已参与规则探索，只能算诊断；"
        "2021-01 → 2024-11 是干净确认窗口；1m 零成本只做复现，不是可交易证据。"),
        "- 不写 evidence、不写台账；若要基于水平位做入场/破位策略，必须新开预注册。",
        "",
        "## 复现",
        "",
        "```bash",
        ("uv run python -m chart_pattern_recognition.strategy."
        "alpha_breakout_no_overlap_levels_report"),
        "```",
        "",
        ("确认窗口：`--start 2021-01-01 --end 2024-11-01 "
        "--output-name ALPHA_BREAKOUT_NO_OVERLAP_LEVELS_2021_2024`。"),
        "",
        ("1m 复现：`--interval 1m --start 2026-05-18 --end 2026-11-18 "
        "--warmup-days 0 --data-dir .data/klines-halfyear "
        "--output-name ALPHA_BREAKOUT_NO_OVERLAP_LEVELS_1M`。"),
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="AlphaTrend 突破翻转 × 三线无重叠：中间腿水平位统计"
    )
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--interval", default=INTERVAL)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--atr-period", type=int, default=8)
    parser.add_argument("--atr-multiple", type=float, default=1.0)
    parser.add_argument("--warmup-days", type=int, default=WARMUP_DAYS)
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-name", default=_OUTPUT_NAME)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    symbols = tuple(
        part.strip() for part in args.symbols.split(",") if part.strip()
    )
    study = run_study(
        start=args.start,
        end=args.end,
        interval=args.interval,
        symbols=symbols,
        atr_period=args.atr_period,
        atr_multiple=args.atr_multiple,
        warmup_days=args.warmup_days,
        data_dir=args.data_dir,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(study)
    payload = {
        "start": study.start,
        "end": study.end,
        "interval": study.interval,
        "warmup_days": study.warmup_days,
        "atr_period": study.atr_period,
        "atr_multiple": study.atr_multiple,
        "symbols": list(study.symbols),
        "loaded_symbols": list(study.loaded_symbols),
        "skipped_symbols": list(study.skipped_symbols),
        "horizons": list(study.horizons),
        "horizon_labels": list(study.horizon_labels),
        "summaries": [asdict(summary) for summary in study.summaries],
        "bins": [asdict(row) for row in study.bins],
        "prebreak": [
            asdict(summary) for summary in study.prebreak_summaries
        ],
    }
    md_path = args.output_dir / f"{args.output_name}.md"
    json_path = args.output_dir / f"{args.output_name}.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(markdown)
    print(f"written: {md_path}")
    print(f"written: {json_path}")


def _horizon_config(interval: str) -> tuple[tuple[int, ...], tuple[str, ...]]:
    step = interval_seconds(interval)
    bars: list[int] = []
    labels: list[str] = []
    for label, hours in (
        ("4h", 4),
        ("1d", 24),
        ("3d", 72),
        ("1w", 168),
    ):
        horizon = max(1, round(hours * 3600 / step))
        if horizon in bars:
            continue
        bars.append(horizon)
        labels.append(label)
    return tuple(bars), tuple(labels)


def _rate(value: float) -> str:
    return f"{value:.1%}"


def _signed_pct(value: float) -> str:
    return f"{value:+.2%}"


def _median_text(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def _break_before_text(summary: CohortSummary) -> str:
    if summary.n_break == 0:
        return "—"
    return (
        f"{summary.breaks_before_reverse}/{summary.n_break} "
        f"({_rate(summary.break_before_reverse_rate)})"
    )


def _parse_day(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


if __name__ == "__main__":
    main()
