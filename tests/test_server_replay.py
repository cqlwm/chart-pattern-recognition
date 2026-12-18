"""L4.10 逐根回放 HTTP：会话生命周期、手动/策略两种模式、手动动作校验。

行情用三角波合成（与 test_server 同款），通过 monkeypatch 行情加载器离线运行。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import chart_pattern_recognition.server.app as api_module
from chart_pattern_recognition.market import quotes
from chart_pattern_recognition.market.binance import OhlcvResult
from chart_pattern_recognition.server import replay_api, request_params
from chart_pattern_recognition.server.replay import ReplaySessionStore

_EPOCH = 1_700_000_000


def _frame(n: int = 120) -> pd.DataFrame:
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 12.0)
    close = 100.0 + np.where(phase <= 6.0, phase * 2.0, (12.0 - phase) * 2.0)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + _EPOCH,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    frame = _frame()

    def fake_load(instrument: object, interval: str, limit: int) -> OhlcvResult:
        assert instrument is not None
        data = frame.iloc[-limit:] if limit < len(frame) else frame
        return OhlcvResult(request_params.instrument_from_request("TESTUSDT", "spot"), data)  # type: ignore[arg-type]

    def fake_range(instrument: object, interval: str, start: int, end: int) -> OhlcvResult:
        assert instrument is not None
        mask = (frame["time"] >= start) & (frame["time"] <= end)
        return OhlcvResult(request_params.instrument_from_request("TESTUSDT", "spot"), frame[mask])  # type: ignore[arg-type]

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)
    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)
    replay_api.replay_store.clear()
    return TestClient(api_module.app)


def _session(client: TestClient, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "symbol": "TESTUSDT",
        "market": "spot",
        "interval": "1h",
        "mode": "manual",
        "account_notional": 5000.0,
    }
    body.update(overrides)
    response = client.post("/api/replay/session", json=body)
    assert response.status_code == 200, response.text
    return dict(response.json())


# ---- 会话创建 ----


def test_create_manual_session_reports_replayable_window(client: TestClient) -> None:
    frame = _frame()

    session = _session(client)

    assert session["mode"] == "manual"
    assert session["strategy_id"] is None
    assert session["length"] == 119, "最后一根未收盘，不可回放"
    assert session["first_time"] == int(frame["time"].iloc[0])
    assert session["last_time"] == int(frame["time"].iloc[118])
    assert session["account_notional"] == 5000.0
    assert isinstance(session["session_id"], str) and session["session_id"]


def test_create_session_honours_time_range(client: TestClient) -> None:
    frame = _frame()

    session = _session(
        client,
        start=int(frame["time"].iloc[10]),
        end=int(frame["time"].iloc[50]),
    )

    assert session["first_time"] == int(frame["time"].iloc[10])
    assert session["last_time"] == int(frame["time"].iloc[49])
    assert session["length"] == 40


def test_create_strategy_session_resolves_strategy(client: TestClient) -> None:
    session = _session(client, mode="strategy", strategy_id="alpha_breakout_flip")

    assert session["mode"] == "strategy"
    assert session["strategy_id"] == "alpha_breakout_flip"


def test_strategy_mode_requires_strategy_id(client: TestClient) -> None:
    response = client.post(
        "/api/replay/session",
        json={"symbol": "TESTUSDT", "market": "spot", "interval": "1h", "mode": "strategy"},
    )

    assert response.status_code == 422
    assert "策略" in response.json()["detail"]


def test_manual_mode_rejects_strategy_id(client: TestClient) -> None:
    response = client.post(
        "/api/replay/session",
        json={
            "symbol": "TESTUSDT",
            "market": "spot",
            "interval": "1h",
            "mode": "manual",
            "strategy_id": "alpha_breakout_flip",
        },
    )

    assert response.status_code == 422


def test_unknown_strategy_is_404(client: TestClient) -> None:
    response = client.post(
        "/api/replay/session",
        json={
            "symbol": "TESTUSDT",
            "market": "spot",
            "interval": "1h",
            "mode": "strategy",
            "strategy_id": "no_such_strategy",
        },
    )

    assert response.status_code == 404


# ---- 推进 ----


def test_step_to_index_returns_frame_with_snapshot_and_account(client: TestClient) -> None:
    session_id = _session(client)["session_id"]

    response = client.post("/api/replay/step", json={"session_id": session_id, "index": 5})

    assert response.status_code == 200, response.text
    frame = response.json()
    assert frame["index"] == 5
    assert frame["time"] == _EPOCH + 5 * 3600
    assert frame["finished"] is False
    assert frame["snapshot"]["as_of_index"] == 5
    assert frame["account"]["index"] == 5
    assert frame["account"]["equity"] == 0.0


def test_step_without_index_advances_one_bar(client: TestClient) -> None:
    session_id = _session(client)["session_id"]

    first = client.post("/api/replay/step", json={"session_id": session_id}).json()
    second = client.post("/api/replay/step", json={"session_id": session_id}).json()

    assert first["index"] == 0
    assert second["index"] == 1


def test_manual_open_then_close_reports_u_pnl(client: TestClient) -> None:
    session_id = _session(client)["session_id"]
    client.post("/api/replay/step", json={"session_id": session_id, "index": 5})

    opened = client.post(
        "/api/replay/step",
        json={
            "session_id": session_id,
            "manual": [{"type": "open_long", "notional": 1000.0, "stop": 95.0, "target": 130.0}],
        },
    ).json()
    assert opened["index"] == 6
    position = opened["account"]["positions"][0]
    assert position["direction"] == 1
    assert position["entry_index"] == 6
    assert position["notional"] == pytest.approx(1000.0)
    assert (position["stop"], position["target"]) == (95.0, 130.0)
    assert position["pnl"] == pytest.approx(-1.4), "开仓当根只付往返成本"

    closed = client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "close_all"}]},
    ).json()
    account = closed["account"]
    assert account["positions"] == []
    assert account["closed"][0]["exit_kind"] == "manual"
    assert account["realized"] == pytest.approx(account["closed"][0]["pnl"])
    assert account["unrealized"] == 0.0
    assert account["equity"] == pytest.approx(account["realized"])


def test_set_stop_and_cancel_are_reflected(client: TestClient) -> None:
    session_id = _session(client)["session_id"]
    client.post("/api/replay/step", json={"session_id": session_id, "index": 5})
    client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "open_long", "notional": 1000.0}]},
    )

    moved = client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "set_stop", "price": 90.0}]},
    ).json()
    assert moved["account"]["positions"][0]["stop"] == 90.0

    cancelled = client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "set_stop", "price": None}]},
    ).json()
    assert cancelled["account"]["positions"][0]["stop"] is None


def test_invalid_manual_action_is_422_and_keeps_cursor(client: TestClient) -> None:
    session_id = _session(client)["session_id"]
    client.post("/api/replay/step", json={"session_id": session_id, "index": 5})
    client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "open_long", "notional": 1000.0}]},
    )

    rejected = client.post(
        "/api/replay/step",
        json={"session_id": session_id, "manual": [{"type": "set_stop", "price": 999.0}]},
    )
    assert rejected.status_code == 422
    assert "多头止损必须在当前价下方" in rejected.json()["detail"]

    after = client.post(
        "/api/replay/step", json={"session_id": session_id, "index": 7}
    ).json()
    assert after["index"] == 7, "被拒绝的动作不消耗 K 线"


@pytest.mark.parametrize(
    "action",
    [
        {"type": "open_long"},
        {"type": "open_long", "notional": 0.0},
        {"type": "open_short", "notional": -5.0},
        {"type": "set_target"},
        {"type": "close_all", "notional": 10.0},
        {"type": "teleport"},
    ],
)
def test_malformed_manual_actions_are_422(
    client: TestClient, action: dict[str, object]
) -> None:
    session_id = _session(client)["session_id"]

    response = client.post("/api/replay/step", json={"session_id": session_id, "manual": [action]})

    assert response.status_code == 422, action


def test_strategy_session_rejects_manual_actions(client: TestClient) -> None:
    session_id = _session(client, mode="strategy", strategy_id="alpha_breakout_flip")[
        "session_id"
    ]

    response = client.post(
        "/api/replay/step",
        json={
            "session_id": session_id,
            "manual": [{"type": "open_long", "notional": 1000.0}],
        },
    )

    assert response.status_code == 422
    assert "策略模式" in response.json()["detail"]


def test_strategy_session_runs_to_the_end(client: TestClient) -> None:
    session_id = _session(client, mode="strategy", strategy_id="alpha_breakout_flip")[
        "session_id"
    ]

    last = client.post("/api/replay/step", json={"session_id": session_id, "index": 118}).json()

    assert last["index"] == 118
    assert last["finished"] is True
    beyond = client.post("/api/replay/step", json={"session_id": session_id})
    assert beyond.status_code == 422


def test_step_index_cannot_go_backwards(client: TestClient) -> None:
    session_id = _session(client)["session_id"]
    client.post("/api/replay/step", json={"session_id": session_id, "index": 20})

    response = client.post("/api/replay/step", json={"session_id": session_id, "index": 5})

    assert response.status_code == 422
    assert "只能前进" in response.json()["detail"]


def test_index_and_manual_are_exclusive(client: TestClient) -> None:
    session_id = _session(client)["session_id"]

    response = client.post(
        "/api/replay/step",
        json={
            "session_id": session_id,
            "index": 3,
            "manual": [{"type": "open_long", "notional": 1000.0}],
        },
    )

    assert response.status_code == 422


# ---- 生命周期 ----


def test_unknown_session_is_404(client: TestClient) -> None:
    response = client.post("/api/replay/step", json={"session_id": "nope"})

    assert response.status_code == 404


def test_delete_session_makes_it_404(client: TestClient) -> None:
    session_id = _session(client)["session_id"]

    assert client.delete(f"/api/replay/session/{session_id}").json() == {"deleted": True}
    assert client.delete(f"/api/replay/session/{session_id}").status_code == 404
    assert (
        client.post("/api/replay/step", json={"session_id": session_id}).status_code == 404
    )


def test_store_expires_by_ttl_and_caps_capacity() -> None:
    now = [0.0]
    store: ReplaySessionStore[str] = ReplaySessionStore(
        ttl_seconds=10.0, max_sessions=2, clock=lambda: now[0]
    )
    store.put("a", "A")
    now[0] = 12.0
    assert store.get("a") is None, "存放后 12 秒无访问，超过 10 秒 TTL 即过期"

    now[0] = 20.0
    store.put("a", "A")
    now[0] = 28.0
    assert store.get("a") == "A"
    now[0] = 35.0
    assert store.get("a") == "A", "8 秒时的访问已续期，距上次访问 7 秒仍有效"
    now[0] = 46.0
    assert store.get("a") is None, "距上次访问 11 秒，超过 TTL"
    assert len(store) == 0

    store.put("c", "C")
    store.put("d", "D")
    store.put("e", "E")
    assert sorted(store.keys()) == ["d", "e"], "容量上限淘汰最久未访问的会话"
    assert store.delete("d") is True
    assert store.delete("d") is False
