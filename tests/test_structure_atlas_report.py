"""结构图谱报告：分组基线、lift、广度与分年切分。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.structure_atlas_report import (
    AtlasRecord,
    aggregate_atlas,
)


def _record(
    *,
    symbol: str = "ETHUSDT",
    pattern: str = "HL:<2|HH:2-4|HL:<2",
    leg_count: int = 3,
    anchor_kind: str = "low",
    horizon: int = 3,
    year: int = 2025,
    up: bool = True,
    net_atr: float = 1.0,
) -> AtlasRecord:
    return AtlasRecord(
        symbol=symbol,
        interval="5m",
        pattern=pattern,
        leg_count=leg_count,
        anchor_kind=anchor_kind,
        horizon=horizon,
        confirm_time=0,
        year=year,
        observed=True,
        up=up,
        net_atr=net_atr,
    )


def test_aggregate_counts_lift_and_baseline() -> None:
    records = (
        _record(pattern="P1", up=True, year=2025),
        _record(pattern="P1", up=True, year=2026),
        _record(pattern="P2", up=False, year=2025),
        _record(pattern="P2", up=False, year=2026),
    )

    cells = aggregate_atlas(records, breadth_min_n=1, year_min_n=1)

    p1 = next(cell for cell in cells if cell.pattern == "P1")
    p2 = next(cell for cell in cells if cell.pattern == "P2")
    assert p1.n == 2
    assert p1.up == 2
    assert p1.up_rate == pytest.approx(1.0)
    assert p1.baseline_rate == pytest.approx(0.5)
    assert p1.lift == pytest.approx(0.5)
    assert p1.breadth == 1
    assert p1.discovery_lift == pytest.approx(0.5)
    assert p1.holdout_lift == pytest.approx(0.5)
    assert p2.up_rate == pytest.approx(0.0)
    assert p2.lift == pytest.approx(-0.5)


def test_baseline_is_grouped_by_kind_and_leg_count() -> None:
    records = (
        _record(pattern="P1", anchor_kind="low", up=True),
        _record(pattern="P1", anchor_kind="low", up=False),
        _record(pattern="P2", anchor_kind="high", up=True),
        _record(pattern="P2", anchor_kind="high", up=True),
    )

    cells = aggregate_atlas(records, breadth_min_n=1, year_min_n=1)

    p1 = next(cell for cell in cells if cell.pattern == "P1")
    p2 = next(cell for cell in cells if cell.pattern == "P2")
    assert p1.baseline_rate == pytest.approx(0.5), "LOW 基线不应混入 HIGH"
    assert p2.baseline_rate == pytest.approx(1.0), "HIGH 组自己的基线"


def test_year_lift_is_none_below_minimum() -> None:
    records = (_record(pattern="P1", up=True, year=2025),)

    cells = aggregate_atlas(records, breadth_min_n=1, year_min_n=10)

    cell = cells[0]
    assert cell.discovery_n == 1
    assert cell.discovery_lift is None
    assert cell.holdout_lift is None


def test_breadth_requires_minimum_per_symbol() -> None:
    records = (
        _record(symbol="A", pattern="P1", up=True),
        _record(symbol="A", pattern="P1", up=True),
        _record(symbol="A", pattern="P2", up=False),
        _record(symbol="B", pattern="P1", up=True),
        _record(symbol="B", pattern="P1", up=True),
        _record(symbol="B", pattern="P2", up=False),
    )

    cells = aggregate_atlas(records, breadth_min_n=2, year_min_n=1)

    p1 = next(cell for cell in cells if cell.pattern == "P1")
    assert p1.breadth == 2, "两个品种都满足 n>=2 且 up 率高于同品种基线"
    assert p1.symbols == 2


def test_empty_records_return_empty() -> None:
    assert aggregate_atlas((), breadth_min_n=1, year_min_n=1) == ()


def test_observed_false_is_ignored() -> None:
    records = (
        _record(up=True),
        AtlasRecord(
            symbol="ETHUSDT",
            interval="5m",
            pattern="P1",
            leg_count=3,
            anchor_kind="low",
            horizon=3,
            confirm_time=0,
            year=2025,
            observed=False,
            up=None,
            net_atr=None,
        ),
    )

    cells = aggregate_atlas(records, breadth_min_n=1, year_min_n=1)

    assert cells[0].n == 1
