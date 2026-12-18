"""竞技场只读 API：首页、排行榜与选手详情。

游戏库独立为 `.data/arena/arena.db`；首次访问且库为空时自动播种演示数据。
API 只读，不提供下单、重置或人工干预入口。
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ..arena.config import ArenaConfig
from ..arena.config_service import (
    AgentConfigView,
    ArenaConfigView,
    ConfigService,
    ModelView,
    ProviderView,
)
from ..arena.demo import build_demo_dataset
from ..arena.enums import LeaderboardPeriod
from ..arena.errors import (
    ArenaConflict,
    ArenaError,
    ArenaNotFound,
    ArenaValidationError,
)
from ..arena.gateway import ArenaToolGateway
from ..arena.service import ArenaService
from ..arena.store import ArenaStore
from ..arena.views import (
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
from .arena_schemas import (
    AgentCardDTO,
    AgentConfigUpdateRequest,
    AgentDetailDTO,
    AgentLLMConfigDTO,
    AgentProfileDTO,
    ArenaConfigDTO,
    ArenaOverviewDTO,
    ClosePositionRequest,
    DecisionDTO,
    DecisionRequest,
    EngineConfigDTO,
    EngineConfigUpdateRequest,
    EquityPointDTO,
    EquityRaceDTO,
    EventDTO,
    HighlightDTO,
    LeaderboardDTO,
    LeaderboardEntryDTO,
    LLMModelDTO,
    ModelUpsertRequest,
    OrderDTO,
    PlaceOrderRequest,
    PositionDTO,
    ProviderDTO,
    ProviderUpsertRequest,
    RaceSeriesDTO,
    ReviewDTO,
    ReviewRequest,
    SeasonDTO,
    SummaryDTO,
    TradeDTO,
    WorkDTO,
    WorkRequestCreate,
)

__all__ = ["configure", "reset", "router"]

router = APIRouter(prefix="/api/arena", tags=["arena"])

_DEFAULT_DB = Path(os.environ.get("ARENA_DB_PATH", ".data/arena/arena.db"))
_db_path = _DEFAULT_DB
_now_fn: Callable[[], int] = lambda: int(time.time())
_lock = threading.Lock()


def configure(
    *,
    db_path: str | Path | None = None,
    now_fn: Callable[[], int] | None = None,
) -> None:
    """测试/部署注入游戏库路径与时钟。"""
    global _db_path, _now_fn
    with _lock:
        if db_path is not None:
            _db_path = Path(db_path)
        if now_fn is not None:
            _now_fn = now_fn


def reset() -> None:
    """恢复默认路径与系统时钟（测试清理用）。"""
    global _db_path, _now_fn
    with _lock:
        _db_path = _DEFAULT_DB
        _now_fn = lambda: int(time.time())


def _open_store() -> ArenaStore:
    with _lock:
        store = ArenaStore(_db_path)
        try:
            if store.is_empty():
                store.replace_dataset(build_demo_dataset(_now_fn()))
        except Exception:
            store.close()
            raise
        return store


def _read[T](fn: Callable[[ArenaService], T]) -> T:
    store = _open_store()
    try:
        return fn(ArenaService(store, now_fn=_now_fn))
    finally:
        store.close()


@router.get("/overview", response_model=ArenaOverviewDTO)
def get_overview() -> ArenaOverviewDTO:
    return _overview_dto(_read(lambda service: service.overview()))


@router.get("/leaderboard", response_model=LeaderboardDTO)
def get_leaderboard(
    period: Annotated[LeaderboardPeriod, Query()] = LeaderboardPeriod.SEASON,
) -> LeaderboardDTO:
    return _leaderboard_dto(_read(lambda service: service.leaderboard(period)))


@router.get("/agents/{agent_id}", response_model=AgentDetailDTO)
def get_agent(agent_id: str) -> AgentDetailDTO:
    try:
        view = _read(lambda service: service.agent_detail(agent_id))
    except ArenaNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    return _agent_detail_dto(view)


def _http_error(exc: ArenaError) -> HTTPException:
    if isinstance(exc, ArenaNotFound):
        return HTTPException(status_code=404, detail=exc.message)
    if isinstance(exc, ArenaConflict):
        return HTTPException(status_code=409, detail=exc.message)
    if isinstance(exc, ArenaValidationError):
        return HTTPException(status_code=422, detail=exc.message)
    return HTTPException(status_code=500, detail=exc.message)


def _call_gateway[T](fn: Callable[[ArenaToolGateway], T]) -> T:
    store = _open_store()
    try:
        return fn(ArenaToolGateway(store, store.load_engine_config()))
    except ArenaError as exc:
        raise _http_error(exc) from exc
    finally:
        store.close()


def _call_config[T](fn: Callable[[ConfigService], T]) -> T:
    store = _open_store()
    try:
        return fn(ConfigService(store, now_fn=_now_fn))
    except ArenaError as exc:
        raise _http_error(exc) from exc
    finally:
        store.close()


@router.get("/config", response_model=ArenaConfigDTO)
def get_config() -> ArenaConfigDTO:
    return _config_dto(_call_config(lambda service: service.snapshot()))


@router.put("/config/providers/{provider_id}", response_model=ProviderDTO)
def put_config_provider(
    provider_id: str, request: ProviderUpsertRequest
) -> ProviderDTO:
    view = _call_config(
        lambda service: service.upsert_provider(
            provider_id,
            name=request.name,
            base_url=request.base_url,
            api_key_env=request.api_key_env,
            enabled=request.enabled,
            temperature=request.temperature,
            timeout_seconds=request.timeout_seconds,
        )
    )
    return _provider_dto(view)


@router.delete("/config/providers/{provider_id}")
def delete_config_provider(provider_id: str) -> dict[str, object]:
    _call_config(lambda service: service.delete_provider(provider_id))
    return {"deleted": True}


@router.put(
    "/config/providers/{provider_id}/models/{model_id}",
    response_model=LLMModelDTO,
)
def put_config_model(
    provider_id: str, model_id: str, request: ModelUpsertRequest
) -> LLMModelDTO:
    view = _call_config(
        lambda service: service.upsert_model(
            provider_id,
            model_id,
            model_name=request.model_name,
            display_name=request.display_name,
            enabled=request.enabled,
            temperature=request.temperature,
            sort_order=request.sort_order,
        )
    )
    return _model_dto(view)


@router.delete("/config/providers/{provider_id}/models/{model_id}")
def delete_config_model(
    provider_id: str, model_id: str
) -> dict[str, object]:
    _call_config(lambda service: service.delete_model(provider_id, model_id))
    return {"deleted": True}


@router.put("/config/agents/{agent_id}", response_model=AgentLLMConfigDTO)
def put_config_agent(
    agent_id: str, request: AgentConfigUpdateRequest
) -> AgentLLMConfigDTO:
    view = _call_config(
        lambda service: service.update_agent_config(
            agent_id,
            provider=request.provider,
            model=request.model,
            system_prompt=request.system_prompt,
            enabled=request.enabled,
            cadence_ticks=request.cadence_ticks,
            max_steps=request.max_steps,
            temperature=request.temperature,
        )
    )
    return _agent_llm_config_dto(view)


@router.put("/config/engine", response_model=EngineConfigDTO)
def put_config_engine(request: EngineConfigUpdateRequest) -> EngineConfigDTO:
    config = _call_config(
        lambda service: service.update_engine_config(
            {
                "symbols": request.symbols,
                "initial_balance": request.initial_balance,
                "taker_fee": request.taker_fee,
                "maker_fee": request.maker_fee,
                "slippage": request.slippage,
                "max_leverage": request.max_leverage,
                "maintenance_margin_rate": request.maintenance_margin_rate,
                "funding_interval_seconds": request.funding_interval_seconds,
                "default_funding_rate": request.default_funding_rate,
                "wage_per_hour": request.wage_per_hour,
                "tick_seconds": request.tick_seconds,
                "history_bars": request.history_bars,
                "max_equity_points": request.max_equity_points,
                "min_work_seconds": request.min_work_seconds,
                "max_work_seconds": request.max_work_seconds,
            }
        )
    )
    return _engine_dto(config)


@router.get("/tools/snapshot")
def get_tool_snapshot(
    agent_id: Annotated[str, Query(min_length=1)],
) -> dict[str, object]:
    return _call_gateway(lambda gateway: gateway.snapshot(agent_id))


@router.get("/tools/klines")
def get_tool_klines(
    symbol: Annotated[str, Query(min_length=1)],
    interval: Annotated[str, Query()] = "1m",
    limit: Annotated[int, Query(ge=1, le=500)] = 120,
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.klines(symbol, interval=interval, limit=limit)
    )


@router.post("/agents/{agent_id}/orders")
def post_tool_order(
    agent_id: str, request: PlaceOrderRequest
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.place_order(
            agent_id,
            symbol=request.symbol,
            side=request.side.value,
            order_type=request.order_type.value,
            quantity=request.quantity,
            notional=request.notional,
            price=request.price,
            leverage=request.leverage,
            reduce_only=request.reduce_only,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            reason=request.reason,
        )
    )


@router.delete("/agents/{agent_id}/orders/{order_id}")
def delete_tool_order(agent_id: str, order_id: str) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.cancel_order(agent_id, order_id)
    )


@router.post("/agents/{agent_id}/close")
def post_tool_close(
    agent_id: str, request: ClosePositionRequest
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.close_position(
            agent_id,
            symbol=request.symbol,
            quantity=request.quantity,
            reason=request.reason,
        )
    )


@router.post("/agents/{agent_id}/decisions")
def post_tool_decision(
    agent_id: str, request: DecisionRequest
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.record_decision(
            agent_id,
            action=request.action.value,
            summary=request.summary,
            reason=request.reason,
            symbol=request.symbol,
            tool_calls=tuple(request.tool_calls),
            no_trade_reason=request.no_trade_reason,
        )
    )


@router.post("/agents/{agent_id}/reviews")
def post_tool_review(
    agent_id: str, request: ReviewRequest
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.write_review(
            agent_id,
            period=request.period.value,
            title=request.title,
            content=request.content,
            tags=tuple(request.tags),
        )
    )


@router.post("/agents/{agent_id}/work")
def post_tool_work(
    agent_id: str, request: WorkRequestCreate
) -> dict[str, object]:
    return _call_gateway(
        lambda gateway: gateway.request_work(
            agent_id,
            job=request.job.value,
            duration_seconds=request.duration_seconds,
        )
    )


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


def _overview_dto(view: ArenaOverviewView) -> ArenaOverviewDTO:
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


def _agent_detail_dto(view: AgentDetailView) -> AgentDetailDTO:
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


def _leaderboard_dto(view: LeaderboardView) -> LeaderboardDTO:
    return LeaderboardDTO(
        period=view.period,
        entries=[_leaderboard_entry_dto(entry) for entry in view.entries],
    )


def _model_dto(view: ModelView) -> LLMModelDTO:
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


def _provider_dto(view: ProviderView) -> ProviderDTO:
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
        models=[_model_dto(model) for model in view.models],
    )


def _agent_llm_config_dto(view: AgentConfigView) -> AgentLLMConfigDTO:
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


def _engine_dto(config: ArenaConfig) -> EngineConfigDTO:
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


def _config_dto(view: ArenaConfigView) -> ArenaConfigDTO:
    return ArenaConfigDTO(
        providers=[_provider_dto(provider) for provider in view.providers],
        agents=[_agent_llm_config_dto(agent) for agent in view.agents],
        engine=_engine_dto(view.engine),
        engine_defaults=_engine_dto(view.engine_defaults),
        engine_updated_at=view.engine_updated_at,
        default_system_prompt=view.default_system_prompt,
    )
