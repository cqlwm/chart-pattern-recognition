"""放量突破报告：样本收集、聚合口径、对照 lift 与渲染。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.volume_breakout import (
    ForwardLeg,
    VolumeBreakoutEvent,
    VolumeBreakoutSpec,
)
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.evaluation.volume_breakout_report import (
    BreakoutReport,
    Group,
    SymbolScan,
    collect_leg_samples,
    render_markdown,
    scan_symbol,
    spec_hash,
    summarize,
    symbol_lifts,
)


def _leg(
    horizon: int,
    excursion: float | None,
    confirm_excursion: float | None = None,
) -> ForwardLeg:
    if excursion is None:
        return ForwardLeg(
            horizon=horizon,
            observed=False,
            pivot_index=None,
            pivot_price=None,
            bars=None,
            excursion_pct=None,
            confirm_index=None,
            confirm_price=None,
            confirm_excursion_pct=None,
        )
    confirmed = (
        excursion if confirm_excursion is None else confirm_excursion
    )
    return ForwardLeg(
        horizon=horizon,
        observed=True,
        pivot_index=10 + horizon * 5,
        pivot_price=100.0 * (1.0 + excursion),
        bars=horizon * 5,
        excursion_pct=excursion,
        confirm_index=20 + horizon * 3,
        confirm_price=100.0 * (1.0 + confirmed),
        confirm_excursion_pct=confirmed,
    )


def _event(
    *,
    direction: int = 1,
    index: int = 10,
    surge: bool = True,
    excursions: tuple[float | None, ...] = (0.005, 0.02, -0.01),
    confirmations: tuple[float | None, ...] | None = None,
) -> VolumeBreakoutEvent:
    confirm_values = excursions if confirmations is None else confirmations
    legs = tuple(
        _leg(horizon, value, confirm)
        for horizon, (value, confirm) in enumerate(
            zip(excursions, confirm_values, strict=True), start=1
        )
    )
    return VolumeBreakoutEvent(
        direction=direction,
        index=index,
        close=100.0,
        level_price=99.0 if direction > 0 else 101.0,
        level_kind=PivotKind.HIGH if direction > 0 else PivotKind.LOW,
        level_index=5,
        level_confirm_index=8,
        bars_to_breakout=2,
        volume_ratio=2.0 if surge else 1.0,
        is_volume_surge=surge,
        legs=legs,
    )


def _scan(symbol: str, events: list[VolumeBreakoutEvent]) -> SymbolScan:
    return SymbolScan(
        symbol=symbol,
        rows=100,
        start_time=0,
        end_time=99,
        events=tuple(events),
        skipped_no_volume=0,
        skipped_stale=0,
    )


def test_collect_filters_group_and_unobserved_legs() -> None:
    scans = [
        _scan("BTCUSDT", [_event(surge=True), _event(surge=False)]),
        _scan(
            "ETHUSDT",
            [_event(surge=True, excursions=(0.01, None, None))],
        ),
    ]

    surge = collect_leg_samples(scans, group=Group.SURGE)
    quiet = collect_leg_samples(scans, group=Group.QUIET)
    everything = collect_leg_samples(scans, group=Group.ALL)

    assert len(surge) == 4, "BTC 一个完整放量事件 3 条腿 + ETH 一条已观测腿"
    assert len(quiet) == 3
    assert len(everything) == 7
    assert all(sample.symbol == "BTCUSDT" for sample in quiet)
    assert [sample.horizon for sample in surge[:3]] == [1, 2, 3]


def test_summarize_computes_rates_and_excursion_thresholds() -> None:
    samples = collect_leg_samples(
        [_scan("BTCUSDT", [_event()])],
        group=Group.ALL,
    )

    rows = summarize(samples, horizons=(1, 2, 3))
    by_key = {(row.direction, row.horizon): row for row in rows}
    first = by_key[(1, 1)]

    assert first.direction == 1
    assert first.horizon == 1
    assert first.n == 1
    assert first.positive == 1
    assert first.positive_rate == pytest.approx(1.0)
    assert first.ge_0_5 == 1
    assert first.ge_1 == 0
    assert first.median_pct == pytest.approx(0.005)


def test_summarize_handles_negative_and_threshold_boundaries() -> None:
    events = [
        _event(excursions=(0.005, -0.02, 0.01)),
        _event(excursions=(-0.005, 0.03, 0.02)),
        _event(excursions=(0.05, 0.005, 0.03)),
    ]
    samples = collect_leg_samples([_scan("BTCUSDT", events)], group=Group.ALL)

    rows = summarize(samples, horizons=(1, 2, 3))
    by_horizon = {
        row.horizon: row for row in rows if row.direction == 1
    }

    assert by_horizon[1].n == 3
    assert by_horizon[1].positive == 2
    assert by_horizon[1].ge_0_5 == 2, "恰好 0.5% 计入阈值"
    assert by_horizon[1].ge_1 == 1
    assert by_horizon[1].ge_3 == 1
    assert by_horizon[1].median_pct == pytest.approx(0.005)
    assert by_horizon[2].positive == 2
    assert by_horizon[2].ge_1 == 1


def test_summarize_returns_empty_row_when_no_observed_leg() -> None:
    samples = collect_leg_samples(
        [_scan("BTCUSDT", [_event(excursions=(None, None, None))])],
        group=Group.ALL,
    )

    rows = summarize(samples, horizons=(1, 2, 3))

    assert len(rows) == 6, "两个方向 × 三个 horizon"
    assert all(row.n == 0 for row in rows)
    assert all(row.positive_rate is None for row in rows)
    assert all(row.median_pct is None for row in rows)


def test_summarize_reports_both_directions() -> None:
    samples = collect_leg_samples(
        [
            _scan(
                "BTCUSDT",
                [
                    _event(direction=1, excursions=(0.01, 0.02, 0.03)),
                    _event(direction=-1, excursions=(0.02, 0.04, 0.06)),
                ],
            )
        ],
        group=Group.ALL,
    )

    rows = summarize(samples, horizons=(1, 2, 3))

    assert {row.direction for row in rows} == {1, -1}
    down = next(row for row in rows if row.direction == -1 and row.horizon == 1)
    assert down.median_pct == pytest.approx(0.02)


def test_summarize_reports_confirmation_excursion() -> None:
    events = [
        _event(
            excursions=(0.02, 0.03, 0.04),
            confirmations=(-0.01, 0.005, 0.02),
        )
    ]
    samples = collect_leg_samples([_scan("BTCUSDT", events)], group=Group.ALL)

    rows = summarize(samples, horizons=(1, 2, 3))
    by_horizon = {row.horizon: row for row in rows if row.direction == 1}

    first = by_horizon[1]
    assert first.confirm_positive == 0, "确认价低于突破起点"
    assert first.confirm_rate == pytest.approx(0.0)
    assert first.confirm_median_pct == pytest.approx(-0.01)
    assert first.confirm_ge_0_5 == 0

    second = by_horizon[2]
    assert second.confirm_positive == 1
    assert second.confirm_ge_0_5 == 1
    assert second.confirm_median_pct == pytest.approx(0.005)

    third = by_horizon[3]
    assert third.confirm_ge_1 == 1
    assert third.confirm_ge_2 == 1


def test_symbol_lifts_reports_confirmation_lift() -> None:
    scans = [
        _scan(
            "BTCUSDT",
            [
                _event(
                    surge=True,
                    excursions=(0.02, None, None),
                    confirmations=(-0.01, None, None),
                ),
                _event(
                    surge=True,
                    excursions=(0.03, None, None),
                    confirmations=(-0.02, None, None),
                ),
                _event(
                    surge=False,
                    excursions=(0.01, None, None),
                    confirmations=(0.01, None, None),
                ),
            ],
        )
    ]

    rows = symbol_lifts(scans, horizons=(1,), min_symbol_n=1)

    row = rows[0]
    assert row.surge_confirm_rate == pytest.approx(0.0)
    assert row.quiet_confirm_rate == pytest.approx(1.0)
    assert row.confirm_lift == pytest.approx(-1.0)


def test_symbol_lifts_compare_surge_with_quiet_control() -> None:
    scans = [
        _scan(
            "BTCUSDT",
            [
                _event(surge=True, excursions=(0.02, None, None)),
                _event(surge=True, excursions=(0.03, None, None)),
                _event(surge=False, excursions=(-0.01, None, None)),
            ],
        ),
        _scan(
            "ETHUSDT",
            [
                _event(surge=True, excursions=(-0.02, None, None)),
                _event(surge=False, excursions=(0.01, None, None)),
                _event(surge=False, excursions=(0.02, None, None)),
            ],
        ),
    ]

    rows = symbol_lifts(scans, horizons=(1,), min_symbol_n=1)
    by_symbol = {row.symbol: row for row in rows}

    assert by_symbol["BTCUSDT"].surge_rate == pytest.approx(1.0)
    assert by_symbol["BTCUSDT"].quiet_rate == pytest.approx(0.0)
    assert by_symbol["BTCUSDT"].lift == pytest.approx(1.0)
    assert by_symbol["ETHUSDT"].surge_rate == pytest.approx(0.0)
    assert by_symbol["ETHUSDT"].quiet_rate == pytest.approx(1.0)
    assert by_symbol["ETHUSDT"].lift == pytest.approx(-1.0)


def test_symbol_lifts_skip_symbols_below_minimum() -> None:
    scans = [
        _scan(
            "BTCUSDT",
            [
                _event(surge=True, excursions=(0.02, None, None)),
                _event(surge=False, excursions=(0.01, None, None)),
            ],
        )
    ]

    rows = symbol_lifts(scans, horizons=(1,), min_symbol_n=2)

    assert rows == ()


def test_scan_symbol_reads_dataframe_and_respects_as_of() -> None:
    rows = 400
    rng = np.random.default_rng(7)
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, rows))
    frame = pd.DataFrame(
        {
            "time": np.arange(rows, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": rng.uniform(10.0, 30.0, rows),
        }
    )

    scan = scan_symbol(
        "BTCUSDT",
        frame,
        spec=VolumeBreakoutSpec(lookback=20),
        as_of_index=rows - 10,
    )

    assert scan.symbol == "BTCUSDT"
    assert scan.rows == rows
    assert scan.start_time == 0
    assert scan.end_time == (rows - 1) * 3600
    assert all(event.index <= rows - 10 for event in scan.events)


def test_render_markdown_contains_tables_and_disclaimer() -> None:
    scans = [
        _scan(
            "BTCUSDT",
            [
                _event(surge=True, excursions=(0.02, 0.03, 0.04)),
                _event(surge=False, excursions=(-0.01, 0.0, 0.01)),
            ],
        )
    ]
    spec = VolumeBreakoutSpec(lookback=20)
    report = BreakoutReport(
        surge=summarize(
            collect_leg_samples(scans, group=Group.SURGE), horizons=(1, 2, 3)
        ),
        quiet=summarize(
            collect_leg_samples(scans, group=Group.QUIET), horizons=(1, 2, 3)
        ),
        lifts=symbol_lifts(scans, horizons=(1,), min_symbol_n=1),
    )

    markdown = render_markdown(
        report,
        market="usdm",
        interval="1h",
        generated_at="2026-12-15 00:00 UTC",
        fingerprint=spec_hash(spec, "1h"),
        spec=spec,
        scans=scans,
    )

    assert "# 放量突破 zigzag 摆动点" in markdown
    assert "同向离开率" in markdown
    assert "确认时离开率" in markdown
    assert "确认时离开幅度" in markdown
    assert "缩量对照" in markdown
    assert "| 方向 | N |" in markdown
    assert "仅诊断" in markdown


def test_spec_hash_changes_with_thresholds() -> None:
    base = spec_hash(VolumeBreakoutSpec(), "1h")
    other = spec_hash(VolumeBreakoutSpec(volume_multiple=2.0), "1h")

    assert base != other
    assert len(base) == 16
