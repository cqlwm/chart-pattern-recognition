"""L0.2 衍生品采集编排：首轮 30 天回看、增量续采、幂等、失败隔离与 CLI。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

from chart_pattern_recognition.derivatives.collect import (
    collect_all,
    collect_one,
    main,
)
from chart_pattern_recognition.derivatives.contracts import (
    METRIC_SPECS,
    Metric,
)
from chart_pattern_recognition.derivatives.store import DerivativeStore

_HANDLER = Callable[[httpx.Request], httpx.Response]
_HOUR_MS = 3_600_000
_NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
_NOW_MS = int(_NOW.timestamp() * 1000)
_NOW_S = _NOW_MS // 1000


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _oi_rows(times: list[int], *, value: float = 100.0) -> list[dict[str, object]]:
    return [
        {
            "symbol": "BTCUSDT",
            "sumOpenInterest": str(value + index),
            "sumOpenInterestValue": str((value + index) * 10_000),
            "timestamp": time,
        }
        for index, time in enumerate(times)
    ]


def _request_start(request: httpx.Request) -> int:
    return int(request.url.params["startTime"])


def _symbol_of(request: httpx.Request) -> str:
    params = request.url.params
    return params.get("symbol") or params.get("pair") or ""


# ---------------------------------------------------------------------------
# 单指标采集
# ---------------------------------------------------------------------------


def test_first_run_looks_back_30_days_and_writes_file(tmp_path: Path) -> None:
    starts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        starts.append(_request_start(request))
        if len(starts) == 1:
            return httpx.Response(
                200, json=_oi_rows([_NOW_MS - 2 * _HOUR_MS, _NOW_MS - _HOUR_MS])
            )
        return httpx.Response(200, json=[])

    store = DerivativeStore(tmp_path)

    result = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=_client(handler),
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    assert starts[0] == _NOW_MS - 30 * 24 * _HOUR_MS
    assert result.error is None
    assert result.fetched_rows == 2
    assert result.stored_rows == 2
    assert result.first_time == (_NOW_MS - 2 * _HOUR_MS) // 1000
    assert result.last_time == (_NOW_MS - _HOUR_MS) // 1000
    assert store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h").exists()


def test_every_run_covers_full_30_day_window_and_updates_overlap(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    old_last_s = _NOW_S - 2 * 3600
    store.write(
        Metric.OPEN_INTEREST,
        "BTCUSDT",
        "1h",
        pd.DataFrame(
            {
                "time": pd.Series([old_last_s], dtype="int64"),
                "open_interest": pd.Series([1.0], dtype="float64"),
                "open_interest_value": pd.Series([10_000.0], dtype="float64"),
            }
        ),
    )
    starts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        starts.append(_request_start(request))
        if len(starts) == 1:
            return httpx.Response(
                200,
                json=_oi_rows([old_last_s * 1000, _NOW_MS - _HOUR_MS], value=50.0),
            )
        return httpx.Response(200, json=[])

    result = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=_client(handler),
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    assert starts[0] == _NOW_MS - 30 * 24 * _HOUR_MS
    assert result.error is None
    assert result.stored_rows == 2
    stored = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert stored["open_interest"].tolist() == [50.0, 51.0]


def test_repeated_collection_is_idempotent(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    rows = _oi_rows([_NOW_MS - _HOUR_MS])
    client = _client(lambda _request: httpx.Response(200, json=rows))

    first = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=client,
        now=_NOW,
        sleep=lambda _seconds: None,
    )
    second = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=client,
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    assert first.stored_rows == 1
    assert second.fetched_rows == 1
    assert second.stored_rows == 1
    assert store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")["time"].tolist() == [
        (_NOW_MS - _HOUR_MS) // 1000
    ]


def test_empty_response_does_not_create_file(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    result = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=_client(lambda _request: httpx.Response(200, json=[])),
        now=_NOW,
    )

    assert result.error is None
    assert result.fetched_rows == 0
    assert result.stored_rows == 0
    assert not store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h").exists()


def test_collect_one_reports_existing_gap(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    store.write(
        Metric.OPEN_INTEREST,
        "BTCUSDT",
        "1h",
        pd.DataFrame(
            {
                "time": pd.Series([_NOW_S - 3 * 3600, _NOW_S - 3600], dtype="int64"),
                "open_interest": pd.Series([1.0, 2.0], dtype="float64"),
                "open_interest_value": pd.Series([10_000.0, 20_000.0], dtype="float64"),
            }
        ),
    )

    result = collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=store,
        client=_client(lambda _request: httpx.Response(200, json=[])),
        now=_NOW,
    )

    assert result.missing_bars == 1


# ---------------------------------------------------------------------------
# 批量采集与失败隔离
# ---------------------------------------------------------------------------


def test_collect_all_returns_one_result_per_metric_and_symbol(tmp_path: Path) -> None:
    results = collect_all(
        symbols=("BTCUSDT",),
        metrics=(Metric.OPEN_INTEREST, Metric.BASIS),
        store=DerivativeStore(tmp_path),
        client=_client(lambda _request: httpx.Response(200, json=[])),
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    assert len(results) == 2
    assert {(item.metric, item.symbol) for item in results} == {
        (Metric.OPEN_INTEREST, "BTCUSDT"),
        (Metric.BASIS, "BTCUSDT"),
    }


def test_collect_all_isolates_one_symbol_failure(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if _symbol_of(request) == "ETHUSDT":
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=_oi_rows([_NOW_MS - _HOUR_MS]))

    results = collect_all(
        symbols=("BTCUSDT", "ETHUSDT"),
        metrics=(Metric.OPEN_INTEREST,),
        store=DerivativeStore(tmp_path),
        client=_client(handler),
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    by_symbol = {item.symbol: item for item in results}
    assert by_symbol["BTCUSDT"].error is None
    assert by_symbol["ETHUSDT"].error is not None
    assert "网络" in by_symbol["ETHUSDT"].error


def test_collect_all_keeps_going_after_one_item_fails(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if _symbol_of(request) == "BTCUSDT":
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=_oi_rows([_NOW_MS - _HOUR_MS]))

    results = collect_all(
        symbols=("BTCUSDT", "ETHUSDT"),
        metrics=(Metric.OPEN_INTEREST,),
        store=DerivativeStore(tmp_path),
        client=_client(handler),
        now=_NOW,
        sleep=lambda _seconds: None,
    )

    assert len(results) == 2
    assert results[0].error is not None
    assert results[1].error is None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_main_writes_data_and_returns_zero(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    code = main(
        [
            "--symbols",
            "BTCUSDT",
            "--metrics",
            "open_interest",
            "--data-dir",
            str(tmp_path),
            "--delay",
            "0",
        ],
        client=_client(lambda _request: httpx.Response(200, json=_oi_rows([_NOW_MS - _HOUR_MS]))),
        store=store,
        now=_NOW,
    )

    assert code == 0
    assert store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h").exists()


def test_main_returns_one_when_any_item_fails(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    code = main(
        [
            "--symbols",
            "BTCUSDT",
            "--metrics",
            "open_interest",
            "--data-dir",
            str(tmp_path),
            "--delay",
            "0",
        ],
        client=_client(handler),
        store=DerivativeStore(tmp_path),
        now=_NOW,
    )

    assert code == 1


def test_main_rejects_unknown_metric(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    try:
        main(["--metrics", "unknown", "--data-dir", str(tmp_path)], store=store, now=_NOW)
    except SystemExit as exc:
        assert exc.code == 2
    else:  # pragma: no cover - 防御性
        raise AssertionError("未知指标应以退出码 2 拒绝")


def test_collect_one_uses_now_injection_not_wall_clock(tmp_path: Path) -> None:
    starts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        starts.append(_request_start(request))
        return httpx.Response(200, json=[])

    collect_one(
        METRIC_SPECS[Metric.OPEN_INTEREST],
        "BTCUSDT",
        store=DerivativeStore(tmp_path),
        client=_client(handler),
        now=_NOW,
    )

    assert starts
    assert set(starts) == {_NOW_MS - 30 * 24 * _HOUR_MS}
