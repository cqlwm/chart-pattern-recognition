"""发帖队列：把前端确认过的文案与图片落盘，等待 Agent 用浏览器 skill 发送。

队列按目录隔离：`.data/social/outbox/<post_id>/request.json + card.png`。
写入使用临时目录 + rename，读取只信任完整目录；状态流转为
`pending -> sent | failed`，`failed` 允许人工重试为 `sent`。
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from ..core.instruments import Instrument, InstrumentError, Market
from ..core.intervals import SUPPORTED_INTERVALS

logger = logging.getLogger(__name__)

DEFAULT_OUTBOX_ROOT = Path(".data/social/outbox")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TITLE_LENGTH = 120
MAX_CONTENT_LENGTH = 5000
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_POST_ID_PATTERN = re.compile(r"\d{10}-[0-9a-f]{8}")
_BASE_ASSET_PATTERN = re.compile(r"[A-Z0-9]{2,20}")


class SocialPostStatus(StrEnum):
    """发帖请求状态。"""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class SocialPostTemplate(StrEnum):
    """前端分享卡片的草稿模板。"""

    STRUCTURE = "structure"
    CONVERGENCE = "convergence"
    REVIEW = "review"
    CUSTOM = "custom"


class SocialPostValidationError(ValueError):
    """发帖请求字段非法。"""


class SocialPostNotFoundError(LookupError):
    """发帖请求不存在。"""


class SocialPostStateError(RuntimeError):
    """发帖请求状态不允许当前操作。"""


@dataclass(frozen=True, slots=True)
class SocialPostDraft:
    """前端提交的待入队内容。"""

    symbol: str
    market: Market
    interval: str
    base_asset: str
    title: str
    content: str
    template: SocialPostTemplate
    image_png: bytes | None = None


@dataclass(frozen=True, slots=True)
class SocialPost:
    """队列中的一条发帖请求。"""

    id: str
    created_at: int
    symbol: str
    market: Market
    interval: str
    base_asset: str
    title: str
    content: str
    template: SocialPostTemplate
    image_file: str | None
    status: SocialPostStatus
    post_url: str | None = None
    error: str | None = None
    updated_at: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "symbol": self.symbol,
            "market": self.market.value,
            "interval": self.interval,
            "base_asset": self.base_asset,
            "title": self.title,
            "content": self.content,
            "template": self.template.value,
            "image_file": self.image_file,
            "status": self.status.value,
            "post_url": self.post_url,
            "error": self.error,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> SocialPost:
        post_id = _require_str(payload, "id")
        if _POST_ID_PATTERN.fullmatch(post_id) is None:
            raise SocialPostValidationError(f"非法发帖 ID：{post_id}")
        try:
            market = Market(_require_str(payload, "market"))
            template = SocialPostTemplate(_require_str(payload, "template"))
            status = SocialPostStatus(_require_str(payload, "status"))
        except ValueError as exc:
            raise SocialPostValidationError(f"发帖请求字段非法：{exc}") from exc
        return cls(
            id=post_id,
            created_at=_require_int(payload, "created_at"),
            symbol=_require_str(payload, "symbol"),
            market=market,
            interval=_require_str(payload, "interval"),
            base_asset=_require_str(payload, "base_asset"),
            title=_require_str(payload, "title"),
            content=_require_str(payload, "content"),
            template=template,
            image_file=_optional_str(payload, "image_file"),
            status=status,
            post_url=_optional_str(payload, "post_url"),
            error=_optional_str(payload, "error"),
            updated_at=_optional_int(payload, "updated_at"),
        )


class OutboxStore:
    """文件系统发帖队列；单机单用户，低并发。"""

    def __init__(self, root: Path = DEFAULT_OUTBOX_ROOT) -> None:
        self._root = root
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    def create(self, draft: SocialPostDraft, *, now: int | None = None) -> SocialPost:
        """校验并原子写入一条新请求。"""
        normalized = _normalize_draft(draft)
        created_at = int(time.time()) if now is None else now
        post_id = self._new_id(created_at)
        post = SocialPost(
            id=post_id,
            created_at=created_at,
            symbol=normalized.symbol,
            market=normalized.market,
            interval=normalized.interval,
            base_asset=normalized.base_asset,
            title=normalized.title,
            content=normalized.content,
            template=normalized.template,
            image_file="card.png" if normalized.image_png is not None else None,
            status=SocialPostStatus.PENDING,
        )

        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            temp_dir = self._root / f".tmp-{post.id}"
            final_dir = self._root / post.id
            temp_dir.mkdir()
            try:
                if normalized.image_png is not None:
                    (temp_dir / "card.png").write_bytes(normalized.image_png)
                _write_json(temp_dir / "request.json", post.to_dict())
                temp_dir.replace(final_dir)
            except BaseException:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise
        return post

    def get(self, post_id: str) -> SocialPost:
        post_dir = self._post_dir(post_id)
        request_path = post_dir / "request.json"
        if not request_path.exists():
            raise SocialPostNotFoundError(f"发帖请求不存在：{post_id}")
        return _read_post(request_path)

    def list(self, status: SocialPostStatus | None = None) -> list[SocialPost]:
        if not self._root.exists():
            return []
        posts: list[SocialPost] = []
        for entry in self._root.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if _POST_ID_PATTERN.fullmatch(entry.name) is None:
                continue
            request_path = entry / "request.json"
            if not request_path.exists():
                continue
            try:
                post = _read_post(request_path)
            except (OSError, SocialPostValidationError) as exc:
                logger.warning("跳过损坏的发帖请求 %s：%s", entry.name, exc)
                continue
            if status is None or post.status is status:
                posts.append(post)
        posts.sort(key=lambda item: (item.created_at, item.id))
        return posts

    def list_pending(self) -> list[SocialPost]:
        return self.list(SocialPostStatus.PENDING)

    def next_pending(self) -> SocialPost | None:
        pending = self.list_pending()
        return pending[0] if pending else None

    def image_path(self, post: SocialPost) -> Path | None:
        if post.image_file is None:
            return None
        return self._post_dir(post.id) / post.image_file

    def mark_sent(
        self,
        post_id: str,
        post_url: str,
        *,
        now: int | None = None,
    ) -> SocialPost:
        url = post_url.strip()
        if not url:
            raise SocialPostValidationError("post_url 不能为空")
        with self._lock:
            post = self.get(post_id)
            if post.status is SocialPostStatus.SENT:
                return post
            updated = SocialPost(
                id=post.id,
                created_at=post.created_at,
                symbol=post.symbol,
                market=post.market,
                interval=post.interval,
                base_asset=post.base_asset,
                title=post.title,
                content=post.content,
                template=post.template,
                image_file=post.image_file,
                status=SocialPostStatus.SENT,
                post_url=url,
                error=None,
                updated_at=int(time.time()) if now is None else now,
            )
            _write_json(self._post_dir(post_id) / "request.json", updated.to_dict())
            return updated

    def mark_failed(
        self,
        post_id: str,
        error: str,
        *,
        now: int | None = None,
    ) -> SocialPost:
        message = error.strip()
        if not message:
            raise SocialPostValidationError("error 不能为空")
        with self._lock:
            post = self.get(post_id)
            if post.status is SocialPostStatus.SENT:
                raise SocialPostStateError(f"已发送的请求不能标记失败：{post_id}")
            updated = SocialPost(
                id=post.id,
                created_at=post.created_at,
                symbol=post.symbol,
                market=post.market,
                interval=post.interval,
                base_asset=post.base_asset,
                title=post.title,
                content=post.content,
                template=post.template,
                image_file=post.image_file,
                status=SocialPostStatus.FAILED,
                post_url=post.post_url,
                error=message,
                updated_at=int(time.time()) if now is None else now,
            )
            _write_json(self._post_dir(post_id) / "request.json", updated.to_dict())
            return updated

    def _new_id(self, created_at: int) -> str:
        while True:
            post_id = f"{created_at:010d}-{secrets.token_hex(4)}"
            if not (self._root / post_id).exists():
                return post_id

    def _post_dir(self, post_id: str) -> Path:
        if _POST_ID_PATTERN.fullmatch(post_id) is None:
            raise SocialPostValidationError(f"非法发帖 ID：{post_id}")
        return self._root / post_id


def _normalize_draft(draft: SocialPostDraft) -> SocialPostDraft:
    if draft.market is not Market.SPOT and draft.market is not Market.USDM:
        raise SocialPostValidationError("仅支持现货与 U 本位合约发帖")
    symbol = draft.symbol.strip().upper()
    try:
        Instrument(draft.market, symbol)
    except InstrumentError as exc:
        raise SocialPostValidationError(str(exc)) from exc
    base_asset = draft.base_asset.strip().lstrip("$").upper()
    if _BASE_ASSET_PATTERN.fullmatch(base_asset) is None:
        raise SocialPostValidationError(f"非法基础资产：{draft.base_asset!r}")
    if draft.interval not in SUPPORTED_INTERVALS:
        raise SocialPostValidationError(f"未知 interval：{draft.interval}")
    title = draft.title.strip()
    if not title:
        raise SocialPostValidationError("title 不能为空")
    if len(title) > MAX_TITLE_LENGTH:
        raise SocialPostValidationError(f"title 不能超过 {MAX_TITLE_LENGTH} 字符")
    content = draft.content.strip()
    if not content:
        raise SocialPostValidationError("content 不能为空")
    if len(content) > MAX_CONTENT_LENGTH:
        raise SocialPostValidationError(f"content 不能超过 {MAX_CONTENT_LENGTH} 字符")
    image_png = draft.image_png
    if image_png is not None:
        if len(image_png) > MAX_IMAGE_BYTES:
            raise SocialPostValidationError("图片不能超过 8MB")
        if not image_png.startswith(_PNG_SIGNATURE):
            raise SocialPostValidationError("图片必须是 PNG")
    return SocialPostDraft(
        symbol=symbol,
        market=draft.market,
        interval=draft.interval,
        base_asset=base_asset,
        title=title,
        content=content,
        template=draft.template,
        image_png=image_png,
    )


def _read_post(path: Path) -> SocialPost:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SocialPostValidationError(f"发帖请求不是对象：{path}")
    return SocialPost.from_dict(cast(dict[str, object], raw))


def _write_json(path: Path, payload: dict[str, object]) -> None:
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temp_path, path)


def _require_str(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise SocialPostValidationError(f"字段 {key} 必须是字符串")
    return value


def _optional_str(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SocialPostValidationError(f"字段 {key} 必须是字符串或 null")
    return value


def _require_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SocialPostValidationError(f"字段 {key} 必须是整数")
    return value


def _optional_int(payload: dict[str, object], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise SocialPostValidationError(f"字段 {key} 必须是整数或 null")
    return value
