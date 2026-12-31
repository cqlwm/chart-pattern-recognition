"""放量突破 zigzag 摆动点：事件构造、量能口径、陈旧 level、去重与右截尾。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.volume_breakout import (
    VolumeBreakoutSpec,
    scan_volume_breakouts,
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


def _spec(horizons: tuple[int, ...] = (1, 2, 3)) -> VolumeBreakoutSpec:
    return VolumeBreakoutSpec(lookback=5, volume_multiple=1.5, horizons=horizons)


def _up_scene() -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    """一个向上突破场景：HIGH(110) 在 8 根确认，10 根放量收盘 111 突破。"""
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[10] = 111.0
    close[18] = 118.0
    close[25] = 119.0
    volume[10] = 300.0
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH, 8),
        _pivot(15, 120.0, PivotKind.HIGH, 18),
        _pivot(22, 130.0, PivotKind.HIGH, 25),
    ]
    return pivots, close, volume


def test_upward_volume_surge_breakout_records_forward_legs() -> None:
    pivots, close, volume = _up_scene()

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert len(scan.events) == 1
    event = scan.events[0]
    assert event.direction == 1
    assert event.index == 10
    assert event.close == pytest.approx(111.0)
    assert event.level_price == pytest.approx(110.0)
    assert event.level_kind is PivotKind.HIGH
    assert event.level_index == 5
    assert event.level_confirm_index == 8
    assert event.bars_to_breakout == 2
    assert event.volume_ratio == pytest.approx(3.0)
    assert event.is_volume_surge is True
    assert [leg.horizon for leg in event.legs] == [1, 2, 3]
    assert event.legs[0].observed is True
    assert event.legs[0].pivot_price == pytest.approx(120.0)
    assert event.legs[0].excursion_pct == pytest.approx((120.0 - 111.0) / 111.0)
    assert event.legs[0].bars == 5
    assert event.legs[1].pivot_price == pytest.approx(130.0)
    assert event.legs[1].excursion_pct == pytest.approx((130.0 - 111.0) / 111.0)
    assert event.legs[2].observed is False
    assert event.legs[2].excursion_pct is None


def test_forward_leg_records_confirmation_price_and_excursion() -> None:
    pivots, close, volume = _up_scene()

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    leg = scan.events[0].legs[0]
    assert leg.confirm_index == 18
    assert leg.confirm_price == pytest.approx(118.0)
    assert leg.confirm_excursion_pct == pytest.approx((118.0 - 111.0) / 111.0)

    second = scan.events[0].legs[1]
    assert second.confirm_index == 25
    assert second.confirm_price == pytest.approx(119.0)
    assert second.confirm_excursion_pct == pytest.approx((119.0 - 111.0) / 111.0)

    censored = scan.events[0].legs[2]
    assert censored.confirm_index is None
    assert censored.confirm_price is None
    assert censored.confirm_excursion_pct is None


def test_breakout_below_threshold_is_not_surge() -> None:
    pivots, close, volume = _up_scene()
    volume[10] = 120.0

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    event = scan.events[0]
    assert event.volume_ratio == pytest.approx(1.2)
    assert event.is_volume_surge is False


def test_exactly_at_threshold_counts_as_surge() -> None:
    pivots, close, volume = _up_scene()
    volume[10] = 150.0

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    event = scan.events[0]
    assert event.volume_ratio == pytest.approx(1.5)
    assert event.is_volume_surge is True


def test_stale_level_already_crossed_at_confirmation_is_dropped() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[8] = 112.0
    close[10] = 111.0
    close[20] = 113.0
    volume[10] = 300.0
    volume[20] = 300.0
    pivots = [_pivot(5, 110.0, PivotKind.HIGH, 8)]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert scan.events == ()
    assert scan.skipped_stale == 1


def test_breakout_before_confirmation_is_not_counted() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[10] = 111.0
    close[12] = 100.0
    close[20] = 112.0
    volume[20] = 300.0
    pivots = [_pivot(5, 110.0, PivotKind.HIGH, 12)]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert len(scan.events) == 1
    assert scan.events[0].index == 20


def test_same_level_is_consumed_after_first_break() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[10] = 111.0
    close[12] = 105.0
    close[14] = 112.0
    volume[10] = 300.0
    volume[14] = 300.0
    pivots = [_pivot(5, 110.0, PivotKind.HIGH, 8)]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert len(scan.events) == 1
    assert scan.events[0].index == 10


def test_newer_same_side_level_replaces_older_level() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[10] = 106.0
    close[12] = 111.0
    volume[10] = 300.0
    volume[12] = 300.0
    pivots = [
        _pivot(4, 110.0, PivotKind.HIGH, 6),
        _pivot(5, 105.0, PivotKind.HIGH, 8),
    ]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert len(scan.events) == 1
    assert scan.events[0].level_price == pytest.approx(105.0)
    assert scan.events[0].index == 10


def test_downward_breakout_uses_low_pivot_and_mirrors_excursion() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.full(n, 100.0)
    close[10] = 89.0
    close[18] = 82.0
    close[25] = 75.0
    volume[10] = 300.0
    pivots = [
        _pivot(5, 90.0, PivotKind.LOW, 8),
        _pivot(15, 80.0, PivotKind.LOW, 18),
        _pivot(22, 70.0, PivotKind.LOW, 25),
    ]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert len(scan.events) == 1
    event = scan.events[0]
    assert event.direction == -1
    assert event.close == pytest.approx(89.0)
    assert event.level_price == pytest.approx(90.0)
    assert event.level_kind is PivotKind.LOW
    assert event.legs[0].pivot_price == pytest.approx(80.0)
    assert event.legs[0].excursion_pct == pytest.approx((89.0 - 80.0) / 89.0)
    assert event.legs[0].confirm_price == pytest.approx(82.0)
    assert event.legs[0].confirm_excursion_pct == pytest.approx((89.0 - 82.0) / 89.0)
    assert event.legs[1].pivot_price == pytest.approx(70.0)
    assert event.legs[1].confirm_excursion_pct == pytest.approx((89.0 - 75.0) / 89.0)


def test_zero_average_volume_is_skipped_and_counted() -> None:
    n = 30
    close = np.full(n, 100.0)
    volume = np.zeros(n)
    close[10] = 111.0
    volume[10] = 100.0
    pivots = [_pivot(5, 110.0, PivotKind.HIGH, 8)]

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=28)

    assert scan.events == ()
    assert scan.skipped_no_volume == 1


def test_forward_leg_after_as_of_is_censored() -> None:
    pivots, close, volume = _up_scene()

    scan = scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=20)

    event = scan.events[0]
    assert event.legs[0].observed is True
    assert event.legs[1].observed is False
    assert event.legs[2].observed is False


def test_empty_input_returns_empty_scan() -> None:
    scan = scan_volume_breakouts([], [], [], spec=_spec())

    assert scan.events == ()
    assert scan.skipped_no_volume == 0
    assert scan.skipped_stale == 0


def test_rejects_invalid_spec() -> None:
    with pytest.raises(ValueError):
        VolumeBreakoutSpec(lookback=0)
    with pytest.raises(ValueError):
        VolumeBreakoutSpec(volume_multiple=0.0)
    with pytest.raises(ValueError):
        VolumeBreakoutSpec(horizons=(1, 3))
    with pytest.raises(ValueError):
        VolumeBreakoutSpec(horizons=())


def test_rejects_out_of_range_as_of() -> None:
    pivots, close, volume = _up_scene()

    with pytest.raises(ValueError):
        scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=99)
    with pytest.raises(ValueError):
        scan_volume_breakouts(pivots, close, volume, spec=_spec(), as_of_index=-1)


def test_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError):
        scan_volume_breakouts([], [1.0, 2.0], [1.0], spec=_spec())
