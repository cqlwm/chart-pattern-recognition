"""只读查询 API：鉴权、分页、空数据与数据集概览。"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chart_pattern_recognition.derivatives.contracts import Metric
from chart_pattern_recognition.derivatives.store import DerivativeStore
from chart_pattern_recognition.evaluation.perp_bos_forward import Record, write_ledger
from chart_pattern_recognition.server import query_api
from chart_pattern_recognition.trading.ledger import TradingLedger

TOKEN = "test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
T0 = 1_760_000_000
HOUR = 3_600


@pytest.fixture()
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    derivatives = tmp_path / "derivatives"
    forward = tmp_path / "forward" / "perp_bos_short.jsonl"
    trading = tmp_path / "trading.db"
    jobs = tmp_path / "jobs"
    monkeypatch.setenv("CPR_DERIVATIVES_DIR", str(derivatives))
    monkeypatch.setenv("CPR_FORWARD_LEDGER", str(forward))
    monkeypatch.setenv("CPR_TRADING_DB", str(trading))
    monkeypatch.setenv("CPR_JOBS_DIR", str(jobs))
    monkeypatch.setenv("CPR_QUERY_TOKEN", TOKEN)

    store = DerivativeStore(derivatives)
    frame = pd.DataFrame(
        {
            "time": [T0, T0 + HOUR, T0 + 2 * HOUR],
            "open_interest": [100.0, 101.0, 102.0],
            "open_interest_value": [1e6, 1.01e6, 1.02e6],
        }
    )
    store.write(Metric.OPEN_INTEREST, "BTCUSDT", "1h", frame)

    write_ledger(
        {
            "BTCUSDT:1760000000:1": Record(
                key="BTCUSDT:1760000000:1",
                symbol="BTCUSDT",
                signal_time=T0,
                direction=1,
                entry=100.0,
                atr=2.0,
                stop=98.0,
                target=104.0,
            ),
            "ETHUSDT:1760007200:-1": Record(
                key="ETHUSDT:1760007200:-1",
                symbol="ETHUSDT",
                signal_time=T0 + 2 * HOUR,
                direction=-1,
                entry=200.0,
                atr=4.0,
                stop=204.0,
                target=192.0,
            ),
        },
        forward,
    )

    ledger = TradingLedger(trading)
    try:
        ledger.create_account(label="模拟 A", initial_balance=10_000.0)
    finally:
        ledger.close()

    jobs.mkdir(parents=True, exist_ok=True)
    runs = [
        {
            "job": "derivatives",
            "status": "ok",
            "started_at": T0,
            "finished_at": T0 + 30,
            "detail": "4 项，32 行",
            "error": None,
        },
        {
            "job": "forward",
            "status": "ok",
            "started_at": T0 + HOUR,
            "finished_at": T0 + HOUR + 5,
            "detail": "records=2",
            "error": None,
        },
    ]
    (jobs / "runs.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in runs) + "\n",
        encoding="utf-8",
    )
    (jobs / "heartbeat.json").write_text(
        json.dumps({"updated_at": T0 + HOUR, "pid": 7, "last_jobs": []}),
        encoding="utf-8",
    )
    return {"derivatives": derivatives, "forward": forward, "trading": trading, "jobs": jobs}


@pytest.fixture()
def client(paths: dict[str, Path]) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(query_api.health_router)
    app.include_router(query_api.router)
    with TestClient(app) as test_client:
        yield test_client


def test_health_is_open_without_token(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"


def test_query_requires_token(client: TestClient) -> None:
    response = client.get("/api/query/capabilities")
    assert response.status_code == 401, response.text


def test_query_rejects_wrong_token(client: TestClient) -> None:
    response = client.get(
        "/api/query/capabilities",
        headers={"Authorization": "Bearer nope"},
    )
    assert response.status_code == 401, response.text


def test_derivatives_paginate_with_cursor(client: TestClient) -> None:
    first = client.get(
        "/api/query/derivatives/open_interest",
        params={"symbol": "btcusdt", "limit": 2},
        headers=HEADERS,
    )
    assert first.status_code == 200, first.text
    page = first.json()
    assert [row["open_interest"] for row in page["rows"]] == [100.0, 101.0]
    assert page["first_time"] == T0
    assert page["last_time"] == T0 + 2 * HOUR
    assert page["next_cursor"] == str(T0 + HOUR)
    assert isinstance(page["rows"][0]["time"], int)

    second = client.get(
        "/api/query/derivatives/open_interest",
        params={"symbol": "BTCUSDT", "limit": 2, "cursor": page["next_cursor"]},
        headers=HEADERS,
    )
    assert second.status_code == 200, second.text
    rest = second.json()
    assert [row["open_interest"] for row in rest["rows"]] == [102.0]
    assert rest["next_cursor"] is None


def test_derivatives_missing_series_returns_empty_page(client: TestClient) -> None:
    response = client.get(
        "/api/query/derivatives/open_interest",
        params={"symbol": "SOLUSDT"},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["rows"] == []
    assert page["first_time"] is None


def test_derivatives_rejects_bad_cursor(client: TestClient) -> None:
    response = client.get(
        "/api/query/derivatives/open_interest",
        params={"symbol": "BTCUSDT", "cursor": "abc"},
        headers=HEADERS,
    )
    assert response.status_code == 400, response.text


def test_forward_records_paginate(client: TestClient) -> None:
    first = client.get(
        "/api/query/forward/records",
        params={"limit": 1},
        headers=HEADERS,
    )
    assert first.status_code == 200, first.text
    page = first.json()
    assert page["rows"][0]["symbol"] == "BTCUSDT"
    assert page["first_time"] == T0
    assert page["last_time"] == T0 + 2 * HOUR
    assert page["next_cursor"] is not None

    second = client.get(
        "/api/query/forward/records",
        params={"limit": 1, "cursor": page["next_cursor"]},
        headers=HEADERS,
    )
    assert second.status_code == 200, second.text
    rest = second.json()
    assert rest["rows"][0]["symbol"] == "ETHUSDT"
    assert rest["next_cursor"] is None


def test_forward_records_filter_by_status(client: TestClient) -> None:
    response = client.get(
        "/api/query/forward/records",
        params={"status": "open"},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["rows"]) == 2


def test_forward_records_reject_bad_cursor(client: TestClient) -> None:
    response = client.get(
        "/api/query/forward/records",
        params={"cursor": base64.urlsafe_b64encode(b"{}").decode("ascii")},
        headers=HEADERS,
    )
    assert response.status_code == 400, response.text


def test_trading_accounts_serializes_enums(client: TestClient) -> None:
    response = client.get("/api/query/trading/accounts", headers=HEADERS)
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    assert len(rows) == 1
    assert rows[0]["kind"] == "paper"
    assert rows[0]["market"] == "usdm"


def test_trading_equity_requires_account(client: TestClient) -> None:
    response = client.get(
        "/api/query/trading/equity",
        params={"account_id": "acct_missing"},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == []


def test_jobs_runs_paginate_by_offset(client: TestClient) -> None:
    first = client.get("/api/query/jobs/runs", params={"limit": 1}, headers=HEADERS)
    assert first.status_code == 200, first.text
    page = first.json()
    assert page["rows"][0]["job"] == "derivatives"
    assert page["next_cursor"] == "1"
    assert page["first_time"] == T0
    assert page["last_time"] == T0 + HOUR + 5

    second = client.get(
        "/api/query/jobs/runs",
        params={"limit": 1, "cursor": "1"},
        headers=HEADERS,
    )
    assert second.status_code == 200, second.text
    rest = second.json()
    assert rest["rows"][0]["job"] == "forward"
    assert rest["next_cursor"] is None


def test_jobs_heartbeat_returns_payload(client: TestClient) -> None:
    response = client.get("/api/query/jobs/heartbeat", headers=HEADERS)
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["last_time"] == T0 + HOUR
    assert page["rows"][0]["pid"] == 7


def test_capabilities_lists_all_datasets(client: TestClient) -> None:
    response = client.get("/api/query/capabilities", headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    names = {item["name"] for item in body["datasets"]}
    assert {
        "derivatives",
        "forward.records",
        "trading.accounts",
        "trading.runs",
        "jobs.runs",
    } <= names
    derivatives = next(item for item in body["datasets"] if item["name"] == "derivatives")
    assert derivatives["rows"] == 3
    assert derivatives["first_time"] == T0
    assert derivatives["retention_days"] == 30


def test_real_app_exposes_health_route() -> None:
    from chart_pattern_recognition.server.app import app

    paths = set(app.openapi()["paths"])
    assert "/api/health" in paths
    assert "/api/query/capabilities" in paths
