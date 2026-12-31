"""Dealing range 测试：确认口径、溢价/折价分区与 as-of 因果。"""

from __future__ import annotations

import math

from chart_pattern_recognition.analysis.dealing_range import (
    DealingRange,
    DealingRangeSpec,
    DealingZone,
    dealing_range,
)
from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.zigzag import PivotKind


def _swing(index: int, kind: PivotKind, price: float, *, right: int = 2) -> Swing:
    return Swing(
        index=index,
        confirm_index=index + right,
        kind=kind,
        price=price,
        amplitude_atr=1.0,
    )


_BASE = (
    _swing(1, PivotKind.HIGH, 115.0),
    _swing(2, PivotKind.HIGH, 110.0),
    _swing(6, PivotKind.LOW, 90.0),
)


def _base_range(close: float = 105.0, *, atr_at: float = 10.0) -> DealingRange:
    result = dealing_range(_BASE, as_of_index=10, close=close, atr_at=atr_at)
    assert result is not None
    return result


def test_uses_last_confirmed_high_and_low() -> None:
    result = _base_range()

    assert result is not None
    assert result.high == 110.0, "应取 index 更晚的高点"
    assert result.low == 90.0
    assert result.equilibrium == 100.0
    assert result.width_atr == 2.0


def test_ignores_swings_confirmed_after_as_of() -> None:
    swings = _BASE + (_swing(10, PivotKind.HIGH, 120.0),)

    result = dealing_range(swings, as_of_index=10, close=105.0, atr_at=10.0)

    assert result is not None
    assert result.high == 110.0, "confirm_index=12 的高点在 as_of=10 不可见"
    assert result.high_index == 2


def test_returns_none_when_one_side_missing() -> None:
    swings = (_swing(2, PivotKind.HIGH, 110.0),)

    assert dealing_range(swings, as_of_index=10, close=105.0, atr_at=10.0) is None


def test_returns_none_when_high_not_above_low() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 90.0),
        _swing(6, PivotKind.LOW, 110.0),
    )

    assert dealing_range(swings, as_of_index=10, close=100.0, atr_at=10.0) is None


def test_zone_boundaries_premium_equilibrium_discount() -> None:
    assert _base_range(101.0).zone is DealingZone.PREMIUM
    assert _base_range(100.0).zone is DealingZone.EQUILIBRIUM
    assert _base_range(99.0).zone is DealingZone.DISCOUNT


def test_equilibrium_band_edges_are_inclusive() -> None:
    result = _base_range()

    assert result is not None
    assert result.premium_low == 101.0
    assert result.discount_high == 99.0
    assert _base_range(result.premium_low).zone is DealingZone.PREMIUM
    assert _base_range(result.discount_high).zone is DealingZone.DISCOUNT


def test_custom_equilibrium_band_changes_boundaries() -> None:
    result = dealing_range(
        _BASE,
        as_of_index=10,
        close=100.0,
        atr_at=10.0,
        spec=DealingRangeSpec(equilibrium_band=0.1),
    )

    assert result is not None
    assert result.premium_low == 102.0
    assert result.discount_high == 98.0
    assert result.zone is DealingZone.EQUILIBRIUM


def test_width_atr_none_when_atr_invalid() -> None:
    zero = _base_range(atr_at=0.0)
    nan = _base_range(atr_at=math.nan)

    assert zero is not None and zero.width_atr is None
    assert nan is not None and nan.width_atr is None


def test_start_index_is_earlier_swing_index() -> None:
    result = _base_range()

    assert result is not None
    assert result.start_index == 2, "高点 index=2 早于低点 index=6"


def test_confirm_index_is_later_confirm_index() -> None:
    result = _base_range()

    assert result is not None
    assert result.high_confirm_index == 4
    assert result.low_confirm_index == 8
    assert result.confirm_index == 8


def test_future_swings_do_not_change_as_of_range() -> None:
    without_future = dealing_range(_BASE, as_of_index=10, close=105.0, atr_at=10.0)
    with_future = dealing_range(
        _BASE + (_swing(12, PivotKind.HIGH, 130.0),),
        as_of_index=10,
        close=105.0,
        atr_at=10.0,
    )

    assert without_future is not None
    assert with_future is not None
    assert without_future == with_future
