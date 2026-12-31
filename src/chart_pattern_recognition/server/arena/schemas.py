"""竞技场 API 传输对象；只做 DTO，不承载业务逻辑。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ...arena.enums import (
    AgentStatus,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
)
from ...trading.enums import OrderSide, OrderType, PositionSide


class SeasonDTO(BaseModel):
    name: str
    day: int
    started_at: int
    tick_seconds: int


class SummaryDTO(BaseModel):
    total_agents: int
    trading_count: int
    holding_count: int
    reviewing_count: int
    working_count: int
    bankrupt_count: int
    total_equity: float
    total_initial: float
    avg_pnl_pct: float


class WorkDTO(BaseModel):
    job: WorkJob
    started_at: int
    ends_at: int
    wage_per_hour: float
    earned: float
    total_wage: float
    progress_pct: float
    remaining_seconds: int


class AgentCardDTO(BaseModel):
    id: str
    name: str
    initials: str
    color: str
    model: str
    persona: str
    tagline: str
    status: AgentStatus
    rank: int
    rank_change: int
    equity: float
    initial_balance: float
    pnl: float
    pnl_pct: float
    daily_pnl_pct: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    trades_count: int
    streak: int
    position_summary: str | None
    liquidation_distance_pct: float | None
    work: WorkDTO | None


class RaceSeriesDTO(BaseModel):
    agent_id: str
    name: str
    color: str
    rank: int
    values: list[float]


class EquityRaceDTO(BaseModel):
    timestamps: list[int]
    series: list[RaceSeriesDTO]


class EventDTO(BaseModel):
    id: int
    ts: int
    kind: EventKind
    agent_id: str | None
    agent_name: str
    agent_color: str
    symbol: str | None
    message: str


class HighlightDTO(BaseModel):
    kind: str
    label: str
    agent_id: str
    agent_name: str
    agent_color: str
    value: str
    detail: str


class ArenaOverviewDTO(BaseModel):
    season: SeasonDTO
    server_time: int
    next_tick_at: int
    summary: SummaryDTO
    top_agents: list[AgentCardDTO]
    cards: list[AgentCardDTO]
    race: EquityRaceDTO
    events: list[EventDTO]
    highlights: list[HighlightDTO]


class AgentProfileDTO(BaseModel):
    id: str
    name: str
    initials: str
    color: str
    model: str
    persona: str
    tagline: str
    status: AgentStatus
    rank: int
    rank_change: int
    equity: float
    balance: float
    initial_balance: float
    pnl: float
    pnl_pct: float
    daily_pnl_pct: float
    weekly_pnl_pct: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    trades_count: int
    streak: int
    created_at: int


class EquityPointDTO(BaseModel):
    ts: int
    equity: float


class PositionDTO(BaseModel):
    id: str
    symbol: str
    side: PositionSide
    leverage: float
    quantity: float
    entry_price: float
    mark_price: float
    liquidation_price: float
    notional: float
    margin: float
    unrealized_pnl: float
    unrealized_pct: float
    liquidation_distance_pct: float
    opened_at: int


class OrderDTO(BaseModel):
    id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType
    price: float
    quantity: float
    notional: float
    status: ArenaOrderStatus
    reduce_only: bool
    created_at: int
    filled_at: int | None


class TradeDTO(BaseModel):
    id: str
    symbol: str
    side: PositionSide
    leverage: float
    quantity: float
    entry_price: float
    exit_price: float
    pnl: float
    pnl_pct: float
    opened_at: int
    closed_at: int
    exit_reason: ArenaExitReason


class DecisionDTO(BaseModel):
    id: str
    ts: int
    action: DecisionAction
    symbol: str | None
    summary: str
    reason: str
    snapshot_hash: str
    tool_calls: list[str]
    no_trade_reason: str | None


class ReviewDTO(BaseModel):
    id: str
    ts: int
    period: ReviewPeriod
    title: str
    content: str
    tags: list[str]
    result_pct: float | None


class AgentDetailDTO(BaseModel):
    profile: AgentProfileDTO
    equity_curve: list[EquityPointDTO]
    benchmark_curve: list[EquityPointDTO]
    positions: list[PositionDTO]
    orders: list[OrderDTO]
    trades: list[TradeDTO]
    decisions: list[DecisionDTO]
    reviews: list[ReviewDTO]
    work: WorkDTO | None
    events: list[EventDTO]


class LeaderboardEntryDTO(BaseModel):
    rank: int
    previous_rank: int
    rank_change: int
    id: str
    name: str
    initials: str
    color: str
    model: str
    persona: str
    status: AgentStatus
    equity: float
    streak: int
    pnl: float
    pnl_pct: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    trades_count: int


class LeaderboardDTO(BaseModel):
    period: LeaderboardPeriod
    entries: list[LeaderboardEntryDTO]


class PlaceOrderRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    side: OrderSide
    order_type: OrderType = OrderType.MARKET
    quantity: float | None = Field(default=None, gt=0)
    notional: float | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, gt=0)
    leverage: float = Field(default=1.0, ge=1.0, le=5.0)
    reduce_only: bool = False
    stop_loss: float | None = Field(default=None, gt=0)
    take_profit: float | None = Field(default=None, gt=0)
    reason: str = Field(default="", max_length=64)


class ClosePositionRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    quantity: float | None = Field(default=None, gt=0)
    reason: str = Field(default="manual", max_length=64)


class DecisionRequest(BaseModel):
    action: DecisionAction
    summary: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)
    symbol: str | None = Field(default=None, max_length=20)
    tool_calls: list[str] = Field(default_factory=list)
    no_trade_reason: str | None = Field(default=None, max_length=200)


class ReviewRequest(BaseModel):
    period: ReviewPeriod
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=2000)
    tags: list[str] = Field(default_factory=list)


class WorkRequestCreate(BaseModel):
    job: WorkJob
    duration_seconds: int = Field(ge=60, le=86_400)


class LLMModelDTO(BaseModel):
    provider_id: str
    id: str
    model_name: str
    display_name: str
    enabled: bool
    temperature: float | None
    sort_order: int
    updated_at: int


class ProviderDTO(BaseModel):
    id: str
    name: str
    base_url: str
    api_key_env: str
    api_key_available: bool
    enabled: bool
    temperature: float
    timeout_seconds: float
    updated_at: int
    models: list[LLMModelDTO]


class AgentLLMConfigDTO(BaseModel):
    agent_id: str
    name: str
    initials: str
    color: str
    persona: str
    tagline: str
    display_model: str
    provider: str
    model: str
    provider_name: str
    model_display_name: str
    model_name: str
    system_prompt: str | None
    default_system_prompt: str
    enabled: bool
    cadence_ticks: int
    max_steps: int
    temperature: float | None
    effective_temperature: float
    provider_enabled: bool
    model_enabled: bool
    api_key_available: bool
    ready: bool
    warnings: list[str]


class EngineConfigDTO(BaseModel):
    symbols: list[str]
    initial_balance: float
    taker_fee: float
    maker_fee: float
    slippage: float
    max_leverage: float
    maintenance_margin_rate: float
    funding_interval_seconds: int
    default_funding_rate: float
    wage_per_hour: float
    tick_seconds: int
    history_bars: int
    max_equity_points: int
    min_work_seconds: int
    max_work_seconds: int


class ArenaConfigDTO(BaseModel):
    providers: list[ProviderDTO]
    agents: list[AgentLLMConfigDTO]
    engine: EngineConfigDTO
    engine_defaults: EngineConfigDTO
    engine_updated_at: int | None
    default_system_prompt: str


class ProviderUpsertRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(min_length=1, max_length=256)
    api_key_env: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=60.0, ge=1.0, le=600.0)


class ModelUpsertRequest(BaseModel):
    model_name: str = Field(min_length=1, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)
    enabled: bool = True
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    sort_order: int = Field(default=0, ge=0, le=1000)


class AgentConfigUpdateRequest(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=64)
    system_prompt: str | None = Field(default=None, max_length=8000)
    enabled: bool = True
    cadence_ticks: int = Field(default=1, ge=1, le=1440)
    max_steps: int = Field(default=6, ge=1, le=20)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)


class EngineConfigUpdateRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=20)
    initial_balance: float = Field(gt=0)
    taker_fee: float = Field(ge=0, lt=1)
    maker_fee: float = Field(ge=0, lt=1)
    slippage: float = Field(ge=0, lt=1)
    max_leverage: float = Field(ge=1, le=125)
    maintenance_margin_rate: float = Field(ge=0, lt=1)
    funding_interval_seconds: int = Field(gt=0)
    default_funding_rate: float = Field(gt=-1, lt=1)
    wage_per_hour: float = Field(ge=0)
    tick_seconds: int = Field(gt=0)
    history_bars: int = Field(gt=0, le=10_080)
    max_equity_points: int = Field(gt=0, le=100_000)
    min_work_seconds: int = Field(gt=0, le=86_400)
    max_work_seconds: int = Field(gt=0, le=86_400)
