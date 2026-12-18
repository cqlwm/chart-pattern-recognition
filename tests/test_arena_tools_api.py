"""竞技场工具 API：快照、K 线、下单/撤单/平仓、决策、复盘与打工申请。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig
from chart_pattern_recognition.arena.enums import AgentStatus
from chart_pattern_recognition.arena.models import MarketBar
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.market.market_cap import MarketCap, MarketCapSource
from chart_pattern_recognition.server import arena as arena_api
from chart_pattern_recognition.server.app import app

_T0 = 1_800_000_000


def _history(config: ArenaConfig) -> dict[str, tuple[MarketBar, ...]]:
    marks = {
        "BTCUSDT": 94_000.0,
        "ETHUSDT": 3_200.0,
        "SOLUSDT": 210.0,
        "DOGEUSDT": 0.38,
        "BNBUSDT": 680.0,
    }
    return {
        symbol: (
            MarketBar(
                symbol=symbol,
                ts=_T0 - 60,
                open=marks[symbol],
                high=marks[symbol] * 1.01,
                low=marks[symbol] * 0.99,
                close=marks[symbol],
                volume=10.0,
            ),
        )
        for symbol in config.symbols
    }


def _dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _fake_market_cap(symbol: str) -> MarketCap | None:
    if symbol != "BTCUSDT":
        return None
    return MarketCap(
        symbol=symbol,
        market_cap_usd=1_800_000_000_000.0,
        price_usd=94_000.0,
        circulating_supply=19_148_936.0,
        source=MarketCapSource.BINANCE,
        as_of=_T0,
    )


@pytest.fixture()
def live_client(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    db_path = tmp_path / "arena.db"
    config = ArenaConfig()
    store = ArenaStore(db_path)
    initialize_live(store, config, now=_T0, history=_history(config))
    store.close()
    arena_api.configure(
        db_path=db_path,
        now_fn=lambda: _T0,
        market_cap_provider=_fake_market_cap,
    )
    try:
        with TestClient(app) as client:
            yield client, db_path
    finally:
        arena_api.reset()


def test_tool_snapshot_and_klines(live_client: tuple[TestClient, Path]) -> None:
    client, _ = live_client

    snapshot = client.get("/api/arena/tools/snapshot?agent_id=agent_01")
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert body["world_time"] == _T0
    assert _dict(body["agent"])["id"] == "agent_01"
    assert len(body["symbols"]) == 5
    by_symbol = {
        str(_dict(item)["symbol"]): _dict(item)
        for item in _list(body["symbols"])
    }
    assert by_symbol["BTCUSDT"]["market_cap_usd"] == pytest.approx(
        1_800_000_000_000.0
    )
    assert by_symbol["BTCUSDT"]["circulating_supply"] == pytest.approx(
        19_148_936.0
    )
    assert by_symbol["ETHUSDT"]["market_cap_usd"] is None
    assert body["snapshot_hash"]

    klines = client.get(
        "/api/arena/tools/klines?symbol=BTCUSDT&interval=1m&limit=10"
    )
    assert klines.status_code == 200, klines.text
    klines_body = klines.json()
    assert klines_body["symbol"] == "BTCUSDT"
    assert len(klines_body["bars"]) == 1
    assert klines_body["bars"][0]["close"] == pytest.approx(94_000.0)

    invalid = client.get(
        "/api/arena/tools/klines?symbol=SOLUSDT&interval=1w&limit=10"
    )
    assert invalid.status_code == 422


def test_tool_order_cancel_and_validation(
    live_client: tuple[TestClient, Path],
) -> None:
    client, db_path = live_client

    placed = client.post(
        "/api/arena/agents/agent_01/orders",
        json={
            "symbol": "BTCUSDT",
            "side": "buy",
            "order_type": "limit",
            "price": 93_000.0,
            "quantity": 0.01,
            "leverage": 2.0,
            "stop_loss": 90_000.0,
            "take_profit": 100_000.0,
        },
    )
    assert placed.status_code == 200, placed.text
    order = placed.json()
    assert order["status"] == "open"
    assert order["price"] == pytest.approx(93_000.0)
    order_id = str(order["id"])

    snapshot = client.get("/api/arena/tools/snapshot?agent_id=agent_01")
    assert snapshot.status_code == 200
    assert len(snapshot.json()["orders"]) == 1

    canceled = client.delete(f"/api/arena/agents/agent_01/orders/{order_id}")
    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["status"] == "canceled"
    again = client.delete(f"/api/arena/agents/agent_01/orders/{order_id}")
    assert again.status_code == 409

    bad_symbol = client.post(
        "/api/arena/agents/agent_01/orders",
        json={
            "symbol": "XRPUSDT",
            "side": "buy",
            "order_type": "market",
            "quantity": 1.0,
        },
    )
    assert bad_symbol.status_code == 422
    bad_leverage = client.post(
        "/api/arena/agents/agent_01/orders",
        json={
            "symbol": "BTCUSDT",
            "side": "buy",
            "order_type": "market",
            "quantity": 0.01,
            "leverage": 10.0,
        },
    )
    assert bad_leverage.status_code == 422
    unknown_agent = client.get("/api/arena/tools/snapshot?agent_id=missing")
    assert unknown_agent.status_code == 404
    assert db_path.exists()


def test_tool_decision_review_and_work(
    live_client: tuple[TestClient, Path],
) -> None:
    client, db_path = live_client

    decision = client.post(
        "/api/arena/agents/agent_01/decisions",
        json={
            "action": "no_trade",
            "summary": "观望",
            "reason": "波动率不足",
            "no_trade_reason": "等待收盘确认",
            "tool_calls": ["get_snapshot"],
        },
    )
    assert decision.status_code == 200, decision.text
    decision_body = decision.json()
    assert decision_body["action"] == "no_trade"
    assert decision_body["snapshot_hash"]

    review = client.post(
        "/api/arena/agents/agent_01/reviews",
        json={
            "period": "day",
            "title": "复盘：保持耐心",
            "content": "没有信号就不交易。",
            "tags": ["纪律"],
        },
    )
    assert review.status_code == 200, review.text
    assert review.json()["result_pct"] == pytest.approx(0.0)

    healthy_work = client.post(
        "/api/arena/agents/agent_01/work",
        json={"job": "delivery", "duration_seconds": 3_600},
    )
    assert healthy_work.status_code == 409

    store = ArenaStore(db_path)
    agent = store.get_agent("agent_01")
    assert agent is not None
    store.update_agent(replace(agent, status=AgentStatus.BANKRUPT))
    store.close()
    work = client.post(
        "/api/arena/agents/agent_01/work",
        json={"job": "delivery", "duration_seconds": 3_600},
    )
    assert work.status_code == 200, work.text
    assert work.json()["status"] == "pending"
    bad_work = client.post(
        "/api/arena/agents/agent_01/work",
        json={"job": "delivery", "duration_seconds": 10},
    )
    assert bad_work.status_code == 422


def test_tool_endpoints_require_live_state(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.db"
    arena_api.configure(db_path=db_path, now_fn=lambda: _T0)
    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/arena/tools/snapshot?agent_id=agent_01"
            )
            assert response.status_code == 409
            assert "live" in response.json()["detail"]
    finally:
        arena_api.reset()
