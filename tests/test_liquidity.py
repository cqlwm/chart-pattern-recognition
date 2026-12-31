"""流动性池测试：未扫摆动点、等高等低聚类、刺破与 as-of 因果。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.analysis.liquidity import (
    LiquidityKind,
    build_liquidity_pools,
    untapped_pools,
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


def _arrays(
    n: int,
    *,
    high_default: float,
    low_default: float,
    high_overrides: dict[int, float] | None = None,
    low_overrides: dict[int, float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    high = np.full(n, high_default, dtype=np.float64)
    low = np.full(n, low_default, dtype=np.float64)
    for index, value in (high_overrides or {}).items():
        high[index] = value
    for index, value in (low_overrides or {}).items():
        low[index] = value
    atr = np.ones(n, dtype=np.float64)
    return high, low, atr


def _base() -> tuple[Swing, ...]:
    return (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.LOW, 90.0),
    )


def test_untapped_swing_high_becomes_pool() -> None:
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0},
        low_overrides={6: 90.0},
    )
    pools = build_liquidity_pools(_base(), high, low, atr, as_of_index=10)

    assert len(pools) == 2, f"应有一个高点池与一个低点池，实际 {pools}"
    high_pool = next(pool for pool in pools if pool.kind is LiquidityKind.SWING_HIGH)
    assert high_pool.price == 100.0
    assert high_pool.swept_index is None
    assert high_pool.member_count == 1


def test_swept_swing_reports_swept_index() -> None:
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 9: 101.0},
        low_overrides={6: 90.0},
    )
    pools = build_liquidity_pools(_base(), high, low, atr, as_of_index=10)

    high_pool = next(pool for pool in pools if pool.kind is LiquidityKind.SWING_HIGH)
    assert high_pool.swept_index == 9, f"高点池应在 index=9 被刺破，实际 {high_pool}"


def test_equal_highs_cluster_uses_extreme_price() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.05),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.05},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert len(pools) == 1, f"两个等高点应聚成一个池，实际 {pools}"
    pool = pools[0]
    assert pool.kind is LiquidityKind.EQUAL_HIGHS
    assert pool.price == 100.05, "高点簇代表价取最大 high"
    assert pool.price_low == 100.0
    assert pool.price_high == 100.05
    assert pool.member_count == 2
    assert pool.index == 6, "代表下标应取极值成员"


def test_equal_lows_cluster_uses_extreme_price() -> None:
    swings = (
        _swing(2, PivotKind.LOW, 90.0),
        _swing(6, PivotKind.LOW, 89.95),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        low_overrides={2: 90.0, 6: 89.95},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert len(pools) == 1, f"两个等低点应聚成一个池，实际 {pools}"
    pool = pools[0]
    assert pool.kind is LiquidityKind.EQUAL_LOWS
    assert pool.price == 89.95, "低点簇代表价取最小 low"
    assert pool.price_low == 89.95
    assert pool.price_high == 90.0
    assert pool.member_count == 2


def test_tolerance_boundary_is_inclusive() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.1),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.1},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert [pool.kind for pool in pools] == [LiquidityKind.EQUAL_HIGHS]


def test_just_outside_tolerance_is_not_clustered() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.11),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.11},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert len(pools) == 2, f"刚超出容差不应聚类，实际 {pools}"
    assert all(pool.kind is LiquidityKind.SWING_HIGH for pool in pools)


def test_clustered_members_are_not_emitted_individually() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.05),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.05},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert len(pools) == 1
    assert pools[0].kind is LiquidityKind.EQUAL_HIGHS
    assert pools[0].member_indices == (2, 6)


def test_cluster_sweep_starts_after_cluster_confirm_index() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.05),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.05, 7: 101.0, 9: 101.0},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    pool = pools[0]
    assert pool.confirm_index == 8
    assert pool.swept_index == 9, "簇在 confirm=8 才成立，index=7 的刺破不算"


def test_cluster_confirm_index_is_max_member_confirm() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 100.0),
        _swing(6, PivotKind.HIGH, 100.05),
    )
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 100.05},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    assert pools[0].confirm_index == 8


def test_as_of_excludes_later_confirmations() -> None:
    swings = _base() + (_swing(10, PivotKind.HIGH, 110.0),)
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 6: 90.0, 10: 105.0},
        low_overrides={6: 90.0},
    )
    pools = build_liquidity_pools(swings, high, low, atr, as_of_index=10)

    high_pools = [pool for pool in pools if pool.kind is LiquidityKind.SWING_HIGH]
    assert len(high_pools) == 1, f"confirm=12 的高点不应出现，实际 {pools}"
    assert high_pools[0].index == 2


def test_as_of_hides_future_sweeps() -> None:
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 11: 101.0},
        low_overrides={6: 90.0},
    )
    pools = build_liquidity_pools(_base(), high, low, atr, as_of_index=10)

    high_pool = next(pool for pool in pools if pool.kind is LiquidityKind.SWING_HIGH)
    assert high_pool.swept_index is None, "as_of=10 时看不到 index=11 的刺破"


def test_empty_swings_returns_empty() -> None:
    high, low, atr = _arrays(12, high_default=95.0, low_default=92.0)

    assert build_liquidity_pools((), high, low, atr, as_of_index=10) == ()


def test_untapped_pools_filters_swept() -> None:
    high, low, atr = _arrays(
        12,
        high_default=95.0,
        low_default=92.0,
        high_overrides={2: 100.0, 9: 101.0},
        low_overrides={6: 90.0},
    )
    pools = build_liquidity_pools(_base(), high, low, atr, as_of_index=10)

    remaining = untapped_pools(pools)

    assert len(remaining) == 1
    assert remaining[0].kind is LiquidityKind.SWING_LOW
