"""收敛监控 API：候选板、事件增量、人工处置与 SSE 推送。

扫描在 `cpr scan run` 独立进程写同一个 SQLite；本模块只读候选并写人工处置。
SSE 用轻量轮询（0.5s）实现：单机单用户足够，进程重启不丢事件，也不需要
跨进程通知通道。边界价按请求时刻重算，不落库——避免顶点附近的价格漂移。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from ..analysis.convergence import (
    ACTIVE_STATES,
    ConvergenceDisposition,
    ConvergenceLevel,
    ConvergenceSort,
    ConvergenceState,
    bars_to_apex,
    boundary_values,
)
from ..analysis.convergence_settings import ConvergenceSettings
from ..analysis.convergence_store import (
    ConvergenceCandidate,
    ConvergenceEvent,
    ConvergenceStore,
)
from ..core.intervals import SUPPORTED_INTERVALS
from ..core.zigzag import PivotKind
from .convergence_schemas import (
    ConvergenceAnchorDTO,
    ConvergenceCandidateDTO,
    ConvergenceCandidateResponse,
    ConvergenceCandidatesResponse,
    ConvergenceCleanupResponse,
    ConvergenceDispositionRequest,
    ConvergenceDispositionResponse,
    ConvergenceEventDTO,
    ConvergenceEventsResponse,
    ConvergenceFavoriteRequest,
    ConvergenceHeartbeatDTO,
    ConvergenceSettingsRequest,
    ConvergenceSettingsResponse,
    ConvergenceStatusResponse,
)

__all__ = ["configure", "event_dto", "reset", "router", "sse_chunk"]

router = APIRouter(prefix="/api/convergence", tags=["convergence"])

_DEFAULT_DB = Path(".data/convergence/convergence.db")
_DEFAULT_HEARTBEAT = Path(".data/convergence/heartbeat.json")

_db_path = _DEFAULT_DB
_heartbeat_path = _DEFAULT_HEARTBEAT
_store: ConvergenceStore | None = None
_lock = threading.Lock()

_STREAM_POLL_SECONDS = 0.5
_STREAM_KEEPALIVE_POLLS = 30


def configure(
    *,
    db_path: str | Path | None = None,
    heartbeat_path: str | Path | None = None,
) -> None:
    """测试/部署注入候选库与心跳路径；会关闭已缓存的连接。"""
    global _db_path, _heartbeat_path, _store
    with _lock:
        if db_path is not None:
            _db_path = Path(db_path)
        if heartbeat_path is not None:
            _heartbeat_path = Path(heartbeat_path)
        if _store is not None:
            _store.close()
            _store = None


def reset() -> None:
    """恢复默认路径并关闭连接（测试清理用）。"""
    global _db_path, _heartbeat_path, _store
    with _lock:
        if _store is not None:
            _store.close()
            _store = None
        _db_path = _DEFAULT_DB
        _heartbeat_path = _DEFAULT_HEARTBEAT


def _get_store() -> ConvergenceStore:
    global _store
    with _lock:
        if _store is None:
            _store = ConvergenceStore(_db_path)
        return _store


@router.get("/candidates", response_model=ConvergenceCandidatesResponse)
def list_candidates(
    active_only: Annotated[
        bool, Query(description="只看正在形成/逼近顶点的候选")
    ] = True,
    state: Annotated[
        list[ConvergenceState] | None, Query(description="按状态过滤")
    ] = None,
    level: Annotated[
        list[ConvergenceLevel] | None, Query(description="按完整度过滤")
    ] = None,
    sort: Annotated[
        ConvergenceSort,
        Query(description="排序方式：volume=成交额降序，time=发现时间倒序"),
    ] = ConvergenceSort.VOLUME,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ConvergenceCandidatesResponse:
    """候选板：默认按成交额降序，可切换为按发现时间倒序。"""
    rows = _get_store().list_candidates(
        active_only=active_only,
        states=None if state is None else tuple(state),
        levels=None if level is None else tuple(level),
        sort=sort,
        limit=limit,
    )
    now = int(time.time())
    return ConvergenceCandidatesResponse(
        candidates=[_candidate_dto(row, now=now) for row in rows]
    )


@router.get("/events", response_model=ConvergenceEventsResponse)
def list_events(
    since: Annotated[
        int, Query(ge=0, description="只返回 id 大于该值的事件")
    ] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> ConvergenceEventsResponse:
    """增量事件：前端断线重连后用 `last_id` 续拉，不会漏候选。"""
    store = _get_store()
    events = store.list_events(since_id=since, limit=limit)
    now = int(time.time())
    return ConvergenceEventsResponse(
        events=[event_dto(event, store, now=now) for event in events],
        last_id=events[-1].id if events else since,
    )


@router.post(
    "/candidates/{candidate_id}/disposition",
    response_model=ConvergenceDispositionResponse,
)
def set_disposition(
    candidate_id: int, body: ConvergenceDispositionRequest
) -> ConvergenceDispositionResponse:
    """人工处置：只写 `disposition`，不改变结构状态。"""
    store = _get_store()
    if store.get(candidate_id) is None:
        raise HTTPException(status_code=404, detail="候选不存在")
    store.set_disposition(
        candidate_id,
        ConvergenceDisposition(body.action),
        now=int(time.time()),
    )
    updated = store.get(candidate_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="候选不存在")
    return ConvergenceDispositionResponse(
        candidate=_candidate_dto(updated, now=int(time.time()))
    )


@router.put(
    "/candidates/{candidate_id}/favorite",
    response_model=ConvergenceCandidateResponse,
)
def set_favorite(
    candidate_id: int, body: ConvergenceFavoriteRequest
) -> ConvergenceCandidateResponse:
    """关注标记：置顶候选；已处理 / 忽略时由存储层自动解除。"""
    store = _get_store()
    if store.get(candidate_id) is None:
        raise HTTPException(status_code=404, detail="候选不存在")
    store.set_favorite(candidate_id, body.favorite, now=int(time.time()))
    updated = store.get(candidate_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="候选不存在")
    return ConvergenceCandidateResponse(
        candidate=_candidate_dto(updated, now=int(time.time()))
    )


@router.get("/settings", response_model=ConvergenceSettingsResponse)
def get_settings() -> ConvergenceSettingsResponse:
    """读取扫描设置；没有记录时返回默认值。"""
    settings = _get_store().get_settings()
    return ConvergenceSettingsResponse(
        universe_size=settings.universe_size,
        intervals=list(settings.intervals),
        supported_intervals=list(SUPPORTED_INTERVALS),
    )


@router.put("/settings", response_model=ConvergenceSettingsResponse)
def save_settings(body: ConvergenceSettingsRequest) -> ConvergenceSettingsResponse:
    """保存扫描设置；扫描进程下一轮读取并生效，无需重启。"""
    try:
        settings = ConvergenceSettings(
            universe_size=body.universe_size,
            intervals=tuple(body.intervals),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    now = int(time.time())
    store = _get_store()
    store.save_settings(settings, now=now)
    return ConvergenceSettingsResponse(
        universe_size=settings.universe_size,
        intervals=list(settings.intervals),
        supported_intervals=list(SUPPORTED_INTERVALS),
        updated_at=now,
    )


@router.post("/cleanup", response_model=ConvergenceCleanupResponse)
def cleanup() -> ConvergenceCleanupResponse:
    """归档已处理/已忽略的候选；事件保留，SSE 游标不回退。"""
    archived = _get_store().archive_disposed(now=int(time.time()))
    return ConvergenceCleanupResponse(archived=archived)


@router.get("/status", response_model=ConvergenceStatusResponse)
def status() -> ConvergenceStatusResponse:
    """状态栏：监控中/已突破/总数、最后事件 id 与扫描进程心跳。"""
    store = _get_store()
    counts = store.counts()
    return ConvergenceStatusResponse(
        at=int(time.time()),
        active=sum(counts.get(state.value, 0) for state in ACTIVE_STATES),
        broken_out=counts.get(ConvergenceState.BROKEN_OUT.value, 0),
        total=sum(counts.values()),
        last_event_id=store.last_event_id(),
        heartbeat=_read_heartbeat(),
    )


@router.get("/stream")
async def stream(
    request: Request, since: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse:
    """SSE 事件流；`since` 作为初始游标，浏览器重连时会带 `Last-Event-ID`。"""
    header_id = request.headers.get("last-event-id")
    if header_id is not None and header_id.isdigit():
        since = max(since, int(header_id))
    return StreamingResponse(
        _event_stream(request, since),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _event_stream(request: Request, since: int) -> AsyncGenerator[str]:
    cursor = since
    idle = 0
    while not await request.is_disconnected():
        store = _get_store()
        events = store.list_events(since_id=cursor, limit=100)
        if events:
            now = int(time.time())
            for event in events:
                cursor = event.id
                yield sse_chunk(event, event_dto(event, store, now=now))
            idle = 0
        else:
            idle += 1
            if idle >= _STREAM_KEEPALIVE_POLLS:
                idle = 0
                yield ": keepalive\n\n"
        await asyncio.sleep(_STREAM_POLL_SECONDS)


def sse_chunk(event: ConvergenceEvent, payload: ConvergenceEventDTO) -> str:
    return (
        f"id: {event.id}\n"
        f"event: {event.event.value}\n"
        f"data: {payload.model_dump_json()}\n\n"
    )


def _candidate_dto(
    candidate: ConvergenceCandidate, *, now: int
) -> ConvergenceCandidateDTO:
    values = (
        None
        if now >= candidate.structure.apex_time
        else boundary_values(candidate.structure, at_time=now)
    )
    upper, lower = (None, None) if values is None else values
    return ConvergenceCandidateDTO(
        id=candidate.id,
        market=candidate.market.value,
        symbol=candidate.symbol,
        interval=candidate.interval,
        state=candidate.state.value,
        level=candidate.level.value,
        score=candidate.structure.score,
        volume=candidate.volume,
        favorite=candidate.favorite,
        direction=(
            None if candidate.direction is None else candidate.direction.value
        ),
        disposition=candidate.disposition.value,
        bars_to_apex=bars_to_apex(
            apex_time=candidate.structure.apex_time,
            now=now,
            interval=candidate.interval,
        ),
        apex_time=candidate.structure.apex_time,
        expires_at=candidate.expires_at,
        known_at=candidate.structure.known_at,
        breakout_stage=candidate.breakout_stage,
        breakout_at=candidate.breakout_at,
        upper_price=upper,
        lower_price=lower,
        width_start=candidate.structure.width_start,
        width_end=candidate.structure.width_end,
        anchors=[
            ConvergenceAnchorDTO(
                time=anchor.time,
                price=anchor.price,
                kind="high" if anchor.kind is PivotKind.HIGH else "low",
            )
            for anchor in candidate.structure.anchors
        ],
        created_at=candidate.created_at,
        updated_at=candidate.updated_at,
    )


def event_dto(
    event: ConvergenceEvent, store: ConvergenceStore, *, now: int
) -> ConvergenceEventDTO:
    candidate = store.get(event.candidate_id)
    return ConvergenceEventDTO(
        id=event.id,
        candidate_id=event.candidate_id,
        event=event.event.value,
        at=event.at,
        stage=event.stage,
        candidate=None if candidate is None else _candidate_dto(candidate, now=now),
    )


def _read_heartbeat() -> ConvergenceHeartbeatDTO | None:
    try:
        raw = _heartbeat_path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = cast(dict[str, Any], json.loads(raw))
    except ValueError:
        return None
    try:
        return ConvergenceHeartbeatDTO.model_validate(payload)
    except ValidationError:
        return None
