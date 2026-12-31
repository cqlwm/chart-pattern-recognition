"""24hr ticker：市场端点、限流观察与错误收敛。"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.market import binance
from chart_pattern_recognition.market.binance import BinanceError, RateLimitSnapshot

_HANDLER = Callable[[httpx.Request], httpx.Response]


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_ticker_uses_spot_endpoint() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=[])

    payload = binance.fetch_ticker_24hr(Market.SPOT, client=_client(handler))

    assert payload == []
    assert paths == ["/api/v3/ticker/24hr"]


def test_fetch_ticker_uses_usdm_endpoint() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=[])

    binance.fetch_ticker_24hr(Market.USDM, client=_client(handler))

    assert paths == ["/fapi/v1/ticker/24hr"]


def test_fetch_ticker_notifies_weight_observer() -> None:
    snapshots: list[RateLimitSnapshot] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"x-mbx-used-weight-1m": "17"}, json=[]
        )

    binance.set_rate_limit_observer(snapshots.append)
    try:
        binance.fetch_ticker_24hr(Market.SPOT, client=_client(handler))
    finally:
        binance.set_rate_limit_observer(None)

    assert snapshots == [RateLimitSnapshot(used_weight_1m=17, retry_after=None)]


def test_fetch_ticker_rejects_coinm() -> None:
    with pytest.raises(BinanceError):
        binance.fetch_ticker_24hr(Market.COINM)


def test_fetch_ticker_wraps_http_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "30"}, json={})

    with pytest.raises(BinanceError, match="429"):
        binance.fetch_ticker_24hr(Market.SPOT, client=_client(handler))


def test_fetch_ticker_wraps_invalid_json() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    with pytest.raises(BinanceError):
        binance.fetch_ticker_24hr(Market.SPOT, client=_client(handler))
