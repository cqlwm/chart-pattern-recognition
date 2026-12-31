"""批量 ticker API：参数校验、DTO 与上游错误。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.derivatives.universe import Ticker24h
from chart_pattern_recognition.market.binance import BinanceError
from chart_pattern_recognition.server import tickers
from chart_pattern_recognition.server.app import app
from chart_pattern_recognition.server.tickers import TickerService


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


def _fake_fetch(market: Market) -> Sequence[Ticker24h]:
    if market is Market.SPOT:
        return [_ticker("BTCUSDT", 50_000.0, 2.0)]
    return [_ticker("ETHUSDT", 3_000.0, -1.5)]


@pytest.fixture
def api() -> Iterator[TestClient]:
    tickers.configure(TickerService(_fake_fetch))
    client = TestClient(app)
    try:
        yield client
    finally:
        tickers.reset()


def test_ticker_returns_requested_quotes(api: TestClient) -> None:
    response = api.get(
        "/api/ticker",
        params={"market": "usdm", "symbols": "ETHUSDT,BTCUSDT"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["market"] == "usdm"
    assert body["at"] > 0
    assert body["tickers"] == [
        {"symbol": "ETHUSDT", "price": 3_000.0, "change": -0.015}
    ]


def test_ticker_returns_spot_quotes(api: TestClient) -> None:
    body = api.get(
        "/api/ticker", params={"market": "spot", "symbols": "BTCUSDT"}
    ).json()

    assert body["tickers"][0]["symbol"] == "BTCUSDT"
    assert body["tickers"][0]["change"] == pytest.approx(0.02)


def test_ticker_rejects_missing_market(api: TestClient) -> None:
    response = api.get("/api/ticker", params={"symbols": "BTCUSDT"})

    assert response.status_code == 422


def test_ticker_rejects_coinm(api: TestClient) -> None:
    response = api.get(
        "/api/ticker", params={"market": "coinm", "symbols": "BTCUSD_PERP"}
    )

    assert response.status_code == 422


def test_ticker_rejects_empty_symbols(api: TestClient) -> None:
    response = api.get("/api/ticker", params={"market": "spot", "symbols": ","})

    assert response.status_code == 422


def test_ticker_rejects_too_many_symbols(api: TestClient) -> None:
    symbols = ",".join(f"SYM{index:03d}USDT" for index in range(101))

    response = api.get(
        "/api/ticker", params={"market": "spot", "symbols": symbols}
    )

    assert response.status_code == 422


def test_ticker_omits_unknown_symbols(api: TestClient) -> None:
    body = api.get(
        "/api/ticker",
        params={"market": "spot", "symbols": "NOPEUSDT,BTCUSDT"},
    ).json()

    assert [row["symbol"] for row in body["tickers"]] == ["BTCUSDT"]


def test_ticker_returns_502_on_upstream_error() -> None:
    def broken(_: Market) -> Sequence[Ticker24h]:
        raise BinanceError("boom")

    tickers.configure(TickerService(broken))
    client = TestClient(app)
    try:
        response = client.get(
            "/api/ticker", params={"market": "spot", "symbols": "BTCUSDT"}
        )
    finally:
        tickers.reset()

    assert response.status_code == 502
    assert "boom" in response.json()["detail"]
