"""竞技场 API DTO 映射：领域 View / 配置 View → Pydantic DTO。"""

from __future__ import annotations

from ...arena.config import ArenaConfig
from ...arena.config_service import (
    AgentConfigView,
    ArenaConfigView,
    ModelView,
    ProviderView,
)
from ...arena.views import (
    AgentCardView,
    AgentDetailView,
    AgentProfileView,
    ArenaOverviewView,
    DecisionView,
    EquityPointView,
    EquityRaceView,
    EventView,
    HighlightView,
    LeaderboardEntryView,
    LeaderboardView,
    OrderView,
    PositionView,
    ReviewView,
    SeasonView,
    SummaryView,
    TradeView,
    WorkView,
)
from .schemas import (
    AgentCardDTO,
    AgentDetailDTO,
    AgentLLMConfigDTO,
    AgentProfileDTO,
    ArenaConfigDTO,
    ArenaOverviewDTO,
    DecisionDTO,
    EngineConfigDTO,
    EquityPointDTO,
    EquityRaceDTO,
    EventDTO,
    HighlightDTO,
    LeaderboardDTO,
    LeaderboardEntryDTO,
    LLMModelDTO,
    OrderDTO,
    PositionDTO,
    ProviderDTO,
    RaceSeriesDTO,
    ReviewDTO,
    SeasonDTO,
    SummaryDTO,
    TradeDTO,
    WorkDTO,
)

__all__ = [
    "agent_detail_dto",
    "agent_llm_config_dto",
    "config_dto",
    "engine_dto",
    "leaderboard_dto",
    "model_dto",
    "overview_dto",
    "provider_dto",
]


def _season_dto(view: SeasonView) -> SeasonDTO:
    return SeasonDTO(
        name=view.name,
        day=view.day,
        started_at=view.started_at,
        tick_seconds=view.tick_seconds,
    )


def _summary_dto(view: SummaryView) -> SummaryDTO:
    return SummaryDTO(
        total_agents=view.total_agents,
        trading_count=view.trading_count,
        holding_count=view.holding_count,
        reviewing_count=view.reviewing_count,
        working_count=view.working_count,
        bankrupt_count=view.bankrupt_count,
        total_equity=view.total_equity,
        total_initial=view.total_initial,
        avg_pnl_pct=view.avg_pnl_pct,
    )


def _work_dto(view: WorkView) -> WorkDTO:
    return WorkDTO(
        job=view.job,
        started_at=view.started_at,
        ends_at=view.ends_at,
        wage_per_hour=view.wage_per_hour,
        earned=view.earned,
        total_wage=view.total_wage,
        progress_pct=view.progress_pct,
        remaining_seconds=view.remaining_seconds,
    )


def _agent_card_dto(view: AgentCardView) -> AgentCardDTO:
    return AgentCardDTO(
        id=view.id,
        name=view.name,
        initials=view.initials,
        color=view.color,
        model=view.model,
        persona=view.persona,
        tagline=view.tagline,
        status=view.status,
        rank=view.rank,
        rank_change=view.rank_change,
        equity=view.equity,
        initial_balance=view.initial_balance,
        pnl=view.pnl,
        pnl_pct=view.pnl_pct,
        daily_pnl_pct=view.daily_pnl_pct,
        max_drawdown_pct=view.max_drawdown_pct,
        win_rate=view.win_rate,
        profit_factor=view.profit_factor,
        trades_count=view.trades_count,
        streak=view.streak,
        position_summary=view.position_summary,
        liquidation_distance_pct=view.liquidation_distance_pct,
        work=None if view.work is None else _work_dto(view.work),
    )


def _race_dto(view: EquityRaceView) -> EquityRaceDTO:
    return EquityRaceDTO(
        timestamps=list(view.timestamps),
        series=[
            RaceSeriesDTO(
                agent_id=series.agent_id,
                name=series.name,
                color=series.color,
                rank=series.rank,
                values=list(series.values),
            )
            for series in view.series
        ],
    )


def _event_dto(view: EventView) -> EventDTO:
    return EventDTO(
        id=view.id,
        ts=view.ts,
        kind=view.kind,
        agent_id=view.agent_id,
        agent_name=view.agent_name,
        agent_color=view.agent_color,
        symbol=view.symbol,
        message=view.message,
    )


