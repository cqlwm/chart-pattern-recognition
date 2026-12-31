"""策略层共用的关键位工具。

`visible_pivot_series` 把已确认折点铺成逐 bar 可见的价格序列；
`select_key_level_target` 在已确认对侧折点中选满足最小盈亏比的最近目标。
两个函数都只依赖 `zigzag` 的值对象，不 import 指标、评估或 server。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from ..core.zigzag import PivotKind, ZigzagPivot


def visible_pivot_pair_series(
    pivots: Sequence[ZigzagPivot], length: int, kind: PivotKind
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """逐 bar 的「最近已确认同向折点」与「上一个已确认同向折点」价格。

    两序列都只在 `confirm_index <= i` 时可见，未确认或不足时填 NaN；用于判定
    当前确认折点相对上一个同向折点是 LH（高点更低）还是 HL（低点更高）。
    """
    events: list[tuple[int, float]] = [
        (int(pivot.confirm_index), float(pivot.price))
        for pivot in pivots
        if pivot.kind is kind and pivot.confirm_index is not None
    ]
    current_values = np.full(length, np.nan, dtype=np.float64)
    previous_values = np.full(length, np.nan, dtype=np.float64)
    latest = np.nan
    previous = np.nan
    cursor = 0
    for i in range(length):
        while cursor < len(events) and events[cursor][0] <= i:
            previous = latest
            latest = events[cursor][1]
            cursor += 1
        current_values[i] = latest
        previous_values[i] = previous
    return current_values, previous_values


def visible_pivot_series(
    pivots: Sequence[ZigzagPivot], length: int, kind: PivotKind
) -> NDArray[np.float64]:
    """逐 bar 的「最近已确认同向折点」价格；`confirm_index <= i` 才可见，否则 NaN。"""
    current, _ = visible_pivot_pair_series(pivots, length, kind)
    return current


def select_key_level_target(
    pivots: Sequence[ZigzagPivot],
    *,
    direction: int,
    entry: float,
    risk: float,
    min_rr: float,
    lookback: int,
    as_of_index: int,
) -> float | None:
    """选择满足最小盈亏比的最近对侧关键位。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        完整折点序列；函数只使用 `confirm_index <= as_of_index` 的已确认折点。
    direction : int
        1 = 做多（找上方高点），-1 = 做空（找下方低点）。
    entry, risk : float
        入场价与止损距离。
    min_rr : float
        目标距离至少为 risk 的多少倍。
    lookback : int
        只考虑最近多少个已确认折点。
    as_of_index : int
        触发根下标；不得使用该根之后才确认的折点。
    """
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 1 或 -1")
    visible = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= as_of_index
        and pivot.index < as_of_index
    ][-lookback:]
    minimum = min_rr * risk
    if direction < 0:
        prices = sorted(
            {
                pivot.price
                for pivot in visible
                if pivot.kind is PivotKind.LOW and pivot.price < entry
            },
            reverse=True,
        )
        for price in prices:
            if entry - price >= minimum:
                return price
        return None
    prices = sorted(
        {
            pivot.price
            for pivot in visible
            if pivot.kind is PivotKind.HIGH and pivot.price > entry
        }
    )
    for price in prices:
        if price - entry >= minimum:
            return price
    return None
