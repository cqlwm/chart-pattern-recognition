"""随机中小市值挤压动量探索报告（squeeze-midsmall-exploratory-v1）。"""

from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.squeeze_momentum import SqueezeState
from chart_pattern_recognition.evaluation.base_rate_forward import (
    FrozenSqueeze,
    collect_squeeze_forward,
)
from chart_pattern_recognition.evaluation.squeeze_midsmall_report import (
    DEFAULT_CAP_MAX_USD,
    DEFAULT_CAP_MIN_USD,
    DEFAULT_SEED,
    SCHEMA_VERSION,
    Candidate,
    SelectionError,
    StratumSpec,
    build_payload,
    build_report,
    build_symbol_analysis,
    main,
    render_markdown,
    report_stem,
    select_universe,
)
from chart_pattern_recognition.evaluation.squeeze_momentum_report import SymbolFacts

_TARGET = FrozenSqueeze(long_min_bars=8, window_bars=5)


def _bars(n: int = 60, *, start: int = 1_750_000_000) -> pd.DataFrame:
    times = start + np.arange(n, dtype=np.int64) * 4 * 3600
    close = np.full(n, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(n, 1.0, dtype=np.float64),
        }
    )


def _write_bars(data_dir: Path, symbol: str, n: int = 60) -> None:
    path = data_dir / "klines" / "usdm" / f"{symbol}_4h.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    _bars(n).to_parquet(path, index=False)


def _cap_frame(
    symbol: str,
    rows: list[tuple[int, float]],
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [day for day, _ in rows],
            "symbol": [symbol] * len(rows),
            "price_usd": [1.0] * len(rows),
            "circulating_supply": [1.0] * len(rows),
            "market_cap_usd": [cap for _, cap in rows],
            "source": ["binance"] * len(rows),
            "as_of": [day + 11 * 3600 for day, _ in rows],
        }
    )


def _write_cap(
    data_dir: Path,
    symbol: str,
    rows: list[tuple[int, float]],
) -> None:
    path = data_dir / "market_cap" / f"{symbol}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    _cap_frame(symbol, rows).to_parquet(path, index=False)


