"""RangeContext 测试：形状、位置、宽度、触碰与标签序列。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.range import (
    RangeContext,
    RangeLocation,
    RangeShape,
    RangeSpec,
    range_context,
)
from chart_pattern_recognition.analysis.snapshot import PivotFact, PivotLabel
from chart_pattern_recognition.core.zigzag import PivotKind


def _fact(
    index: int,
    price: float,
    kind: PivotKind,
    label: PivotLabel,
) -> PivotFact:
    return PivotFact(
        index=index,
        time=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=index + 1,
        label=label,
        amplitude_atr=1.0,
    )


def _facts(
    highs: list[tuple[float, PivotLabel]],
    lows: list[tuple[float, PivotLabel]],
) -> tuple[PivotFact, ...]:
    facts: list[PivotFact] = []
    index = 0
    for price, label in highs:
        facts.append(_fact(index, price, PivotKind.HIGH, label))
        index += 1
    for price, label in lows:
        facts.append(_fact(index, price, PivotKind.LOW, label))
        index += 1
    return tuple(facts)


def _shape(
    highs: list[tuple[float, PivotLabel]],
    lows: list[tuple[float, PivotLabel]],
) -> RangeContext:
    return range_context(
        _facts(highs, lows),
        atr_at=2.0,
        close=100.0,
        spec=RangeSpec(),
    )


def test_expanding_shape() -> None:
    ctx = _shape(
        [(110.0, PivotLabel.HH), (120.0, PivotLabel.EQH)],
        [(90.0, PivotLabel.LL), (80.0, PivotLabel.EQL)],
    )

    assert ctx.shape is RangeShape.EXPANDING
    assert ctx.high == 120.0
    assert ctx.low == 80.0
    assert ctx.width_atr == pytest.approx(20.0)
    assert ctx.upper_touches == 1
    assert ctx.lower_touches == 1


def test_contracting_shape() -> None:
    ctx = _shape(
        [(120.0, PivotLabel.LH), (115.0, PivotLabel.EQH)],
        [(80.0, PivotLabel.HL), (85.0, PivotLabel.EQL)],
    )

    assert ctx.shape is RangeShape.CONTRACTING


def test_box_shape() -> None:
    ctx = _shape(
        [(120.0, PivotLabel.EQH), (120.1, PivotLabel.EQH)],
        [(80.0, PivotLabel.EQL), (79.9, PivotLabel.EQL)],
    )

    assert ctx.shape is RangeShape.BOX


def test_mixed_shape() -> None:
    ctx = _shape(
        [(120.0, PivotLabel.HH), (119.0, PivotLabel.EQH)],
        [(80.0, PivotLabel.HL), (81.0, PivotLabel.EQL)],
    )

    assert ctx.shape is RangeShape.MIXED


def test_insufficient_labels_is_mixed_or_none() -> None:
    ctx = _shape(
        [(120.0, PivotLabel.HH)],
        [(80.0, PivotLabel.LL)],
    )

    assert ctx.shape is RangeShape.MIXED


def test_missing_side_is_none() -> None:
    facts = _facts([(120.0, PivotLabel.HH), (119.0, PivotLabel.EQH)], [])
    ctx = range_context(facts, atr_at=2.0, close=100.0, spec=RangeSpec())

    assert ctx.shape is RangeShape.NONE
    assert ctx.location is RangeLocation.NA
    assert ctx.high is None
    assert ctx.low is None
    assert ctx.width_atr is None


def test_location_priority() -> None:
    facts = _facts(
        [(110.0, PivotLabel.EQH), (110.0, PivotLabel.EQH)],
        [(90.0, PivotLabel.EQL), (90.0, PivotLabel.EQL)],
    )
    spec = RangeSpec()

    assert range_context(facts, 2.0, 111.0, spec).location is RangeLocation.BREAKOUT_UP
    assert range_context(facts, 2.0, 89.0, spec).location is RangeLocation.BREAKOUT_DOWN
    assert range_context(facts, 2.0, 109.5, spec).location is RangeLocation.UPPER_EDGE
    assert range_context(facts, 2.0, 90.5, spec).location is RangeLocation.LOWER_EDGE
    assert range_context(facts, 2.0, 100.0, spec).location is RangeLocation.INSIDE


def test_touches_use_tolerance() -> None:
    facts = _facts(
        [
            (110.0, PivotLabel.EQH),
            (109.5, PivotLabel.EQH),
            (105.0, PivotLabel.LH),
        ],
        [
            (90.0, PivotLabel.EQL),
            (90.5, PivotLabel.EQL),
            (95.0, PivotLabel.HL),
        ],
    )
    ctx = range_context(facts, 2.0, 100.0, RangeSpec())

    assert ctx.upper_touches == 2
    assert ctx.lower_touches == 2


def test_width_uses_atr_at_as_of() -> None:
    facts = _facts(
        [(110.0, PivotLabel.EQH), (110.0, PivotLabel.EQH)],
        [(90.0, PivotLabel.EQL), (90.0, PivotLabel.EQL)],
    )
    assert range_context(facts, 2.0, 100.0, RangeSpec()).width_atr == pytest.approx(10.0)
    assert range_context(facts, 0.0, 100.0, RangeSpec()).width_atr is None


def test_label_sequence_is_truncated_without_padding() -> None:
    highs = [(100.0 + index, PivotLabel.HH) for index in range(8)]
    lows = [(90.0 - index, PivotLabel.LL) for index in range(8)]
    ctx = range_context(
        _facts(highs, lows),
        atr_at=2.0,
        close=100.0,
        spec=RangeSpec(lookback=5),
    )

    assert len(ctx.label_sequence) == 5
    assert ctx.label_sequence[-1] is PivotLabel.LL
