"""发帖队列 API：创建、查询、状态回写与输入校验。"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.server import social
from chart_pattern_recognition.server.app import app

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    root = tmp_path / "outbox"
    social.configure(root=root)
    client = TestClient(app)
    try:
        yield client, root
    finally:
        social.reset()


def _payload(
    *,
    symbol: str = "SOLUSDT",
    market: str = "usdm",
    interval: str = "5m",
    base_asset: str = "SOL",
    title: str = "$SOL · 5m 结构速览",
    content: str = "结构：最近确认高点 56.40 / 低点 54.60。",
    template: str = "structure",
    image_base64: str | None = base64.b64encode(PNG_BYTES).decode(),
) -> dict[str, object]:
    return {
        "symbol": symbol,
        "market": market,
        "interval": interval,
        "base_asset": base_asset,
        "title": title,
        "content": content,
        "template": template,
        "image_base64": image_base64,
    }


def test_create_and_list_pending(api: tuple[TestClient, Path]) -> None:
    client, root = api
    response = client.post("/api/social/outbox", json=_payload())
    assert response.status_code == 201, response.text
    assert root.is_dir(), "队列根目录应创建"

    data = response.json()
    assert data["status"] == "pending", "新请求应为 pending"
    assert data["id"], "应返回队列 ID"
    assert data["image_path"].endswith("card.png"), "应返回图片路径"
    assert Path(data["image_path"]).read_bytes() == PNG_BYTES, "图片应落盘"

    listing = client.get("/api/social/outbox", params={"status": "pending"})
    assert listing.status_code == 200, listing.text
    items = listing.json()["posts"]
    assert len(items) == 1, "应列出一条 pending"
    assert items[0]["id"] == data["id"]


def test_image_endpoint_serves_card(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    created = client.post("/api/social/outbox", json=_payload()).json()
    assert created["image_url"] == f"/api/social/outbox/{created['id']}/image", "应返回图片 URL"

    response = client.get(created["image_url"])
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png", "图片应以 PNG 返回"
    assert response.content == PNG_BYTES, "图片字节应一致"


def test_image_endpoint_returns_404_without_image(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    created = client.post("/api/social/outbox", json=_payload(image_base64=None)).json()
    response = client.get(f"/api/social/outbox/{created['id']}/image")
    assert response.status_code == 404, response.text


def test_create_without_image(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.post("/api/social/outbox", json=_payload(image_base64=None))
    assert response.status_code == 201, response.text
    assert response.json()["image_path"] is None, "纯文字帖不应返回图片路径"


def test_rejects_empty_content(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.post("/api/social/outbox", json=_payload(content="   "))
    assert response.status_code == 400, response.text
    assert "content" in response.json()["detail"]


def test_rejects_invalid_base64(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.post("/api/social/outbox", json=_payload(image_base64="not-base64!!"))
    assert response.status_code == 400, response.text


def test_rejects_coinm_market(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.post("/api/social/outbox", json=_payload(market="coinm"))
    assert response.status_code == 422, response.text


def test_get_unknown_returns_404(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.get("/api/social/outbox/1700000000-00000000")
    assert response.status_code == 404, response.text


def test_mark_sent_and_failed(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    first = client.post("/api/social/outbox", json=_payload()).json()
    second = client.post("/api/social/outbox", json=_payload(content="第二条")).json()

    sent = client.post(
        f"/api/social/outbox/{first['id']}/sent",
        json={"post_url": "https://www.binance.com/zh-CN/square/post/1"},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent", "应回写 sent"
    assert sent.json()["post_url"].endswith("/post/1"), "应记录帖子链接"

    failed = client.post(
        f"/api/social/outbox/{second['id']}/failed",
        json={"error": "登录态失效"},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "failed", "应回写 failed"
    assert failed.json()["error"] == "登录态失效", "应记录失败原因"


def test_mark_unknown_returns_404(api: tuple[TestClient, Path]) -> None:
    client, _ = api
    response = client.post(
        "/api/social/outbox/1700000000-00000000/sent",
        json={"post_url": "https://example.com/post/1"},
    )
    assert response.status_code == 404, response.text
