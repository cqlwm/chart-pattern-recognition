"""L4.5b 价格-only ATR ZigZag：SMC 老流动性（LTH）折点。

规则见 `.memory/09-preregistration-smc-lth.md`。纯函数：ATR 由调用方传入，
本模块不读盘、不触网、不看未来。

关键口径：

- 从运行极值回撤 `k × ATR[extreme_index]` 且以 **close** 确认；
- 折点价格取极值根的 `high` / `low`，`confirm_index` 是触发回撤的 K 线；
- 严格交替；同一根只在初始无方向阶段可能同时触发，高点优先；
- 第一个折点的反向参照取「极值之前的运行反侧极值」，后续折点取前一个折点。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind
from .swings import Swing

__all__ = [
    "DEFAULT_PRICE_ZIGZAG_SPEC",
    "PriceZigzagSpec",
    "detect_price_zigzag",
]


@dataclass(frozen=True, slots=True)
class PriceZigzagSpec:
    """LTH 折点参数；`smc-lth-v1` 之后不得原地调参。"""

    version: str = "smc-lth-v1"
    k: float = 3.5

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not isfinite(self.k) or self.k <= 0.0:
            raise ValueError("k 必须为正的有限数")


DEFAULT_PRICE_ZIGZAG_SPEC = PriceZigzagSpec()


def detect_price_zigzag(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: PriceZigzagSpec = DEFAULT_PRICE_ZIGZAG_SPEC,
) -> tuple[Swing, ...]:
    """扫描整段行情，返回严格交替的 LTH 折点。

    Raises
    ------
    ValueError
        `high / low / close / atr` 长度不一致。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(high_arr.shape[0])
    if (
        low_arr.shape[0] != n
        or close_arr.shape[0] != n
        or atr_arr.shape[0] != n
    ):
        raise ValueError("high / low / close / atr 长度必须一致")
    if n == 0:
        return ()

    valid = np.flatnonzero(np.isfinite(atr_arr))
    if valid.shape[0] == 0:
        return ()
    start = int(valid[0])

    raw: list[tuple[int, PivotKind, float, int, float]] = []
    direction = 0
    high_index = start
    high_price = float(high_arr[start])
    low_index = start
    low_price = float(low_arr[start])
    low_before_high = low_price
    high_before_low = high_price

    for index in range(start + 1, n):
        if not isfinite(float(atr_arr[index])):
            continue

        if direction == 0:
            if high_arr[index] > high_price:
                high_index = index
                high_price = float(high_arr[index])
                low_before_high = low_price
            if low_arr[index] < low_price:
                low_index = index
                low_price = float(low_arr[index])
                high_before_low = high_price

            if close_arr[index] <= high_price - spec.k * float(atr_arr[high_index]):
                raw.append((high_index, PivotKind.HIGH, high_price, index, low_before_high))
                direction = -1
                low_index, low_price = _extremum(low_arr, high_index, index, higher=False)
            elif close_arr[index] >= low_price + spec.k * float(atr_arr[low_index]):
                raw.append((low_index, PivotKind.LOW, low_price, index, high_before_low))
                direction = 1
                high_index, high_price = _extremum(high_arr, low_index, index, higher=True)
        elif direction > 0:
            if high_arr[index] > high_price:
                high_index = index
                high_price = float(high_arr[index])
            if close_arr[index] <= high_price - spec.k * float(atr_arr[high_index]):
                opposite = float(raw[-1][2])
                raw.append((high_index, PivotKind.HIGH, high_price, index, opposite))
                direction = -1
                low_index, low_price = _extremum(low_arr, high_index, index, higher=False)
        else:
            if low_arr[index] < low_price:
                low_index = index
                low_price = float(low_arr[index])
            if close_arr[index] >= low_price + spec.k * float(atr_arr[low_index]):
                opposite = float(raw[-1][2])
                raw.append((low_index, PivotKind.LOW, low_price, index, opposite))
                direction = 1
                high_index, high_price = _extremum(high_arr, low_index, index, higher=True)

    swings: list[Swing] = []
    for index, kind, price, confirm, opposite in raw:
        atr_at = float(atr_arr[confirm])
        amplitude = (
            abs(price - opposite) / atr_at
            if isfinite(atr_at) and atr_at > 0.0
            else 0.0
        )
        swings.append(
            Swing(
                index=index,
                confirm_index=confirm,
                kind=kind,
                price=price,
                amplitude_atr=amplitude,
            )
        )
    return tuple(swings)


def _extremum(
    values: NDArray[np.float64],
    start: int,
    end: int,
    *,
    higher: bool,
) -> tuple[int, float]:
    """返回 `(start, end]` 内极值的位置与价格；区间为空时取 `end`。

    并列取最早一根，与 `ZigzagPivot` 的段内极值口径一致。
    """
    segment = values[start + 1 : end + 1]
    if segment.shape[0] == 0:
        return end, float(values[end])
    offset = int(np.argmax(segment)) if higher else int(np.argmin(segment))
    index = start + 1 + offset
    return index, float(values[index])
