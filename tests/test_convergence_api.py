"""收敛监控 API：候选板、事件增量、人工处置与扫描状态。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceEvaluation,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.analysis.convergence_store import ConvergenceStore
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.server import convergence
from chart_pattern_recognition.server.app import app

_NOW = 1_700_000_000


def _evaluation(
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    *,
    apex: int = 4_000_000_000,
    known_at: int | None = None,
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
        apex_time=apex,
        width_start=20.0,
        width_end=10.0,
        score=0.8,
        bars_to_apex=12,
        known_at=_NOW - 1_000 if known_at is None else known_at,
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
    volume: float = 0.0,
    now: int = _NOW,
    known_at: int | None = None,
) -> int:
    result = store.upsert(
        market=Market.USDM,
        symbol=symbol,
        interval=interval,
        evaluation=_evaluation(level, known_at=known_at),
        now=now,
        volume=volume,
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
    assert row["known_at"] == _NOW - 1_000
    assert row["volume"] == 0.0
    assert row["favorite"] is False
    assert row["breakout_stage"] == 0
    assert row["breakout_at"] is None
    assert len(row["anchors"]) == 4
    assert [anchor["kind"] for anchor in row["anchors"]] == [
        "high",
        "low",
        "high",
        "low",
    ]
    assert row["upper_price"] is not None
    assert row["lower_price"] is not None


def test_candidate_past_apex_keeps_but_hides_boundaries(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(apex=1_000),
        now=_NOW,
    )

    row = client.get("/api/convergence/candidates").json()["candidates"][0]

    assert row["upper_price"] is None
    assert row["lower_price"] is None
    assert row["bars_to_apex"] < 0, "顶点过后应实时显示已越过"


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


def test_candidates_sort_volume_or_time(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    _create(
        store,
        "OLDERUSDT",
        volume=9e8,
        now=_NOW + 60,
        known_at=_NOW - 1_000,
    )
    _create(
        store,
        "NEWERUSDT",
        volume=1e7,
        now=_NOW,
        known_at=_NOW - 500,
    )

    by_volume = client.get("/api/convergence/candidates").json()
    by_time = client.get(
        "/api/convergence/candidates", params={"sort": "time"}
    ).json()

    assert [row["symbol"] for row in by_volume["candidates"]] == [
        "OLDERUSDT",
        "NEWERUSDT",
    ], "默认按成交额降序"
    assert [row["symbol"] for row in by_time["candidates"]] == [
        "NEWERUSDT",
        "OLDERUSDT",
    ], "sort=time 按 known_at 确认时间倒序，落库时间不影响"


def test_candidates_reject_unknown_sort(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.get(
        "/api/convergence/candidates", params={"sort": "unknown"}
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


def test_breakout_is_exposed_in_candidate_and_event(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)
    store.apply_breakouts(
        candidate_id,
        stage=1,
        direction=ConvergenceDirection.DOWN,
        at=_NOW - 300,
        now=_NOW,
    )

    candidate = client.get("/api/convergence/candidates").json()["candidates"][0]
    events = client.get("/api/convergence/events").json()["events"]

    assert candidate["state"] == "broken_out"
    assert candidate["breakout_stage"] == 1
    assert candidate["breakout_at"] == _NOW - 300
    assert candidate["direction"] == "down"
    assert events[-1]["event"] == "breakout"
    assert events[-1]["stage"] == 1
    assert events[-1]["at"] == _NOW - 300


def test_status_separates_active_and_broken_out(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    candidate_id = _create(store)
    store.apply_breakouts(
        candidate_id,
        stage=1,
        direction=ConvergenceDirection.UP,
        at=_NOW,
        now=_NOW,
    )

    body = client.get("/api/convergence/status").json()

    assert body["active"] == 0
    assert body["broken_out"] == 1
    assert body["total"] == 1


def test_settings_defaults(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    body = client.get("/api/convergence/settings").json()

    assert body["universe_size"] == 100
    assert body["intervals"] == ["1d", "4h", "1h", "30m", "15m"]
    assert "1m" in body["supported_intervals"]
    assert "1M" in body["supported_intervals"]


def test_settings_round_trip_normalizes_intervals(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api

    response = client.put(
        "/api/convergence/settings",
        json={"universe_size": 50, "intervals": ["15m", "1d", "15m"]},
    )

    assert response.status_code == 200
    assert response.json()["universe_size"] == 50
    assert response.json()["intervals"] == ["1d", "15m"]
    assert store.get_settings().intervals == ("1d", "15m")


def test_settings_reject_unknown_interval(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, _ = api

    response = client.put(
        "/api/convergence/settings",
        json={"universe_size": 50, "intervals": ["7m"]},
    )

    assert response.status_code == 422


def test_cleanup_archives_disposed_candidates(
    api: tuple[TestClient, ConvergenceStore],
) -> None:
    client, store = api
    handled = _create(store, "AAAUSDT")
    _create(store, "BBBUSDT")
    client.post(
        f"/api/convergence/candidates/{handled}/disposition",
        json={"action": "handled"},
    )

    first = client.post("/api/convergence/cleanup").json()
    second = client.post("/api/convergence/cleanup").json()

    assert first["archived"] == 1
    assert second["archived"] == 0
    assert [
        row["symbol"]
        for row in client.get("/api/convergence/candidates").json()["candidates"]
    ] == ["BBBUSDT"]
