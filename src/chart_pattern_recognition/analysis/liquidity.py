"""流动性池：未扫摆动点与等高等低聚类。

口径见 `.memory/02-domain-model.md` 的 `LiquidityPool`：

- 只使用 `confirm_index <= as_of_index` 的摆动点；刺破判定要求 `confirm_index < index`。
- 单个摆动点用 `first_pierce_map` 计算首次刺破；未被刺破时 `swept_index=None`。
- 等高等低按同类 Swing 的价格排序，以簇内首个成员为锚，价格差
  `<= equal_tolerance_atr * ATR[anchor.confirm_index]` 贪心成簇。
- 簇代表价取极值（高点 max、低点 min）；簇的 `swept_index` 从 `confirm_index + 1`
  起逐根扫描，避免把簇成立前的刺破算进来。
- 该模块只服务图表标注，不参与 `pools.py` 的目标选择。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind
from .swings import Swing, first_pierce_map

__all__ = [
    "DEFAULT_LIQUIDITY_SPEC",
    "LiquidityKind",
    "LiquidityPool",
    "LiquiditySpec",
    "build_liquidity_pools",
    "untapped_pools",
]


class LiquidityKind(StrEnum):
    """流动性池类型。"""

    SWING_HIGH = "swing_high"
    SWING_LOW = "swing_low"
    EQUAL_HIGHS = "equal_highs"
    EQUAL_LOWS = "equal_lows"


@dataclass(frozen=True, slots=True)
class LiquiditySpec:
    """流动性池参数；`liquidity-v1` 之后不得原地调参。"""

    version: str = "liquidity-v1"
    equal_tolerance_atr: float = 0.1
    min_equal_members: int = 2

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.equal_tolerance_atr < 0.0:
            raise ValueError("equal_tolerance_atr 不能为负")
        if self.min_equal_members < 2:
            raise ValueError("min_equal_members 必须至少为 2")


DEFAULT_LIQUIDITY_SPEC = LiquiditySpec()


@dataclass(frozen=True, slots=True)
class LiquidityPool:
    """一个未扫或已扫的流动性池。"""

    kind: LiquidityKind
    price: float
    price_low: float
    price_high: float
    index: int
    confirm_index: int
    member_count: int
    member_indices: tuple[int, ...]
    swept_index: int | None


def build_liquidity_pools(
    swings: Sequence[Swing],
    high: ArrayLike,
    low: ArrayLike,
    atr: ArrayLike,
    *,
    as_of_index: int,
    spec: LiquiditySpec = DEFAULT_LIQUIDITY_SPEC,
) -> tuple[LiquidityPool, ...]:
    """返回 `as_of_index` 时可见的全部流动性池（含已扫）。

    Raises
    ------
    ValueError
        `high / low / atr` 长度不一致，或 `as_of_index` 越界。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(high_arr.shape[0])
    if low_arr.shape[0] != n or atr_arr.shape[0] != n:
        raise ValueError("high / low / atr 长度必须一致")
    if n == 0:
        return ()
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")

    visible = tuple(
        sorted(
            (
                swing
                for swing in swings
                if 0 <= swing.index < n and 0 <= swing.confirm_index <= as_of_index
            ),
            key=lambda swing: (swing.confirm_index, swing.index),
        )
    )
    if not visible:
        return ()

    truncated_high = high_arr[: as_of_index + 1]
    truncated_low = low_arr[: as_of_index + 1]
    pierce = first_pierce_map(visible, truncated_high, truncated_low)

    pools: list[LiquidityPool] = []
    consumed: set[tuple[int, PivotKind]] = set()

    for kind, members in (
        (LiquidityKind.EQUAL_HIGHS, _cluster(visible, PivotKind.HIGH, atr_arr, spec)),
        (LiquidityKind.EQUAL_LOWS, _cluster(visible, PivotKind.LOW, atr_arr, spec)),
    ):
        for cluster in members:
            if len(cluster) < spec.min_equal_members:
                continue
            pool = _equal_pool(
                kind,
                cluster,
                high_arr,
                low_arr,
                as_of_index,
            )
            pools.append(pool)
            consumed.update((swing.index, swing.kind) for swing in cluster)

    for swing in visible:
        if (swing.index, swing.kind) in consumed:
            continue
        pools.append(
            LiquidityPool(
                kind=(
                    LiquidityKind.SWING_HIGH
                    if swing.kind is PivotKind.HIGH
                    else LiquidityKind.SWING_LOW
                ),
                price=swing.price,
                price_low=swing.price,
                price_high=swing.price,
                index=swing.index,
                confirm_index=swing.confirm_index,
                member_count=1,
                member_indices=(swing.index,),
                swept_index=pierce.get((swing.index, swing.kind)),
            )
        )

    return tuple(
        sorted(
            pools,
            key=lambda pool: (pool.confirm_index, pool.price, pool.kind.value),
        )
    )


def untapped_pools(
    pools: Sequence[LiquidityPool],
) -> tuple[LiquidityPool, ...]:
    """只返回尚未被刺破的池。"""
    return tuple(pool for pool in pools if pool.swept_index is None)


def _cluster(
    swings: Sequence[Swing],
    kind: PivotKind,
    atr: np.ndarray,
    spec: LiquiditySpec,
) -> tuple[tuple[Swing, ...], ...]:
    ordered = sorted(
        (swing for swing in swings if swing.kind is kind),
        key=lambda swing: (swing.price, swing.index),
    )
    clusters: list[tuple[Swing, ...]] = []
    current: list[Swing] = []
    anchor: Swing | None = None
    for swing in ordered:
        if anchor is None or not _within_tolerance(swing, anchor, atr, spec):
            if current:
                clusters.append(tuple(current))
            current = [swing]
            anchor = swing
        else:
            current.append(swing)
    if current:
        clusters.append(tuple(current))
    return tuple(clusters)


def _within_tolerance(
    swing: Swing,
    anchor: Swing,
    atr: np.ndarray,
    spec: LiquiditySpec,
) -> bool:
    confirm = anchor.confirm_index
    if not 0 <= confirm < atr.shape[0]:
        return False
    atr_value = float(atr[confirm])
    if not isfinite(atr_value) or atr_value <= 0.0:
        return False
    return abs(swing.price - anchor.price) <= spec.equal_tolerance_atr * atr_value


def _equal_pool(
    kind: LiquidityKind,
    cluster: Sequence[Swing],
    high: np.ndarray,
    low: np.ndarray,
    as_of_index: int,
) -> LiquidityPool:
    is_high = kind is LiquidityKind.EQUAL_HIGHS
    representative = (
        max(cluster, key=lambda swing: (swing.price, -swing.index))
        if is_high
        else min(cluster, key=lambda swing: (swing.price, swing.index))
    )
    confirm_index = max(swing.confirm_index for swing in cluster)
    price = representative.price
    return LiquidityPool(
        kind=kind,
        price=price,
        price_low=min(swing.price for swing in cluster),
        price_high=max(swing.price for swing in cluster),
        index=representative.index,
        confirm_index=confirm_index,
        member_count=len(cluster),
        member_indices=tuple(swing.index for swing in cluster),
        swept_index=_first_sweep(
            high,
            low,
            price,
            confirm_index,
            as_of_index,
            high_pool=is_high,
        ),
    )


def _first_sweep(
    high: np.ndarray,
    low: np.ndarray,
    price: float,
    confirm_index: int,
    as_of_index: int,
    *,
    high_pool: bool,
) -> int | None:
    for index in range(confirm_index + 1, as_of_index + 1):
        if high_pool and float(high[index]) > price:
            return index
        if not high_pool and float(low[index]) < price:
            return index
    return None
