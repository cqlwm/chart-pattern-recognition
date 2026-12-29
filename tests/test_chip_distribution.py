"""近似筹码分布：三角分配、固定半衰期衰减、因果性与边界。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.chip_distribution import (
    DEFAULT_CHIP_SPEC,
    ChipSnapshot,
    ChipSpec,
    chip_distribution,
)


def _snapshot(
    bars: list[tuple[float, float, float, float]],
    spec: ChipSpec = DEFAULT_CHIP_SPEC,
    index: int | None = None,
) -> ChipSnapshot | None:
    high = np.asarray([bar[0] for bar in bars], dtype=np.float64)
    low = np.asarray([bar[1] for bar in bars], dtype=np.float64)
    close = np.asarray([bar[2] for bar in bars], dtype=np.float64)
    volume = np.asarray([bar[3] for bar in bars], dtype=np.float64)
    return chip_distribution(high, low, close, volume, index=index, spec=spec)


def test_triangular_bar_peaks_near_typical_price() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=10, n_bins=60)
    snapshot = _snapshot([(20.0, 10.0, 20.0, 1.0)], spec)

    assert snapshot is not None
    # mode = (H+L+C)/3 = 16.67；三角分布均值 = (L+H+mode)/3 = 15.56
    assert snapshot.poc == pytest.approx(16.67, abs=0.3)
    assert snapshot.average_cost == pytest.approx(15.56, abs=0.2)
    assert sum(item.weight for item in snapshot.bins) == pytest.approx(1.0)
    assert snapshot.poc_share == pytest.approx(
        max(item.weight for item in snapshot.bins)
    )


def test_flat_bar_puts_mass_on_its_price() -> None:
    spec = ChipSpec(
        lookback_bars=10, half_life_bars=10, n_bins=40, peak_cluster_ratio=0.3
    )
    snapshot = _snapshot(
        [(100.0, 100.0, 100.0, 1.0), (210.0, 190.0, 200.0, 1.0)], spec
    )

    assert snapshot is not None
    prices = [peak.price for peak in snapshot.peaks]
    assert any(price == pytest.approx(100.0, abs=2.0) for price in prices)
    assert any(price == pytest.approx(200.0, abs=4.0) for price in prices)
    # 半衰期 10 根：旧柱权重 0.933；新柱三角分布以 200 为峰，一半在 200 下方
    assert snapshot.profit_ratio == pytest.approx(0.741, abs=0.02)


def test_future_bars_do_not_change_as_of_snapshot() -> None:
    rng = np.random.default_rng(7)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, 120)))
    high = close * 1.01
    low = close * 0.99
    volume = rng.uniform(1.0, 10.0, 120)
    full = chip_distribution(high, low, close, volume, index=80)
    sliced = chip_distribution(
        high[:81], low[:81], close[:81], volume[:81], index=80
    )

    assert full is not None and sliced is not None
    assert full == sliced


def test_half_life_decays_older_bars() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=1, n_bins=40)
    snapshot = _snapshot(
        [(100.0, 100.0, 100.0, 1.0), (200.0, 200.0, 200.0, 1.0)], spec
    )

    assert snapshot is not None
    # 旧 bar 衰减 0.5 后权重 0.5，新 bar 权重 1 → 新柱占总筹码 2/3
    assert snapshot.poc_share == pytest.approx(2.0 / 3.0, abs=0.01)
    assert snapshot.poc == pytest.approx(200.0, abs=3.0)


def test_lookback_truncates_older_bars() -> None:
    spec = ChipSpec(lookback_bars=2, half_life_bars=10, n_bins=10)
    bars = [
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 1.0),
        (200.0, 200.0, 200.0, 1.0),
    ]
    snapshot = _snapshot(bars, spec)
    truncated = _snapshot(bars[1:], spec)

    assert snapshot is not None and truncated is not None
    assert snapshot == truncated


def test_wide_distribution_has_higher_concentration() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=10, n_bins=10)
    narrow = _snapshot(
        [(100.0, 100.0, 100.0, 1.0), (100.0, 100.0, 100.0, 1.0)], spec
    )
    wide = _snapshot(
        [(100.0, 100.0, 100.0, 1.0), (200.0, 200.0, 200.0, 1.0)], spec
    )

    assert narrow is not None and wide is not None
    assert wide.concentration > narrow.concentration
    assert wide.range_high > narrow.range_high


def test_profit_ratio_is_mass_below_close() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=10, n_bins=60)
    symmetric = _snapshot([(110.0, 90.0, 100.0, 1.0)], spec)
    near_top = _snapshot([(121.0, 119.0, 120.9, 1.0)], spec)
    near_bottom = _snapshot([(302.0, 298.0, 299.0, 1.0)], spec)

    assert symmetric is not None and near_top is not None and near_bottom is not None
    # 三角分布峰值 = 现价 100：正好一半筹码在现价下方
    assert symmetric.profit_ratio == pytest.approx(0.5, abs=0.02)
    assert near_top.profit_ratio > 0.98
    assert near_bottom.profit_ratio < 0.2


def test_zero_volume_returns_none() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=10, n_bins=10)
    assert _snapshot([(10.0, 9.0, 10.0, 0.0), (11.0, 10.0, 11.0, 0.0)], spec) is None


def test_bad_inputs_raise() -> None:
    spec = ChipSpec(lookback_bars=10, half_life_bars=10, n_bins=10)
    with pytest.raises(ValueError):
        chip_distribution([1.0, 2.0], [1.0], [1.0, 2.0], [1.0, 1.0], spec=spec)
    with pytest.raises(ValueError):
        chip_distribution([2.0], [1.0], [1.5], [1.0], index=3, spec=spec)
    with pytest.raises(ValueError):
        chip_distribution([1.0], [1.0], [1.0], [-1.0], spec=spec)
    with pytest.raises(ValueError):
        chip_distribution([-1.0], [-2.0], [-1.5], [1.0], spec=spec)
    with pytest.raises(ValueError):
        chip_distribution([1.0], [2.0], [1.5], [1.0], spec=spec)


def test_spec_validation() -> None:
    with pytest.raises(ValueError):
        ChipSpec(lookback_bars=0)
    with pytest.raises(ValueError):
        ChipSpec(half_life_bars=0)
    with pytest.raises(ValueError):
        ChipSpec(n_bins=1)
    with pytest.raises(ValueError):
        ChipSpec(peak_cluster_ratio=0.0)
    with pytest.raises(ValueError):
        ChipSpec(peak_min_share=0.0)
    with pytest.raises(ValueError):
        ChipSpec(range_mass=1.0)