def _highlight_dto(view: HighlightView) -> HighlightDTO:
    return HighlightDTO(
        kind=view.kind,
        label=view.label,
        agent_id=view.agent_id,
        agent_name=view.agent_name,
        agent_color=view.agent_color,
        value=view.value,
        detail=view.detail,
    )


def overview_dto(view: ArenaOverviewView) -> ArenaOverviewDTO:
    return ArenaOverviewDTO(
        season=_season_dto(view.season),
        server_time=view.server_time,
        next_tick_at=view.next_tick_at,
        summary=_summary_dto(view.summary),
        top_agents=[_agent_card_dto(card) for card in view.top_agents],
        cards=[_agent_card_dto(card) for card in view.cards],
        race=_race_dto(view.race),
        events=[_event_dto(event) for event in view.events],
        highlights=[_highlight_dto(item) for item in view.highlights],
    )


def _profile_dto(view: AgentProfileView) -> AgentProfileDTO:
    return AgentProfileDTO(
        id=view.id,
        name=view.name,
        initials=view.initials,
        color=view.color,
        model=view.model,
        persona=view.persona,
        tagline=view.tagline,
        status=view.status,
        rank=view.rank,
        rank_change=view.rank_change,
        equity=view.equity,
        balance=view.balance,
        initial_balance=view.initial_balance,
        pnl=view.pnl,
        pnl_pct=view.pnl_pct,
        daily_pnl_pct=view.daily_pnl_pct,
        weekly_pnl_pct=view.weekly_pnl_pct,
        max_drawdown_pct=view.max_drawdown_pct,
        win_rate=view.win_rate,
        profit_factor=view.profit_factor,
        trades_count=view.trades_count,
        streak=view.streak,
        created_at=view.created_at,
    )


def _equity_point_dto(view: EquityPointView) -> EquityPointDTO:
    return EquityPointDTO(ts=view.ts, equity=view.equity)


def _position_dto(view: PositionView) -> PositionDTO:
    return PositionDTO(
        id=view.id,
        symbol=view.symbol,
        side=view.side,
        leverage=view.leverage,
        quantity=view.quantity,
        entry_price=view.entry_price,
        mark_price=view.mark_price,
        liquidation_price=view.liquidation_price,
        notional=view.notional,
        margin=view.margin,
        unrealized_pnl=view.unrealized_pnl,
        unrealized_pct=view.unrealized_pct,
        liquidation_distance_pct=view.liquidation_distance_pct,
        opened_at=view.opened_at,
    )


def _order_dto(view: OrderView) -> OrderDTO:
    return OrderDTO(
        id=view.id,
        symbol=view.symbol,
        side=view.side,
        position_side=view.position_side,
        order_type=view.order_type,
        price=view.price,
        quantity=view.quantity,
        notional=view.notional,
        status=view.status,
        reduce_only=view.reduce_only,
        created_at=view.created_at,
        filled_at=view.filled_at,
    )


def _trade_dto(view: TradeView) -> TradeDTO:
    return TradeDTO(
        id=view.id,
        symbol=view.symbol,
        side=view.side,
        leverage=view.leverage,
        quantity=view.quantity,
        entry_price=view.entry_price,
        exit_price=view.exit_price,
        pnl=view.pnl,
        pnl_pct=view.pnl_pct,
        opened_at=view.opened_at,
        closed_at=view.closed_at,
        exit_reason=view.exit_reason,
    )


def _decision_dto(view: DecisionView) -> DecisionDTO:
    return DecisionDTO(
        id=view.id,
        ts=view.ts,
        action=view.action,
        symbol=view.symbol,
        summary=view.summary,
        reason=view.reason,
        snapshot_hash=view.snapshot_hash,
        tool_calls=list(view.tool_calls),
        no_trade_reason=view.no_trade_reason,
    )


def _review_dto(view: ReviewView) -> ReviewDTO:
    return ReviewDTO(
        id=view.id,
        ts=view.ts,
        period=view.period,
        title=view.title,
        content=view.content,
        tags=list(view.tags),
        result_pct=view.result_pct,
    )


