"""逐笔筹码分布：笔区间 (start, end] 分配成交量、无衰减、折点可知时点。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.chanlun.model import BiDirection
from chart_pattern_recognition.analysis.chip_distribution import volume_profile
from chart_pattern_recognition.analysis.leg_chips import (
    DEFAULT_LEG_CHIP_SPEC,
    LegChipSpec,
    build_leg_chips,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirmed: bool = True,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=confirm_index if confirmed else None,
    )


def _bars() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    low = np.asarray(
        [12.0, 11.0, 10.0, 10.5, 11.0, 12.0, 14.0, 14.5, 15.0, 16.0],
        dtype=np.float64,
    )
    high = np.asarray(
        [13.0, 12.0, 11.0, 11.5, 13.0, 20.0, 16.0, 16.5, 16.0, 17.0],
        dtype=np.float64,
    )
    close = (high + low) / 2.0
    volume = np.arange(1.0, 11.0)
    return high, low, close, volume


def test_build_leg_chips_aligns_bis_excludes_start_bar_and_keeps_known_index() -> None:
    high, low, close, volume = _bars()
    volume[2] = 1000.0  # 起点折点根：归上一笔，不能计入本笔
    pivots = [
        _pivot(2, 10.0, PivotKind.LOW, confirm_index=5),
        _pivot(5, 20.0, PivotKind.HIGH, confirm_index=8),
        _pivot(8, 15.0, PivotKind.LOW, confirmed=False),
    ]

    chips = build_leg_chips(pivots, high, low, close, volume)

    assert len(chips) == 2
    first, second = chips
    assert first.direction is BiDirection.UP
    assert first.confirmed is True
    assert first.known_index == 8
    assert first.total_volume == pytest.approx(4.0 + 5.0 + 6.0)
    assert second.direction is BiDirection.DOWN
    assert second.confirmed is False
    assert second.known_index is None
    assert second.total_volume == pytest.approx(7.0 + 8.0 + 9.0)
    for leg in chips:
        assert sum(item.weight for item in leg.bins) == pytest.approx(1.0)
        assert leg.poc == pytest.approx(
            max(item.center for item in leg.bins if item.weight == leg.poc_share)
        )


def test_build_leg_chips_without_decay() -> None:
    spec = LegChipSpec(n_bins=40)
    high = np.asarray([100.0, 100.0, 200.0], dtype=np.float64)
    low = np.asarray([100.0, 100.0, 200.0], dtype=np.float64)
    close = np.asarray([100.0, 100.0, 200.0], dtype=np.float64)
    volume = np.asarray([1.0, 1.0, 1.0], dtype=np.float64)
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=2),
        _pivot(2, 200.0, PivotKind.HIGH, confirmed=False),
    ]

    [leg] = build_leg_chips(pivots, high, low, close, volume, spec)

    # 笔内不衰减：两根等量 bar 各占一半，而不是近期权重更大
    assert leg.total_volume == pytest.approx(2.0)
    shares = sorted(peak.share for peak in leg.peaks)
    assert len(leg.peaks) == 2
    assert shares[0] == pytest.approx(0.5, abs=0.02)
    assert shares[1] == pytest.approx(0.5, abs=0.02)


def test_single_bar_leg_poc_near_typical_price() -> None:
    high = np.asarray([10.1, 20.0], dtype=np.float64)
    low = np.asarray([10.0, 10.5], dtype=np.float64)
    close = np.asarray([10.0, 19.0], dtype=np.float64)
    volume = np.asarray([1.0, 2.0], dtype=np.float64)
    pivots = [
        _pivot(0, 10.0, PivotKind.LOW, confirmed=True, confirm_index=1),
        _pivot(1, 20.0, PivotKind.HIGH, confirmed=False),
    ]

    [leg] = build_leg_chips(pivots, high, low, close, volume)

    # 只含终点折点根 1：typical = (10.5 + 20 + 19) / 3 = 16.5
    assert leg.total_volume == pytest.approx(2.0)
    assert leg.poc == pytest.approx(16.5, abs=0.8)
    assert leg.poc_share == pytest.approx(
        max(item.weight for item in leg.bins)
    )


def test_zero_volume_leg_is_skipped() -> None:
    high, low, close, _ = _bars()
    volume = np.zeros_like(close)
    volume[3] = 1.0
    pivots = [
        _pivot(2, 10.0, PivotKind.LOW, confirm_index=5),
        _pivot(5, 20.0, PivotKind.HIGH, confirm_index=8),
        _pivot(8, 15.0, PivotKind.LOW, confirmed=False),
    ]

    chips = build_leg_chips(pivots, high, low, close, volume)

    assert len(chips) == 1
    assert chips[0].direction is BiDirection.UP
    assert chips[0].total_volume == pytest.approx(1.0)


def test_empty_or_single_pivot_returns_empty() -> None:
    high, low, close, volume = _bars()
    assert build_leg_chips([], high, low, close, volume) == ()
    assert (
        build_leg_chips(
            [_pivot(2, 10.0, PivotKind.LOW, confirmed=False)],
            high,
            low,
            close,
            volume,
        )
        == ()
    )


def test_leg_chip_spec_validation() -> None:
    with pytest.raises(ValueError):
        LegChipSpec(n_bins=1)
    with pytest.raises(ValueError):
        LegChipSpec(peak_cluster_ratio=0.0)
    with pytest.raises(ValueError):
        LegChipSpec(peak_min_share=0.0)
    assert DEFAULT_LEG_CHIP_SPEC.n_bins >= 2


def test_volume_profile_basic_and_none() -> None:
    high = np.asarray([20.0], dtype=np.float64)
    low = np.asarray([10.0], dtype=np.float64)
    close = np.asarray([20.0], dtype=np.float64)
    volume = np.asarray([1.0], dtype=np.float64)

    profile = volume_profile(
        high, low, close, volume, n_bins=60, peak_cluster_ratio=0.35, peak_min_share=0.02
    )

    assert profile is not None
    assert profile.total_volume == pytest.approx(1.0)
    assert profile.poc == pytest.approx(16.67, abs=0.3)
    assert sum(item.weight for item in profile.bins) == pytest.approx(1.0)
    assert (
        volume_profile(
            high,
            low,
            close,
            np.zeros(1, dtype=np.float64),
            n_bins=60,
            peak_cluster_ratio=0.35,
            peak_min_share=0.02,
        )
        is None
    )


def test_volume_profile_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        volume_profile(
            [1.0, 2.0],
            [1.0],
            [1.0, 2.0],
            [1.0, 1.0],
            n_bins=10,
            peak_cluster_ratio=0.35,
            peak_min_share=0.02,
        )
    with pytest.raises(ValueError):
        volume_profile(
            [1.0],
            [2.0],
            [1.5],
            [1.0],
            n_bins=10,
            peak_cluster_ratio=0.35,
            peak_min_share=0.02,
        )
    with pytest.raises(ValueError):
        volume_profile(
            [1.0],
            [1.0],
            [1.0],
            [1.0],
            n_bins=1,
            peak_cluster_ratio=0.35,
            peak_min_share=0.02,
        )