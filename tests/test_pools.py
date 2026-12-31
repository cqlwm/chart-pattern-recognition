"""目标池测试：最近可用池、已破/未确认排除、固定 R 规则。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.pools import (
    PoolIndex,
    TargetRule,
    build_pool_index,
    nearest_pool,
    resolve_target,
)
from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.zigzag import PivotKind


def _swing(index: int, price: float, kind: PivotKind, confirm: int | None = None) -> Swing:
    return Swing(
        index=index,
        confirm_index=index + 2 if confirm is None else confirm,
        kind=kind,
        price=price,
        amplitude_atr=1.0,
    )


def _pools() -> tuple[tuple[Swing, ...], PoolIndex]:
    swings = (
        _swing(2, 90.0, PivotKind.LOW),
        _swing(10, 110.0, PivotKind.HIGH),
        _swing(20, 120.0, PivotKind.HIGH),
        _swing(30, 130.0, PivotKind.HIGH),
    )
    return swings, build_pool_index(swings)


def test_nearest_pool_picks_closest_above() -> None:
    _, pools = _pools()

    pool = nearest_pool(pools, {}, entry=100.0, trigger_index=26, direction=1)

    assert pool is not None
    assert pool.price == 110.0


def test_nearest_pool_skips_broken_level() -> None:
    swings, pools = _pools()
    broken = (swings[1].index, swings[1].kind)

    pool = nearest_pool(pools, {broken: 12}, entry=100.0, trigger_index=26, direction=1)

    assert pool is not None
    assert pool.price == 120.0, "110 的池已在 12 被突破，不能再当目标"


def test_nearest_pool_skips_unconfirmed_level() -> None:
    _, pools = _pools()

    pool = nearest_pool(pools, {}, entry=100.0, trigger_index=20, direction=1)

    assert pool is not None
    assert pool.price == 110.0, "120 的池确认于 22，触发根 20 时不可见"


def test_nearest_pool_supports_short_side() -> None:
    swings = (
        _swing(2, 130.0, PivotKind.HIGH),
        _swing(10, 90.0, PivotKind.LOW),
        _swing(20, 80.0, PivotKind.LOW),
    )
    pools = build_pool_index(swings)

    pool = nearest_pool(pools, {}, entry=100.0, trigger_index=26, direction=-1)

    assert pool is not None
    assert pool.price == 90.0


def test_nearest_pool_returns_none_when_nothing_available() -> None:
    _, pools = _pools()

    assert nearest_pool(pools, {}, entry=200.0, trigger_index=26, direction=1) is None


def test_nearest_pool_rejects_invalid_direction() -> None:
    _, pools = _pools()

    with pytest.raises(ValueError, match="direction"):
        nearest_pool(pools, {}, entry=100.0, trigger_index=26, direction=0)


def test_fixed_target_rules() -> None:
    _, pools = _pools()

    for rule, expected in ((TargetRule.FIXED_2R, 110.0), (TargetRule.FIXED_3R, 115.0)):
        resolved = resolve_target(
            rule,
            entry=100.0,
            risk=5.0,
            direction=1,
            pools=pools,
            break_at={},
            trigger_index=26,
        )
        assert resolved is not None
        assert resolved[0] == pytest.approx(expected)
        assert resolved[1] is None
