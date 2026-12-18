"""逐根回放会话路由：创建、推进与删除。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..market.binance import BinanceError
from ..replay import ReplayMode
from ..strategy import (
    CorpusNotFoundError,
    InvalidParamsError,
    UnknownStrategyError,
    get_strategy,
)
from . import request_params, windows
from .replay import (
    ReplaySessionEntry,
    ReplaySessionNotFound,
    ReplaySessionStore,
)
from .replay import (
    create_session as create_replay_session,
)
from .replay import (
    delete_session as delete_replay_session,
)
from .replay import (
    step as step_replay,
)
from .replay_schemas import (
    ReplayFrameResponse,
    ReplaySessionRequest,
    ReplaySessionResponse,
    ReplayStepRequest,
)

router = APIRouter()

#: 逐根回放的内存会话表：30 分钟无访问过期，最多同时保留 16 个会话。
replay_store: ReplaySessionStore[ReplaySessionEntry] = ReplaySessionStore(
    ttl_seconds=1800.0, max_sessions=16
)


@router.post("/api/replay/session", response_model=ReplaySessionResponse)
def post_replay_session(request: ReplaySessionRequest) -> ReplaySessionResponse:
    """创建逐根回放会话；行情窗口与图表同一份缓存。"""
    instrument = request_params.instrument_from_request(request.symbol, request.market)
    request_params.validate_interval(request.interval)
    if request.mode is ReplayMode.MANUAL and request.strategy_id is not None:
        raise HTTPException(status_code=422, detail="手动模式不能指定 strategy_id")
    if request.mode is ReplayMode.STRATEGY and request.strategy_id is None:
        raise HTTPException(status_code=422, detail="策略模式必须指定 strategy_id")
    try:
        strategy = None if request.strategy_id is None else get_strategy(request.strategy_id)
        frame = windows.load_replay_frame(instrument, request)
        htf = (
            None
            if strategy is None
            else windows.load_htf_frame(
                instrument,
                interval=request.interval,
                params=request.params,
                start=None if request.start is None else windows.from_epoch(request.start),
                end=None if request.end is None else windows.from_epoch(request.end),
                bars=request.bars,
                strategy=strategy,
            )
        )
        return create_replay_session(
            replay_store, request, instrument=instrument, frame=frame, strategy=strategy, htf=htf
        )
    except UnknownStrategyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CorpusNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidParamsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/replay/step", response_model=ReplayFrameResponse)
def post_replay_step(request: ReplayStepRequest) -> ReplayFrameResponse:
    """推进回放：给 index 则前进到该根，否则前进一根并应用手动动作。"""
    try:
        return step_replay(replay_store, request)
    except ReplaySessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/api/replay/session/{session_id}", response_model=dict[str, bool])
def delete_replay(session_id: str) -> dict[str, bool]:
    """结束回放会话；会话不存在时 404。"""
    if not delete_replay_session(replay_store, session_id):
        raise HTTPException(status_code=404, detail=f"回放会话 {session_id} 不存在")
    return {"deleted": True}
