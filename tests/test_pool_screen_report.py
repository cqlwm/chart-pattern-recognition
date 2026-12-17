"""标的池筛选报告（`evaluation/pool_screen_report.py`）的单元测试。

报告只统计事实，因此测试重点是：漏斗计数、分档边界、容量换算、
与旧口径的重叠度，以及空池子不炸。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.derivatives.liquidity_screen import (
    RejectReason,
    ScreenSpec,
)
from chart_pattern_recognition.derivatives.universe import (
    BookTicker,
    ContractInfo,
    ContractStatus,
    ContractType,
    Ticker24h,
    UnderlyingType,
    UniverseSnapshot,
)
from chart_pattern_recognition.evaluation.pool_screen_report import (
    PoolReport,
    build_report,
    load_pool_snapshot,
    render_markdown,
    save_pool_snapshot,
    write_report,
)

NOW_MS = 1_766_000_000_000
DAY_MS = 86_400_000
FETCHED_AT = "2026-12-16T00:00:00+00:00"
OPEN_SPEC = ScreenSpec(exclude_top_n=0)

_RAW_EXCHANGE_INFO: object = {
    "symbols": [
        {
            "symbol": "AAAUSDT",
            "baseAsset": "AAA",
            "quoteAsset": "USDT",
            "marginAsset": "USDT",
            "underlyingType": "COIN",
            "underlyingSubType": ["COIN"],
            "contractType": "PERPETUAL",
            "status": "TRADING",
            "onboardDate": NOW_MS - 365 * DAY_MS,
            "filters": [],
        }
    ]
}

_RAW_TICKERS: object = [
    {
        "symbol": "AAAUSDT",
        "lastPrice": "1.0",
        "priceChangePercent": "0.0",
        "quoteVolume": "5000000",
        "count": "20000",
        "highPrice": "1.05",
        "lowPrice": "0.95",
    }
]


def _contract(
    symbol: str,
    *,
    status: ContractStatus = ContractStatus.TRADING,
    age_days: float = 365.0,
) -> ContractInfo:
    return ContractInfo(
        symbol=symbol,
        base_asset=symbol.removesuffix("USDT"),
        quote_asset="USDT",
        margin_asset="USDT",
        underlying_type=UnderlyingType.COIN,
        underlying_sub_type="",
        contract_type=ContractType.PERPETUAL,
        status=status,
        onboard_ms=NOW_MS - int(age_days * DAY_MS),
        delivery_ms=None,
        tick_size=0.01,
        step_size=0.001,
        min_notional=5.0,
    )


def _ticker(symbol: str, volume: float) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=1.0,
        change_pct=0.0,
        quote_volume=volume,
        count=20_000,
        high=1.05,
        low=0.95,
    )


def _quote(symbol: str, spread: float = 5.0) -> BookTicker:
    half = spread / 2.0 / 10_000.0
    return BookTicker(symbol=symbol, bid=1.0 - half, ask=1.0 + half, time=NOW_MS)


def _report(
    contracts: list[ContractInfo],
    tickers: list[Ticker24h],
    quotes: list[BookTicker],
    *,
    spec: ScreenSpec = OPEN_SPEC,
    legacy_size: int = 100,
) -> PoolReport:
    return build_report(
        contracts,
        tickers,
        quotes,
        spec=spec,
        now_ms=NOW_MS,
        fetched_at=FETCHED_AT,
        legacy_size=legacy_size,
    )


# ---------- 漏斗 ----------


def test_funnel_reports_each_gate_once() -> None:
    report = _report(
        [
            _contract("AAAUSDT", status=ContractStatus.SETTLING),
            _contract("BBBUSDT"),
            _contract("CCCUSDT"),
        ],
        [
            _ticker("AAAUSDT", 5_000_000.0),
            _ticker("BBBUSDT", 1_000.0),
            _ticker("CCCUSDT", 5_000_000.0),
        ],
        [_quote("AAAUSDT"), _quote("BBBUSDT"), _quote("CCCUSDT")],
    )

    steps = {step.reason: step for step in report.funnel}
    assert steps[RejectReason.NOT_TRADING].rejected == 1
    assert steps[RejectReason.NOT_TRADING].remaining == 2
    assert steps[RejectReason.VOLUME_TOO_LOW].rejected == 1
    assert steps[RejectReason.VOLUME_TOO_LOW].remaining == 1


def test_funnel_totals_match_rejection_count() -> None:
    report = _report(
        [_contract("AAAUSDT"), _contract("BBBUSDT")],
        [_ticker("AAAUSDT", 1_000.0), _ticker("BBBUSDT", 1_000.0)],
        [_quote("AAAUSDT"), _quote("BBBUSDT")],
    )

    assert sum(step.rejected for step in report.funnel) == len(report.rejected)


# ---------- 分档 ----------


def test_volume_buckets_split_at_edges() -> None:
    symbols = ["A1USDT", "B1USDT", "C1USDT", "D1USDT"]
    volumes = [1_500_000.0, 5_000_000.0, 20_000_000.0, 60_000_000.0]
    report = _report(
        [_contract(symbol) for symbol in symbols],
        [_ticker(symbol, volume) for symbol, volume in zip(symbols, volumes, strict=True)],
        [_quote(symbol) for symbol in symbols],
    )

    counts = {bucket.label: bucket.count for bucket in report.volume_buckets}
    assert counts["< $2M"] == 1
    assert counts["$2–10M"] == 1
    assert counts["$10–50M"] == 1
    assert counts["≥ $50M"] == 1


def test_volume_bucket_at_edge_goes_to_upper_bucket() -> None:
    report = _report(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 2_000_000.0)],
        [_quote("AAAUSDT")],
    )

    counts = {bucket.label: bucket.count for bucket in report.volume_buckets}
    assert counts["< $2M"] == 0
    assert counts["$2–10M"] == 1


def test_selected_buckets_respect_quota() -> None:
    """最终名单必须体现分档配额，而不是按成交额取前 N。"""
    items: list[ContractInfo] = []
    for index in range(20):
        items.append(_contract(f"LOW{index}USDT"))
    for index in range(60):
        items.append(_contract(f"MID{index}USDT"))
    for index in range(50):
        items.append(_contract(f"HIGH{index}USDT"))
    for index in range(15):
        items.append(_contract(f"TOP{index}USDT"))

    volumes = (
        [1_500_000.0 - index * 1_000 for index in range(20)]
        + [5_000_000.0 + index * 1_000 for index in range(60)]
        + [20_000_000.0 + index * 1_000 for index in range(50)]
        + [60_000_000.0 + index * 1_000 for index in range(15)]
    )
    report = _report(
        items,
        [
            _ticker(contract.symbol, volume)
            for contract, volume in zip(items, volumes, strict=True)
        ],
        [_quote(contract.symbol) for contract in items],
        spec=ScreenSpec(exclude_top_n=0, max_results=100),
    )

    counts = {
        bucket.label: bucket.count for bucket in report.selected_buckets
    }
    assert counts["< $2M"] == 10
    assert counts["$2–10M"] == 42
    assert counts["$10–50M"] == 40
    assert counts["≥ $50M"] == 8


# ---------- 容量 ----------


def test_capacity_scales_with_participation() -> None:
    """容量 = 中位成交额 × 12 × 参与率；参与率翻十倍，容量翻十倍。"""
    report = _report(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )

    assert report.capacity_low is not None
    assert report.capacity_high is not None
    assert report.capacity_low == pytest.approx(5_000_000.0 * 12 * 0.001)
    assert report.capacity_mid == pytest.approx(5_000_000.0 * 12 * 0.005)
    assert report.capacity_high == pytest.approx(5_000_000.0 * 12 * 0.010)
    assert report.capacity_high == pytest.approx(report.capacity_low * 10.0)


def test_capacity_uses_median_not_mean() -> None:
    report = _report(
        [_contract("AAAUSDT"), _contract("BBBUSDT"), _contract("CCCUSDT")],
        [
            _ticker("AAAUSDT", 1_000_000.0),
            _ticker("BBBUSDT", 2_000_000.0),
            _ticker("CCCUSDT", 900_000_000.0),
        ],
        [_quote("AAAUSDT"), _quote("BBBUSDT"), _quote("CCCUSDT")],
    )

    assert report.capacity_mid == pytest.approx(2_000_000.0 * 12 * 0.005)


# ---------- 重叠度 ----------


def test_overlap_counts_selected_against_legacy_top() -> None:
    symbols = ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT"]
    volumes = [40_000_000.0, 30_000_000.0, 5_000_000.0, 3_000_000.0]
    report = _report(
        [_contract(symbol) for symbol in symbols],
        [_ticker(symbol, volume) for symbol, volume in zip(symbols, volumes, strict=True)],
        [_quote(symbol) for symbol in symbols],
        legacy_size=2,
    )

    assert report.legacy_symbols == ("AAAUSDT", "BBBUSDT")
    assert report.overlap == 2


def test_overlap_is_zero_when_pools_disjoint() -> None:
    """旧口径头部全被漏斗剔除时，重叠度必须为 0，这是“结论不可迁移”的信号。"""
    report = _report(
        [_contract("AAAUSDT"), _contract("BBBUSDT")],
        [_ticker("AAAUSDT", 90_000_000.0), _ticker("BBBUSDT", 5_000_000.0)],
        [_quote("AAAUSDT"), _quote("BBBUSDT")],
        spec=ScreenSpec(exclude_top_n=1),
        legacy_size=1,
    )

    assert report.legacy_symbols == ("AAAUSDT",)
    assert [item.contract.symbol for item in report.selected] == ["BBBUSDT"]
    assert report.overlap == 0


# ---------- 空值 ----------


def test_empty_selection_keeps_capacity_none() -> None:
    report = _report([], [], [])

    assert report.selected == ()
    assert report.capacity_low is None
    assert report.capacity_mid is None
    assert report.spread_p50 is None
    assert report.traded_universe == 0


def test_render_handles_empty_selection() -> None:
    text = render_markdown(_report([], [], []))

    assert "本次筛选没有品种通过全部闸门" in text


# ---------- 渲染 ----------


def test_render_includes_selected_symbols_and_fingerprint() -> None:
    report = _report(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT", 6.0)],
    )
    text = render_markdown(report)

    assert "## 一、漏斗" in text
    assert "## 四、入选名单" in text
    assert "`AAAUSDT`" in text
    assert report.spec.fingerprint() in text


def test_render_omits_zero_rejection_rows() -> None:
    report = _report(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    text = render_markdown(report)

    assert "非 TRADING" not in text


# ---------- 快照往返 ----------


def test_pool_snapshot_roundtrip(tmp_path: Path) -> None:
    contracts = (_contract("AAAUSDT"),)
    tickers = (_ticker("AAAUSDT", 5_000_000.0),)
    snapshot = UniverseSnapshot(
        fetched_at=FETCHED_AT,
        contracts=contracts,
        tickers=tickers,
        raw_exchange_info=_RAW_EXCHANGE_INFO,
        raw_tickers=_RAW_TICKERS,
    )
    quotes = (_quote("AAAUSDT", 4.0),)

    save_pool_snapshot(snapshot, quotes, directory=tmp_path)
    loaded, loaded_quotes = load_pool_snapshot(directory=tmp_path)

    assert loaded.fetched_at == FETCHED_AT
    assert loaded_quotes[0].symbol == "AAAUSDT"
    assert loaded_quotes[0].bid == pytest.approx(quotes[0].bid)


def test_write_report_creates_markdown_and_json(tmp_path: Path) -> None:
    report = _report(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )

    path = write_report(report, directory=tmp_path)

    assert path.name == "POOL_SCREEN.md"
    assert path.with_suffix(".json").exists()
