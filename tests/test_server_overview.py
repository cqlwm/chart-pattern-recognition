"""`/api/overview` 端点测试：固定五行、per-row error、无决策字段。"""

from __future__ import annotations

import threading
from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.core.instruments import Instrument
from chart_pattern_recognition.market import quotes
from chart_pattern_recognition.market.binance import BinanceError, OhlcvResult
from chart_pattern_recognition.server import app as api_module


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
    calls: list[tuple[Instrument, str, int, bool]] = []

    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        calls.append((instrument, interval, limit, include_forming))
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "btcusdt"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == "overview-v2"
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
    assert sorted(call[1] for call in calls) == ["15m", "1d", "1h", "4h", "5m"]
    assert all(call[2] == 600 for call in calls)
    assert all(call[3] is False for call in calls), "概览只用已收盘 K 线"
    assert all(
        row["as_of_index"] == len(_frame()) - 1 for row in payload["timeframes"]
    ), "closed-only 帧的 as-of 是最后一根（已收盘）K 线"

    rows_by_interval = {row["interval"]: row for row in payload["timeframes"]}
    assert payload["reference_price"] == rows_by_interval["5m"]["last_price"]
    key_levels = payload["key_levels"]
    assert key_levels, "合成行情应生成关键位表"
    for level in key_levels:
        assert {
            "price",
            "interval",
            "kind",
            "source",
            "distance_atr",
            "distance_pct",
            "formed_time",
            "break_time",
        } <= set(level)
        assert level["interval"] in {"1d", "4h", "1h", "15m", "5m"}
        assert level["kind"] in {
            "support",
            "resistance",
            "potential_support",
            "potential_resistance",
        }
        assert level["source"] in {"pivot", "alpha", "ema"}
    distances = [
        abs(level["distance_pct"])
        for level in key_levels
        if level["distance_pct"] is not None
    ]
    assert distances == sorted(distances), "关键位按 |distance_pct| 升序"
    assert isinstance(rows_by_interval["1h"]["key_levels"], list)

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


def test_overview_loads_timeframes_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    barrier = threading.Barrier(5, timeout=2.0)

    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        barrier.wait()
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    )

    assert response.status_code == 200
    rows = response.json()["timeframes"]
    assert all(
        row["status"] == "ok" for row in rows
    ), "五周期行情加载应并发执行，不能串行等待"


def test_overview_endpoint_uppercases_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Instrument] = []

    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        seen.append(instrument)
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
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
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        if interval == "5m":
            raise BinanceError("5m 行情不可用")
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    )

    assert response.status_code == 200
    payload = response.json()
    rows = {row["interval"]: row for row in payload["timeframes"]}
    assert rows["5m"]["status"] == "error"
    assert "5m 行情不可用" in rows["5m"]["error"]
    assert rows["1h"]["status"] == "ok"
    assert rows["1d"]["status"] == "ok"
    assert payload["reference_price"] is None
    assert payload["key_levels"]
    assert all(row["interval"] != "5m" for row in payload["key_levels"])
    assert all(row["distance_pct"] is None for row in payload["key_levels"])
    assert all(row["distance_atr"] is None for row in payload["key_levels"])


def test_overview_endpoint_all_rows_error_still_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        raise BinanceError("上游失败")

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
    response = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    )

    assert response.status_code == 200
    payload = response.json()
    rows = payload["timeframes"]
    assert len(rows) == 5
    assert all(row["status"] == "error" for row in rows)
    assert all("上游失败" in row["error"] for row in rows)
    assert payload["reference_price"] is None
    assert payload["key_levels"] == []


def test_overview_endpoint_forwards_stale_and_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stub(
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        return OhlcvResult(
            instrument,
            _frame(),
            stale=True,
            last_bar_time=1_700_000_000,
            age_seconds=123,
            warning="行情滞后",
        )

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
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
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
    payload = _client().get(
        "/api/overview", params={"market": "spot", "symbol": "BTCUSDT"}
    ).json()

    assert "guidance" not in payload
    assert "action" not in payload
    for level in payload["key_levels"]:
        for key in ("action", "entry", "stop", "target", "size", "suggestion"):
            assert key not in level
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
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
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
        *,
        include_forming: bool = True,
    ) -> OhlcvResult:
        return OhlcvResult(instrument, _frame())

    monkeypatch.setattr(quotes, "load_ohlcv", stub)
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
