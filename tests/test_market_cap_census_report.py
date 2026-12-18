"""低市值池子普查报告（`evaluation/market_cap_census_report.py`）单元测试。

所有输入在内存构造或落 `tmp_path`；不触网、不读写仓库 `.data/`。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from chart_pattern_recognition.derivatives.universe import (
    BookTicker,
    ContractInfo,
    ContractStatus,
    ContractType,
    Ticker24h,
    UnderlyingType,
    UniverseError,
    UniverseSnapshot,
)
from chart_pattern_recognition.evaluation import market_cap_census_report as report
from chart_pattern_recognition.evaluation.market_cap_census_report import (
    AtrSnapshot,
    build_census,
    cost_to_risk,
    main,
    market_cap_bucket,
    render_markdown,
    round_trip_cost_bp,
    scan_atr,
    write_report,
)
from chart_pattern_recognition.market.market_cap import (
    MarketCap,
    MarketCapSource,
    MarketCapStore,
    utc_day_start,
)

_DAY_MS = 86_400_000
_NOW_S = 1_797_584_400
_NOW_MS = _NOW_S * 1000


def _contract(
    symbol: str,
    *,
    base: str | None = None,
    quote: str = "USDT",
    underlying: UnderlyingType = UnderlyingType.COIN,
    contract_type: ContractType = ContractType.PERPETUAL,
    status: ContractStatus = ContractStatus.TRADING,
    age_days: float | None = 400.0,
) -> ContractInfo:
    return ContractInfo(
        symbol=symbol,
        base_asset=base or symbol.removesuffix("USDT"),
        quote_asset=quote,
        margin_asset=quote,
        underlying_type=underlying,
        underlying_sub_type="",
        contract_type=contract_type,
        status=status,
        onboard_ms=None
        if age_days is None
        else _NOW_MS - int(age_days * _DAY_MS),
        delivery_ms=None,
        tick_size=0.01,
        step_size=0.001,
        min_notional=5.0,
    )


def _ticker(symbol: str, quote_volume: float) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=100.0,
        change_pct=1.0,
        quote_volume=quote_volume,
        count=100,
        high=105.0,
        low=95.0,
    )


def _quote(symbol: str, spread_bp_value: float, *, mid: float = 100.0) -> BookTicker:
    half = mid * spread_bp_value / 10_000.0 / 2.0
    return BookTicker(symbol=symbol, bid=mid - half, ask=mid + half, time=_NOW_MS)


def _cap(symbol: str, market_cap_usd: float) -> MarketCap:
    return MarketCap(
        symbol=symbol,
        market_cap_usd=market_cap_usd,
        price_usd=market_cap_usd / 20_000_000.0,
        circulating_supply=20_000_000.0,
        source=MarketCapSource.BINANCE,
        as_of=_NOW_S,
    )


def _snapshot(
    contracts: tuple[ContractInfo, ...],
    tickers: tuple[Ticker24h, ...],
) -> UniverseSnapshot:
    return UniverseSnapshot(
        fetched_at="2026-12-18T00:00:00+00:00",
        contracts=contracts,
        tickers=tickers,
        raw_exchange_info={"symbols": []},
        raw_tickers=[],
    )


def _write_ohlcv(
    path: Path,
    bars: int,
    *,
    high: float = 11.0,
    low: float = 9.0,
    close: float = 10.0,
) -> None:
    frame = pd.DataFrame(
        {
            "time": [1_700_000_000 + index * 3600 for index in range(bars)],
            "open": [close] * bars,
            "high": [high] * bars,
            "low": [low] * bars,
            "close": [close] * bars,
            "volume": [1.0] * bars,
        }
    )
    frame.to_parquet(path, index=False)


# ---------------------------------------------------------------------------
# 分桶与成本口径
# ---------------------------------------------------------------------------


def test_market_cap_bucket_boundaries() -> None:
    assert market_cap_bucket(None) == "unknown"
    assert market_cap_bucket(float("nan")) == "unknown"
    assert market_cap_bucket(0.0) == "unknown"
    assert market_cap_bucket(49_999_999.0) == "< $50M"
    assert market_cap_bucket(50_000_000.0) == "$50–200M"
    assert market_cap_bucket(199_999_999.0) == "$50–200M"
    assert market_cap_bucket(200_000_000.0) == "$200–500M"
    assert market_cap_bucket(500_000_000.0) == "$500M–1B"
    assert market_cap_bucket(999_999_999.0) == "$500M–1B"
    assert market_cap_bucket(1_000_000_000.0) == "≥ $1B"


def test_cost_helpers_compute_roundtrip_and_cost_to_risk() -> None:
    assert round_trip_cost_bp(2.0) == pytest.approx(12.0)
    assert round_trip_cost_bp(10.0) == pytest.approx(20.0)
    assert cost_to_risk(20.0, 8.0) == pytest.approx(0.025)
    assert cost_to_risk(12.0, 4.0) == pytest.approx(0.03)
    with pytest.raises(ValueError):
        cost_to_risk(10.0, 0.0)


# ---------------------------------------------------------------------------
# 本地 ATR 扫描
# ---------------------------------------------------------------------------


def test_scan_atr_prefers_4h_and_falls_back_to_1h(tmp_path: Path) -> None:
    _write_ohlcv(tmp_path / "AAAAUSDT_4h.parquet", 20)
    _write_ohlcv(
        tmp_path / "AAAAUSDT_1h.parquet", 20, high=10.5, low=9.5
    )
    _write_ohlcv(
        tmp_path / "BBBBUSDT_1h.parquet", 20, high=10.5, low=9.5
    )
    _write_ohlcv(tmp_path / "CCCCUSDT_4h.parquet", 10)
    _write_ohlcv(
        tmp_path / "CCCCUSDT_1h.parquet", 20, high=10.5, low=9.5
    )
    (tmp_path / "DDDDUSDT_4h.parquet").write_bytes(b"not-parquet")

    result = scan_atr(
        ("AAAAUSDT", "BBBBUSDT", "CCCCUSDT", "DDDDUSDT", "MISSINGUSDT"),
        cache_dir=tmp_path,
    )

    assert set(result) == {"AAAAUSDT", "BBBBUSDT", "CCCCUSDT"}
    aaaa = result["AAAAUSDT"]
    assert aaaa.interval == "4h"
    assert aaaa.bars == 20
    assert aaaa.atr_pct == pytest.approx(20.0)
    bbbb = result["BBBBUSDT"]
    assert bbbb.interval == "1h"
    assert bbbb.atr_pct == pytest.approx(10.0)
    cccc = result["CCCCUSDT"]
    assert cccc.interval == "1h"
    assert cccc.atr_pct == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# 普查汇总
# ---------------------------------------------------------------------------


def _sample_census() -> report.MarketCapCensus:
    contracts = (
        _contract("BTCUSDT", age_days=400.0),
        _contract("BIG2USDT", age_days=200.0),
        _contract("LOWUSDT", age_days=100.0),
        _contract("NOCAPUSDT", age_days=100.0),
        _contract("NOATRUSDT", age_days=90.0),
        _contract("ETHUSDT", status=ContractStatus.SETTLING),
        _contract(
            "TSLAUSDT",
            underlying=UnderlyingType.EQUITY,
            contract_type=ContractType.TRADIFI_PERPETUAL,
        ),
        _contract("BTCUSDC", quote="USDC"),
        _contract(
            "QTRUSDT", contract_type=ContractType.CURRENT_QUARTER
        ),
        _contract("PENDUSDT", status=ContractStatus.PENDING_TRADING),
    )
    tickers = (
        _ticker("BTCUSDT", 50_000_000.0),
        _ticker("BIG2USDT", 100_000_000.0),
        _ticker("LOWUSDT", 3_000_000.0),
        _ticker("NOCAPUSDT", 500_000.0),
        _ticker("NOATRUSDT", 4_000_000.0),
    )
    quotes = (
        _quote("BTCUSDT", 2.0),
        _quote("BIG2USDT", 20.0),
        _quote("LOWUSDT", 10.0),
        _quote("NOCAPUSDT", 50.0),
        _quote("NOATRUSDT", 5.0),
    )
    caps = {
        "BTCUSDT": _cap("BTCUSDT", 900_000_000_000.0),
        "BIG2USDT": _cap("BIG2USDT", 2_000_000_000.0),
        "LOWUSDT": _cap("LOWUSDT", 120_000_000.0),
        "NOATRUSDT": _cap("NOATRUSDT", 300_000_000.0),
    }
    atr = {
        "BTCUSDT": AtrSnapshot(interval="4h", bars=500, atr_pct=4.0),
        "BIG2USDT": AtrSnapshot(interval="4h", bars=500, atr_pct=5.0),
        "LOWUSDT": AtrSnapshot(interval="4h", bars=500, atr_pct=8.0),
        "NOCAPUSDT": AtrSnapshot(interval="1h", bars=300, atr_pct=2.0),
    }
    return build_census(
        contracts,
        tickers,
        quotes,
        caps,
        atr,
        now_ms=_NOW_MS,
        fetched_at="2026-12-18T00:00:00+00:00",
    )


def test_build_census_filters_population_and_computes_metrics() -> None:
    census = _sample_census()

    assert census.universe == 5, "仅 TRADING/COIN/PERPETUAL/USDT 进入普查"
    assert [row.contract.symbol for row in census.rows] == [
        "BTCUSDT",
        "BIG2USDT",
        "LOWUSDT",
        "NOCAPUSDT",
        "NOATRUSDT",
    ]
    by_symbol = {row.contract.symbol: row for row in census.rows}

    btc = by_symbol["BTCUSDT"]
    assert btc.spread_bp == pytest.approx(2.0)
    assert btc.cost_bp == pytest.approx(12.0)
    assert btc.cost_r == pytest.approx(0.03)
    assert btc.cap_bucket == "≥ $1B"
    assert btc.age_days == pytest.approx(400.0)
    assert btc.market_cap_source is MarketCapSource.BINANCE

    low = by_symbol["LOWUSDT"]
    assert low.cost_bp == pytest.approx(20.0)
    assert low.cost_r == pytest.approx(0.025)
    assert low.cap_bucket == "$50–200M"

    nocap = by_symbol["NOCAPUSDT"]
    assert nocap.market_cap_usd is None
    assert nocap.circulating_supply is None
    assert nocap.cap_bucket == "unknown"
    assert nocap.cost_r == pytest.approx(0.3)
    assert nocap.atr_interval == "1h"

    noatr = by_symbol["NOATRUSDT"]
    assert noatr.cost_bp == pytest.approx(15.0)
    assert noatr.cost_r is None
    assert noatr.atr_pct is None
    assert noatr.cap_bucket == "$200–500M"

    assert census.cap_coverage == 4
    assert tuple(row.contract.symbol for row in census.unknown_caps) == (
        "NOCAPUSDT",
    )
    assert census.spread_coverage == 5
    assert census.atr_4h == 3
    assert census.atr_1h == 1


def test_layer_summaries_group_by_market_cap_bucket() -> None:
    census = _sample_census()
    layers = {layer.label: layer for layer in census.layers}

    assert list(layers) == [
        "< $50M",
        "$50–200M",
        "$200–500M",
        "$500M–1B",
        "≥ $1B",
        "unknown",
    ]
    assert layers["< $50M"].count == 0
    assert layers["< $50M"].median_age_days is None

    low = layers["$50–200M"]
    assert low.count == 1
    assert low.with_spread == 1
    assert low.with_atr == 1
    assert low.with_4h_atr == 1
    assert low.median_age_days == pytest.approx(100.0)
    assert low.median_quote_volume == pytest.approx(3_000_000.0)
    assert low.median_spread_bp == pytest.approx(10.0)
    assert low.median_atr_pct == pytest.approx(8.0)
    assert low.median_cost_r == pytest.approx(0.025)
    assert low.cost_r_buckets == {
        "<0.05R": 1,
        "0.05–0.10R": 0,
        "0.10–0.15R": 0,
        "≥0.15R": 0,
    }

    midlow = layers["$200–500M"]
    assert midlow.count == 1
    assert midlow.with_atr == 0
    assert midlow.median_atr_pct is None
    assert midlow.median_cost_r is None
    assert all(count == 0 for count in midlow.cost_r_buckets.values())

    big = layers["≥ $1B"]
    assert big.count == 2
    assert big.with_4h_atr == 2
    assert big.median_age_days == pytest.approx(300.0)
    assert big.median_quote_volume == pytest.approx(75_000_000.0)
    assert big.median_spread_bp == pytest.approx(11.0)
    assert big.median_atr_pct == pytest.approx(4.5)
    assert big.median_cost_r == pytest.approx(0.045)
    assert big.cost_r_buckets == {
        "<0.05R": 1,
        "0.05–0.10R": 1,
        "0.10–0.15R": 0,
        "≥0.15R": 0,
    }

    unknown = layers["unknown"]
    assert unknown.count == 1
    assert unknown.median_cost_r == pytest.approx(0.3)
    assert unknown.cost_r_buckets["≥0.15R"] == 1


def test_build_census_handles_missing_market_data() -> None:
    contracts = (_contract("SPARSEUSDT"),)

    census = build_census(
        contracts,
        (),
        (),
        {},
        {},
        now_ms=_NOW_MS,
        fetched_at="2026-12-18T00:00:00+00:00",
    )

    row = census.rows[0]
    assert row.ticker is None
    assert row.spread_bp is None
    assert row.cost_bp is None
    assert row.cost_r is None
    assert row.cap_bucket == "unknown"
    assert census.cap_coverage == 0
    assert census.unknown_caps == (row,)
    assert census.spread_coverage == 0
    assert census.atr_4h == 0
    assert census.atr_1h == 0
    unknown = census.layers[-1]
    assert unknown.label == "unknown"
    assert unknown.count == 1
    assert unknown.median_age_days == pytest.approx(400.0)
    assert unknown.median_quote_volume is None
    assert unknown.median_spread_bp is None
    assert unknown.median_atr_pct is None
    assert unknown.median_cost_r is None
    assert all(count == 0 for count in unknown.cost_r_buckets.values())


# ---------------------------------------------------------------------------
# 渲染与落盘
# ---------------------------------------------------------------------------


def test_render_markdown_states_scope_and_warnings() -> None:
    census = _sample_census()

    markdown = render_markdown(census)

    assert "低市值池子普查" in markdown
    assert "survivor-conditional" in markdown
    assert "不选币" in markdown
    assert "market-cap-census-v1" in markdown
    assert "< $50M" in markdown
    assert "$50–200M" in markdown
    assert "≥ $1B" in markdown
    assert "unknown" in markdown
    assert "NOCAPUSDT" in markdown
    assert "成本/R" in markdown


def test_write_report_writes_markdown_and_json(tmp_path: Path) -> None:
    census = _sample_census()

    path = write_report(census, tmp_path)

    assert path == tmp_path / "MARKET_CAP_CENSUS.md"
    assert path.exists()
    payload = cast(
        dict[str, object],
        json.loads((tmp_path / "MARKET_CAP_CENSUS.json").read_text("utf-8")),
    )
    assert payload["schema"] == "market-cap-census-v1"
    assert payload["universe"] == 5
    summary = cast(dict[str, object], payload["summary"])
    assert summary["cap_coverage"] == 4
    assert summary["spread_coverage"] == 5
    assert summary["atr_4h"] == 3
    assert summary["atr_1h"] == 1
    layers = cast(list[object], payload["layers"])
    assert len(layers) == 6
    rows = cast(list[object], payload["rows"])
    assert len(rows) == 5
    first = cast(dict[str, object], rows[0])
    assert first["symbol"] == "BTCUSDT"
    assert first["cap_bucket"] == "≥ $1B"


# ---------------------------------------------------------------------------
# main：离线复用缓存 / 在线补拉缺失市值
# ---------------------------------------------------------------------------


def _patch_loader(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: UniverseSnapshot,
    quotes: tuple[BookTicker, ...] = (),
) -> None:
    def fake_loader(
        pool_dir: Path = Path(".data/universe/pools"),
        snapshot_dir: Path = Path(".data/universe/snapshots"),
    ) -> tuple[UniverseSnapshot, tuple[BookTicker, ...]]:
        return snapshot, quotes

    monkeypatch.setattr(report, "load_census_snapshot", fake_loader)


def test_main_offline_uses_cached_market_caps_without_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot(
        (_contract("BTCUSDT"), _contract("LOWUSDT")),
        (_ticker("BTCUSDT", 50_000_000.0), _ticker("LOWUSDT", 3_000_000.0)),
    )
    _patch_loader(monkeypatch, snapshot, (_quote("BTCUSDT", 2.0),))
    cap_store = MarketCapStore(tmp_path / "caps")
    cap_store.upsert(
        _cap("BTCUSDT", 900_000_000_000.0),
        day=utc_day_start(_NOW_S),
    )

    def fail_fetch(symbol: str, *, now: int | None = None) -> MarketCap | None:
        raise AssertionError(f"offline 模式不得拉取市值：{symbol}")

    monkeypatch.setattr(report, "current_market_cap", fail_fetch)

    path = main(
        fetch_market_cap=False,
        pool_dir=tmp_path / "pools",
        snapshot_dir=tmp_path / "snapshots",
        kline_dir=tmp_path / "klines",
        market_cap_dir=tmp_path / "caps",
        output_dir=tmp_path / "out",
        now_ms=_NOW_MS,
    )

    assert path == tmp_path / "out" / "MARKET_CAP_CENSUS.md"
    payload = cast(
        dict[str, object],
        json.loads(path.with_suffix(".json").read_text("utf-8")),
    )
    rows = cast(list[object], payload["rows"])
    by_symbol = {
        str(cast(dict[str, object], row)["symbol"]): cast(
            dict[str, object], row
        )
        for row in rows
    }
    assert by_symbol["BTCUSDT"]["market_cap_usd"] == pytest.approx(
        900_000_000_000.0
    )
    assert by_symbol["LOWUSDT"]["market_cap_usd"] is None
    summary = cast(dict[str, object], payload["summary"])
    assert summary["cap_coverage"] == 1


def test_main_fetches_missing_caps_with_delay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot(
        (
            _contract("BTCUSDT"),
            _contract("LOWUSDT"),
            _contract("MIDUSDT"),
        ),
        (
            _ticker("BTCUSDT", 50_000_000.0),
            _ticker("LOWUSDT", 3_000_000.0),
            _ticker("MIDUSDT", 8_000_000.0),
        ),
    )
    _patch_loader(monkeypatch, snapshot)
    cap_store = MarketCapStore(tmp_path / "caps")
    cap_store.upsert(
        _cap("BTCUSDT", 900_000_000_000.0),
        day=utc_day_start(_NOW_S),
    )
    calls: list[str] = []

    def fake_fetch(symbol: str, *, now: int | None = None) -> MarketCap | None:
        calls.append(symbol)
        return _cap(symbol, 120_000_000.0)

    monkeypatch.setattr(report, "current_market_cap", fake_fetch)
    sleeps: list[float] = []

    main(
        fetch_market_cap=True,
        delay_s=0.1,
        pool_dir=tmp_path / "pools",
        snapshot_dir=tmp_path / "snapshots",
        kline_dir=tmp_path / "klines",
        market_cap_dir=tmp_path / "caps",
        output_dir=tmp_path / "out",
        now_ms=_NOW_MS,
        sleep=sleeps.append,
    )

    assert calls == ["LOWUSDT", "MIDUSDT"], "已缓存品种不得重复拉取"
    assert sleeps == [0.1], "只在请求之间 sleep，首次请求不等待"
    payload = cast(
        dict[str, object],
        json.loads(
            (tmp_path / "out" / "MARKET_CAP_CENSUS.json").read_text("utf-8")
        ),
    )
    summary = cast(dict[str, object], payload["summary"])
    assert summary["cap_coverage"] == 3


def test_load_census_snapshot_falls_back_to_universe_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot((), ())

    def fail_pool(
        directory: Path = Path(".data/universe/pools"),
    ) -> tuple[UniverseSnapshot, tuple[BookTicker, ...]]:
        raise UniverseError("缺少盘口快照")

    def fake_latest(
        directory: Path = Path(".data/universe/snapshots"),
    ) -> UniverseSnapshot:
        return snapshot

    monkeypatch.setattr(report, "load_pool_snapshot", fail_pool)
    monkeypatch.setattr(report, "load_latest_snapshot", fake_latest)

    loaded, quotes = report.load_census_snapshot()

    assert loaded is snapshot
    assert quotes == ()
