"""对侧摆动点池：按价格排序的查询结构。

目标价与"未被突破"判定共用同一份事实：

- 池一旦被刺破即失效，`first_pierce_map` 记录首次刺破根；
- 查询时要求池的 `confirm_index < trigger_index` 且 `break_index > trigger_index`；
- 多头取上方**最近**的可用高点池，空头取下方最近的可用低点池。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from ..core.zigzag import PivotKind
from .swings import Swing

__all__ = ["PoolIndex", "TargetRule", "build_pool_index", "nearest_pool", "resolve_target"]


class TargetRule(StrEnum):
    """目标价规则；各假设族按需只取其中几档。"""

    POOL = "pool"
    FIXED_2R = "fixed_2r"
    FIXED_3R = "fixed_3r"


@dataclass(frozen=True, slots=True)
class PoolIndex:
    """按价格排序的对侧摆动点。"""

    swings_by_index: Mapping[int, Swing]
    highs: tuple[Swing, ...]
    high_prices: tuple[float, ...]
    lows: tuple[Swing, ...]
    low_prices: tuple[float, ...]


def build_pool_index(swings: tuple[Swing, ...]) -> PoolIndex:
    """把摆动点拆成高点/低点两个按价格升序的序列。"""
    highs = tuple(
        sorted((item for item in swings if item.kind is PivotKind.HIGH), key=lambda item: item.price)
    )
    lows = tuple(
        sorted((item for item in swings if item.kind is PivotKind.LOW), key=lambda item: item.price)
    )
    return PoolIndex(
        swings_by_index={item.index: item for item in swings},
        highs=highs,
        high_prices=tuple(item.price for item in highs),
        lows=lows,
        low_prices=tuple(item.price for item in lows),
    )


def nearest_pool(
    pools: PoolIndex,
    break_at: Mapping[tuple[int, PivotKind], int],
    entry: float,
    trigger_index: int,
    direction: int,
) -> Swing | None:
    """入场价外侧最近且截至触发根未被突破的对侧摆动点。

    Raises
    ------
    ValueError
        `direction` 不是 ±1。
    """
    if direction > 0:
        position = bisect_right(pools.high_prices, entry)
        candidates = pools.highs
    elif direction < 0:
        position = bisect_left(pools.low_prices, entry) - 1
        candidates = pools.lows
    else:
        raise ValueError("direction 必须是 1 或 -1")
    while 0 <= position < len(candidates):
        swing = candidates[position]
        if swing.confirm_index < trigger_index and (
            break_at.get((swing.index, swing.kind), trigger_index + 1) > trigger_index
        ):
            return swing
        position += 1 if direction > 0 else -1
    return None


def resolve_target(
    rule: TargetRule,
    *,
    entry: float,
    risk: float,
    direction: int,
    pools: PoolIndex,
    break_at: Mapping[tuple[int, PivotKind], int],
    trigger_index: int,
) -> tuple[float, Swing | None] | None:
    """按规则返回 `(目标价, 目标摆动点)`；池规则无可用池时返回 None。"""
    if rule is TargetRule.POOL:
        swing = nearest_pool(pools, break_at, entry, trigger_index, direction)
        if swing is None:
            return None
        return swing.price, swing
    multiple = 2.0 if rule is TargetRule.FIXED_2R else 3.0
    return entry + direction * multiple * risk, None
