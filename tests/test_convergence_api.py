"""收敛监控 API：候选板、事件增量、人工处置与扫描状态。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceEvaluation,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.analysis.convergence_store import ConvergenceStore
from chart_pattern_recognition.instruments import Market
from chart_pattern_recognition.server import convergence
from chart_pattern_recognition.server.app import app
from chart_pattern_recognition.zigzag import PivotKind

_NOW = 1_700_000_000


def _evaluation(
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
) -> ConvergenceEvaluation:
    structure = ConvergenceStructure(
        level=level,
        anchors=(
            ConvergenceAnchor(time=_NOW - 20_000, price=110.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=_NOW - 15_000, price=90.0, kind=PivotKind.LOW),
            ConvergenceAnchor(time=_NOW - 5_000, price=106.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=_NOW - 1_000, price=96.0, kind=PivotKind.LOW),
        ),
        upper_slope=-0.0001,
        lower_slope=0.0001,
        apex_time=_NOW + 82_500,
        width_start=20.0,
        width_end=10.0,
        score=0.8,
        bars_to_apex=12,
    )
    return ConvergenceEvaluation(
        state=ConvergenceState.FORMING,
        structure=structure,
        direction=None,
        upper_price=102.0,
        lower_price=98.0,
    )


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[TestClient, ConvergenceStore]]:
    db = tmp_path / "convergence.db"
    convergence.configure(
        db_path=db, heartbeat_path=tmp_path / "heartbeat.json"
    )
    store = ConvergenceStore(db)
    client = TestClient(app)
    try:
        yield client, store
    finally:
        store.close()
        convergence.reset()


def _create(
    store: ConvergenceStore,
    symbol: str = "ETHUSDT",
    *,
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    interval: str = "1h",
) -> int:
    result = store.upsert(
        market=Market.USDM,
        symbol=symbol,
        interval=interval,
        evaluation=_evaluation(level),
        now=_NOW,
    )
    return result.candidate_id


def test_candidates_empty_when_nothing_scanned(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.get("/api/convergence/candidates")

    assert response.status_code == 200
    assert response.json()["candidates"] == []


def test_candidates_return_geometry(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)

    body = client.get("/api/convergence/candidates").json()

    assert len(body["candidates"]) == 1
    row = body["candidates"][0]
    assert row["id"] == candidate_id
    assert row["market"] == "usdm"
    assert row["symbol"] == "ETHUSDT"
    assert row["state"] == "forming"
    assert row["level"] == "confirmed_6pt"
    assert row["disposition"] == "none"
    assert row["volume"] == 0.0
    assert row["favorite"] is False
    assert len(row["anchors"]) == 4
    assert [anchor["kind"] for anchor in row["anchors"]] == [
        "high",
        "low",
        "high",
        "low",
    ]
    assert row["upper_price"] is not None
    assert row["lower_price"] is not None


def test_candidates_filter_by_level(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    _create(store, "AAAUSDT", level=ConvergenceLevel.CONFIRMED_6PT)
    _create(store, "BBBUSDT", level=ConvergenceLevel.WARNING_4PT)

    body = client.get(
        "/api/convergence/candidates",
        params=[("level", ConvergenceLevel.WARNING_4PT.value)],
    ).json()

    assert [row["symbol"] for row in body["candidates"]] == ["BBBUSDT"]


def test_candidates_reject_unknown_level(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.get(
        "/api/convergence/candidates", params={"level": "unknown"}
    )

    assert response.status_code == 422


def test_events_expose_cursor(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    _create(store)

    first = client.get("/api/convergence/events").json()

    assert [event["event"] for event in first["events"]] == ["created"]
    assert first["events"][0]["candidate"]["symbol"] == "ETHUSDT"

    tail = client.get(
        "/api/convergence/events", params={"since": first["last_id"]}
    ).json()

    assert tail["events"] == []
    assert tail["last_id"] == first["last_id"]


def test_disposition_marks_handled_without_touching_state(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)

    response = client.post(
        f"/api/convergence/candidates/{candidate_id}/disposition",
        json={"action": "handled"},
    )

    assert response.status_code == 200
    candidate = response.json()["candidate"]
    assert candidate["disposition"] == "handled"
    assert candidate["state"] == "forming", "人工处置不改变结构状态"


def test_disposition_ignored_writes_event(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)

    client.post(
        f"/api/convergence/candidates/{candidate_id}/disposition",
        json={"action": "ignored"},
    )

    events = client.get("/api/convergence/events").json()["events"]
    assert [event["event"] for event in events] == ["created", "ignored"]


def test_favorite_marks_candidate(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)

    response = client.put(
        f"/api/convergence/candidates/{candidate_id}/favorite",
        json={"favorite": True},
    )

    assert response.status_code == 200
    assert response.json()["candidate"]["favorite"] is True


def test_favorite_is_cleared_by_handling(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)
    client.put(
        f"/api/convergence/candidates/{candidate_id}/favorite",
        json={"favorite": True},
    )

    response = client.post(
        f"/api/convergence/candidates/{candidate_id}/disposition",
        json={"action": "handled"},
    )

    assert response.json()["candidate"]["favorite"] is False, "已处理应自动取消关注"


def test_favorite_returns_404_for_unknown(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.put(
        "/api/convergence/candidates/999/favorite",
        json={"favorite": True},
    )

    assert response.status_code == 404


def test_disposition_returns_404_for_unknown(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.post(
        "/api/convergence/candidates/999/disposition",
        json={"action": "handled"},
    )

    assert response.status_code == 404


def test_disposition_rejects_unknown_action(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)

    response = client.post(
        f"/api/convergence/candidates/{candidate_id}/disposition",
        json={"action": "maybe"},
    )

    assert response.status_code == 422


def test_status_reports_counts_and_heartbeat(
    api: tuple[TestClient, ConvergenceStore], tmp_path: Path
) -> None:
    client, store = api
    _create(store)
    (tmp_path / "heartbeat.json").write_text(
        json.dumps(
            {
                "at": _NOW,
                "universe": 10,
                "due": 5,
                "scanned": 5,
                "created": 1,
                "updated": 4,
                "broken_out": 0,
                "expired": 0,
                "invalidated": 0,
                "failed": 0,
            }
        ),
        encoding="utf-8",
    )

    body = client.get("/api/convergence/status").json()

    assert body["active"] == 1
    assert body["total"] == 1
    assert body["last_event_id"] >= 1
    assert body["heartbeat"]["universe"] == 10


def test_status_tolerates_missing_heartbeat(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    body = client.get("/api/convergence/status").json()

    assert body["heartbeat"] is None


def test_sse_chunk_is_event_stream_format(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    _, store = api
    _create(store)
    event = store.list_events()[0]

    payload = convergence.event_dto(event, store, now=_NOW)
    chunk = convergence.sse_chunk(event, payload)

    assert chunk.startswith(f"id: {event.id}\n")
    assert "event: created\n" in chunk
    assert chunk.endswith("\n\n")
    assert '"symbol":"ETHUSDT"' in chunk
