"""限流观察者：从币安响应头提取已用权重与 retry-after。"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from chart_pattern_recognition.analysis.convergence_store import (
    ConvergenceStore,
)
from chart_pattern_recognition.core.instruments import Instrument
from chart_pattern_recognition.market import binance
from chart_pattern_recognition.market.binance import (
    BinanceError,
    RateLimitSnapshot,
)
from chart_pattern_recognition.pipelines.convergence_jobs import (
    ConvergenceScanner,
    ScanSpec,
    UniverseEntry,
)

_HANDLER = Callable[[httpx.Request], httpx.Response]
_ROW = ["1700000000000", "1.0", "2.0", "0.5", "1.5", "10.0"]


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_klines_notifies_weight_observer() -> None:
    snapshots: list[RateLimitSnapshot] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"x-mbx-used-weight-1m": "42"}, json=[_ROW]
        )

    binance.set_rate_limit_observer(snapshots.append)
    try:
        rows = binance.fetch_klines(
            Instrument.usdm("BTCUSDT"), "1h", 2, client=_client(handler)
        )
    finally:
        binance.set_rate_limit_observer(None)

    assert len(rows) == 1
    assert snapshots == [RateLimitSnapshot(used_weight_1m=42, retry_after=None)]


def test_observer_receives_retry_after_on_429() -> None:
    snapshots: list[RateLimitSnapshot] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"retry-after": "30", "x-mbx-used-weight-1m": "2401"},
            json={"code": -1003, "msg": "too many requests"},
        )

    binance.set_rate_limit_observer(snapshots.append)
    try:
        with pytest.raises(BinanceError):
            binance.fetch_klines(
                Instrument.usdm("BTCUSDT"), "1h", 2, client=_client(handler)
            )
    finally:
        binance.set_rate_limit_observer(None)

    assert snapshots == [RateLimitSnapshot(used_weight_1m=2401, retry_after=30)]


def test_missing_headers_are_tolerated() -> None:
    snapshots: list[RateLimitSnapshot] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[_ROW])

    binance.set_rate_limit_observer(snapshots.append)
    try:
        binance.fetch_klines(
            Instrument.usdm("BTCUSDT"), "1h", 2, client=_client(handler)
        )
    finally:
        binance.set_rate_limit_observer(None)

    assert snapshots == [
        RateLimitSnapshot(used_weight_1m=None, retry_after=None)
    ]


def test_broken_observer_does_not_break_fetch() -> None:
    def broken(_: RateLimitSnapshot) -> None:
        raise RuntimeError("observer boom")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"x-mbx-used-weight-1m": "1"}, json=[_ROW]
        )

    binance.set_rate_limit_observer(broken)
    try:
        rows = binance.fetch_klines(
            Instrument.usdm("BTCUSDT"), "1h", 2, client=_client(handler)
        )
    finally:
        binance.set_rate_limit_observer(None)

    assert len(rows) == 1, "观察者故障不得影响行情拉取"


def test_observer_is_cleared_after_tick() -> None:
    store = ConvergenceStore(None)
    client = _client(lambda _: httpx.Response(200, json=[_ROW]))
    scanner = ConvergenceScanner(
        store,
        spec=ScanSpec(
            intervals=("1h",),
            universe_size=1,
            history_bars=60,
            requests_per_second=1000.0,
        ),
        fetch=lambda instrument, interval, limit: binance.fetch_ohlcv(
            instrument, interval, limit, client=client
        ),
        universe=lambda: [
            UniverseEntry(
                instrument=Instrument.usdm("AAAUSDT"), quote_volume=1e9
            )
        ],
    )

    scanner.tick(1_700_000_000)

    assert binance.has_rate_limit_observer() is False, "一轮结束后必须注销观察者"
    store.close()
