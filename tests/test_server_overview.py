"""`/api/overview` 端点测试：固定五行、per-row error、无决策字段。"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.instruments import Instrument
from chart_pattern_recognition.server import app as api_module
from chart_pattern_recognition.server import quotes
from chart_pattern_recognition.server.binance import BinanceError, OhlcvResult


def _frame(n: int = 320) -> pd.DataFrame:
    index = np.arange(n, dtype=np.float64)
    close = 100.0 + 0.05 * index + 5.0 * np.sin(index / 7.0)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


@pytest.fixture(autouse=True)
def _clear_ohlcv_cache() -> Iterator[None]:
    quotes.clear_cache()
    yield
    quotes.clear_cache()


def _client() -> TestClient:
    return TestClient(api_module.app)


def test_overview_endpoint_returns_five_timeframes_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Instrument, str, int]] = []

    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        calls.append((instrument, interval, limit))
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "btcusdt"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == "overview-v1"
    assert payload["symbol"] == "BTCUSDT"
    assert payload["market"] == "spot"
    assert isinstance(payload["generated_at"], int)
    assert [row["interval"] for row in payload["timeframes"]] == [
        "1d",
        "4h",
        "1h",
        "15m",
        "5m",
    ]
    assert all(row["status"] == "ok" for row in payload["timeframes"])
    assert [call[1] for call in calls] == ["1d", "4h", "1h", "15m", "5m"]
    assert all(call[2] == 600 for call in calls)

    zigzag = payload["timeframes"][0]["zigzag"]
    assert zigzag["forming_label"]["status"] in {
        "guaranteed",
        "borderline",
        "unknown",
    }
    assert zigzag["range"]["shape"] in {
        "expanding",
        "contracting",
        "box",
        "mixed",
        "none",
    }
    assert isinstance(zigzag["range"]["label_sequence"], list)
    assert zigzag["range"]["provisional"] in {True, False}


def test_overview_endpoint_uppercases_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Instrument] = []

    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen.append(instrument)
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "btcusdt"}
    )

    assert response.status_code == 200
    assert seen
    assert all(instrument.symbol == "BTCUSDT" for instrument in seen)


def test_overview_endpoint_rejects_invalid_symbol_and_market() -> None:
    client = _client()
    assert (
        client.get(
            "/api/overview", params={"market": "spot", "symbol": "BAD!"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/overview", params={"market": "coinm", "symbol": "BTCUSDT"}
        ).status_code
        == 422
    )


def test_overview_endpoint_per_row_error_keeps_other_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        if interval == "5m":
            raise BinanceError("5m 行情不可用")
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    )

    assert response.status_code == 200
    rows = {row["interval"]: row for row in response.json()["timeframes"]}
    assert rows["5m"]["status"] == "error"
    assert "5m 行情不可用" in rows["5m"]["error"]
    assert rows["1h"]["status"] == "ok"
    assert rows["1d"]["status"] == "ok"


def test_overview_endpoint_all_rows_error_still_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        raise BinanceError("上游失败")

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    )

    assert response.status_code == 200
    rows = response.json()["timeframes"]
    assert len(rows) == 5
    assert all(row["status"] == "error" for row in rows)
    assert all("上游失败" in row["error"] for row in rows)


def test_overview_endpoint_forwards_stale_and_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        return OhlcvResult(
            instrument,
            _frame(),
            stale=True,
            last_bar_time=1_700_000_000,
            age_seconds=123,
            warning="行情滞后",
        )

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    payload = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    ).json()

    row = payload["timeframes"][0]
    assert row["stale"] is True
    assert row["data_age_seconds"] == 123
    assert row["warning"] == "行情滞后"


def test_overview_response_has_no_guidance_or_action_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    payload = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    ).json()

    assert "guidance" not in payload
    assert "action" not in payload
    for row in payload["timeframes"]:
        for key in (
            "action",
            "reasons",
            "scenarios",
            "disclaimer",
            "entry",
            "stop",
            "target",
            "size",
        ):
            assert key not in row


def test_overview_endpoint_is_idempotent_except_generated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    client = _client()
    params = {"market": "spot", "symbol": "BTCUSDT"}
    first = client.get("/api/overview", params=params).json()
    second = client.get("/api/overview", params=params).json()

    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second


def test_overview_endpoint_ignores_extra_interval_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(api_module, "load_ohlcv", stub)
    payload = _client().get(
        "/api/overview",
        params={"market": "spot", "symbol": "BTCUSDT", "interval": "1m"},
    ).json()

    assert [row["interval"] for row in payload["timeframes"]] == [
        "1d",
        "4h",
        "1h",
        "15m",
        "5m",
    ]
