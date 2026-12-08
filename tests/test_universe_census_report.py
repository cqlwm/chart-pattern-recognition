"""宇宙普查：类别汇总、缓存 join、年龄/流动性分桶与快照落盘。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from chart_pattern_recognition.derivatives.universe import (
    ContractInfo,
    ContractStatus,
    ContractType,
    Ticker24h,
    UnderlyingType,
    UniverseSnapshot,
)
from chart_pattern_recognition.evaluation.universe_census_report import (
    CacheCoverage,
    build_census,
    load_latest_snapshot,
    render_markdown,
    save_snapshot,
    scan_cache,
    write_report,
)

_DAY = 86_400_000
_NOW = 1_800_000_000_000


def _contract(
    symbol: str,
    *,
    base: str | None = None,
    underlying: UnderlyingType = UnderlyingType.COIN,
    contract_type: ContractType = ContractType.PERPETUAL,
    status: ContractStatus = ContractStatus.TRADING,
    onboard_ms: int | None = _NOW - 400 * _DAY,
) -> ContractInfo:
    return ContractInfo(
        symbol=symbol,
        base_asset=base or symbol.removesuffix("USDT"),
        quote_asset="USDT",
        margin_asset="USDT",
        underlying_type=underlying,
        underlying_sub_type="",
        contract_type=contract_type,
        status=status,
        onboard_ms=onboard_ms,
        delivery_ms=None,
        tick_size=0.01,
        step_size=0.001,
        min_notional=5.0,
    )


def _ticker(symbol: str, quote_volume: float, *, change: float = 1.0) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=100.0,
        change_pct=change,
        quote_volume=quote_volume,
        count=100,
        high=101.0,
        low=99.0,
    )


def _snapshot(
    contracts: tuple[ContractInfo, ...],
    tickers: tuple[Ticker24h, ...],
) -> UniverseSnapshot:
    return UniverseSnapshot(
        fetched_at="2026-12-07T12:00:00+00:00",
        contracts=contracts,
        tickers=tickers,
        raw_exchange_info={"symbols": []},
        raw_tickers=[],
    )


def _two_pepe_census():
    contracts = (
        _contract("BTCUSDT"),
        _contract("PEPEUSDT", base="PEPE", onboard_ms=_NOW - 30 * _DAY),
        _contract("1000PEPEUSDT", base="PEPE", onboard_ms=_NOW - 700 * _DAY),
        _contract(
            "TSLAUSDT",
            underlying=UnderlyingType.EQUITY,
            contract_type=ContractType.TRADIFI_PERPETUAL,
            onboard_ms=_NOW - 200 * _DAY,
        ),
        _contract("OLDUSDT", status=ContractStatus.SETTLING),
    )
    tickers = (
        _ticker("BTCUSDT", 50_000_000.0),
        _ticker("PEPEUSDT", 500_000.0),
        _ticker("1000PEPEUSDT", 2_000_000.0),
        _ticker("TSLAUSDT", 20_000_000.0),
    )
    coverage = {
        "BTCUSDT": CacheCoverage(
            symbol="BTCUSDT",
            intervals=("1h",),
            bars=1000,
            first_s=1_700_000_000,
            last_s=1_790_000_000,
        )
    }
    return build_census(_snapshot(contracts, tickers), coverage, now_ms=_NOW)


def test_census_counts_status_and_contract_types() -> None:
    census = _two_pepe_census()

    assert census.status_counts == {
        ContractStatus.TRADING.value: 4,
        ContractStatus.SETTLING.value: 1,
    }
    assert census.contract_type_counts == {
        ContractType.PERPETUAL.value: 4,
        ContractType.TRADIFI_PERPETUAL.value: 1,
    }
    assert len(census.rows) == 5, "SETTLING 也要留在明细里"


def test_trading_pool_excludes_non_trading() -> None:
    census = _two_pepe_census()
    trading = [row for row in census.rows if row.contract.is_trading]

    assert {row.contract.symbol for row in trading} == {
        "BTCUSDT",
        "PEPEUSDT",
        "1000PEPEUSDT",
        "TSLAUSDT",
    }


def test_unique_base_assets_are_deduped() -> None:
    census = _two_pepe_census()
    coin = next(
        item for item in census.by_type if item.underlying_type is UnderlyingType.COIN
    )

    assert coin.contracts == 4, "COIN 含 3 个 TRADING + 1 个 SETTLING"
    assert coin.trading == 3
    assert coin.unique_bases == 2, "PEPE 与 1000PEPE 同一 base，只算一个"


def test_cache_join_and_interval_counts() -> None:
    census = _two_pepe_census()

    assert census.cached_symbols == 1
    assert census.cached_by_interval == {"1h": 1}
    btc = next(row for row in census.rows if row.contract.symbol == "BTCUSDT")
    assert btc.coverage is not None
    assert btc.coverage.bars == 1000


def test_age_buckets_use_onboard_date() -> None:
    census = _two_pepe_census()

    assert census.age_buckets == {
        "<90d": 1,
        "90-365d": 1,
        "1-2y": 2,
        "2-5y": 0,
        ">5y": 0,
        "unknown": 0,
    }


def test_liquidity_buckets() -> None:
    census = _two_pepe_census()

    assert census.liquidity_buckets == {
        "<1M": 1,
        "1-10M": 1,
        ">=10M": 2,
        "no_ticker": 0,
    }


def test_uncached_liquid_is_sorted_and_capped() -> None:
    census = _two_pepe_census()

    assert [row.contract.symbol for row in census.uncached_liquid] == [
        "TSLAUSDT",
        "1000PEPEUSDT",
    ]


def test_render_markdown_marks_survivor_bias_and_sections() -> None:
    text = render_markdown(_two_pepe_census())

    assert "宇宙普查" in text
    assert "当前快照" in text
    assert "survivor-conditional" in text
    assert "SETTLING" in text
    assert "未缓存" in text
    assert "点差" in text, "必须写明 24hr 没有 bid/ask"


def test_write_report_creates_json(tmp_path: Path) -> None:
    path = write_report(_two_pepe_census(), tmp_path)

    payload = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert payload["schema"] == "universe-census-v1"
    assert payload["summary"]["trading"] == 4
    assert len(payload["rows"]) == 5


def test_scan_cache_reads_parquet_and_skips_missing(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "time": [1_700_000_000, 1_700_003_600],
            "open": [1.0, 2.0],
            "high": [1.0, 2.0],
            "low": [1.0, 2.0],
            "close": [1.0, 2.0],
            "volume": [1.0, 1.0],
        }
    )
    frame.to_parquet(tmp_path / "BTCUSDT_1h.parquet", index=False)

    coverage = scan_cache(("BTCUSDT", "ETHUSDT"), cache_dir=tmp_path)

    assert set(coverage) == {"BTCUSDT"}
    assert coverage["BTCUSDT"].bars == 2
    assert coverage["BTCUSDT"].first_s == 1_700_000_000
    assert coverage["BTCUSDT"].last_s == 1_700_003_600


def test_save_and_load_snapshot_round_trip(tmp_path: Path) -> None:
    snapshot = _snapshot(
        (_contract("BTCUSDT"),),
        (_ticker("BTCUSDT", 1_000_000.0),),
    )
    snapshot = UniverseSnapshot(
        fetched_at=snapshot.fetched_at,
        contracts=snapshot.contracts,
        tickers=snapshot.tickers,
        raw_exchange_info={
            "symbols": [
                {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT"}
            ]
        },
        raw_tickers=[
            {
                "symbol": "BTCUSDT",
                "lastPrice": "100.0",
                "quoteVolume": "1000",
                "count": 1,
                "highPrice": "101.0",
                "lowPrice": "99.0",
            }
        ],
    )

    directory = save_snapshot(snapshot, tmp_path)
    loaded = load_latest_snapshot(tmp_path)

    assert directory.exists()
    assert loaded.fetched_at == snapshot.fetched_at
    assert loaded.raw_exchange_info == snapshot.raw_exchange_info
    assert loaded.raw_tickers == snapshot.raw_tickers
