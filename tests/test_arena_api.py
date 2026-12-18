"""竞技场只读 API：首页、排行榜、选手详情与自动演示播种。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.server import arena as arena_api
from chart_pattern_recognition.server.app import app

_NOW = 1_800_000_000


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    arena_api.configure(db_path=tmp_path / "arena.db", now_fn=lambda: _NOW)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        arena_api.reset()


def test_overview_auto_seeds_and_returns_contract(client: TestClient) -> None:
    response = client.get("/api/arena/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) >= {
        "season",
        "server_time",
        "next_tick_at",
        "summary",
        "top_agents",
        "cards",
        "race",
        "events",
        "highlights",
    }
    assert body["season"]["name"] == "Season 01"
    assert body["season"]["tick_seconds"] == 60
    assert body["server_time"] == _NOW
    assert body["next_tick_at"] == _NOW + 60
    assert body["summary"]["total_agents"] == 10
    assert body["summary"]["working_count"] == 1
    assert body["summary"]["bankrupt_count"] == 1
    assert len(body["top_agents"]) == 8
    assert len(body["cards"]) == 10
    assert body["cards"][0]["rank"] == 1
    assert body["cards"][0]["pnl_pct"] == pytest.approx(18.4)
    assert body["race"]["timestamps"]
    assert len(body["race"]["series"]) == 10
    assert all(len(series["values"]) == len(body["race"]["timestamps"]) for series in body["race"]["series"])
    assert body["events"]
    assert [item["kind"] for item in body["highlights"]] == [
        "best",
        "worst",
        "drawdown",
        "comeback",
    ]

    again = client.get("/api/arena/overview")
    assert again.status_code == 200
    assert len(again.json()["cards"]) == 10
    assert len(again.json()["events"]) == len(body["events"])


def test_leaderboard_periods_and_invalid_period(client: TestClient) -> None:
    default = client.get("/api/arena/leaderboard")
    assert default.status_code == 200, default.text
    season = default.json()
    assert season["period"] == "season"
    assert len(season["entries"]) == 10
    assert [entry["rank"] for entry in season["entries"]] == list(range(1, 11))
    pnl_values = [entry["pnl_pct"] for entry in season["entries"]]
    assert pnl_values == sorted(pnl_values, reverse=True)

    for period in ("day", "week"):
        response = client.get(f"/api/arena/leaderboard?period={period}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["period"] == period
        assert len(body["entries"]) == 10
        values = [entry["pnl_pct"] for entry in body["entries"]]
        assert values == sorted(values, reverse=True)

    invalid = client.get("/api/arena/leaderboard?period=month")
    assert invalid.status_code == 422


def test_agent_detail_returns_profile_and_records(client: TestClient) -> None:
    response = client.get("/api/arena/agents/agent_01")

    assert response.status_code == 200, response.text
    body = response.json()
    profile = body["profile"]
    assert profile["id"] == "agent_01"
    assert profile["name"] == "量子追涨"
    assert profile["status"] == "holding"
    assert profile["rank"] == 1
    assert profile["pnl_pct"] == pytest.approx(18.4)
    assert profile["daily_pnl_pct"] == pytest.approx(5.8)
    assert profile["equity"] == pytest.approx(11_840.0)
    assert body["equity_curve"]
    assert body["benchmark_curve"]
    assert body["positions"]
    assert body["positions"][0]["side"] == "long"
    assert body["positions"][0]["symbol"] == "BTCUSDT"
    assert body["orders"]
    assert body["trades"]
    assert body["decisions"]
    assert body["reviews"]
    assert body["events"]
    assert body["work"] is None


def test_agent_detail_working_and_bankrupt_agents(client: TestClient) -> None:
    working = client.get("/api/arena/agents/agent_09")
    assert working.status_code == 200, working.text
    body = working.json()
    assert body["profile"]["status"] == "working"
    assert body["work"] is not None
    assert body["work"]["job"] == "delivery"
    assert body["work"]["progress_pct"] == pytest.approx(33.333333, rel=1e-5)
    assert body["work"]["remaining_seconds"] == 14_400
    assert body["positions"] == []

    bankrupt = client.get("/api/arena/agents/agent_10")
    assert bankrupt.status_code == 200, bankrupt.text
    assert bankrupt.json()["profile"]["status"] == "bankrupt"
    assert bankrupt.json()["work"] is None


def test_agent_detail_missing_returns_404(client: TestClient) -> None:
    response = client.get("/api/arena/agents/not_exist")

    assert response.status_code == 404
    assert "选手不存在" in response.json()["detail"]