def agent_detail_dto(view: AgentDetailView) -> AgentDetailDTO:
    return AgentDetailDTO(
        profile=_profile_dto(view.profile),
        equity_curve=[_equity_point_dto(point) for point in view.equity_curve],
        benchmark_curve=[
            _equity_point_dto(point) for point in view.benchmark_curve
        ],
        positions=[_position_dto(position) for position in view.positions],
        orders=[_order_dto(order) for order in view.orders],
        trades=[_trade_dto(trade) for trade in view.trades],
        decisions=[_decision_dto(decision) for decision in view.decisions],
        reviews=[_review_dto(review) for review in view.reviews],
        work=None if view.work is None else _work_dto(view.work),
        events=[_event_dto(event) for event in view.events],
    )


def _leaderboard_entry_dto(view: LeaderboardEntryView) -> LeaderboardEntryDTO:
    return LeaderboardEntryDTO(
        rank=view.rank,
        previous_rank=view.previous_rank,
        rank_change=view.rank_change,
        id=view.id,
        name=view.name,
        initials=view.initials,
        color=view.color,
        model=view.model,
        persona=view.persona,
        status=view.status,
        equity=view.equity,
        streak=view.streak,
        pnl=view.pnl,
        pnl_pct=view.pnl_pct,
        max_drawdown_pct=view.max_drawdown_pct,
        win_rate=view.win_rate,
        profit_factor=view.profit_factor,
        trades_count=view.trades_count,
    )


def leaderboard_dto(view: LeaderboardView) -> LeaderboardDTO:
    return LeaderboardDTO(
        period=view.period,
        entries=[_leaderboard_entry_dto(entry) for entry in view.entries],
    )


def model_dto(view: ModelView) -> LLMModelDTO:
    return LLMModelDTO(
        provider_id=view.provider_id,
        id=view.id,
        model_name=view.model_name,
        display_name=view.display_name,
        enabled=view.enabled,
        temperature=view.temperature,
        sort_order=view.sort_order,
        updated_at=view.updated_at,
    )


def provider_dto(view: ProviderView) -> ProviderDTO:
    return ProviderDTO(
        id=view.id,
        name=view.name,
        base_url=view.base_url,
        api_key_env=view.api_key_env,
        api_key_available=view.api_key_available,
        enabled=view.enabled,
        temperature=view.temperature,
        timeout_seconds=view.timeout_seconds,
        updated_at=view.updated_at,
        models=[model_dto(model) for model in view.models],
    )


def agent_llm_config_dto(view: AgentConfigView) -> AgentLLMConfigDTO:
    return AgentLLMConfigDTO(
        agent_id=view.agent_id,
        name=view.name,
        initials=view.initials,
        color=view.color,
        persona=view.persona,
        tagline=view.tagline,
        display_model=view.display_model,
        provider=view.provider,
        model=view.model,
        provider_name=view.provider_name,
        model_display_name=view.model_display_name,
        model_name=view.model_name,
        system_prompt=view.system_prompt,
        default_system_prompt=view.default_system_prompt,
        enabled=view.enabled,
        cadence_ticks=view.cadence_ticks,
        max_steps=view.max_steps,
        temperature=view.temperature,
        effective_temperature=view.effective_temperature,
        provider_enabled=view.provider_enabled,
        model_enabled=view.model_enabled,
        api_key_available=view.api_key_available,
        ready=view.ready,
        warnings=list(view.warnings),
    )


def engine_dto(config: ArenaConfig) -> EngineConfigDTO:
    return EngineConfigDTO(
        symbols=list(config.symbols),
        initial_balance=config.initial_balance,
        taker_fee=config.taker_fee,
        maker_fee=config.maker_fee,
        slippage=config.slippage,
        max_leverage=config.max_leverage,
        maintenance_margin_rate=config.maintenance_margin_rate,
        funding_interval_seconds=config.funding_interval_seconds,
        default_funding_rate=config.default_funding_rate,
        wage_per_hour=config.wage_per_hour,
        tick_seconds=config.tick_seconds,
        history_bars=config.history_bars,
        max_equity_points=config.max_equity_points,
        min_work_seconds=config.min_work_seconds,
        max_work_seconds=config.max_work_seconds,
    )


def config_dto(view: ArenaConfigView) -> ArenaConfigDTO:
    return ArenaConfigDTO(
        providers=[provider_dto(provider) for provider in view.providers],
        agents=[agent_llm_config_dto(agent) for agent in view.agents],
        engine=engine_dto(view.engine),
        engine_defaults=engine_dto(view.engine_defaults),
        engine_updated_at=view.engine_updated_at,
        default_system_prompt=view.default_system_prompt,
    )
