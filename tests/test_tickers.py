"""自选批量行情：ticker 解析、过滤、缓存与市场隔离。"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.derivatives.universe import Ticker24h
from chart_pattern_recognition.server.tickers import TickerService

Clock = Callable[[], float]


def _ticker(symbol: str, price: float, change_pct: float) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=price,
        change_pct=change_pct,
        quote_volume=1.0,
        count=1,
        high=price,
        low=price,
    )


def _snapshot(market: Market) -> Sequence[Ticker24h]:
    if market is Market.SPOT:
        return [
            _ticker("BTCUSDT", 50_000.0, 2.0),
            _ticker("ETHUSDT", 3_000.0, -1.5),
        ]
    return [
        _ticker("ETHUSDT", 3_010.0, 1.0),
        _ticker("BTCUSDT", 50_100.0, -0.5),
    ]


def test_quotes_normalize_change_and_preserve_requested_order() -> None:
    service = TickerService(_snapshot)

    quotes = service.quotes(Market.SPOT, ["ETHUSDT", "BTCUSDT"])

    assert [quote.symbol for quote in quotes] == ["ETHUSDT", "BTCUSDT"]
    assert quotes[0].price == pytest.approx(3_000.0)
    assert quotes[0].change == pytest.approx(-0.015)
    assert quotes[1].change == pytest.approx(0.02)


def test_quotes_omit_unknown_symbols() -> None:
    service = TickerService(_snapshot)

    quotes = service.quotes(Market.SPOT, ["NOPEUSDT", "BTCUSDT"])

    assert [quote.symbol for quote in quotes] == ["BTCUSDT"]


def test_empty_symbols_do_not_fetch() -> None:
    calls: list[Market] = []

    def fetch(market: Market) -> Sequence[Ticker24h]:
        calls.append(market)
        return _snapshot(market)

    service = TickerService(fetch)

    assert service.quotes(Market.SPOT, []) == []
    assert calls == []


def test_cache_reuses_snapshot_within_ttl() -> None:
    now = [0.0]
    calls: list[Market] = []

    def fetch(market: Market) -> Sequence[Ticker24h]:
        calls.append(market)
        return _snapshot(market)

    service = TickerService(fetch, ttl=5.0, clock=lambda: now[0])

    service.quotes(Market.SPOT, ["BTCUSDT"])
    service.quotes(Market.SPOT, ["ETHUSDT"])
    now[0] = 4.9
    service.quotes(Market.SPOT, ["BTCUSDT"])

    assert calls == [Market.SPOT], "同一市场在 TTL 内只应拉一次"


def test_cache_refreshes_after_ttl() -> None:
    now = [0.0]
    calls: list[Market] = []

    def fetch(market: Market) -> Sequence[Ticker24h]:
        calls.append(market)
        return _snapshot(market)

    service = TickerService(fetch, ttl=5.0, clock=lambda: now[0])
    service.quotes(Market.SPOT, ["BTCUSDT"])
    now[0] = 5.1
    service.quotes(Market.SPOT, ["BTCUSDT"])

    assert calls == [Market.SPOT, Market.SPOT]


def test_markets_are_cached_separately() -> None:
    calls: list[Market] = []

    def fetch(market: Market) -> Sequence[Ticker24h]:
        calls.append(market)
        return _snapshot(market)

    service = TickerService(fetch)

    spot = service.quotes(Market.SPOT, ["BTCUSDT"])
    usdm = service.quotes(Market.USDM, ["BTCUSDT"])

    assert calls == [Market.SPOT, Market.USDM]
    assert spot[0].price != usdm[0].price, "现货与永续不能共用缓存"
