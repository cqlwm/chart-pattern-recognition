"""竞技场 HTTP 路由：观赛只读接口、工具网关端点与配置接口。

游戏库独立为 `.data/arena/arena.db`；首次访问且库为空时自动播种演示数据。
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...arena.config_service import ConfigService
from ...arena.demo import build_demo_dataset
from ...arena.enums import LeaderboardPeriod
from ...arena.errors import (
    ArenaConflict,
    ArenaError,
    ArenaNotFound,
    ArenaValidationError,
)
from ...arena.gateway import ArenaToolGateway
from ...arena.service import ArenaService
from ...arena.store import ArenaStore
from ...market.market_cap import MarketCapProvider, current_market_cap
from .presenters import (
    agent_detail_dto,
    agent_llm_config_dto,
    config_dto,
    engine_dto,
    leaderboard_dto,
    model_dto,
    overview_dto,
    provider_dto,
)
from .schemas import (
    AgentConfigUpdateRequest,
    AgentDetailDTO,
    AgentLLMConfigDTO,
    ArenaConfigDTO,
    ArenaOverviewDTO,
    ClosePositionRequest,
    DecisionRequest,
    EngineConfigDTO,
    EngineConfigUpdateRequest,
    LeaderboardDTO,
    LLMModelDTO,
    ModelUpsertRequest,
    PlaceOrderRequest,
    ProviderDTO,
    ProviderUpsertRequest,
    ReviewRequest,
    WorkRequestCreate,
)

__all__ = ["configure", "reset", "router"]

router = APIRouter(prefix="/api/arena", tags=["arena"])

_DEFAULT_DB = Path(os.environ.get("ARENA_DB_PATH", ".data/arena/arena.db"))
_db_path = _DEFAULT_DB
_now_fn: Callable[[], int] = lambda: int(time.time())
_market_cap_provider: MarketCapProvider = current_market_cap
_lock = threading.Lock()


def configure(
    *,
    db_path: str | Path | None = None,
    now_fn: Callable[[], int] | None = None,
    market_cap_provider: MarketCapProvider | None = None,
) -> None:
    """测试/部署注入游戏库路径、时钟与市值提供者。"""
    global _db_path, _now_fn, _market_cap_provider
    with _lock:
        if db_path is not None:
            _db_path = Path(db_path)
        if now_fn is not None:
            _now_fn = now_fn
        if market_cap_provider is not None:
            _market_cap_provider = market_cap_provider


def reset() -> None:
    """恢复默认路径、系统时钟与实时市值源（测试清理用）。"""
    global _db_path, _now_fn, _market_cap_provider
    with _lock:
        _db_path = _DEFAULT_DB
        _now_fn = lambda: int(time.time())
        _market_cap_provider = current_market_cap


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
    return overview_dto(_read(lambda service: service.overview()))


@router.get("/leaderboard", response_model=LeaderboardDTO)
def get_leaderboard(
    period: Annotated[LeaderboardPeriod, Query()] = LeaderboardPeriod.SEASON,
) -> LeaderboardDTO:
    return leaderboard_dto(_read(lambda service: service.leaderboard(period)))


@router.get("/agents/{agent_id}", response_model=AgentDetailDTO)
def get_agent(agent_id: str) -> AgentDetailDTO:
    try:
        view = _read(lambda service: service.agent_detail(agent_id))
    except ArenaNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    return agent_detail_dto(view)


def _http_error(exc: ArenaError) -> HTTPException:
    if isinstance(exc, ArenaNotFound):
        return HTTPException(status_code=404, detail=exc.message)
    if isinstance(exc, ArenaConflict):
        return HTTPException(status_code=409, detail=exc.message)
    if isinstance(exc, ArenaValidationError):
        return HTTPException(status_code=422, detail=exc.message)
    return HTTPException(status_code=500, detail=exc.message)


def _call_gateway[T](fn: Callable[[ArenaToolGateway], T]) -> T:
    with _lock:
        provider = _market_cap_provider
    store = _open_store()
    try:
        return fn(
            ArenaToolGateway(
                store,
                store.load_engine_config(),
                market_cap_provider=provider,
            )
        )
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
    return config_dto(_call_config(lambda service: service.snapshot()))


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
    return provider_dto(view)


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
    return model_dto(view)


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
    return agent_llm_config_dto(view)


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
    return engine_dto(config)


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
