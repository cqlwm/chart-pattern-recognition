"""交易 API：账户/运行创建、只读查询与命令提交。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.server import trading as trading_api
from chart_pattern_recognition.server.app import app
from chart_pattern_recognition.trading.ledger import TradingLedger


@pytest.fixture(autouse=True)
def _trading_db(tmp_path: Path) -> Iterator[Path]:
    db_path = tmp_path / "trading.db"
    trading_api.configure(db_path)
    yield db_path


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _create_account(client: TestClient, label: str = "模拟 A") -> dict[str, object]:
    response = client.post(
        "/api/trading/accounts",
        json={"label": label, "initial_balance": 10_000.0},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_run(client: TestClient, account_id: str) -> dict[str, object]:
    response = client.post(
        "/api/trading/runs",
        json={
            "account_id": account_id,
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTCUSDT",
            "interval": "1h",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health_without_database(client: TestClient) -> None:
    response = client.get("/api/trading/health")
    assert response.status_code == 200
    body = response.json()
    assert body["db_exists"] is False
    assert body["online_runs"] == 0


def test_create_account_and_list(client: TestClient) -> None:
    account = _create_account(client)

    assert account["kind"] == "paper"
    assert account["market"] == "usdm"
    assert account["balance"] == pytest.approx(10_000.0)
    assert account["available"] == pytest.approx(10_000.0)
    assert account["margin_used"] == pytest.approx(0.0)
    assert account["equity"] == pytest.approx(10_000.0)

    listed = client.get("/api/trading/accounts")
    assert listed.status_code == 200
    assert len(listed.json()["accounts"]) == 1


def test_create_run_and_duplicate_is_conflict(client: TestClient) -> None:
    account = _create_account(client)
    run = _create_run(client, str(account["id"]))

    assert run["strategy_id"] == "alpha_breakout_no_overlap"
    assert run["status"] == "running"
    assert run["online"] is False

    duplicate = client.post(
        "/api/trading/runs",
        json={
            "account_id": account["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTCUSDT",
            "interval": "1h",
        },
    )
    assert duplicate.status_code == 409
    assert "同一账户同一标的" in duplicate.json()["detail"]


def test_create_run_persists_custom_params(client: TestClient) -> None:
    account = _create_account(client)
    response = client.post(
        "/api/trading/runs",
        json={
            "account_id": account["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTCUSDT",
            "interval": "1h",
            "params": {"risk_reward": 2.0, "require_no_overlap": 0},
        },
    )
    assert response.status_code == 200, response.text
    params = response.json()["params"]
    assert params["risk_reward"] == pytest.approx(2.0)
    assert params["require_no_overlap"] == pytest.approx(0.0)
    assert params["atr_period"] == pytest.approx(8.0)


def test_create_run_rejects_unsupported_market_and_bad_symbol(
    client: TestClient,
) -> None:
    account = _create_account(client)

    spot = client.post(
        "/api/trading/runs",
        json={
            "account_id": account["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTCUSDT",
            "interval": "1h",
            "market": "spot",
        },
    )
    assert spot.status_code == 422

    bad_symbol = client.post(
        "/api/trading/runs",
        json={
            "account_id": account["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTC_USDT",
            "interval": "1h",
        },
    )
    assert bad_symbol.status_code == 422


def test_create_run_accepts_all_binance_intervals(client: TestClient) -> None:
    account_a = _create_account(client, label="模拟 A")
    five_minutes = client.post(
        "/api/trading/runs",
        json={
            "account_id": account_a["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "BTCUSDT",
            "interval": "5m",
        },
    )
    assert five_minutes.status_code == 200, five_minutes.text

    account_b = _create_account(client, label="模拟 B")
    monthly = client.post(
        "/api/trading/runs",
        json={
            "account_id": account_b["id"],
            "strategy_id": "alpha_breakout_no_overlap",
            "symbol": "ETHUSDT",
            "interval": "1M",
        },
    )
    assert monthly.status_code == 200, monthly.text
    assert monthly.json()["interval"] == "1M"


def test_submit_pause_command_is_idempotent(client: TestClient) -> None:
    account = _create_account(client)
    run = _create_run(client, str(account["id"]))

    first = client.post(
        f"/api/trading/runs/{run['id']}/commands",
        json={"action": "pause", "idempotency_key": "pause-1"},
    )
    assert first.status_code == 200
    second = client.post(
        f"/api/trading/runs/{run['id']}/commands",
        json={"action": "pause", "idempotency_key": "pause-1"},
    )
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]

    commands = client.get(f"/api/trading/commands?run_id={run['id']}")
    assert commands.status_code == 200
    assert len(commands.json()["commands"]) == 1
    assert commands.json()["commands"][0]["status"] == "pending"


def test_command_on_unknown_run_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/trading/runs/run_missing/commands",
        json={"action": "pause"},
    )
    assert response.status_code == 404


def test_kill_switch_submits_account_command(client: TestClient) -> None:
    account = _create_account(client)
    _create_run(client, str(account["id"]))

    response = client.post(
        f"/api/trading/accounts/{account['id']}/kill-switch",
        json={"idempotency_key": "kill-1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "kill_switch"
    assert body["account_id"] == account["id"]
    assert body["run_id"] is None


def test_overview_and_empty_collections(client: TestClient) -> None:
    account = _create_account(client)
    _create_run(client, str(account["id"]))

    overview = client.get("/api/trading/overview")
    assert overview.status_code == 200
    body = overview.json()
    assert len(body["accounts"]) == 1
    assert len(body["runs"]) == 1
    assert body["positions"] == []
    assert body["recent_orders"] == []
    assert body["recent_commands"] == []
    assert body["online_runs"] == 0

    positions = client.get(f"/api/trading/positions?account_id={account['id']}")
    assert positions.status_code == 200
    assert positions.json()["positions"] == []

    orders = client.get(f"/api/trading/orders?account_id={account['id']}")
    assert orders.status_code == 200
    assert orders.json()["orders"] == []


def test_equity_can_filter_by_run(
    client: TestClient, _trading_db: Path
) -> None:
    account = _create_account(client)
    run = _create_run(client, str(account["id"]))
    ledger = TradingLedger(_trading_db)
    ledger.append_equity(
        account_id=str(account["id"]),
        run_id=str(run["id"]),
        ts=1_760_000_000,
        balance=10_000.0,
        margin_used=100.0,
        unrealized=2.5,
        equity=10_002.5,
    )
    ledger.close()

    response = client.get(
        f"/api/trading/equity?account_id={account['id']}&run_id={run['id']}"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == run["id"]
    assert len(body["points"]) == 1
    assert body["points"][0]["equity"] == pytest.approx(10_002.5)
