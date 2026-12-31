"""收敛内破未破外层低点：结构识别规则。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.convergent_spring import (
    DEFAULT_CONVERGENT_SPRING_SPEC,
    ConvergentSpringSpec,
    detect_convergent_springs,
    spec_hash,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int | None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _example() -> list[ZigzagPivot]:
    """用户给出的 ETHUSDT 5m 七段结构（含末段未确认折点）。"""
    return [
        _pivot(0, 1416.83, PivotKind.LOW, 10),
        _pivot(5, 1518.35, PivotKind.HIGH, 14),
        _pivot(20, 1437.70, PivotKind.LOW, 24),
        _pivot(25, 1485.15, PivotKind.HIGH, 28),
        _pivot(38, 1441.57, PivotKind.LOW, 42),
        _pivot(45, 1476.39, PivotKind.HIGH, 48),
        _pivot(60, 1423.80, PivotKind.LOW, 75),
        _pivot(90, 1457.38, PivotKind.HIGH, None),
    ]


def test_detects_example_spring() -> None:
    events = detect_convergent_springs(_example(), settled_index=80)

    assert len(events) == 1, f"示例结构应命中一次，实际 {len(events)}"
    event = events[0]
    assert event.outer_low.price == 1416.83
    assert event.outer_high.price == 1518.35
    assert [p.price for p in event.internal_lows] == [1437.70, 1441.57]
    assert [p.price for p in event.internal_highs] == [1485.15, 1476.39]
    assert event.final_low.price == 1423.80
    assert event.final_low.index == 60
    assert event.confirm_index == 75
    assert event.entry_index == 75
    assert event.stop_price == 1423.80
    assert event.pattern_id == "convergent-spring-0-60"


def test_no_event_when_final_low_breaks_outer_low() -> None:
    pivots = _example()
    pivots[6] = _pivot(60, 1410.0, PivotKind.LOW, 75)

    assert detect_convergent_springs(pivots, settled_index=80) == ()


def test_no_event_when_internal_highs_not_descending() -> None:
    pivots = _example()
    pivots[5] = _pivot(45, 1490.0, PivotKind.HIGH, 48)

    assert detect_convergent_springs(pivots, settled_index=80) == ()


def test_no_event_when_internal_lows_not_ascending() -> None:
    pivots = _example()
    pivots[4] = _pivot(38, 1435.0, PivotKind.LOW, 42)

    assert detect_convergent_springs(pivots, settled_index=80) == ()


def test_requires_two_internal_highs_and_two_internal_lows() -> None:
    pivots = [
        _pivot(0, 1416.83, PivotKind.LOW, 10),
        _pivot(5, 1518.35, PivotKind.HIGH, 14),
        _pivot(20, 1437.70, PivotKind.LOW, 24),
        _pivot(25, 1485.15, PivotKind.HIGH, 28),
        _pivot(60, 1423.80, PivotKind.LOW, 75),
    ]

    assert detect_convergent_springs(pivots, settled_index=80) == ()


def test_keeps_nearest_outer_low_when_same_final_low_repeats() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, 1),
        _pivot(1, 200.0, PivotKind.HIGH, 2),
        _pivot(2, 105.0, PivotKind.LOW, 3),
        _pivot(3, 180.0, PivotKind.HIGH, 4),
        _pivot(4, 120.0, PivotKind.LOW, 5),
        _pivot(5, 170.0, PivotKind.HIGH, 6),
        _pivot(6, 130.0, PivotKind.LOW, 7),
        _pivot(7, 160.0, PivotKind.HIGH, 8),
        _pivot(8, 110.0, PivotKind.LOW, 9),
        _pivot(9, 140.0, PivotKind.HIGH, None),
    ]

    events = detect_convergent_springs(pivots, settled_index=9)

    assert len(events) == 1, "同一终低点只允许一条事件"
    assert events[0].outer_low.price == 105.0
    assert events[0].final_low.price == 110.0


def test_excludes_final_low_confirmed_after_settled_index() -> None:
    assert detect_convergent_springs(_example(), settled_index=74) == ()
    assert len(detect_convergent_springs(_example(), settled_index=75)) == 1


def test_accepts_longer_converging_structure() -> None:
    pivots = [
        _pivot(0, 1416.83, PivotKind.LOW, 10),
        _pivot(5, 1518.35, PivotKind.HIGH, 14),
        _pivot(20, 1437.70, PivotKind.LOW, 24),
        _pivot(25, 1485.15, PivotKind.HIGH, 28),
        _pivot(38, 1441.57, PivotKind.LOW, 42),
        _pivot(45, 1476.39, PivotKind.HIGH, 48),
        _pivot(52, 1445.00, PivotKind.LOW, 55),
        _pivot(56, 1470.00, PivotKind.HIGH, 58),
        _pivot(60, 1423.80, PivotKind.LOW, 75),
        _pivot(90, 1457.38, PivotKind.HIGH, None),
    ]

    events = detect_convergent_springs(pivots, settled_index=80)

    assert len(events) == 1
    assert len(events[0].internal_highs) == 3
    assert len(events[0].internal_lows) == 3


def test_strict_variant_requires_break_below_all_internal_lows() -> None:
    pivots = _example()
    pivots[6] = _pivot(60, 1440.0, PivotKind.LOW, 75)
    strict = ConvergentSpringSpec(require_break_below_all_internal_lows=True)

    default_events = detect_convergent_springs(pivots, settled_index=80)
    strict_events = detect_convergent_springs(
        pivots,
        settled_index=80,
        spec=strict,
    )

    assert len(default_events) == 1, "主口径只要求跌破最近内部低点"
    assert strict_events == (), "严格口径要求跌破全部内部低点"


def test_rejects_non_alternating_pivots() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, 1),
        _pivot(1, 110.0, PivotKind.LOW, 2),
    ]

    with pytest.raises(ValueError, match="交替"):
        detect_convergent_springs(pivots, settled_index=2)


def test_rejects_decreasing_pivot_indices() -> None:
    pivots = [
        _pivot(2, 100.0, PivotKind.LOW, 3),
        _pivot(1, 110.0, PivotKind.HIGH, 4),
    ]

    with pytest.raises(ValueError, match="递增"):
        detect_convergent_springs(pivots, settled_index=4)


def test_empty_pivots_return_empty() -> None:
    assert detect_convergent_springs([], settled_index=0) == ()


def test_spec_hash_changes_with_breakout_scope() -> None:
    default = DEFAULT_CONVERGENT_SPRING_SPEC
    strict = ConvergentSpringSpec(require_break_below_all_internal_lows=True)

    assert spec_hash(default) != spec_hash(strict)
    assert spec_hash(default) == spec_hash(ConvergentSpringSpec())
