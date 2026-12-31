"""API 层数据传输对象：行情概览与 as-of 快照（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from ..analysis.key_levels import (
    KeyLevelFact,
    KeyLevelKind,
    KeyLevelRow,
    KeyLevelSource,
)
from ..analysis.overview import (
    AlphaTrendState,
    BarDirection,
    FormingLabelStatus,
    OverviewLevelSource,
    TimeframeOverview,
    TouchFact,
)
from ..analysis.range import RangeContext, RangeLocation, RangeShape
from ..analysis.snapshot import (
    DataQuality,
    KeyLevel,
    LevelKind,
    LevelSource,
    MarketSnapshot,
    PatternFact,
    PivotFact,
    PivotLabel,
    RegimeSnapshot,
    StructureState,
    TrendSide,
    VolBand,
)
from ..core.instruments import Market
from ..core.patterns import (
    FormingReason,
    PatternDirection,
    PatternKind,
    PatternStatus,
)
from ..core.zigzag import PivotKind


class RegimeSnapshotDTO(BaseModel):
    """快照的 regime 事实。"""

    vol: VolBand
    trend: TrendSide
    atr_pct: float | None
    ema_distance_atr: float | None


class PivotFactDTO(BaseModel):
    """快照中的 confirmed 折点。"""

    index: int
    time: int | None
    price: float
    kind: Literal["high", "low"]
    confirmed: bool
    confirm_index: int | None
    label: PivotLabel
    amplitude_atr: float | None


class RangeContextDTO(BaseModel):
    """区间形状/位置/边界触碰。"""

    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: list[PivotLabel]


class StructureSnapshotDTO(BaseModel):
    """快照中的结构与折点序列。"""

    state: StructureState
    pivots: list[PivotFactDTO]
    last_confirmed: PivotFactDTO | None
    forming: PivotFactDTO | None
    last_high_label: PivotLabel | None
    last_low_label: PivotLabel | None
    range: RangeContextDTO | None


class KeyLevelDTO(BaseModel):
    """快照中的关键价位。"""

    price: float
    kind: LevelKind
    source: LevelSource
    index: int
    time: int | None
    distance_atr: float | None


class PatternFactDTO(BaseModel):
    """快照中的 confirmed 形态。"""

    id: str
    kind: PatternKind
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None
    score: float
    start_index: int
    end_index: int
    confirmed_at_index: int | None


class DataQualityDTO(BaseModel):
    """快照的数据可用性。"""

    bars: int
    first_time: int | None
    last_time: int | None
    warmup_ok: bool
    atr_ready: bool
    ema_ready: bool


class MarketSnapshotDTO(BaseModel):
    """as-of 市场状态快照的 API 形态。"""

    version: str
    symbol: str
    interval: str
    as_of_index: int
    as_of_time: int | None
    last_price: float
    alpha_value: float | None
    regime: RegimeSnapshotDTO
    structure: StructureSnapshotDTO
    levels: list[KeyLevelDTO]
    patterns: list[PatternFactDTO]
    quality: DataQualityDTO


class OverviewStatus(StrEnum):
    """行情概览行的数据状态；error 行只表示取数或计算失败。"""

    OK = "ok"
    ERROR = "error"


class BarFactDTO(BaseModel):
    """最后一根已收盘 K 线的涨跌、振幅与 ATR。"""

    direction: BarDirection
    change: float | None
    change_pct: float | None
    amplitude_pct: float | None
    atr: float | None
    atr_pct: float | None


class AlphaTrendFactDTO(BaseModel):
    """AlphaTrend 当前段与价格相对 AlphaValue 的事实。"""

    state: AlphaTrendState
    alpha_value: float | None
    side: TrendSide
    distance_atr: float | None
    distance_pct: float | None
    touch: TouchFact | None
    segment_bars: int | None


class EmaZigzagIntersectionDTO(BaseModel):
    """EMA200 与已确认 zigzag 线段的几何交叉。"""

    segments_checked: int
    crossings: int
    last_time: int | None
    last_price: float | None


class EmaFactDTO(BaseModel):
    """EMA200 位置与交叉事实。"""

    value: float | None
    side: TrendSide
    distance_atr: float | None
    distance_pct: float | None
    zigzag_intersection: EmaZigzagIntersectionDTO


class FormingLabelFactDTO(BaseModel):
    """forming 折点的标签事实：价格未确认，标签可能已确定。"""

    label: PivotLabel | None
    status: FormingLabelStatus
    delta_atr: float | None
    previous_price: float | None
    running_price: float | None


class RangeFactDTO(BaseModel):
    """概览区间事实；provisional 标签只参与形状，不参与 confirmed 边界。"""

    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: list[PivotLabel]
    provisional: bool
    provisional_label: PivotLabel | None


class ZigzagFactDTO(BaseModel):
    """AlphaTrendZigzag 的结构事实。"""

    state: StructureState
    last_high_label: PivotLabel | None
    last_low_label: PivotLabel | None
    last_confirmed: PivotFactDTO | None
    forming: PivotFactDTO | None
    forming_label: FormingLabelFactDTO
    range: RangeFactDTO


class OverviewLevelDTO(BaseModel):
    """概览关键位；距离以现价为基准。"""

    price: float
    kind: LevelKind
    source: OverviewLevelSource
    distance_atr: float | None
    distance_pct: float | None


class KeyLevelFactDTO(BaseModel):
    """单周期关键位事实。"""

    price: float
    kind: KeyLevelKind
    source: KeyLevelSource
    formed_time: int | None
    break_time: int | None


class KeyLevelRowDTO(BaseModel):
    """跨周期平铺关键位表的一行；距离以 5m as-of 收盘价为参考价。"""

    price: float
    interval: str
    kind: KeyLevelKind
    source: KeyLevelSource
    distance_atr: float | None
    distance_pct: float | None
    formed_time: int | None
    break_time: int | None


class TimeframeOverviewDTO(BaseModel):
    """单周期事实行；status=error 时其余事实字段为空。"""

    interval: str
    status: OverviewStatus
    error: str | None = None
    as_of_index: int | None = None
    as_of_time: int | None = None
    last_price: float | None = None
    bar: BarFactDTO | None = None
    alpha_trend: AlphaTrendFactDTO | None = None
    ema200: EmaFactDTO | None = None
    zigzag: ZigzagFactDTO | None = None
    patterns: list[PatternFactDTO] = Field(default_factory=list[PatternFactDTO])
    levels: list[OverviewLevelDTO] = Field(default_factory=list[OverviewLevelDTO])
    key_levels: list[KeyLevelFactDTO] = Field(default_factory=list[KeyLevelFactDTO])
    quality: DataQualityDTO | None = None
    stale: bool = False
    data_age_seconds: int | None = None
    warning: str | None = None


class MarketOverviewResponse(BaseModel):
    """`/api/overview` 的完整载荷：symbol 级固定五周期事实行 + 跨周期关键位表。"""

    version: str
    symbol: str
    market: Market
    generated_at: int
    reference_price: float | None
    key_levels: list[KeyLevelRowDTO]
    timeframes: list[TimeframeOverviewDTO]


def snapshot_dto(snapshot: MarketSnapshot) -> MarketSnapshotDTO:
    """Domain MarketSnapshot → API DTO。"""
    return MarketSnapshotDTO(
        version=snapshot.version,
        symbol=snapshot.symbol,
        interval=snapshot.interval,
        as_of_index=snapshot.as_of_index,
        as_of_time=snapshot.as_of_time,
        last_price=snapshot.last_price,
        alpha_value=snapshot.alpha_value,
        regime=_regime_dto(snapshot.regime),
        structure=StructureSnapshotDTO(
            state=snapshot.structure.state,
            pivots=[_pivot_dto(pivot) for pivot in snapshot.structure.pivots],
            last_confirmed=(
                None
                if snapshot.structure.last_confirmed is None
                else _pivot_dto(snapshot.structure.last_confirmed)
            ),
            forming=(
                None
                if snapshot.structure.forming is None
                else _pivot_dto(snapshot.structure.forming)
            ),
            last_high_label=snapshot.structure.last_high_label,
            last_low_label=snapshot.structure.last_low_label,
            range=(
                None
                if snapshot.structure.range is None
                else _range_context_dto(snapshot.structure.range)
            ),
        ),
        levels=[_level_dto(level) for level in snapshot.levels],
        patterns=[_pattern_fact_dto(pattern) for pattern in snapshot.patterns],
        quality=_quality_dto(snapshot.quality),
    )


def timeframe_overview_dto(
    overview: TimeframeOverview,
    *,
    stale: bool,
    data_age_seconds: int | None,
    warning: str | None,
) -> TimeframeOverviewDTO:
    """Domain TimeframeOverview → API DTO。"""
    return TimeframeOverviewDTO(
        interval=overview.interval,
        status=OverviewStatus.OK,
        as_of_index=overview.as_of_index,
        as_of_time=overview.as_of_time,
        last_price=overview.last_price,
        bar=BarFactDTO(
            direction=overview.bar.direction,
            change=overview.bar.change,
            change_pct=overview.bar.change_pct,
            amplitude_pct=overview.bar.amplitude_pct,
            atr=overview.bar.atr,
            atr_pct=overview.bar.atr_pct,
        ),
        alpha_trend=AlphaTrendFactDTO(
            state=overview.alpha_trend.state,
            alpha_value=overview.alpha_trend.alpha_value,
            side=overview.alpha_trend.side,
            distance_atr=overview.alpha_trend.distance_atr,
            distance_pct=overview.alpha_trend.distance_pct,
            touch=overview.alpha_trend.touch,
            segment_bars=overview.alpha_trend.segment_bars,
        ),
        ema200=EmaFactDTO(
            value=overview.ema200.value,
            side=overview.ema200.side,
            distance_atr=overview.ema200.distance_atr,
            distance_pct=overview.ema200.distance_pct,
            zigzag_intersection=EmaZigzagIntersectionDTO(
                segments_checked=overview.ema200.zigzag_intersection.segments_checked,
                crossings=overview.ema200.zigzag_intersection.crossings,
                last_time=overview.ema200.zigzag_intersection.last_time,
                last_price=overview.ema200.zigzag_intersection.last_price,
            ),
        ),
        zigzag=ZigzagFactDTO(
            state=overview.zigzag.state,
            last_high_label=overview.zigzag.last_high_label,
            last_low_label=overview.zigzag.last_low_label,
            last_confirmed=(
                None
                if overview.zigzag.last_confirmed is None
                else _pivot_dto(overview.zigzag.last_confirmed)
            ),
            forming=(
                None
                if overview.zigzag.forming is None
                else _pivot_dto(overview.zigzag.forming)
            ),
            forming_label=FormingLabelFactDTO(
                label=overview.zigzag.forming_label.label,
                status=overview.zigzag.forming_label.status,
                delta_atr=overview.zigzag.forming_label.delta_atr,
                previous_price=overview.zigzag.forming_label.previous_price,
                running_price=overview.zigzag.forming_label.running_price,
            ),
            range=RangeFactDTO(
                shape=overview.zigzag.range.shape,
                location=overview.zigzag.range.location,
                high=overview.zigzag.range.high,
                low=overview.zigzag.range.low,
                width_atr=overview.zigzag.range.width_atr,
                upper_touches=overview.zigzag.range.upper_touches,
                lower_touches=overview.zigzag.range.lower_touches,
                label_sequence=list(overview.zigzag.range.label_sequence),
                provisional=overview.zigzag.range.provisional,
                provisional_label=overview.zigzag.range.provisional_label,
            ),
        ),
        patterns=[
            _pattern_fact_dto(pattern) for pattern in overview.patterns
        ],
        levels=[
            OverviewLevelDTO(
                price=level.price,
                kind=level.kind,
                source=level.source,
                distance_atr=level.distance_atr,
                distance_pct=level.distance_pct,
            )
            for level in overview.levels
        ],
        key_levels=[
            _key_level_fact_dto(fact) for fact in overview.key_levels
        ],
        quality=_quality_dto(overview.quality),
        stale=stale,
        data_age_seconds=data_age_seconds,
        warning=warning,
    )


def error_timeframe_dto(interval: str, message: str) -> TimeframeOverviewDTO:
    """取数/计算失败的单行占位。"""
    return TimeframeOverviewDTO(
        interval=interval,
        status=OverviewStatus.ERROR,
        error=message,
    )


def key_level_row_dto(row: KeyLevelRow) -> KeyLevelRowDTO:
    """Domain KeyLevelRow → API DTO。"""
    return KeyLevelRowDTO(
        price=row.price,
        interval=row.interval,
        kind=row.kind,
        source=row.source,
        distance_atr=row.distance_atr,
        distance_pct=row.distance_pct,
        formed_time=row.formed_time,
        break_time=row.break_time,
    )


def _key_level_fact_dto(fact: KeyLevelFact) -> KeyLevelFactDTO:
    return KeyLevelFactDTO(
        price=fact.price,
        kind=fact.kind,
        source=fact.source,
        formed_time=fact.formed_time,
        break_time=fact.break_time,
    )


def _regime_dto(regime: RegimeSnapshot) -> RegimeSnapshotDTO:
    return RegimeSnapshotDTO(
        vol=regime.vol,
        trend=regime.trend,
        atr_pct=regime.atr_pct,
        ema_distance_atr=regime.ema_distance_atr,
    )


def _pivot_dto(pivot: PivotFact) -> PivotFactDTO:
    return PivotFactDTO(
        index=pivot.index,
        time=pivot.time,
        price=pivot.price,
        kind="high" if pivot.kind is PivotKind.HIGH else "low",
        confirmed=pivot.confirmed,
        confirm_index=pivot.confirm_index,
        label=pivot.label,
        amplitude_atr=pivot.amplitude_atr,
    )


def _range_context_dto(context: RangeContext) -> RangeContextDTO:
    return RangeContextDTO(
        shape=context.shape,
        location=context.location,
        high=context.high,
        low=context.low,
        width_atr=context.width_atr,
        upper_touches=context.upper_touches,
        lower_touches=context.lower_touches,
        label_sequence=list(context.label_sequence),
    )


def _level_dto(level: KeyLevel) -> KeyLevelDTO:
    return KeyLevelDTO(
        price=level.price,
        kind=level.kind,
        source=level.source,
        index=level.index,
        time=level.time,
        distance_atr=level.distance_atr,
    )


def _pattern_fact_dto(pattern: PatternFact) -> PatternFactDTO:
    return PatternFactDTO(
        id=pattern.id,
        kind=pattern.kind,
        direction=pattern.direction,
        status=pattern.status,
        forming_reason=pattern.forming_reason,
        score=pattern.score,
        start_index=pattern.start_index,
        end_index=pattern.end_index,
        confirmed_at_index=pattern.confirmed_at_index,
    )


def _quality_dto(quality: DataQuality) -> DataQualityDTO:
    return DataQualityDTO(
        bars=quality.bars,
        first_time=quality.first_time,
        last_time=quality.last_time,
        warmup_ok=quality.warmup_ok,
        atr_ready=quality.atr_ready,
        ema_ready=quality.ema_ready,
    )
