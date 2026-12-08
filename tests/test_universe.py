"""宇宙快照：exchangeInfo / ticker 解析与类别枚举。"""

from __future__ import annotations

import httpx
import pytest

from chart_pattern_recognition.derivatives.universe import (
    ContractStatus,
    ContractType,
    UnderlyingType,
    UniverseError,
    fetch_snapshot,
    parse_exchange_info,
    parse_tickers,
)


def _symbol(
    symbol: str = "BTCUSDT",
    *,
    base: str = "BTC",
    quote: str = "USDT",
    underlying: str | None = "COIN",
    contract: str = "PERPETUAL",
    status: str = "TRADING",
    onboard: int | None = 1_567_965_300_000,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "symbol": symbol,
        "baseAsset": base,
        "quoteAsset": quote,
        "marginAsset": quote,
        "contractType": contract,
        "status": status,
        "onboardDate": onboard,
        "deliveryDate": 4_133_404_800_000,
        "underlyingSubType": ["Crypto", "PoW"],
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
            {"filterType": "LOT_SIZE", "stepSize": "0.001"},
            {"filterType": "MIN_NOTIONAL", "notional": "5"},
        ],
    }
    if underlying is not None:
        payload["underlyingType"] = underlying
    return payload


def test_parse_exchange_info_classifies_contracts() -> None:
    contracts = parse_exchange_info(
        {
            "symbols": [
                _symbol(),
                _symbol(
                    "TSLAUSDT",
                    base="TSLA",
                    underlying="EQUITY",
                    contract="TRADIFI_PERPETUAL",
                    onboard=1_769_610_600_000,
                ),
                _symbol("0GUSDT", status="SETTLING", onboard=1_700_000_000_000),
            ]
        }
    )

    assert len(contracts) == 3
    btc, tsla, settling = contracts
    assert btc.underlying_type is UnderlyingType.COIN
    assert btc.contract_type is ContractType.PERPETUAL
    assert btc.status is ContractStatus.TRADING
    assert btc.tick_size == 0.10
    assert btc.step_size == 0.001
    assert btc.min_notional == 5.0
    assert tsla.underlying_type is UnderlyingType.EQUITY
    assert tsla.contract_type is ContractType.TRADIFI_PERPETUAL
    assert settling.is_trading is False
    assert settling.status is ContractStatus.SETTLING


def test_missing_underlying_type_is_unknown_not_coin() -> None:
    contracts = parse_exchange_info({"symbols": [_symbol(underlying=None)]})

    assert contracts[0].underlying_type is UnderlyingType.UNKNOWN


def test_unknown_enum_values_are_not_dropped() -> None:
    contracts = parse_exchange_info(
        {
            "symbols": [
                _symbol(
                    underlying="BOND",
                    contract="FUTURE",
                    status="HALTED",
                )
            ]
        }
    )

    contract = contracts[0]
    assert contract.underlying_type is UnderlyingType.UNKNOWN
    assert contract.contract_type is ContractType.UNKNOWN
    assert contract.status is ContractStatus.UNKNOWN


def test_invalid_exchange_info_payload_raises() -> None:
    with pytest.raises(UniverseError):
        parse_exchange_info([])
    with pytest.raises(UniverseError):
        parse_exchange_info({"symbols": [{"symbol": "BTCUSDT"}]})


def test_age_days_uses_onboard_date() -> None:
    contract = parse_exchange_info({"symbols": [_symbol()]})[0]
    now_ms = 1_567_965_300_000 + 365 * 86_400_000

    assert contract.age_days(now_ms) == pytest.approx(365.0)
    assert contract.age_days(0) == pytest.approx(0.0), "不得返回负数"
    assert (
        parse_exchange_info({"symbols": [_symbol(onboard=None)]})[0].age_days(now_ms)
        is None
    )


def test_parse_tickers_and_range_bps() -> None:
    tickers = parse_tickers(
        [
            {
                "symbol": "BTCUSDT",
                "lastPrice": "100.0",
                "priceChangePercent": "3.5",
                "quoteVolume": "1200000",
                "count": 1234,
                "highPrice": "101.0",
                "lowPrice": "99.0",
            }
        ]
    )

    assert len(tickers) == 1
    ticker = tickers[0]
    assert ticker.change_pct == pytest.approx(3.5)
    assert ticker.quote_volume == pytest.approx(1_200_000.0)
    assert ticker.range_bps == pytest.approx(200.0)


def test_ticker_invalid_payload_raises() -> None:
    with pytest.raises(UniverseError):
        parse_tickers({"symbol": "BTCUSDT"})
    with pytest.raises(UniverseError):
        parse_tickers([{"symbol": "BTCUSDT", "lastPrice": "1.0"}])


def test_fetch_snapshot_uses_both_public_endpoints() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "fapi.binance.com"
        if request.url.path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json={"symbols": [_symbol()]})
        if request.url.path == "/fapi/v1/ticker/24hr":
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTCUSDT",
                        "lastPrice": "100.0",
                        "priceChangePercent": "1.0",
                        "quoteVolume": "10000000",
                        "count": 10,
                        "highPrice": "101.0",
                        "lowPrice": "99.0",
                    }
                ],
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    snapshot = fetch_snapshot(client)

    assert len(snapshot.contracts) == 1
    assert len(snapshot.tickers) == 1
    assert snapshot.fetched_at


def test_fetch_snapshot_propagates_http_error() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(500))
    )

    with pytest.raises(UniverseError):
        fetch_snapshot(client)
