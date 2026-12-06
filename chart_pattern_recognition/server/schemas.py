"""API 层数据传输对象，与 `web/src/types.ts` 一一对应。"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from ..analysis.dealing_range import DealingZone
from ..analysis.guidance import (
    Guidance,
    GuidanceAction,
    GuidanceReasonCode,
    ScenarioDirection,
)
from ..analysis.liquidity import LiquidityKind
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
from ..analysis.structure_events import StructureEventKind, TrendBias
from ..analysis.trend_channel import BreakTrigger, ChannelRole, ChannelSide
from ..analysis.trend_speed import TrendShape
from ..instruments import Market
from ..patterns import (
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternStatus,
    VertexRole,
)
from ..review.enums import (
    FillCoverage,
    MetricsSource,
    ReviewProcess,
    ReviewSide,
    ReviewStatus,
)
from ..strategy.contracts import DEFAULT_COST, ExitKind
from ..zigzag import PivotKind
from .studies import StudyKind


class Bar(BaseModel):
    """一根 K 线，time 为 UTC 秒。"""

    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class TrendBarDTO(BaseModel):
    """一根趋势 K 线：一段 AlphaTrend 方向段的 OHLCV 聚合。"""

    index: int
    start_time: int
    end_time: int
    bar_count: int
    duration_sec: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    direction: Literal["up", "down"]
    is_complete: bool
    has_gap: bool
    start_bar_index: int
    end_bar_index: int


class TrendBarsResponse(BaseModel):
    """趋势 K 线集合；横轴按 `index` 等宽排列，时间只作为元数据。"""

    symbol: str
    interval: str
    market: Market
    atr_period: int
    atr_multiple: float
    generated_at: int
    warmup_bars: int
    bars: list[TrendBarDTO]
    stale: bool = False
    last_bar_time: int | None = None
    data_age_seconds: int | None = None
    warning: str | None = None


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
    label: PivotLabel = PivotLabel.NA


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


class SmcStructureEventDTO(BaseModel):
    """图表上的 BOS / CHoCH 标注。"""

    kind: StructureEventKind
    direction: TrendBias
    time: int
    level_time: int
    level_price: float
    level_kind: Literal["high", "low"]
    break_price: float
    trend_before: TrendBias
    trend_after: TrendBias


class SmcDealingRangeDTO(BaseModel):
    """图表上的 premium / discount 区间。"""

    high: float
    low: float
    equilibrium: float
    premium_low: float
    discount_high: float
    zone: DealingZone
    start_time: int
    confirm_time: int
    end_time: int
    width_atr: float | None


class SmcLiquidityPoolDTO(BaseModel):
    """图表上的流动性池虚线。"""

    kind: LiquidityKind
    price: float
    price_low: float
    price_high: float
    time: int
    confirm_time: int
    swept_time: int | None
    member_count: int


class SmcDTO(BaseModel):
    """SMC 结构标注的完整载荷；只做展示，不进入决策/证据链。"""

    version: str
    as_of_time: int
    structure: list[SmcStructureEventDTO]
    dealing_range: SmcDealingRangeDTO | None
    liquidity: list[SmcLiquidityPoolDTO]


class TrendSpeedLineDTO(BaseModel):
    """高低点拟合轨道线；role 为 high / low。"""

    role: Literal["high", "low"]
    start_time: int
    start_value: float
    end_time: int
    end_value: float


class TrendSpeedDTO(BaseModel):
    """最近一段高低点的速度事实；百分比字段以 100 表示 100%。"""

    version: str
    shape: TrendShape
    high_speed_pct: float
    low_speed_pct: float
    high_change_pct: float
    low_change_pct: float
    width_speed_pct: float | None
    width_change_pct: float | None
    high_r2: float | None
    low_r2: float | None
    high_count: int
    low_count: int
    span_bars: int
    start_time: int
    end_time: int
    lines: list[TrendSpeedLineDTO]


class TrendChannelBreakDTO(BaseModel):
    """经 AlphaTrend 确认的顺势破线事件；`time` 为标记时间。"""

    time: int
    break_time: int
    side: ChannelSide
    role: ChannelRole
    trigger: BreakTrigger
    price: float
    line_price: float
    first_time: int
    second_time: int


class StudyWindowDTO(BaseModel):
    """studies 实际计算的同一帧；前端必须与 chart bars 逐项一致才接受。"""

    first_time: int
    last_time: int
    bars: int
    settled_time: int


class StudyComputeSpecDTO(BaseModel):
    """一个指标实例的计算规格。"""

    kind: StudyKind
    period: int = Field(default=8, ge=2, le=200)
    atr_multiple: float = Field(default=1.0, ge=0.1, le=10.0)


class StudiesRequest(BaseModel):
    """批量 study 请求；窗口语义与 `/api/chart` 完全一致。"""

    market: Market
    symbol: str = Field(min_length=5, max_length=20)
    interval: str
    limit: int = Field(default=500, ge=50, le=1000)
    start: int | None = None
    end: int | None = None
    studies: list[StudyComputeSpecDTO] = Field(
        default_factory=list[StudyComputeSpecDTO],
        max_length=32,
    )


class StudyChannelLineDTO(BaseModel):
    """趋势通道的一条 epoch；`valid_until_time=null` 表示当前线。"""

    role: ChannelRole
    first_time: int
    first_value: float
    second_time: int
    second_value: float
    valid_from_time: int
    valid_until_time: int | None
    draw_end_time: int
    draw_end_value: float


class AlphaTrendStudyDTO(BaseModel):
    """AlphaTrend 实例数据集。"""

    key: str
    kind: Literal["alpha_trend"]
    period: int
    atr_multiple: float
    version: str
    points: list[AlphaPoint]


class ZigzagStudyDTO(BaseModel):
    """Zigzag 实例数据集，折点带结构标签。"""

    key: str
    kind: Literal["zigzag"]
    period: int
    atr_multiple: float
    version: str
    pivots: list[Pivot]


class TrendChannelStudyDTO(BaseModel):
    """趋势通道实例数据集：自己的骨架、最近 N 条线与全部破线。"""

    key: str
    kind: Literal["trend_channel"]
    period: int
    atr_multiple: float
    version: str
    alpha_trend: list[AlphaPoint]
    pivots: list[Pivot]
    lines: list[StudyChannelLineDTO]
    breaks: list[TrendChannelBreakDTO]


class StructureHealthPointDTO(BaseModel):
    """一根 K 线的结构健康度；PENDING 时 ratio / amplitude_atr 为空。"""

    time: int
    grade: str
    side: int
    ratio: float | None
    amplitude_atr: float | None


class StructureHealthStudyDTO(BaseModel):
    """结构健康度实例数据集：逐根一个点。"""

    key: str
    kind: Literal["structure_health"]
    period: int
    atr_multiple: float
    version: str
    points: list[StructureHealthPointDTO]


StudyDatasetDTO = Annotated[
    AlphaTrendStudyDTO
    | ZigzagStudyDTO
    | TrendChannelStudyDTO
    | StructureHealthStudyDTO,
    Field(discriminator="kind"),
]


class StudiesResponse(BaseModel):
    """批量 study 响应；datasets 按首次出现顺序返回。"""

    symbol: str
    interval: str
    market: Market
    window: StudyWindowDTO
    datasets: list[StudyDatasetDTO]


class ChartResponse(BaseModel):
    """一次请求返回绘图所需的行情与结构事实。"""

    symbol: str
    interval: str
    market: Market
    bars: list[Bar]
    pivots: list[Pivot]
    patterns: list[Pattern]
    smc: SmcDTO
    trend_speed: TrendSpeedDTO | None
    stale: bool = False
    last_bar_time: int | None = None
    data_age_seconds: int | None = None
    warning: str | None = None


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
    requires_htf: bool
    params: list[StrategyParamDTO]


class StrategyListResponse(BaseModel):
    strategies: list[StrategyRowDTO]


class BacktestRequest(BaseModel):
    """一次回测请求。

    - `bars`：行情窗口（最近 N 根已收盘 K 线，默认 5000）；
    - `start` / `end`：给出时按闭区间读取，忽略 `bars`；
    - `segment`：在所选窗口内再按 70/30 切训练段 / holdout；
    - `fee` / `slippage`：单边比例（0.0005 = 5bp = 0.05%），填 0
      可查看未扣成本的价格毛收益。
    """

    strategy_id: str
    symbol: str
    interval: str
    market: Market
    params: dict[str, float] = {}
    bars: int = 5000
    segment: Literal["full", "train", "holdout"] = "full"
    start: str | None = None
    end: str | None = None
    marker_start: int | None = None
    marker_end: int | None = None
    acknowledge_holdout: bool = False
    fee: float = Field(default=DEFAULT_COST.fee, ge=0.0, le=0.1)
    slippage: float = Field(default=DEFAULT_COST.slippage, ge=0.0, le=0.1)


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
    exit_kind: ExitKind


class BacktestOpenPositionDTO(BaseModel):
    """帧末仍未平仓的持仓；只用于图表展示，不计入已实现统计。"""

    entry_time: int
    last_time: int
    direction: int
    entry: float
    last: float
    bars: int
    mfe: float
    mae: float
    net: float


class EquityPointDTO(BaseModel):
    time: int
    value: float


class AccountStatsDTO(BaseModel):
    """单标的账户模拟：每笔风险 = 当前权益的 risk_pct%。"""

    initial_capital: float
    risk_pct: float
    n: int
    final: float
    low: float
    high: float
    max_drawdown: float
    total_return: float
    worst_trade: float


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
    market: Market
    segment: str
    params: dict[str, float]
    window: BacktestWindowDTO
    metrics: BacktestStatsDTO
    equity: list[EquityPointDTO]
    trades: list[BacktestTradeDTO]
    open_positions: list[BacktestOpenPositionDTO]
    trades_truncated: bool
    ledger: LedgerStatusDTO
    tier: str
    tier_reason: str
    warnings: list[str]
    account: AccountStatsDTO | None = None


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


class AuditFindingDTO(BaseModel):
    """一条审计发现。"""

    severity: Literal["blocker", "major", "minor"]
    where: str
    note: str


class AuditReviewDTO(BaseModel):
    """一次人工审计记录；`status` 由当前 manifest 推导。"""

    review_id: str
    case_id: str
    manifest_hash: str
    reviewer: str
    scope: Literal["manifest", "samples", "claim"]
    verdict: Literal["pass", "concern", "fail"]
    checklist: dict[str, bool]
    sample_ids: list[str]
    findings: list[AuditFindingDTO]
    created_at: str
    status: Literal["valid", "expired"]


class AuditCaseSummaryDTO(BaseModel):
    """审计案件列表的一行。"""

    case_id: str
    hypothesis_id: str
    version: str
    spec_path: str
    command: list[str]
    blocked_reason: str | None
    manifest_hash: str | None
    manifest_created_at: str | None
    manifest_status: Literal[
        "blocked", "no_manifest", "no_review", "valid", "expired"
    ]
    review_count: int
    last_review: AuditReviewDTO | None


class AuditCasesResponse(BaseModel):
    as_of: str
    cases: list[AuditCaseSummaryDTO]


class AuditCaseResponse(BaseModel):
    case: AuditCaseSummaryDTO
    declaration: dict[str, object]
    manifest: dict[str, object] | None
    reviews: list[AuditReviewDTO]


class AuditFreezeResponse(BaseModel):
    case_id: str
    manifest_hash: str
    written: bool
    manifest: dict[str, object]


class AuditCheckDTO(BaseModel):
    name: str
    ok: bool
    detail: str


class AuditVerifyResponse(BaseModel):
    case_id: str
    manifest_hash: str
    status: Literal[
        "OK",
        "CODE_CHANGED",
        "DIRTY_WORKTREE",
        "SPEC_CHANGED",
        "DATA_CHANGED",
        "OUTPUT_CHANGED",
    ]
    checks: list[AuditCheckDTO]
    verified_at: str


class AuditReviewRequest(BaseModel):
    """追加一条人工审计；`manifest_hash` 缺省取当前最新。"""

    reviewer: str = "human"
    scope: Literal["manifest", "samples", "claim"] = "manifest"
    verdict: Literal["pass", "concern", "fail"]
    checklist: dict[str, bool] = Field(default_factory=dict[str, bool])
    sample_ids: list[str] = Field(default_factory=list[str])
    findings: list[AuditFindingDTO] = Field(default_factory=list[AuditFindingDTO])
    manifest_hash: str | None = None
    created_at: str | None = None


class ReviewDatasetDTO(BaseModel):
    """一个复盘数据集；统计口径为已平仓位。"""

    id: str
    name: str
    source: str
    total: int
    reviewed: int
    updated: str | None
    description: str | None
    badge: str | None
    margin_balance: float | None
    aum: float | None
    sharpe: float | None
    copy_count: int | None
    total_pnl: float
    win_rate: float


class ReviewDatasetListResponse(BaseModel):
    datasets: list[ReviewDatasetDTO]


class ReviewAnnotationDTO(BaseModel):
    trade_id: str
    reviewed: bool
    skipped: bool
    process: ReviewProcess | None
    note: str
    updated: int | None
    status: ReviewStatus


class ReviewTradeDTO(BaseModel):
    """仓位级事实 + 人工标注；不含行情派生指标。"""

    id: str
    index: int
    symbol: str
    side: ReviewSide
    leverage: float
    opened: int
    closed: int
    entry_px: float
    exit_px: float
    qty: float
    notional: float
    pnl: float
    price_pnl_pct: float
    roi_pct: float
    hold_hours: float
    open_month: str
    concurrent_notional: float
    size_percentile: float
    fill_count: int
    fill_coverage: FillCoverage
    annotation: ReviewAnnotationDTO


class ReviewTradesResponse(BaseModel):
    dataset: ReviewDatasetDTO
    trades: list[ReviewTradeDTO]


class ReviewMetricsDTO(BaseModel):
    trade_id: str
    interval: str
    mae_pct: float | None
    mfe_pct: float | None
    capture: float | None
    mae_multiple: float | None
    entry_efficiency: float | None
    post_exit_drift_pct: float | None
    price_pnl_pct: float | None
    bars_used: int
    expected_bars: int
    window_start: int | None
    window_end: int | None
    metrics_source: MetricsSource
    warning: str | None


class ReviewAnnotationRequest(BaseModel):
    """追加/合并一条标注；未提供的字段保持原值。"""

    trade_id: str = Field(min_length=1, max_length=64)
    reviewed: bool | None = None
    skipped: bool | None = None
    process: ReviewProcess | None = None
    note: str | None = Field(default=None, max_length=2000)
