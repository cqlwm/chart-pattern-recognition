"""发帖队列：请求落盘、状态流转、幂等与输入校验。"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.social.outbox import (
    MAX_IMAGE_BYTES,
    OutboxStore,
    SocialPostDraft,
    SocialPostNotFoundError,
    SocialPostStatus,
    SocialPostTemplate,
    SocialPostValidationError,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _draft(
    *,
    symbol: str = "SOLUSDT",
    market: Market = Market.USDM,
    interval: str = "5m",
    base_asset: str = "SOL",
    title: str = "$SOL · 5m 结构速览",
    content: str = "结构：最近确认高点 56.40 / 低点 54.60。",
    template: SocialPostTemplate = SocialPostTemplate.STRUCTURE,
    image_png: bytes | None = PNG_BYTES,
) -> SocialPostDraft:
    return SocialPostDraft(
        symbol=symbol,
        market=market,
        interval=interval,
        base_asset=base_asset,
        title=title,
        content=content,
        template=template,
        image_png=image_png,
    )


def test_create_persists_request_and_image(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    post = store.create(_draft(), now=1_700_000_000)

    assert post.status is SocialPostStatus.PENDING, "新请求应为 pending"
    assert post.created_at == 1_700_000_000, "创建时间应使用注入的 UTC 秒"
    assert post.image_file == "card.png", "图片应固定保存为 card.png"

    request_path = tmp_path / post.id / "request.json"
    image_path = tmp_path / post.id / "card.png"
    assert request_path.exists(), "request.json 应落盘"
    assert image_path.read_bytes() == PNG_BYTES, "图片字节应原样保存"

    loaded = store.get(post.id)
    assert loaded == post, "读回结果应与写入一致"


def test_create_without_image_is_allowed(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    post = store.create(_draft(image_png=None), now=1_700_000_000)
    assert post.image_file is None, "纯文字帖不应生成图片文件"
    assert not (tmp_path / post.id / "card.png").exists(), "不应写入空图片"


def test_list_pending_sorts_by_created_at_and_filters_status(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    older = store.create(_draft(content="第一条"), now=1_700_000_000)
    newer = store.create(_draft(content="第二条"), now=1_700_000_001)
    store.mark_sent(older.id, "https://www.binance.com/zh-CN/square/post/1")

    pending = store.list_pending()
    assert [item.id for item in pending] == [newer.id], "只应返回 pending，且按时间排序"

    all_posts = store.list()
    assert [item.id for item in all_posts] == [older.id, newer.id], "全量列表应按创建时间升序"


def test_mark_sent_is_idempotent_and_keeps_first_url(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    post = store.create(_draft(), now=1_700_000_000)

    sent = store.mark_sent(post.id, "https://example.com/post/1", now=1_700_000_010)
    assert sent.status is SocialPostStatus.SENT, "应标记为 sent"
    assert sent.post_url == "https://example.com/post/1", "应记录帖子链接"
    assert sent.updated_at == 1_700_000_010, "应记录更新时间"

    again = store.mark_sent(post.id, "https://example.com/post/2", now=1_700_000_020)
    assert again.post_url == "https://example.com/post/1", "已发送请求不应被新链接覆盖"
    assert again.updated_at == 1_700_000_010, "幂等调用不应改变更新时间"


def test_failed_can_retry_to_sent(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    post = store.create(_draft(), now=1_700_000_000)

    failed = store.mark_failed(post.id, "登录态失效", now=1_700_000_010)
    assert failed.status is SocialPostStatus.FAILED, "应标记为 failed"
    assert failed.error == "登录态失效", "应记录失败原因"

    sent = store.mark_sent(post.id, "https://example.com/post/1", now=1_700_000_020)
    assert sent.status is SocialPostStatus.SENT, "失败请求允许人工重试后成功"
    assert sent.error is None, "成功时应清空失败原因"


def test_unknown_post_raises_not_found(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    with pytest.raises(SocialPostNotFoundError):
        store.get("1700000000-00000000")


def test_invalid_post_id_is_rejected(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    with pytest.raises(SocialPostValidationError):
        store.get("../escape")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("market", Market.COINM),
        ("interval", "2m"),
        ("base_asset", ""),
        ("title", ""),
        ("content", ""),
        ("content", "x" * 5001),
        ("image_png", b"not-a-png"),
    ],
)
def test_rejects_invalid_draft(tmp_path: Path, field: str, value: object) -> None:
    store = OutboxStore(tmp_path)
    draft = _draft()
    if field == "market":
        draft = _draft(market=Market.COINM)
    elif field == "interval":
        draft = _draft(interval="2m")
    elif field == "base_asset":
        draft = _draft(base_asset="")
    elif field == "title":
        draft = _draft(title="")
    elif field == "content":
        draft = _draft(content=str(value))
    elif field == "image_png":
        draft = _draft(image_png=cast(bytes, value))
    with pytest.raises(SocialPostValidationError):
        store.create(draft)


def test_rejects_oversized_image(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    huge = PNG_BYTES + b"0" * (MAX_IMAGE_BYTES + 1 - len(PNG_BYTES))
    with pytest.raises(SocialPostValidationError):
        store.create(_draft(image_png=huge))


def test_create_leaves_no_temp_directory(tmp_path: Path) -> None:
    store = OutboxStore(tmp_path)
    store.create(_draft(), now=1_700_000_000)
    leftovers = [path.name for path in tmp_path.iterdir() if path.name.startswith(".tmp-")]
    assert leftovers == [], f"不应残留临时目录：{leftovers}"