def _day(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


def _tiny_strata() -> tuple[StratumSpec, ...]:
    return (
        StratumSpec("$50–200M", 50_000_000.0, 200_000_000.0, 2),
        StratumSpec("$200–500M", 200_000_000.0, 500_000_000.0, 1),
        StratumSpec("$500M–1B", 500_000_000.0, 1_000_000_000.0, 1),
    )


def test_select_universe_is_deterministic_per_stratum(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    low = [f"LOW{index:02d}USDT" for index in range(6)]
    mid = [f"MID{index:02d}USDT" for index in range(4)]
    high = [f"HIGH{index:02d}USDT" for index in range(4)]
    for index, symbol in enumerate(low):
        _write_bars(data_dir, symbol)
        _write_cap(
            data_dir,
            symbol,
            [(_day("2026-12-18"), 60_000_000.0 + index * 1_000_000.0)],
        )
    for index, symbol in enumerate(mid):
        _write_bars(data_dir, symbol)
        _write_cap(
            data_dir,
            symbol,
            [(_day("2026-12-18"), 220_000_000.0 + index * 1_000_000.0)],
        )
    for index, symbol in enumerate(high):
        _write_bars(data_dir, symbol)
        _write_cap(
            data_dir,
            symbol,
            [(_day("2026-12-18"), 520_000_000.0 + index * 1_000_000.0)],
        )

    first = select_universe(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=20261230,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=10,
        strata=_tiny_strata(),
    )
    second = select_universe(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=20261230,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=10,
        strata=_tiny_strata(),
    )
    assert first.symbols == second.symbols
    rng = random.Random(20261230)
    expected = (
        rng.sample(low, 2)
        + rng.sample(mid, 1)
        + rng.sample(high, 1)
    )
    assert first.symbols == tuple(expected)
    assert dict(first.pool_counts) == {
        "$50–200M": 6,
        "$200–500M": 4,
        "$500M–1B": 4,
    }
    assert [item.layer for item in first.selected] == [
        "$50–200M",
        "$50–200M",
        "$200–500M",
        "$500M–1B",
    ]


def test_select_universe_filters_and_audits_exclusions(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    day = _day("2026-12-18")
    _write_bars(data_dir, "LOWUSDT")
    _write_cap(data_dir, "LOWUSDT", [(day, 50_000_000.0)])
    _write_bars(data_dir, "MIDUSDT")
    _write_cap(data_dir, "MIDUSDT", [(day, 200_000_000.0)])
    _write_bars(data_dir, "HIGHUSDT")
    _write_cap(data_dir, "HIGHUSDT", [(day, 500_000_000.0)])
    _write_bars(data_dir, "EDGEHIGHUSDT")
    _write_cap(data_dir, "EDGEHIGHUSDT", [(day, 1_000_000_000.0)])
    _write_bars(data_dir, "TINYUSDT")
    _write_cap(data_dir, "TINYUSDT", [(day, 10_000_000.0)])
    _write_cap(data_dir, "NOKLUSDT", [(day, 100_000_000.0)])
    _write_bars(data_dir, "NOCAPUSDT")
    _write_bars(data_dir, "SHORTUSDT", n=9)
    _write_cap(data_dir, "SHORTUSDT", [(day, 100_000_000.0)])

    selection = select_universe(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=1,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=10,
        strata=(
            StratumSpec("$50–200M", 50_000_000.0, 200_000_000.0, 1),
            StratumSpec("$200–500M", 200_000_000.0, 500_000_000.0, 1),
            StratumSpec("$500M–1B", 500_000_000.0, 1_000_000_000.0, 1),
        ),
        as_of=date(2026, 12, 18),
    )

    assert selection.symbols == ("LOWUSDT", "MIDUSDT", "HIGHUSDT")
    assert dict(selection.exclusions) == {
        "insufficient_bars": 1,
        "missing_kline": 1,
        "missing_market_cap": 1,
        "out_of_cap_range": 2,
    }
    assert selection.universe_count == 8


def test_select_universe_pins_snapshot_as_of(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    day1 = _day("2026-12-17")
    day2 = _day("2026-12-18")
    strata = (
        StratumSpec("$50–200M", 50_000_000.0, 200_000_000.0, 1),
        StratumSpec("$200–500M", 200_000_000.0, 500_000_000.0, 1),
        StratumSpec("$500M–1B", 500_000_000.0, 1_000_000_000.0, 1),
    )
    _write_bars(data_dir, "LOWUSDT")
    _write_cap(
        data_dir,
        "LOWUSDT",
        [(day1, 100_000_000.0), (day2, 900_000_000.0)],
    )
    _write_bars(data_dir, "MIDUSDT")
    _write_cap(data_dir, "MIDUSDT", [(day1, 250_000_000.0)])
    _write_bars(data_dir, "HIGHUSDT")
    _write_cap(data_dir, "HIGHUSDT", [(day1, 700_000_000.0)])
    _write_bars(data_dir, "LOW2USDT")
    _write_cap(data_dir, "LOW2USDT", [(day2, 120_000_000.0)])

    pinned = select_universe(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=7,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=10,
        strata=strata,
        as_of=date(2026, 12, 17),
    )
    latest = select_universe(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=7,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=10,
        strata=strata,
    )

    assert pinned.selected[0].market_cap_usd == 100_000_000.0
    assert pinned.selected[0].market_cap_as_of == day1 + 11 * 3600
    assert pinned.symbols == ("LOWUSDT", "MIDUSDT", "HIGHUSDT")
    assert latest.symbols[:2] == ("LOW2USDT", "MIDUSDT")
    assert len(latest.symbols) == 3
    assert latest.symbols[2] in {"LOWUSDT", "HIGHUSDT"}
    latest_by_symbol = {item.symbol: item for item in latest.selected}
    assert latest_by_symbol["LOWUSDT"].market_cap_usd == 900_000_000.0
    assert latest_by_symbol["LOWUSDT"].layer == "$500M–1B"


def test_select_universe_rejects_small_pool(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    day = _day("2026-12-18")
    _write_bars(data_dir, "LOWUSDT")
    _write_cap(data_dir, "LOWUSDT", [(day, 100_000_000.0)])
    with pytest.raises(SelectionError, match="少于配额"):
        select_universe(
            data_dir,
            market=Market.USDM,
            interval="4h",
            seed=1,
            cap_min_usd=DEFAULT_CAP_MIN_USD,
            cap_max_usd=DEFAULT_CAP_MAX_USD,
            min_bars=10,
            strata=_tiny_strata(),
            as_of=date(2026, 12, 18),
        )


def _facts() -> SymbolFacts:
    n = 40
    times = (1000 + np.arange(n, dtype=np.int64) * 100).astype(np.int64)
    close = np.full(n, 100.0, dtype=np.float64)
    atr = np.full(n, 10.0, dtype=np.float64)
    atr[25] = 12.0
    momentum = np.full(n, np.nan, dtype=np.float64)
    momentum[10:] = 1.0
    state = np.full(n, int(SqueezeState.OFF), dtype=np.int8)
    state[12:20] = int(SqueezeState.ON)
    return SymbolFacts(
        symbol="TESTUSDT",
        time=times,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=np.zeros(n, dtype=np.int8),
    )


def test_build_symbol_analysis_uses_non_overlapping_forward_scan() -> None:
    facts = _facts()
    scan = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=_TARGET,
        frozen_at=0,
    )
    candidate = Candidate(
        symbol="TESTUSDT",
        layer="$50–200M",
        market_cap_usd=100_000_000.0,
        market_cap_as_of=1_700_000_000,
        bars=40,
    )
    analysis = build_symbol_analysis(
        candidate,
        facts,
        scan,
        interval="4h",
        window_bars=5,
    )

    assert analysis.row.n == len(scan.samples) == 1
    assert analysis.row.up == 1
    assert analysis.row.baseline_n == scan.group_observed
    assert analysis.row.baseline_up == scan.group_up
    assert analysis.row.lift is not None
    assert analysis.row.lift_ci_low is not None
    assert analysis.row.positive is False
    assert sum(count for count, _ in analysis.year_events.values()) == 1
    assert analysis.year_events == {1970: (1, 1)}


def _synthetic_dataset(
    tmp_path: Path,
    *,
    bars: int = 60,
) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    day = _day("2026-12-18")
    for symbol, cap in (
        ("LOWUSDT", 100_000_000.0),
        ("MIDUSDT", 300_000_000.0),
        ("HIGHUSDT", 700_000_000.0),
    ):
        _write_bars(data_dir, symbol, n=bars)
        _write_cap(data_dir, symbol, [(day, cap)])
    return data_dir, tmp_path / "review"


def test_build_report_payload_and_markdown(tmp_path: Path) -> None:
    data_dir, _ = _synthetic_dataset(tmp_path)
    report = build_report(
        data_dir,
        market=Market.USDM,
        interval="4h",
        seed=DEFAULT_SEED,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=50,
        strata=(
            StratumSpec("$50–200M", 50_000_000.0, 200_000_000.0, 1),
            StratumSpec("$200–500M", 200_000_000.0, 500_000_000.0, 1),
            StratumSpec("$500M–1B", 500_000_000.0, 1_000_000_000.0, 1),
        ),
        as_of=date(2026, 12, 18),
    )
    payload = build_payload(report, generated_on="2026-12-30")
    markdown = render_markdown(report, generated_on="2026-12-30")

    assert payload["schema"] == SCHEMA_VERSION
    assert payload["exploratory_only"] is True
    assert payload["not_preregistered_forward_test"] is True
    assert payload["rule"]["scan_spec_fingerprint"] == "f001775d9d0b1304"
    assert payload["selection"]["symbols"] == [
        "LOWUSDT",
        "MIDUSDT",
        "HIGHUSDT",
    ]
    assert payload["selection"]["as_of"] == "2026-12-18"
    assert payload["selection"]["universe_count"] == 3
    assert payload["pooled"]["n"] == 0
    assert payload["pooled"]["breadth"] is None
    assert len(payload["symbols"]) == 3
    assert "随机中小市值币历史回测" in markdown
    assert "探索性历史回测" in markdown
    assert "LOWUSDT" in markdown
    assert "MIDUSDT" in markdown
    assert "HIGHUSDT" in markdown
    assert "不写 evidence/trials" in markdown
    json.dumps(payload, ensure_ascii=False)


def _cli_dataset(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    day = _day("2026-12-18")
    layers = (
        ("LOW", 6, 60_000_000.0, 10_000_000.0),
        ("MID", 3, 250_000_000.0, 20_000_000.0),
        ("HIGH", 3, 600_000_000.0, 30_000_000.0),
    )
    for prefix, count, base_cap, step in layers:
        for index in range(count):
            symbol = f"{prefix}{index:02d}USDT"
            _write_bars(data_dir, symbol)
            _write_cap(data_dir, symbol, [(day, base_cap + index * step)])
    return data_dir, tmp_path / "review"


def test_cli_writes_report_and_does_not_touch_evidence(tmp_path: Path) -> None:
    data_dir, output_dir = _cli_dataset(tmp_path)
    ledger = tmp_path / "trials.jsonl"
    code = main(
        [
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(output_dir),
            "--market",
            "usdm",
            "--interval",
            "4h",
            "--seed",
            str(DEFAULT_SEED),
            "--min-bars",
            "50",
            "--as-of",
            "2026-12-18",
            "--generated-on",
            "2026-12-30",
            "--ledger",
            str(ledger),
        ]
    )
    assert code == 0
    stem = report_stem(Market.USDM, "4h")
    assert stem == "SQUEEZE_MOMENTUM_USDM_4H_MIDSMALL_RANDOM"
    json_path = output_dir / f"{stem}.json"
    md_path = output_dir / f"{stem}.md"
    assert json_path.exists()
    assert md_path.exists()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(payload["selection"]["symbols"]) == 12
    assert payload["selection"]["strata"] == {
        "$50–200M": [6, 6],
        "$200–500M": [3, 3],
        "$500M–1B": [3, 3],
    }
    assert not ledger.exists()


_REAL_DATA = (
    Path(".data/klines/usdm/SPKUSDT_4h.parquet").exists()
    and Path(".data/market_cap/SPKUSDT.parquet").exists()
)


@pytest.mark.skipif(not _REAL_DATA, reason="缺少本地中小市值回归缓存")
def test_real_cache_reproduces_existing_midsmall_report() -> None:
    report = build_report(
        Path(".data"),
        market=Market.USDM,
        interval="4h",
        seed=20261230,
        cap_min_usd=DEFAULT_CAP_MIN_USD,
        cap_max_usd=DEFAULT_CAP_MAX_USD,
        min_bars=2190,
        as_of=date(2026, 12, 18),
    )
    assert report.selection.symbols == (
        "SPKUSDT",
        "BATUSDT",
        "NEOUSDT",
        "MANAUSDT",
        "SENTUSDT",
        "EGLDUSDT",
        "FETUSDT",
        "STXUSDT",
        "FILUSDT",
        "NIGHTUSDT",
        "ARBUSDT",
        "ETCUSDT",
    )
    assert dict(report.selection.pool_counts) == {
        "$50–200M": 57,
        "$200–500M": 19,
        "$500M–1B": 13,
    }
    assert report.pooled.n == 2130
    assert report.pooled.up == 1103
    assert report.pooled.baseline_n == 96144
    assert report.pooled.baseline_up == 39232
    assert report.pooled.breadth == pytest.approx(1.0)
    assert report.pooled.lift == pytest.approx(0.10978579079737205)
    assert report.pooled.lift_ci_low == pytest.approx(0.08833889425636247)
    assert report.pooled.lift_ci_high == pytest.approx(0.13123268733838164)
    assert [row.year for row in report.years] == [
        2020,
        2021,
        2022,
        2023,
        2024,
        2025,
        2026,
    ]