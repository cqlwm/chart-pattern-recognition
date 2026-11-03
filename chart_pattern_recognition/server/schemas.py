"""API 层数据传输对象，与 `web/src/types.ts` 一一对应。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from ..analysis.guidance import (
    Guidance,
    GuidanceAction,
    GuidanceReasonCode,
    ScenarioDirection,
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
from ..patterns import (
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternStatus,
    VertexRole,
)
from ..zigzag import PivotKind
from .binance import Market


class Bar(BaseModel):
    """一根 K 线，time 为 UTC 秒。"""

    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class AlphaPoint(BaseModel):
    """AlphaTrend 棘轮线采样点，已剔除 NaN。"""

    time: int
    value: float


class Pivot(BaseModel):
    """zigzag 折点。"""

    time: int
    value: float
    kind: Literal["high", "low"]
    confirmed: bool


class PatternPoint(BaseModel):
    """形态关键点。"""

    time: int
    value: float
    role: VertexRole
    kind: Literal["high", "low"]


class PatternLine(BaseModel):
    """形态骨架线，端点可能延伸到确认根或当前 K 线。"""

    role: GuideRole
    start_time: int
    start_value: float
    end_time: int
    end_value: float


class Pattern(BaseModel):
    """一次形态命中。"""

    id: str
    kind: PatternKind
    name: str
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None
    score: float
    start_time: int
    end_time: int
    confirmed_at_time: int | None
    points: list[PatternPoint]
    lines: list[PatternLine]


class ChartResponse(BaseModel):
    """一次请求返回绘图所需的全部数据。"""

    symbol: str
    interval: str
    market: Market
    bars: list[Bar]
    alpha_trend: list[AlphaPoint]
    pivots: list[Pivot]
    patterns: list[Pattern]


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


class GuidanceReasonDTO(BaseModel):
    """一条可展示的否决理由。"""

    code: GuidanceReasonCode
    message: str


class ScenarioDTO(BaseModel):
    """描述性情景。"""

    direction: ScenarioDirection
    trigger_price: float
    invalidation_price: float | None
    label: str


class GuidanceDTO(BaseModel):
    """P1 指导输出。"""

    action: GuidanceAction
    reasons: list[GuidanceReasonDTO]
    scenarios: list[ScenarioDTO]
    watch_levels: list[float]
    snapshot_hash: str
    snapshot_version: str
    disclaimer: str


class AnalysisResponse(BaseModel):
    """`/api/analysis` 的完整载荷。"""

    symbol: str
    interval: str
    market: Market
    snapshot: MarketSnapshotDTO
    guidance: GuidanceDTO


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


def guidance_dto(guidance: Guidance) -> GuidanceDTO:
    """Domain Guidance → API DTO。"""
    return GuidanceDTO(
        action=guidance.action,
        reasons=[
            GuidanceReasonDTO(code=reason.code, message=reason.message)
            for reason in guidance.reasons
        ],
        scenarios=[
            ScenarioDTO(
                direction=scenario.direction,
                trigger_price=scenario.trigger_price,
                invalidation_price=scenario.invalidation_price,
                label=scenario.label,
            )
            for scenario in guidance.scenarios
        ],
        watch_levels=list(guidance.watch_levels),
        snapshot_hash=guidance.snapshot_hash,
        snapshot_version=guidance.snapshot_version,
        disclaimer=guidance.disclaimer,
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


class HypothesisDocDTO(BaseModel):
    """假设说明书：怎么进场、怎么出场、何时失效。"""

    title: str
    summary: str
    entry: list[str]
    exit: list[str]
    invalidation: list[str]
    params: dict[str, Any]
    source: str


class EvidenceRowDTO(BaseModel):
    """研究看板的一行证据；可选字段缺失表示"不可识别"，不是 0。"""

    hypothesis_id: str
    version: str
    family: str
    tier: str
    reason: str
    spec_hash: str
    data_start: str
    data_end: str
    n: int
    mean: float
    median: float
    win_rate: float
    ci_low: float
    ci_high: float
    baseline_n: int | None
    baseline_mean: float | None
    lift: float | None
    p_value: float | None
    p_adjusted: float | None
    direction_hit: float | None
    train_mean: float | None
    holdout_mean: float | None
    positive_symbols: int | None
    total_symbols: int | None
    timeframe_consistent: bool | None
    extras: dict[str, Any]
    doc: HypothesisDocDTO
    family_attempts: int
    holdout_consumed: bool
    live_eligible: bool


class ResearchHypothesesResponse(BaseModel):
    """假设看板。"""

    as_of: str
    data_end: str
    records: list[EvidenceRowDTO]


class FamilyBudgetDTO(BaseModel):
    """一个统计族的尝试次数与预算。"""

    family: str
    attempts: int
    budget: int


class ResearchOverviewResponse(BaseModel):
    """研究概览：Tier 计数与全局 M。"""

    as_of: str
    data_end: str
    counts: dict[str, int]
    attempts: int
    budget: int
    families: list[FamilyBudgetDTO]
    live_eligible: int


class TrialRowDTO(BaseModel):
    """台账一行。"""

    trial_id: str
    spec_hash: str
    hypothesis_id: str
    family: str
    version: str
    tier: str
    n: int
    mean: float
    ci_low: float
    ci_high: float
    p_adjusted: float | None
    data_start: str
    data_end: str
    recorded_at: str
    note: str | None


class ResearchTrialsResponse(BaseModel):
    """试验台账。"""

    as_of: str
    m_global: int
    budget: int
    records: list[TrialRowDTO]


class SampleRowDTO(BaseModel):
    """一笔逐笔样本；`None` 表示该口径不适用。"""

    sample_id: str
    hypothesis_id: str
    version: str
    symbol: str
    interval: str
    direction: int
    trigger_time: int
    entry: float
    stop: float | None
    target: float | None
    outcome: str
    exit_time: int | None
    exit_price: float | None
    r_net: float | None
    r_gross: float | None
    mfe_atr: float | None
    mae_atr: float | None
    label_sign: int | None
    label_atr: float | None
    bars_held: int | None
    regime: str
    state: str | None
    range_shape: str | None
    range_location: str | None
    distance_to_boundary_atr: float | None
    pivot_kind: str | None
    extras: dict[str, Any]


class HypothesisSamplesResponse(BaseModel):
    """某假设的全部样本与诊断视图计数。"""

    hypothesis_id: str
    total: int
    views: dict[str, int]
    samples: list[SampleRowDTO]


class SampleChartDTO(BaseModel):
    """样本前后的一段行情；指标在全历史上算好再截窗。"""

    bars: list[Bar]
    alpha: list[AlphaPoint]
    pivots: list[Pivot]
    start_time: int
    end_time: int
    range_high: float | None
    range_low: float | None


class SampleDetailResponse(BaseModel):
    """样本指标 + 对照图表。"""

    sample: SampleRowDTO
    chart: SampleChartDTO


class StrategyParamDTO(BaseModel):
    """策略参数的元数据；bool 用 0/1 表示。"""

    name: str
    label: str
    kind: Literal["int", "float", "bool"]
    default: float
    min: float
    max: float
    step: float


class StrategyRowDTO(BaseModel):
    """`/api/strategies` 的一项。"""

    id: str
    name: str
    description: str
    version: str
    family: str
    intervals: list[str]
    params: list[StrategyParamDTO]


class StrategyListResponse(BaseModel):
    strategies: list[StrategyRowDTO]


class BacktestRequest(BaseModel):
    """一次回测请求。

    - `bars`：行情窗口（最近 N 根已收盘 K 线，默认 5000）；
    - `start` / `end`：给出时按闭区间读取，忽略 `bars`；
    - `segment`：在所选窗口内再按 70/30 切训练段 / holdout。
    """

    strategy_id: str
    symbol: str
    interval: str
    params: dict[str, float] = {}
    bars: int = 5000
    segment: Literal["full", "train", "holdout"] = "full"
    start: str | None = None
    end: str | None = None
    marker_start: int | None = None
    marker_end: int | None = None
    acknowledge_holdout: bool = False


class BacktestWindowDTO(BaseModel):
    """统计窗口与图表窗口分离。"""

    stats_start: str
    stats_end: str
    bars: int
    split: str
    split_time: str
    chart_start: int | None
    chart_end: int | None


class BacktestStatsDTO(BaseModel):
    n: int
    wins: int
    losses: int
    win_rate: float
    total_net: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    profit_factor: float | None
    max_drawdown: float
    avg_bars: float
    n_long: int
    n_short: int
    gross_profit: float
    gross_loss: float
    avg_win: float
    avg_loss: float
    largest_win: float
    largest_loss: float
    fee_cost: float
    slippage_cost: float
    net_long: float
    net_short: float
    win_rate_long: float
    win_rate_short: float
    mean_r: float | None
    median_r: float | None
    ci_r_low: float | None
    ci_r_high: float | None
    total_r: float | None
    n_stop: int
    n_target: int
    n_timeout: int
    n_open: int


class BacktestTradeDTO(BaseModel):
    entry_time: int
    exit_time: int
    direction: int
    entry: float
    exit: float
    bars: int
    net: float
    mfe: float
    mae: float


class EquityPointDTO(BaseModel):
    time: int
    value: float


class LedgerStatusDTO(BaseModel):
    spec_hash: str
    family: str
    attempts: int
    budget: int
    holdout_consumed: bool
    recorded: bool
    trial_id: str | None


class BacktestResponse(BaseModel):
    strategy_id: str
    strategy_name: str
    symbol: str
    interval: str
    segment: str
    params: dict[str, float]
    window: BacktestWindowDTO
    metrics: BacktestStatsDTO
    equity: list[EquityPointDTO]
    trades: list[BacktestTradeDTO]
    trades_truncated: bool
    ledger: LedgerStatusDTO
    tier: str
    tier_reason: str
    warnings: list[str]


class StrategyDeskRowDTO(BaseModel):
    """研究台的一行：策略 + 状态 + 最新证据摘要。"""

    id: str
    hypothesis_id: str
    name: str
    description: str
    version: str
    family: str
    lifecycle: str
    intervals: list[str]
    requires_htf: bool
    params: list[StrategyParamDTO]
    status: str
    status_reason: str
    tier: str | None
    tier_reason: str | None
    n: int | None
    mean: float | None
    win_rate: float | None
    ci_low: float | None
    ci_high: float | None
    spec_hash: str | None
    data_start: str | None
    data_end: str | None
    attempts: int
    last_trial_at: str | None


class StrategyDeskResponse(BaseModel):
    as_of: str
    strategies: list[StrategyDeskRowDTO]
