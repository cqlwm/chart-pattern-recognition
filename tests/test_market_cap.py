"""USDT-M 合约对应币种的市值：Binance 流通量主源、CoinGecko 兜底与 UTC 日快照。

所有网络请求走 `httpx.MockTransport`，磁盘落在 `tmp_path`，不触网。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from chart_pattern_recognition.market import market_cap
from chart_pattern_recognition.market.binance import (
    RateLimitSnapshot,
    set_rate_limit_observer,
)
from chart_pattern_recognition.market.cache import TtlCache
from chart_pattern_recognition.market.market_cap import (
    COINGECKO_API_KEY_ENV,
    MarketCap,
    MarketCapError,
    MarketCapSource,
    MarketCapStore,
    backfill_market_cap_history,
    base_asset,
    coingecko_symbol,
    current_market_cap,
    fetch_binance_market_cap,
    fetch_coingecko_history,
    fetch_coingecko_market_cap,
    parse_binance_open_interest,
    parse_coingecko_market,
    resolve_market_cap,
    utc_day_start,
)

_HANDLER = Callable[[httpx.Request], httpx.Response]
# 2026-12-18 09:00:00 UTC
_NOW = 1_797_584_400
_DAY = 1_797_552_000
_STEP_DAY = 86_400


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _binance_payload(
    *,
    symbol: str = "BTCUSDT",
    oi: str = "100",
    oi_value: str = "4400000",
    supply: str = "20000000",
    timestamp: int = _NOW * 1000,
) -> list[dict[str, object]]:
    return [
        {
            "symbol": symbol,
            "sumOpenInterest": oi,
            "sumOpenInterestValue": oi_value,
            "CMCCirculatingSupply": supply,
            "timestamp": timestamp,
        }
    ]


def _cg_entry(
    *,
    coin_id: str = "bitcoin",
    symbol: str = "btc",
    market_cap: float = 880_000_000_000.0,
    price: float = 44_000.0,
    supply: float | None = 20_000_000.0,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "id": coin_id,
        "symbol": symbol,
        "market_cap": market_cap,
        "current_price": price,
    }
    if supply is not None:
        entry["circulating_supply"] = supply
    return entry


def _cap(
    *,
    symbol: str = "BTCUSDT",
    market_cap_usd: float = 880_000_000_000.0,
    price_usd: float = 44_000.0,
    circulating_supply: float = 20_000_000.0,
    source: MarketCapSource = MarketCapSource.BINANCE,
    as_of: int = _NOW,
) -> MarketCap:
    return MarketCap(
        symbol=symbol,
        market_cap_usd=market_cap_usd,
        price_usd=price_usd,
        circulating_supply=circulating_supply,
        source=source,
        as_of=as_of,
    )


# ---------------------------------------------------------------------------
# 基础工具与模型
# ---------------------------------------------------------------------------


def test_base_asset_and_coingecko_symbol_strip_quote_and_multiplier() -> None:
    assert base_asset("BTCUSDT") == "BTC"
    assert base_asset("ethusdc") == "ETH"
    assert base_asset("1000PEPEUSDT") == "1000PEPE"
    assert coingecko_symbol("BTCUSDT") == "btc"
    assert coingecko_symbol("1000PEPEUSDT") == "pepe"
    assert coingecko_symbol("1MBABYDOGEUSDT") == "babydoge"


@pytest.mark.parametrize("symbol", ["", "../BTC", "BTC/USDT", "BTC USDT"])
def test_base_asset_rejects_invalid_symbol(symbol: str) -> None:
    with pytest.raises(ValueError):
        base_asset(symbol)


def test_utc_day_start_aligns_to_midnight() -> None:
    assert utc_day_start(_DAY) == _DAY
    assert utc_day_start(_NOW) == _DAY
    assert utc_day_start(_DAY + _STEP_DAY - 1) == _DAY
    assert utc_day_start(_DAY + _STEP_DAY) == _DAY + _STEP_DAY
    with pytest.raises(ValueError):
        utc_day_start(-1)


def test_market_cap_rejects_non_positive_or_non_finite() -> None:
    with pytest.raises(ValueError):
        _cap(market_cap_usd=0.0)
    with pytest.raises(ValueError):
        _cap(price_usd=float("nan"))
    with pytest.raises(ValueError):
        _cap(circulating_supply=float("inf"))
    with pytest.raises(ValueError):
        _cap(as_of=-1)


# ---------------------------------------------------------------------------
# Binance 主源
# ---------------------------------------------------------------------------


def test_parse_binance_open_interest_computes_market_cap() -> None:
    cap = parse_binance_open_interest(_binance_payload(), symbol="BTCUSDT")

    assert cap.symbol == "BTCUSDT"
    assert cap.price_usd == pytest.approx(44_000.0)
    assert cap.circulating_supply == pytest.approx(20_000_000.0)
    assert cap.market_cap_usd == pytest.approx(880_000_000_000.0)
    assert cap.source is MarketCapSource.BINANCE
    assert cap.as_of == _NOW


def test_parse_binance_open_interest_normalizes_multiplier_contract() -> None:
    payload = _binance_payload(
        symbol="1000PEPEUSDT",
        oi="1000",
        oi_value="4",
        supply="1000000000",
    )

    cap = parse_binance_open_interest(payload, symbol="1000PEPEUSDT")

    assert cap.price_usd == pytest.approx(0.000004)
    assert cap.circulating_supply == pytest.approx(1_000_000_000_000.0)
    assert cap.market_cap_usd == pytest.approx(4_000_000.0)


def test_parse_binance_open_interest_uses_last_row() -> None:
    first = _binance_payload(supply="10", oi="100", oi_value="1000000")[0]
    second = _binance_payload(
        supply="20",
        oi="100",
        oi_value="2000000",
        timestamp=(_NOW + 3_600) * 1000,
    )[0]

    cap = parse_binance_open_interest([first, second], symbol="BTCUSDT")

    assert cap.circulating_supply == pytest.approx(20.0)
    assert cap.as_of == _NOW + 3_600


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"symbol": "BTCUSDT"},
        [1],
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": "0",
                "sumOpenInterestValue": "1",
                "CMCCirculatingSupply": "10",
                "timestamp": _NOW * 1000,
            }
        ],
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": "1",
                "sumOpenInterestValue": "1",
                "CMCCirculatingSupply": "0",
                "timestamp": _NOW * 1000,
            }
        ],
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": "bad",
                "sumOpenInterestValue": "1",
                "CMCCirculatingSupply": "10",
                "timestamp": _NOW * 1000,
            }
        ],
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": "1",
                "sumOpenInterestValue": "1",
                "CMCCirculatingSupply": "10",
            }
        ],
    ],
)
def test_parse_binance_open_interest_rejects_invalid_payload(payload: object) -> None:
    with pytest.raises(MarketCapError):
        parse_binance_open_interest(payload, symbol="BTCUSDT")


def test_fetch_binance_market_cap_requests_latest_open_interest() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_binance_payload())

    cap = fetch_binance_market_cap("BTCUSDT", client=_client(handler))

    assert cap.market_cap_usd == pytest.approx(880_000_000_000.0)
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == "/futures/data/openInterestHist"
    assert request.url.params["symbol"] == "BTCUSDT"
    assert request.url.params["period"] == "1h"
    assert request.url.params["limit"] == "1"


def test_fetch_binance_market_cap_wraps_http_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"code": -1000, "msg": "boom"})

    with pytest.raises(MarketCapError, match="500"):
        fetch_binance_market_cap("BTCUSDT", client=_client(handler))


def test_fetch_binance_market_cap_rejects_invalid_json() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    with pytest.raises(MarketCapError):
        fetch_binance_market_cap("BTCUSDT", client=_client(handler))


def test_fetch_binance_market_cap_notifies_rate_limit_observer() -> None:
    snapshots: list[RateLimitSnapshot] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"x-mbx-used-weight-1m": "11"},
            json=_binance_payload(),
        )

    set_rate_limit_observer(snapshots.append)
    try:
        fetch_binance_market_cap("BTCUSDT", client=_client(handler))
    finally:
        set_rate_limit_observer(None)

    assert snapshots == [RateLimitSnapshot(used_weight_1m=11, retry_after=None)]


# ---------------------------------------------------------------------------
# CoinGecko 兜底
# ---------------------------------------------------------------------------


def test_parse_coingecko_market_picks_largest_cap_and_derives_supply() -> None:
    payload: list[object] = [
        _cg_entry(coin_id="tiny", symbol="btc", market_cap=1_000.0, price=10.0),
        _cg_entry(
            coin_id="bitcoin",
            symbol="btc",
            market_cap=880_000_000_000.0,
            price=44_000.0,
            supply=None,
        ),
    ]

    cap = parse_coingecko_market(payload, symbol="BTCUSDT", as_of=_NOW)

    assert cap.symbol == "BTCUSDT"
    assert cap.market_cap_usd == pytest.approx(880_000_000_000.0)
    assert cap.price_usd == pytest.approx(44_000.0)
    assert cap.circulating_supply == pytest.approx(20_000_000.0)
    assert cap.source is MarketCapSource.COINGECKO
    assert cap.as_of == _NOW


@pytest.mark.parametrize(
    "payload",
    [
        [],
        [_cg_entry(symbol="eth")],
        [_cg_entry(market_cap=0.0)],
        [_cg_entry(price=0.0)],
        [{"symbol": "btc"}],
    ],
)
def test_parse_coingecko_market_rejects_missing_or_invalid(payload: object) -> None:
    with pytest.raises(MarketCapError):
        parse_coingecko_market(payload, symbol="BTCUSDT", as_of=_NOW)


def test_fetch_coingecko_market_cap_sends_demo_key_and_strips_prefix() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                _cg_entry(
                    coin_id="pepe",
                    symbol="pepe",
                    market_cap=1_500_000_000.0,
                    price=0.0035,
                    supply=420_000_000_000.0,
                )
            ],
        )

    cap = fetch_coingecko_market_cap(
        "1000PEPEUSDT",
        client=_client(handler),
        api_key="demo-key",
        now=_NOW,
    )

    assert cap.symbol == "1000PEPEUSDT"
    assert cap.market_cap_usd == pytest.approx(1_500_000_000.0)
    assert cap.source is MarketCapSource.COINGECKO
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == "/api/v3/coins/markets"
    assert request.url.params["vs_currency"] == "usd"
    assert request.url.params["symbols"] == "pepe"
    assert request.headers["x-cg-demo-api-key"] == "demo-key"


def test_fetch_coingecko_market_cap_reads_api_key_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(COINGECKO_API_KEY_ENV, "env-key")
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-cg-demo-api-key"))
        return httpx.Response(200, json=[_cg_entry()])

    fetch_coingecko_market_cap("BTCUSDT", client=_client(handler), now=_NOW)

    assert seen == ["env-key"]


def test_fetch_coingecko_market_cap_omits_header_without_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(COINGECKO_API_KEY_ENV, raising=False)
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-cg-demo-api-key"))
        return httpx.Response(200, json=[_cg_entry()])

    fetch_coingecko_market_cap("BTCUSDT", client=_client(handler), now=_NOW)

    assert seen == [None]


def test_fetch_coingecko_market_cap_retries_unstripped_symbol() -> None:
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        symbol = request.url.params["symbols"]
        queries.append(symbol)
        if symbol == "1000pepe":
            return httpx.Response(
                200,
                json=[
                    _cg_entry(
                        coin_id="1000pepe",
                        symbol="1000pepe",
                        market_cap=1_000_000.0,
                        price=0.1,
                        supply=10_000_000.0,
                    )
                ],
            )
        return httpx.Response(200, json=[])

    cap = fetch_coingecko_market_cap(
        "1000PEPEUSDT",
        client=_client(handler),
        api_key="",
        now=_NOW,
    )

    assert queries == ["pepe", "1000pepe"]
    assert cap.market_cap_usd == pytest.approx(1_000_000.0)


def test_fetch_coingecko_market_cap_raises_when_not_found() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with pytest.raises(MarketCapError):
        fetch_coingecko_market_cap(
            "UNKNOWNUSDT", client=_client(handler), api_key="", now=_NOW
        )


def test_resolve_market_cap_prefers_binance() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json=_binance_payload())

    cap = resolve_market_cap("BTCUSDT", client=_client(handler), api_key="k", now=_NOW)

    assert cap.source is MarketCapSource.BINANCE
    assert hosts == ["fapi.binance.com"]


def test_resolve_market_cap_falls_back_to_coingecko() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "fapi.binance.com":
            return httpx.Response(500, json={"msg": "down"})
        return httpx.Response(200, json=[_cg_entry()])

    cap = resolve_market_cap("BTCUSDT", client=_client(handler), api_key="k", now=_NOW)

    assert cap.source is MarketCapSource.COINGECKO
    assert cap.as_of == _NOW
    assert hosts == ["fapi.binance.com", "api.coingecko.com"]


def test_resolve_market_cap_raises_when_both_sources_fail() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"msg": "down"})

    with pytest.raises(MarketCapError, match="BTCUSDT"):
        resolve_market_cap("BTCUSDT", client=_client(handler), api_key="k", now=_NOW)


# ---------------------------------------------------------------------------
# 每日快照存储
# ---------------------------------------------------------------------------


def test_store_upsert_is_idempotent_and_roundtrips(tmp_path: Path) -> None:
    store = MarketCapStore(tmp_path)
    cap = _cap()

    store.upsert(cap, day=_DAY)
    store.upsert(cap, day=_DAY)

    frame = store.read("BTCUSDT")
    assert len(frame) == 1
    loaded = store.snapshot_for_day("BTCUSDT", _DAY)
    assert loaded is not None
    assert loaded.symbol == "BTCUSDT"
    assert loaded.market_cap_usd == pytest.approx(cap.market_cap_usd)
    assert loaded.price_usd == pytest.approx(cap.price_usd)
    assert loaded.circulating_supply == pytest.approx(cap.circulating_supply)
    assert loaded.source is MarketCapSource.BINANCE
    assert loaded.as_of == cap.as_of
    assert store.snapshot_for_day("BTCUSDT", _DAY + _STEP_DAY) is None
    latest = store.latest("BTCUSDT")
    assert latest is not None
    assert latest.as_of == cap.as_of


def test_store_replaces_same_day_and_isolates_symbols(tmp_path: Path) -> None:
    store = MarketCapStore(tmp_path)
    store.upsert(_cap(market_cap_usd=100.0), day=_DAY)
    store.upsert(
        _cap(market_cap_usd=200.0, as_of=_NOW + _STEP_DAY),
        day=_DAY + _STEP_DAY,
    )
    store.upsert(
        _cap(
            symbol="ETHUSDT",
            market_cap_usd=300.0,
            price_usd=10.0,
            circulating_supply=30.0,
        ),
        day=_DAY,
    )
    store.upsert(
        _cap(market_cap_usd=250.0, as_of=_NOW + _STEP_DAY + 60),
        day=_DAY + _STEP_DAY,
    )

    btc = store.read("BTCUSDT")
    eth = store.read("ETHUSDT")
    assert len(btc) == 2, "同一 UTC 日应覆盖而不是追加"
    assert len(eth) == 1, "不同标的必须隔离存储"
    day1 = store.snapshot_for_day("BTCUSDT", _DAY)
    day2 = store.snapshot_for_day("BTCUSDT", _DAY + _STEP_DAY)
    eth_day1 = store.snapshot_for_day("ETHUSDT", _DAY)
    assert day1 is not None and day1.market_cap_usd == pytest.approx(100.0)
    assert day2 is not None and day2.market_cap_usd == pytest.approx(250.0)
    assert eth_day1 is not None and eth_day1.market_cap_usd == pytest.approx(300.0)


def test_store_recovers_from_corrupt_file_and_ignores_missing(tmp_path: Path) -> None:
    store = MarketCapStore(tmp_path)

    assert len(store.read("BTCUSDT")) == 0
    assert store.snapshot_for_day("BTCUSDT", _DAY) is None
    assert store.latest("BTCUSDT") is None

    path = store.path("BTCUSDT")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not-a-parquet")

    assert len(store.read("BTCUSDT")) == 0
    assert store.latest("BTCUSDT") is None

    store.upsert(_cap(), day=_DAY)
    assert len(store.read("BTCUSDT")) == 1


@pytest.mark.parametrize("symbol", ["../BTCUSDT", "BTC/USDT", "BTC USDT", ""])
def test_store_rejects_invalid_symbol(tmp_path: Path, symbol: str) -> None:
    store = MarketCapStore(tmp_path)
    with pytest.raises(ValueError):
        store.path(symbol)


# ---------------------------------------------------------------------------
# 当日解析：内存 → 磁盘 → 主源 → 兜底
# ---------------------------------------------------------------------------


def _fresh_cache() -> TtlCache[tuple[str, int], MarketCap | None]:
    return TtlCache(ttl=300.0, max_entries=32)


@pytest.fixture()
def isolated_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> MarketCapStore:
    store = MarketCapStore(tmp_path)
    monkeypatch.setattr(market_cap, "_store", store)
    monkeypatch.setattr(market_cap, "_cache", _fresh_cache())
    return store


def test_current_market_cap_caches_within_day_and_persists_daily(
    isolated_store: MarketCapStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, int | None]] = []

    def fake_resolve(
        symbol: str, *, now: int | None = None
    ) -> MarketCap:
        calls.append((symbol, now))
        return _cap(symbol=symbol, as_of=now or _NOW)

    monkeypatch.setattr(market_cap, "resolve_market_cap", fake_resolve)

    first = current_market_cap("BTCUSDT", now=_NOW)
    assert first is not None
    assert first.market_cap_usd == pytest.approx(880_000_000_000.0)
    assert calls == [("BTCUSDT", _NOW)]
    assert len(isolated_store.read("BTCUSDT")) == 1

    again = current_market_cap("BTCUSDT", now=_NOW + 60)
    assert again is not None and again.as_of == _NOW
    assert calls == [("BTCUSDT", _NOW)], "同日命中内存缓存，不得重复拉取"

    monkeypatch.setattr(market_cap, "_cache", _fresh_cache())
    from_disk = current_market_cap("BTCUSDT", now=_NOW + 120)
    assert from_disk is not None and from_disk.as_of == _NOW
    assert calls == [("BTCUSDT", _NOW)], "重新加载后同日应命中磁盘快照"

    next_day = current_market_cap("BTCUSDT", now=_NOW + _STEP_DAY)
    assert next_day is not None and next_day.as_of == _NOW + _STEP_DAY
    assert calls == [("BTCUSDT", _NOW), ("BTCUSDT", _NOW + _STEP_DAY)]
    assert len(isolated_store.read("BTCUSDT")) == 2


def test_current_market_cap_caches_failure_and_retries_after_cache_reset(
    isolated_store: MarketCapStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    failing = {"value": True}

    def fake_resolve(symbol: str, *, now: int | None = None) -> MarketCap:
        calls.append(symbol)
        if failing["value"]:
            raise MarketCapError("upstream down")
        return _cap(symbol=symbol, as_of=_NOW)

    monkeypatch.setattr(market_cap, "resolve_market_cap", fake_resolve)

    assert current_market_cap("BTCUSDT", now=_NOW) is None
    assert current_market_cap("BTCUSDT", now=_NOW + 10) is None
    assert calls == ["BTCUSDT"], "失败结果在 TTL 内负缓存，避免每个 tick 重试上游"
    assert len(isolated_store.read("BTCUSDT")) == 0

    monkeypatch.setattr(market_cap, "_cache", _fresh_cache())
    failing["value"] = False
    recovered = current_market_cap("BTCUSDT", now=_NOW + 20)
    assert recovered is not None
    assert calls == ["BTCUSDT", "BTCUSDT"]


def test_current_market_cap_isolates_symbol_fetches(
    isolated_store: MarketCapStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_resolve(symbol: str, *, now: int | None = None) -> MarketCap:
        calls.append(symbol)
        if symbol == "ETHUSDT":
            raise MarketCapError("no supply")
        return _cap(symbol=symbol, as_of=_NOW)

    monkeypatch.setattr(market_cap, "resolve_market_cap", fake_resolve)

    btc = current_market_cap("BTCUSDT", now=_NOW)
    eth = current_market_cap("ETHUSDT", now=_NOW)

    assert btc is not None
    assert eth is None
    assert calls == ["BTCUSDT", "ETHUSDT"]
    assert len(isolated_store.read("BTCUSDT")) == 1
    assert len(isolated_store.read("ETHUSDT")) == 0


def test_current_market_cap_survives_store_write_failure(
    isolated_store: MarketCapStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_resolve(symbol: str, *, now: int | None = None) -> MarketCap:
        return _cap(symbol=symbol, as_of=_NOW)

    def broken_upsert(cap: MarketCap, *, day: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(market_cap, "resolve_market_cap", fake_resolve)
    monkeypatch.setattr(isolated_store, "upsert", broken_upsert)

    cap = current_market_cap("BTCUSDT", now=_NOW)

    assert cap is not None
    assert cap.market_cap_usd == pytest.approx(880_000_000_000.0)


# ---------------------------------------------------------------------------
# CoinGecko 历史市值回补
# ---------------------------------------------------------------------------


def test_fetch_coingecko_history_aggregates_last_point_per_utc_day() -> None:
    requests: list[httpx.Request] = []
    day2 = _DAY + _STEP_DAY
    day3 = _DAY + 2 * _STEP_DAY

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/v3/coins/markets":
            return httpx.Response(200, json=[_cg_entry()])
        assert request.url.path == "/api/v3/coins/bitcoin/market_chart/range"
        return httpx.Response(
            200,
            json={
                "market_caps": [
                    [(_DAY + 3_600) * 1000, 100.0],
                    [(_DAY + 7_200) * 1000, 110.0],
                    [(day2 + 3_600) * 1000, 120.0],
                    [(day3 + 3_600) * 1000, 130.0],
                ],
                "prices": [
                    [(_DAY + 3_600) * 1000, 10.0],
                    [(_DAY + 7_200) * 1000, 11.0],
                    [(day2 + 7_200) * 1000, 12.0],
                ],
            },
        )

    caps = fetch_coingecko_history(
        "BTCUSDT",
        start_sec=_DAY,
        end_sec=day3 + _STEP_DAY,
        client=_client(handler),
        api_key="demo",
    )

    assert len(caps) == 2, "第三日缺少价格点应跳过"
    first = caps[0]
    assert first.symbol == "BTCUSDT"
    assert first.market_cap_usd == pytest.approx(110.0)
    assert first.price_usd == pytest.approx(11.0)
    assert first.circulating_supply == pytest.approx(10.0)
    assert first.as_of == _DAY + 7_200
    assert first.source is MarketCapSource.COINGECKO
    second = caps[1]
    assert second.market_cap_usd == pytest.approx(120.0)
    assert second.price_usd == pytest.approx(12.0), "缺精确时间戳时回退到当日最后价格"
    assert second.circulating_supply == pytest.approx(10.0)
    assert second.as_of == day2 + 3_600
    range_request = requests[1]
    assert range_request.headers["x-cg-demo-api-key"] == "demo"
    assert range_request.url.params["vs_currency"] == "usd"
    assert range_request.url.params["from"] == str(_DAY)
    assert range_request.url.params["to"] == str(day3 + _STEP_DAY)


def test_fetch_coingecko_history_requires_coin_id() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with pytest.raises(MarketCapError):
        fetch_coingecko_history(
            "BTCUSDT",
            start_sec=_DAY,
            end_sec=_DAY + _STEP_DAY,
            client=_client(handler),
            api_key="",
        )


def test_backfill_market_cap_history_writes_daily_rows_and_is_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = MarketCapStore(tmp_path)
    calls: list[tuple[str, int, int]] = []
    caps = [
        _cap(
            market_cap_usd=100.0,
            price_usd=10.0,
            circulating_supply=10.0,
            source=MarketCapSource.COINGECKO,
            as_of=_DAY + 3_600,
        ),
        _cap(
            market_cap_usd=200.0,
            price_usd=20.0,
            circulating_supply=10.0,
            source=MarketCapSource.COINGECKO,
            as_of=_DAY + _STEP_DAY + 3_600,
        ),
    ]

    def fake_history(
        symbol: str,
        *,
        start_sec: int,
        end_sec: int,
        client: httpx.Client | None = None,
        api_key: str | None = None,
    ) -> list[MarketCap]:
        calls.append((symbol, start_sec, end_sec))
        return caps

    monkeypatch.setattr(market_cap, "fetch_coingecko_history", fake_history)

    written = backfill_market_cap_history(
        "BTCUSDT",
        days=2,
        end_sec=_DAY + 2 * _STEP_DAY,
        store=store,
    )
    assert written == 2
    assert calls == [("BTCUSDT", _DAY, _DAY + 2 * _STEP_DAY)]
    assert len(store.read("BTCUSDT")) == 2

    written_again = backfill_market_cap_history(
        "BTCUSDT",
        days=2,
        end_sec=_DAY + 2 * _STEP_DAY,
        store=store,
    )
    assert written_again == 2
    assert len(store.read("BTCUSDT")) == 2, "重复回补必须幂等覆盖同日行"
