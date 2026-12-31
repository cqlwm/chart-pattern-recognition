"""发帖队列 API：前端确认后入队，Agent 通过 CLI 取件并回写结果。"""

from __future__ import annotations

import base64
import binascii
import threading
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..core.instruments import Market
from ..social.outbox import (
    DEFAULT_OUTBOX_ROOT,
    OutboxStore,
    SocialPost,
    SocialPostDraft,
    SocialPostNotFoundError,
    SocialPostStateError,
    SocialPostStatus,
    SocialPostTemplate,
    SocialPostValidationError,
)
from .social_schemas import (
    SocialPostCreate,
    SocialPostDTO,
    SocialPostFailedRequest,
    SocialPostListResponse,
    SocialPostSentRequest,
)

__all__ = ["configure", "get_store", "reset", "router"]

router = APIRouter(prefix="/api/social", tags=["social"])

_root = DEFAULT_OUTBOX_ROOT
_store: OutboxStore | None = None
_lock = threading.Lock()


def configure(*, root: str | Path | None = None) -> None:
    """测试/部署注入队列根目录。"""
    global _root, _store
    with _lock:
        if root is not None:
            _root = Path(root)
        _store = None


def reset() -> None:
    """恢复默认路径并丢弃缓存实例。"""
    configure(root=DEFAULT_OUTBOX_ROOT)


def get_store() -> OutboxStore:
    global _store
    with _lock:
        if _store is None:
            _store = OutboxStore(_root)
        return _store


@router.post("/outbox", status_code=201, response_model=SocialPostDTO)
def create_post(payload: SocialPostCreate) -> SocialPostDTO:
    """把前端确认过的文案与图片写入本地队列。"""
    image_png = _decode_image(payload.image_base64)
    draft = SocialPostDraft(
        symbol=payload.symbol,
        market=Market(payload.market),
        interval=payload.interval,
        base_asset=payload.base_asset,
        title=payload.title,
        content=payload.content,
        template=SocialPostTemplate(payload.template),
        image_png=image_png,
    )
    try:
        post = get_store().create(draft)
    except SocialPostValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _post_dto(post, get_store())


@router.get("/outbox", response_model=SocialPostListResponse)
def list_posts(
    status: Annotated[str | None, Query()] = None,
) -> SocialPostListResponse:
    """按状态列出队列；默认返回全部。"""
    parsed: SocialPostStatus | None = None
    if status is not None:
        try:
            parsed = SocialPostStatus(status)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"未知状态：{status}") from exc
    posts = get_store().list(parsed)
    return SocialPostListResponse(posts=[_post_dto(post, get_store()) for post in posts])


@router.get("/outbox/{post_id}", response_model=SocialPostDTO)
def get_post(post_id: str) -> SocialPostDTO:
    return _post_dto(_get_or_404(post_id), get_store())


@router.get("/outbox/{post_id}/image")
def get_post_image(post_id: str) -> FileResponse:
    """返回队列中的卡片 PNG，供前端面板预览。"""
    post = _get_or_404(post_id)
    image_path = get_store().image_path(post)
    if image_path is None or not image_path.exists():
        raise HTTPException(status_code=404, detail="该请求没有图片")
    return FileResponse(image_path, media_type="image/png", filename="card.png")


@router.post("/outbox/{post_id}/sent", response_model=SocialPostDTO)
def mark_sent(post_id: str, payload: SocialPostSentRequest) -> SocialPostDTO:
    """Agent 发送成功后回写帖子链接。"""
    _get_or_404(post_id)
    try:
        post = get_store().mark_sent(post_id, payload.post_url)
    except SocialPostValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _post_dto(post, get_store())


@router.post("/outbox/{post_id}/failed", response_model=SocialPostDTO)
def mark_failed(post_id: str, payload: SocialPostFailedRequest) -> SocialPostDTO:
    """Agent 发送失败后回写原因，允许之后人工重试。"""
    _get_or_404(post_id)
    try:
        post = get_store().mark_failed(post_id, payload.error)
    except SocialPostValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SocialPostStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _post_dto(post, get_store())


def _get_or_404(post_id: str) -> SocialPost:
    try:
        return get_store().get(post_id)
    except SocialPostValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SocialPostNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _post_dto(post: SocialPost, store: OutboxStore) -> SocialPostDTO:
    image_path = store.image_path(post)
    return SocialPostDTO(
        id=post.id,
        created_at=post.created_at,
        symbol=post.symbol,
        market=post.market.value,
        interval=post.interval,
        base_asset=post.base_asset,
        title=post.title,
        content=post.content,
        template=post.template.value,
        image_path=str(image_path.resolve()) if image_path is not None else None,
        image_url=f"/api/social/outbox/{post.id}/image" if image_path is not None else None,
        status=post.status.value,
        post_url=post.post_url,
        error=post.error,
        updated_at=post.updated_at,
    )


def _decode_image(raw: str | None) -> bytes | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if value.startswith("data:"):
        _, separator, value = value.partition(",")
        if not separator:
            raise HTTPException(status_code=400, detail="图片 data URL 非法")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="图片 base64 非法") from exc
    return decoded
