"""竞技场只读视图对象：服务层输出，API 层再映射为 Pydantic DTO。"""

from __future__ import annotations

from dataclasses import dataclass

from ..trading.enums import OrderSide, OrderType, PositionSide
from .enums import (
    AgentStatus,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
)


@dataclass(frozen=True, slots=True)
class SeasonView:
    name: str
    day: int
    started_at: int
    tick_seconds: int


@dataclass(frozen=True, slots=True)
class SummaryView:
    total_agents: int
    trading_count: int
    holding_count: int
    reviewing_count: int
    working_count: int
    bankrupt_count: int
    total_equity: float
    total_initial: float
    avg_pnl_pct: float


@dataclass(frozen=True, slots=True)
class WorkView:
    job: WorkJob
    started_at: int
    ends_at: int
    wage_per_hour: float
    earned: float
    total_wage: float
    progress_pct: float
    remaining_seconds: int


@dataclass(frozen=True, slots=True)
class AgentCardView:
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
    work: WorkView | None


@dataclass(frozen=True, slots=True)
class RaceSeriesView:
    agent_id: str
    name: str
    color: str
    rank: int
    values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class EquityRaceView:
    timestamps: tuple[int, ...]
    series: tuple[RaceSeriesView, ...]


@dataclass(frozen=True, slots=True)
class EventView:
    id: int
    ts: int
    kind: EventKind
    agent_id: str | None
    agent_name: str
    agent_color: str
    symbol: str | None
    message: str


@dataclass(frozen=True, slots=True)
class HighlightView:
    kind: str
    label: str
    agent_id: str
    agent_name: str
    agent_color: str
    value: str
    detail: str


@dataclass(frozen=True, slots=True)
class ArenaOverviewView:
    season: SeasonView
    server_time: int
    next_tick_at: int
    summary: SummaryView
    top_agents: tuple[AgentCardView, ...]
    cards: tuple[AgentCardView, ...]
    race: EquityRaceView
    events: tuple[EventView, ...]
    highlights: tuple[HighlightView, ...]


@dataclass(frozen=True, slots=True)
class AgentProfileView:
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


@dataclass(frozen=True, slots=True)
class EquityPointView:
    ts: int
    equity: float


@dataclass(frozen=True, slots=True)
class PositionView:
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


@dataclass(frozen=True, slots=True)
class OrderView:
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


@dataclass(frozen=True, slots=True)
class TradeView:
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


@dataclass(frozen=True, slots=True)
class DecisionView:
    id: str
    ts: int
    action: DecisionAction
    symbol: str | None
    summary: str
    reason: str
    snapshot_hash: str
    tool_calls: tuple[str, ...]
    no_trade_reason: str | None


@dataclass(frozen=True, slots=True)
class ReviewView:
    id: str
    ts: int
    period: ReviewPeriod
    title: str
    content: str
    tags: tuple[str, ...]
    result_pct: float | None


@dataclass(frozen=True, slots=True)
class AgentDetailView:
    profile: AgentProfileView
    equity_curve: tuple[EquityPointView, ...]
    benchmark_curve: tuple[EquityPointView, ...]
    positions: tuple[PositionView, ...]
    orders: tuple[OrderView, ...]
    trades: tuple[TradeView, ...]
    decisions: tuple[DecisionView, ...]
    reviews: tuple[ReviewView, ...]
    work: WorkView | None
    events: tuple[EventView, ...]


@dataclass(frozen=True, slots=True)
class LeaderboardEntryView:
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


@dataclass(frozen=True, slots=True)
class LeaderboardView:
    period: LeaderboardPeriod
    entries: tuple[LeaderboardEntryView, ...]
