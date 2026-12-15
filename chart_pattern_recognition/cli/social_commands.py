"""`cpr social outbox`：Agent 取件、回写发送结果的最小命令面。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from ..social.outbox import (
    OutboxStore,
    SocialPost,
    SocialPostNotFoundError,
    SocialPostStateError,
    SocialPostStatus,
    SocialPostValidationError,
)
from .commands import CommandContext
from .errors import CliError, ExitCode


def run_social_outbox_list(args: Any, context: CommandContext) -> int:
    """列出队列；默认全部，可按状态过滤。"""
    store = OutboxStore(Path(cast(Path, args.root)))
    raw_status = cast(str | None, args.status)
    status = None if raw_status is None else SocialPostStatus(raw_status)
    posts = store.list(status)
    if context.json:
        _print_json({"posts": [post.to_dict() for post in posts]})
        return int(ExitCode.OK)
    if not posts:
        print("发帖队列为空")
        return int(ExitCode.OK)
    for post in posts:
        print(
            f"{_format_time(post.created_at)}  {post.id}  {post.status.value:<7}  "
            f"{post.symbol} {post.interval}  {post.title}  "
            f"image={post.image_file or '-'}"
        )
    return int(ExitCode.OK)


def run_social_outbox_next(args: Any, context: CommandContext) -> int:
    """输出最早的一条 pending；为空时 JSON 返回 null。"""
    store = OutboxStore(Path(cast(Path, args.root)))
    post = store.next_pending()
    if context.json:
        _print_json(
            {"request": None, "image_path": None}
            if post is None
            else _show_payload(post, store)
        )
        return int(ExitCode.OK)
    if post is None:
        print("没有待发送的请求")
        return int(ExitCode.OK)
    _print_post(post, store)
    return int(ExitCode.OK)


def run_social_outbox_show(args: Any, context: CommandContext) -> int:
    """按 ID 输出完整请求，供 Agent 读取文案与图片路径。"""
    store = OutboxStore(Path(cast(Path, args.root)))
    post = _get(store, cast(str, args.post_id))
    if context.json:
        _print_json(_show_payload(post, store))
    else:
        _print_post(post, store)
    return int(ExitCode.OK)


def run_social_outbox_sent(args: Any, context: CommandContext) -> int:
    """发送成功后回写帖子链接。"""
    store = OutboxStore(Path(cast(Path, args.root)))
    try:
        post = store.mark_sent(cast(str, args.post_id), cast(str, args.post_url))
    except SocialPostValidationError as exc:
        raise CliError(str(exc), ExitCode.USAGE) from exc
    if context.json:
        _print_json(_show_payload(post, store))
    else:
        print(f"已标记 sent：{post.id}  {post.post_url}")
    return int(ExitCode.OK)


def run_social_outbox_failed(args: Any, context: CommandContext) -> int:
    """发送失败后回写原因；请求之后仍可人工重试。"""
    store = OutboxStore(Path(cast(Path, args.root)))
    try:
        post = store.mark_failed(cast(str, args.post_id), cast(str, args.error))
    except SocialPostValidationError as exc:
        raise CliError(str(exc), ExitCode.USAGE) from exc
    except SocialPostStateError as exc:
        raise CliError(str(exc), ExitCode.DATA) from exc
    if context.json:
        _print_json(_show_payload(post, store))
    else:
        print(f"已标记 failed：{post.id}  {post.error}")
    return int(ExitCode.OK)


def _get(store: OutboxStore, post_id: str) -> SocialPost:
    try:
        return store.get(post_id)
    except (SocialPostValidationError, SocialPostNotFoundError) as exc:
        raise CliError(str(exc), ExitCode.DATA) from exc


def _show_payload(post: SocialPost, store: OutboxStore) -> dict[str, object]:
    image_path = store.image_path(post)
    return {
        "request": post.to_dict(),
        "image_path": None if image_path is None else str(image_path.resolve()),
    }


def _print_post(post: SocialPost, store: OutboxStore) -> None:
    image_path = store.image_path(post)
    print(f"ID        : {post.id}")
    print(f"状态      : {post.status.value}")
    print(f"创建时间  : {_format_time(post.created_at)}")
    print(f"标的      : {post.symbol} ({post.market.value}) {post.interval}")
    print(f"基础资产  : {post.base_asset}")
    print(f"标题      : {post.title}")
    print(f"图片      : {'' if image_path is None else image_path.resolve()}")
    print(f"帖子链接  : {post.post_url or '-'}")
    print(f"失败原因  : {post.error or '-'}")
    print("---")
    print(post.content)


def _format_time(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).isoformat(timespec="seconds")


def _print_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
