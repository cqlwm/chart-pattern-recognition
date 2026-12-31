"""API 层数据传输对象：图表 / 指标 study / 折点 / 形态（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from ..analysis.dealing_range import DealingZone
from ..analysis.liquidity import LiquidityKind
from ..analysis.snapshot import (
    PivotLabel,
)
from ..analysis.structure_events import StructureEventKind, TrendBias
from ..analysis.trend_channel import BreakTrigger, ChannelRole, ChannelSide
from ..analysis.trend_speed import TrendShape
from ..core.instruments import Market
from ..core.patterns import (
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternStatus,
    VertexRole,
)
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
    bb_length: int = Field(default=20, ge=2, le=200)
    bb_multiple: float = Field(default=1.5, gt=0.0, le=10.0)
    kc_length: int = Field(default=20, ge=2, le=200)
    kc_multiple: float = Field(default=1.5, gt=0.0, le=10.0)
    use_true_range: bool = True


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


class LegChipPeakDTO(BaseModel):
    """逐笔筹码分布里的密集峰区。"""

    price: float
    low: float
    high: float
    share: float


class LegChipBinDTO(BaseModel):
    """逐笔筹码分布的一个价格格子；weight 为占该笔总成交量的比例。"""

    low: float
    high: float
    center: float
    weight: float


class TrendChannelLegChipDTO(BaseModel):
    """走势通道里一笔（相邻 ZigZag 折点连接）的筹码分布。"""

    start_time: int
    end_time: int
    start_price: float
    end_price: float
    direction: Literal["up", "down"]
    confirmed: bool
    known_time: int | None
    total_volume: float
    average_cost: float
    poc: float
    poc_share: float
    peaks: list[LegChipPeakDTO]
    bins: list[LegChipBinDTO]


class TrendChannelStudyDTO(BaseModel):
    """趋势通道实例数据集：自己的骨架、最近 N 条线、全部破线与逐笔筹码。"""

    key: str
    kind: Literal["trend_channel"]
    period: int
    atr_multiple: float
    version: str
    leg_chip_version: str
    alpha_trend: list[AlphaPoint]
    pivots: list[Pivot]
    lines: list[StudyChannelLineDTO]
    breaks: list[TrendChannelBreakDTO]
    leg_chips: list[TrendChannelLegChipDTO]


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


class ChanlunBiDTO(BaseModel):
    """缠论笔：两端时间、价格、方向与确认时点。"""

    start_time: int
    end_time: int
    start_price: float
    end_price: float
    direction: str
    confirmed: bool
    known_time: int | None


class ChanlunSegmentDTO(BaseModel):
    """缠论线段。"""

    start_time: int
    end_time: int
    start_price: float
    end_price: float
    direction: str
    bi_count: int
    confirmed: bool
    known_time: int | None


class ChanlunZhongshuDTO(BaseModel):
    """缠论中枢。"""

    start_time: int
    end_time: int
    zg: float
    zd: float
    gg: float
    dd: float
    segment_count: int
    relation: str
    confirmed: bool
    known_time: int | None


class ChanlunTrendDTO(BaseModel):
    """缠论走势段。"""

    kind: str
    start_time: int
    end_time: int
    zhongshu_count: int
    confirmed: bool
    known_time: int | None


class ChanlunDivergenceDTO(BaseModel):
    """缠论背驰。"""

    time: int
    price: float
    kind: str
    direction: str
    area_a: float
    area_c: float
    ratio: float
    known_time: int | None


class ChanlunSignalDTO(BaseModel):
    """缠论三类买卖点。"""

    time: int
    price: float
    kind: str
    source: str
    confirmed: bool
    known_time: int | None


class ChanlunStudyDTO(BaseModel):
    """缠论结构实例数据集。"""

    key: str
    kind: Literal["chanlun"]
    period: int
    atr_multiple: float
    version: str
    bis: list[ChanlunBiDTO]
    segments: list[ChanlunSegmentDTO]
    zhongshus: list[ChanlunZhongshuDTO]
    trends: list[ChanlunTrendDTO]
    divergences: list[ChanlunDivergenceDTO]
    signals: list[ChanlunSignalDTO]


class DailyOhlcBarDTO(BaseModel):
    """一根 UTC 自然日的日线 OHLC；time 为当日 00:00 UTC。"""

    time: int
    open: float
    high: float
    low: float
    close: float


class DailyOhlcStudyDTO(BaseModel):
    """日内日线 OHLC 价位实例数据集。"""

    key: str
    kind: Literal["daily_ohlc"]
    period: int
    atr_multiple: float
    version: str
    bars: list[DailyOhlcBarDTO]


class SqueezeMomentumPointDTO(BaseModel):
    """一根 K 线的挤压动量与三态（-1 关闭 / 0 无挤压 / 1 挤压中）。"""

    time: int
    momentum: float
    state: Literal[-1, 0, 1]


class SqueezeMomentumStudyDTO(BaseModel):
    """挤压动量实例数据集；只含动量已脱离 warmup 的点。"""

    key: str
    kind: Literal["squeeze_momentum"]
    period: int
    atr_multiple: float
    version: str
    points: list[SqueezeMomentumPointDTO]


StudyDatasetDTO = Annotated[
    AlphaTrendStudyDTO
    | ZigzagStudyDTO
    | TrendChannelStudyDTO
    | StructureHealthStudyDTO
    | ChanlunStudyDTO
    | DailyOhlcStudyDTO
    | SqueezeMomentumStudyDTO,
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
