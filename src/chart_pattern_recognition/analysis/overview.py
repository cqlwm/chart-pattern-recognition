"""L4.5 行情概览：symbol 级、固定多周期、只描述事实。

概览不是决策对象：不输出 action / 理由 / 情景 / 入场 / 止损 / 目标 / 仓位。
每个周期独立 as-of（最后一根已收盘 K 线），由 ``build_timeframe_overview`` 生成一行；
symbol 级固定五周期的聚合在 server 层完成。

设计约束：

- 复用 ``snapshot``：结构、regime、关键位、confirmed 形态、数据质量都来自
  ``MarketSnapshot``；本模块只补 bar 涨跌/振幅、AlphaTrend 段状态与触及、
  EMA200×zigzag 交叉与 EMA 关键位。
- 先截断到 ``as_of_index`` 再 ``prepare_inputs``，保证 forming 折点不会被未来行改写。
- 纯函数：不 import FastAPI，不做 IO。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import isfinite
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.intervals import SUPPORTED_INTERVALS
from ..core.patterns import DEFAULT_PATTERN_SPEC
from ..core.zigzag import PivotKind, ZigzagPivot
from .key_levels import (
    REFERENCE_INTERVAL,
    KeyLevelFact,
    KeyLevelFrame,
    KeyLevelTable,
    aggregate_key_levels,
    build_key_level_facts,
)
from .labels import PivotLabel
from .range import RangeLocation, RangeShape, range_context, shape_from_labels
from .snapshot import (
    DEFAULT_SNAPSHOT_SPEC,
    DataQuality,
    LevelKind,
    LevelSource,
    MarketSnapshot,
    PatternFact,
    PivotFact,
    RegimeSnapshot,
    SnapshotInputs,
    SnapshotSpec,
    StructureState,
    TrendSide,
    build_snapshot,
    prepare_inputs,
)

OVERVIEW_VERSION = "overview-v2"

_ZERO_EPS = 1e-12
_HIGH = "high"
_LOW = "low"
_CLOSE = "close"
_TREND = "trend"
_IS_BREAKOUT = "is_breakout"


class BarDirection(StrEnum):
    """最后一根已收盘 K 线相对前一根收盘的方向。"""

    UP = "up"
    DOWN = "down"
    FLAT = "flat"
    UNKNOWN = "unknown"


class AlphaTrendState(StrEnum):
    """AlphaTrend 当前段方向。"""

    BULLISH = "bullish"
    BEARISH = "bearish"
    UNKNOWN = "unknown"


class TouchFact(StrEnum):
    """as-of 当根是否触及 AlphaValue。"""

    CLOSE_BREACH = "close_breach"
    WICK = "wick"
    NONE = "none"


class OverviewLevelSource(StrEnum):
    """概览关键位来源。"""

    PIVOT = "pivot"
    ALPHA = "alpha"
    EMA = "ema"


class FormingLabelStatus(StrEnum):
    """forming 折点标签的确定程度。"""

    GUARANTEED = "guaranteed"
    BORDERLINE = "borderline"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class OverviewSpec:
    """行情概览口径。"""

    version: str = OVERVIEW_VERSION
    intervals: tuple[str, ...] = ("1d", "4h", "1h", "15m", "5m")
    bar_limit: int = 600
    atr_period: int = 8
    atr_multiple: float = 1.0
    ema_period: int = 200
    ema_zigzag_segments: int = 4
    pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score
    snapshot_spec: SnapshotSpec = DEFAULT_SNAPSHOT_SPEC

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("version 不能为空")
        if not self.intervals:
            raise ValueError("intervals 不能为空")
        if len(set(self.intervals)) != len(self.intervals):
            raise ValueError("intervals 不能重复")
        for interval in self.intervals:
            if interval not in SUPPORTED_INTERVALS:
                raise ValueError(f"未知 interval: {interval}")
        if self.bar_limit <= 0:
            raise ValueError("bar_limit 必须为正")
        if self.atr_period <= 0:
            raise ValueError("atr_period 必须为正")
        if self.atr_multiple <= 0.0:
            raise ValueError("atr_multiple 必须为正")
        if self.ema_period <= 0:
            raise ValueError("ema_period 必须为正")
        if self.ema_zigzag_segments < 0:
            raise ValueError("ema_zigzag_segments 不能为负")
        if not 0.0 <= self.pattern_min_score <= 1.0:
            raise ValueError("pattern_min_score 必须在 [0,1]")
        if self.bar_limit <= self.ema_period:
            raise ValueError("bar_limit 必须大于 ema_period")


DEFAULT_OVERVIEW_SPEC = OverviewSpec()


@dataclass(frozen=True, slots=True)
class BarFact:
    """最后一根已收盘 K 线的涨跌、振幅与 ATR。"""

    direction: BarDirection
    change: float | None
    change_pct: float | None
    amplitude_pct: float | None
    atr: float | None
    atr_pct: float | None


@dataclass(frozen=True, slots=True)
class AlphaTrendFact:
    """AlphaTrend 当前段与价格相对 AlphaValue 的事实。"""

    state: AlphaTrendState
    alpha_value: float | None
    side: TrendSide
    distance_atr: float | None
    distance_pct: float | None
    touch: TouchFact | None
    segment_bars: int | None


@dataclass(frozen=True, slots=True)
class EmaZigzagIntersection:
    """EMA200 与已确认 zigzag 线段的几何交叉。"""

    segments_checked: int
    crossings: int
    last_time: int | None
    last_price: float | None


@dataclass(frozen=True, slots=True)
class EmaFact:
    """EMA200 位置与交叉事实。"""

    value: float | None
    side: TrendSide
    distance_atr: float | None
    distance_pct: float | None
    zigzag_intersection: EmaZigzagIntersection


@dataclass(frozen=True, slots=True)
class FormingLabelFact:
    """forming 折点的标签事实：价格未确认，标签可能已确定。"""

    label: PivotLabel | None
    status: FormingLabelStatus
    delta_atr: float | None
    previous_price: float | None
    running_price: float | None


@dataclass(frozen=True, slots=True)
class RangeFact:
    """概览区间事实；provisional 标签只参与形状，不参与 confirmed 边界。"""

    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: tuple[PivotLabel, ...]
    provisional: bool
    provisional_label: PivotLabel | None


@dataclass(frozen=True, slots=True)
class ZigzagFact:
    """AlphaTrendZigzag 的结构事实。"""

    state: StructureState
    last_high_label: PivotLabel | None
    last_low_label: PivotLabel | None
    last_confirmed: PivotFact | None
    forming: PivotFact | None
    forming_label: FormingLabelFact
    range: RangeFact


@dataclass(frozen=True, slots=True)
class OverviewLevel:
    """概览关键位；距离以现价为基准。"""

    price: float
    kind: LevelKind
    source: OverviewLevelSource
    distance_atr: float | None
    distance_pct: float | None


@dataclass(frozen=True, slots=True)
class TimeframeOverview:
    """单周期事实行。"""

    interval: str
    as_of_index: int
    as_of_time: int | None
    last_price: float
    bar: BarFact
    alpha_trend: AlphaTrendFact
    ema200: EmaFact
    zigzag: ZigzagFact
    patterns: tuple[PatternFact, ...]
    levels: tuple[OverviewLevel, ...]
    key_levels: tuple[KeyLevelFact, ...]
    quality: DataQuality


def build_timeframe_overview(
    df: DataFrame,
    *,
    symbol: str,
    interval: str,
    as_of_index: int | None = None,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
) -> TimeframeOverview:
    """从 OHLCV 生成单周期事实行。

    ``as_of_index`` 缺省为倒数第二根（最后一根通常未收盘）。函数先截断到
    ``as_of_index`` 再计算指标，保证 forming 折点与形态都只看到 as-of 及之前的数据。
    """
    n = len(df)
    if n == 0:
        raise ValueError("行情为空")
    as_of = max(n - 2, 0) if as_of_index is None else as_of_index
    if not 0 <= as_of < n:
        raise ValueError(f"as_of_index={as_of} 越界（行情长度 {n}）")

    frame = df.iloc[: as_of + 1]
    inputs = prepare_inputs(
        frame,
        settled_index=as_of,
        atr_multiple=spec.atr_multiple,
        period=spec.atr_period,
        ema_period=spec.ema_period,
        pattern_min_score=spec.pattern_min_score,
    )
    return build_overview_from_inputs(
        inputs,
        symbol=symbol,
        interval=interval,
        as_of_index=as_of,
        spec=spec,
    )


def build_overview_from_inputs(
    inputs: SnapshotInputs,
    *,
    symbol: str,
    interval: str,
    as_of_index: int,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
) -> TimeframeOverview:
    """由已按 as-of 截断的 ``SnapshotInputs`` 组装事实行；供测试与上层复用。"""
    bars = inputs.bars
    n = len(bars)
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")
    for column in (_HIGH, _LOW, _CLOSE, _TREND, _IS_BREAKOUT):
        if column not in bars.columns:
            raise ValueError(f"行情缺少 {column} 列")

    high = bars[_HIGH].to_numpy(dtype=np.float64)
    low = bars[_LOW].to_numpy(dtype=np.float64)
    close = bars[_CLOSE].to_numpy(dtype=np.float64)
    trend = bars[_TREND].to_numpy(dtype=np.int64)
    is_breakout = bars[_IS_BREAKOUT].to_numpy(dtype=np.bool_)
    atr = np.asarray(inputs.atr, dtype=np.float64)
    ema = np.asarray(inputs.ema, dtype=np.float64)
    alpha = np.asarray(inputs.alpha_value, dtype=np.float64)
    times = inputs.times

    snapshot = build_snapshot(
        inputs,
        symbol=symbol,
        interval=interval,
        as_of_index=as_of_index,
        spec=spec.snapshot_spec,
    )

    atr_at = _positive_or_none(float(atr[as_of_index]))
    bar = _bar_fact(high, low, close, atr, as_of_index)
    alpha_trend = _alpha_trend_fact(
        high=high,
        low=low,
        close=close,
        alpha=alpha,
        trend=trend,
        is_breakout=is_breakout,
        as_of_index=as_of_index,
        atr_at=atr_at,
    )
    ema200 = _ema_fact(
        ema=ema,
        close=close,
        as_of_index=as_of_index,
        regime=snapshot.regime,
        pivots=snapshot.structure.pivots,
        times=times,
        max_segments=spec.ema_zigzag_segments,
    )
    forming = _forming_pivot(inputs.pivots, times, as_of_index)
    forming_label = _forming_label_fact(
        forming=forming,
        confirmed=snapshot.structure.pivots,
        high=high,
        low=low,
        trend=trend,
        is_breakout=is_breakout,
        as_of_index=as_of_index,
        atr_at=atr_at,
        epsilon_atr=spec.snapshot_spec.epsilon_atr,
    )
    zigzag = ZigzagFact(
        state=snapshot.structure.state,
        last_high_label=snapshot.structure.last_high_label,
        last_low_label=snapshot.structure.last_low_label,
        last_confirmed=snapshot.structure.last_confirmed,
        forming=forming,
        forming_label=forming_label,
        range=_range_fact(
            snapshot,
            forming=forming,
            provisional_label=forming_label.label,
            atr_at=atr_at,
            spec=spec,
        ),
    )
    levels = overview_levels(
        snapshot,
        ema_value=ema200.value,
        atr_at=atr_at if atr_at is not None else 0.0,
        atr_ready=snapshot.quality.atr_ready,
    )
    key_levels = build_key_level_facts(inputs, as_of_index=as_of_index)

    return TimeframeOverview(
        interval=interval,
        as_of_index=as_of_index,
        as_of_time=snapshot.as_of_time,
        last_price=snapshot.last_price,
        bar=bar,
        alpha_trend=alpha_trend,
        ema200=ema200,
        zigzag=zigzag,
        patterns=snapshot.patterns,
        levels=levels,
        key_levels=key_levels,
        quality=snapshot.quality,
    )


def aggregate_overview_key_levels(
    overviews: Sequence[TimeframeOverview],
    *,
    reference_interval: str = REFERENCE_INTERVAL,
) -> KeyLevelTable:
    """把已成功组装的周期行汇总成跨周期平铺关键位表。"""
    frames = tuple(
        KeyLevelFrame(
            interval=overview.interval,
            last_price=overview.last_price,
            atr=overview.bar.atr,
            facts=overview.key_levels,
        )
        for overview in overviews
    )
    return aggregate_key_levels(frames, reference_interval=reference_interval)


def ema_zigzag_intersection(
    ema: NDArray[np.float64],
    times: NDArray[np.int64] | None,
    pivots: Sequence[PivotFact],
    *,
    max_segments: int = 4,
) -> EmaZigzagIntersection:
    """EMA200 与最近 ``max_segments`` 条已确认 zigzag 线段的交叉。

    线段在相邻折点之间按 bar 线性插值；逐 bar 比较 ``ema - line`` 的符号。
    非有限 EMA 跳过；符号翻转或恰好落在线上算一次交叉；零点只计一次。
    """
    if max_segments < 0:
        raise ValueError("max_segments 不能为负")
    if times is not None and len(times) != len(ema):
        raise ValueError("times 与 ema 长度必须一致")
    if max_segments == 0 or len(pivots) < 2:
        return EmaZigzagIntersection(
            segments_checked=0,
            crossings=0,
            last_time=None,
            last_price=None,
        )

    for pivot in pivots:
        if not 0 <= pivot.index < len(ema):
            raise ValueError(f"pivot.index={pivot.index} 越界（EMA 长度 {len(ema)}）")
    for previous, current in pairwise(pivots):
        if current.index <= previous.index:
            raise ValueError("zigzag 折点下标必须严格递增")

    selected = (
        pivots[-(max_segments + 1) :]
        if len(pivots) > max_segments + 1
        else pivots
    )
    pairs = list(pairwise(selected))
    crossings = 0
    last_index: int | None = None
    last_price: float | None = None

    for start_pivot, end_pivot in pairs:
        start = start_pivot.index
        end = end_pivot.index
        span = end - start
        last_sign = 0
        for index in range(start, end + 1):
            ema_value = float(ema[index])
            if not isfinite(ema_value):
                continue
            line = start_pivot.price + (
                (end_pivot.price - start_pivot.price) * (index - start) / span
            )
            diff = ema_value - line
            scale = max(abs(ema_value), abs(line), 1.0)
            if abs(diff) <= _ZERO_EPS * scale:
                if last_sign != 0:
                    crossings += 1
                    last_index = index
                    last_price = ema_value
                    last_sign = 0
                continue
            sign = 1 if diff > 0.0 else -1
            if last_sign != 0 and sign != last_sign:
                crossings += 1
                last_index = index
                last_price = ema_value
            last_sign = sign

    return EmaZigzagIntersection(
        segments_checked=len(pairs),
        crossings=crossings,
        last_time=(
            None
            if times is None or last_index is None
            else int(times[last_index])
        ),
        last_price=last_price,
    )


def overview_levels(
    snapshot: MarketSnapshot,
    *,
    ema_value: float | None,
    atr_at: float,
    atr_ready: bool,
) -> tuple[OverviewLevel, ...]:
    """快照关键位 + EMA200；不重复追加 Alpha，按 |distance_atr| 升序，最多 4 条。"""
    levels: list[OverviewLevel] = []
    for level in snapshot.levels:
        source = (
            OverviewLevelSource.PIVOT
            if level.source is LevelSource.PIVOT
            else OverviewLevelSource.ALPHA
        )
        levels.append(
            OverviewLevel(
                price=level.price,
                kind=level.kind,
                source=source,
                distance_atr=level.distance_atr,
                distance_pct=_distance_pct(level.price, snapshot.last_price),
            )
        )

    if ema_value is not None and isfinite(ema_value):
        distance_atr = (
            (ema_value - snapshot.last_price) / atr_at
            if atr_ready and atr_at > 0.0
            else None
        )
        levels.append(
            OverviewLevel(
                price=ema_value,
                kind=(
                    LevelKind.SUPPORT
                    if ema_value <= snapshot.last_price
                    else LevelKind.RESISTANCE
                ),
                source=OverviewLevelSource.EMA,
                distance_atr=distance_atr,
                distance_pct=_distance_pct(ema_value, snapshot.last_price),
            )
        )

    levels.sort(key=_level_sort_key)
    return tuple(levels[:4])


def _bar_fact(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    as_of_index: int,
) -> BarFact:
    close_value = float(close[as_of_index])
    atr_value = _positive_or_none(float(atr[as_of_index]))
    atr_pct = (
        atr_value / close_value
        if atr_value is not None and close_value > 0.0
        else None
    )
    if as_of_index == 0:
        return BarFact(
            direction=BarDirection.UNKNOWN,
            change=None,
            change_pct=None,
            amplitude_pct=None,
            atr=atr_value,
            atr_pct=atr_pct,
        )

    previous_close = float(close[as_of_index - 1])
    change = close_value - previous_close
    change_pct = change / previous_close if previous_close > 0.0 else None
    amplitude_pct = (
        (float(high[as_of_index]) - float(low[as_of_index])) / previous_close
        if previous_close > 0.0
        else None
    )
    if change > 0.0:
        direction = BarDirection.UP
    elif change < 0.0:
        direction = BarDirection.DOWN
    else:
        direction = BarDirection.FLAT
    return BarFact(
        direction=direction,
        change=change,
        change_pct=change_pct,
        amplitude_pct=amplitude_pct,
        atr=atr_value,
        atr_pct=atr_pct,
    )


def _alpha_trend_fact(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    alpha: NDArray[np.float64],
    trend: NDArray[np.int64],
    is_breakout: NDArray[np.bool_],
    as_of_index: int,
    atr_at: float | None,
) -> AlphaTrendFact:
    alpha_value = _finite_or_none(float(alpha[as_of_index]))
    trend_value = int(trend[as_of_index])
    if trend_value > 0:
        state = AlphaTrendState.BULLISH
    elif trend_value < 0:
        state = AlphaTrendState.BEARISH
    else:
        state = AlphaTrendState.UNKNOWN

    close_value = float(close[as_of_index])
    side = TrendSide.NA
    distance_atr: float | None = None
    distance_pct: float | None = None
    touch: TouchFact | None = None
    if alpha_value is not None:
        side = TrendSide.ABOVE if close_value > alpha_value else TrendSide.BELOW
        distance = close_value - alpha_value
        if atr_at is not None and atr_at > 0.0:
            distance_atr = distance / atr_at
        if close_value > 0.0:
            distance_pct = distance / close_value
        if state is not AlphaTrendState.UNKNOWN:
            touch = _alpha_touch(
                state=state,
                close_value=close_value,
                high_value=float(high[as_of_index]),
                low_value=float(low[as_of_index]),
                alpha_value=alpha_value,
            )

    return AlphaTrendFact(
        state=state,
        alpha_value=alpha_value,
        side=side,
        distance_atr=distance_atr,
        distance_pct=distance_pct,
        touch=touch,
        segment_bars=_segment_bars(trend, is_breakout, as_of_index),
    )


def _alpha_touch(
    *,
    state: AlphaTrendState,
    close_value: float,
    high_value: float,
    low_value: float,
    alpha_value: float,
) -> TouchFact:
    if state is AlphaTrendState.BULLISH:
        if close_value < alpha_value:
            return TouchFact.CLOSE_BREACH
        if low_value <= alpha_value <= high_value:
            return TouchFact.WICK
        return TouchFact.NONE
    if state is AlphaTrendState.BEARISH:
        if close_value > alpha_value:
            return TouchFact.CLOSE_BREACH
        if low_value <= alpha_value <= high_value:
            return TouchFact.WICK
        return TouchFact.NONE
    return TouchFact.NONE


def _segment_bars(
    trend: NDArray[np.int64],
    is_breakout: NDArray[np.bool_],
    as_of_index: int,
) -> int | None:
    start = _last_breakout_index(is_breakout, trend, as_of_index)
    return None if start is None else as_of_index - start + 1


def _last_breakout_index(
    is_breakout: NDArray[np.bool_],
    trend: NDArray[np.int64],
    as_of_index: int,
) -> int | None:
    for index in range(as_of_index, -1, -1):
        if bool(is_breakout[index]) and int(trend[index]) != 0:
            return index
    return None


def _ema_fact(
    *,
    ema: NDArray[np.float64],
    close: NDArray[np.float64],
    as_of_index: int,
    regime: RegimeSnapshot,
    pivots: Sequence[PivotFact],
    times: NDArray[np.int64] | None,
    max_segments: int,
) -> EmaFact:
    value = _finite_or_none(float(ema[as_of_index]))
    close_value = float(close[as_of_index])
    distance_pct = (
        (close_value - value) / close_value
        if value is not None and close_value > 0.0
        else None
    )
    return EmaFact(
        value=value,
        side=regime.trend,
        distance_atr=regime.ema_distance_atr,
        distance_pct=distance_pct,
        zigzag_intersection=ema_zigzag_intersection(
            ema,
            times,
            pivots,
            max_segments=max_segments,
        ),
    )


def _forming_pivot(
    pivots: Sequence[ZigzagPivot],
    times: NDArray[np.int64] | None,
    as_of_index: int,
) -> PivotFact | None:
    if not pivots:
        return None
    pivot = pivots[-1]
    if pivot.confirmed or pivot.index > as_of_index:
        return None
    return PivotFact(
        index=pivot.index,
        time=_pivot_time(pivot, times),
        price=pivot.price,
        kind=pivot.kind,
        confirmed=False,
        confirm_index=None,
        label=PivotLabel.NA,
        amplitude_atr=None,
    )


def _forming_label_fact(
    *,
    forming: PivotFact | None,
    confirmed: Sequence[PivotFact],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    trend: NDArray[np.int64],
    is_breakout: NDArray[np.bool_],
    as_of_index: int,
    atr_at: float | None,
    epsilon_atr: float,
) -> FormingLabelFact:
    if forming is None or atr_at is None or atr_at <= 0.0:
        return _unknown_forming_label()
    start = _last_breakout_index(is_breakout, trend, as_of_index)
    if start is None:
        return _unknown_forming_label()

    if forming.kind is PivotKind.LOW:
        previous = _last_confirmed_kind(confirmed, PivotKind.LOW)
        if previous is None:
            return _unknown_forming_label()
        running = float(np.min(low[start : as_of_index + 1]))
        delta = (running - previous.price) / atr_at
        return _forming_label_result(
            candidate=PivotLabel.LL,
            delta=delta,
            previous_price=previous.price,
            running_price=running,
            epsilon_atr=epsilon_atr,
        )

    previous = _last_confirmed_kind(confirmed, PivotKind.HIGH)
    if previous is None:
        return _unknown_forming_label()
    running = float(np.max(high[start : as_of_index + 1]))
    delta = (running - previous.price) / atr_at
    return _forming_label_result(
        candidate=PivotLabel.HH,
        delta=delta,
        previous_price=previous.price,
        running_price=running,
        epsilon_atr=epsilon_atr,
    )


def _last_confirmed_kind(
    facts: Sequence[PivotFact],
    kind: PivotKind,
) -> PivotFact | None:
    for fact in reversed(facts):
        if fact.kind is kind:
            return fact
    return None


def _forming_label_result(
    *,
    candidate: PivotLabel,
    delta: float,
    previous_price: float,
    running_price: float,
    epsilon_atr: float,
) -> FormingLabelFact:
    guaranteed = (
        delta < -epsilon_atr
        if candidate is PivotLabel.LL
        else delta > epsilon_atr
    )
    if guaranteed:
        return FormingLabelFact(
            label=candidate,
            status=FormingLabelStatus.GUARANTEED,
            delta_atr=delta,
            previous_price=previous_price,
            running_price=running_price,
        )
    status = (
        FormingLabelStatus.BORDERLINE
        if abs(delta) <= epsilon_atr
        else FormingLabelStatus.UNKNOWN
    )
    return FormingLabelFact(
        label=None,
        status=status,
        delta_atr=delta,
        previous_price=previous_price,
        running_price=running_price,
    )


def _unknown_forming_label() -> FormingLabelFact:
    return FormingLabelFact(
        label=None,
        status=FormingLabelStatus.UNKNOWN,
        delta_atr=None,
        previous_price=None,
        running_price=None,
    )


def _range_fact(
    snapshot: MarketSnapshot,
    *,
    forming: PivotFact | None,
    provisional_label: PivotLabel | None,
    atr_at: float | None,
    spec: OverviewSpec,
) -> RangeFact:
    range_spec = spec.snapshot_spec.range_spec
    confirmed = snapshot.structure.pivots
    base = range_context(
        confirmed,
        atr_at if atr_at is not None else 0.0,
        snapshot.last_price,
        range_spec,
    )
    if provisional_label is None or forming is None:
        return RangeFact(
            shape=base.shape,
            location=base.location,
            high=base.high,
            low=base.low,
            width_atr=base.width_atr,
            upper_touches=base.upper_touches,
            lower_touches=base.lower_touches,
            label_sequence=base.label_sequence,
            provisional=False,
            provisional_label=None,
        )

    provisional = PivotFact(
        index=forming.index,
        time=forming.time,
        price=forming.price,
        kind=forming.kind,
        confirmed=False,
        confirm_index=None,
        label=provisional_label,
        amplitude_atr=None,
    )
    recent = (*confirmed[-range_spec.lookback :], provisional)
    return RangeFact(
        shape=shape_from_labels(recent, range_spec),
        location=base.location,
        high=base.high,
        low=base.low,
        width_atr=base.width_atr,
        upper_touches=base.upper_touches,
        lower_touches=base.lower_touches,
        label_sequence=(*base.label_sequence, provisional_label),
        provisional=True,
        provisional_label=provisional_label,
    )


def _pivot_time(
    pivot: ZigzagPivot,
    times: NDArray[np.int64] | None,
) -> int | None:
    if pivot.datetime is not None:
        return _timestamp_seconds(pivot.datetime)
    if times is not None and 0 <= pivot.index < len(times):
        return int(times[pivot.index])
    return None


def _timestamp_seconds(value: object) -> int:
    timestamp = pd.Timestamp(cast(Any, value))
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    return int(timestamp.timestamp())


def _distance_pct(price: float, reference: float) -> float | None:
    if reference <= 0.0:
        return None
    return (price - reference) / reference


def _level_sort_key(level: OverviewLevel) -> tuple[float, float]:
    distance = level.distance_atr
    return (
        abs(distance) if distance is not None else float("inf"),
        level.price,
    )


def _finite_or_none(value: float) -> float | None:
    return value if isfinite(value) else None


def _positive_or_none(value: float) -> float | None:
    return value if isfinite(value) and value > 0.0 else None
