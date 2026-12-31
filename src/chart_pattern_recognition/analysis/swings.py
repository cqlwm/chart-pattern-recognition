"""L4.5b 分形摆动点：SMC 结构事实层。

口径见 `.memory/02-domain-model.md` 的 `Swing`：

- 高点：`high[i]` 严格大于左右各 `left_bars` / `right_bars` 根；低点镜像。
- 两侧严格比较，因此等高点在 `smc-v1` 不成点，也不构成流动性池（已知限制）。
- `confirm_index = index + right_bars`，即右侧窗口走完的那一刻；任何"当时可见"的判断
  必须用它，不能用 `index`。
- 幅度 = 与之前最近一个**已确认反向**摆动点的距离 / `ATR[confirm_index]`；
  没有反向点时整点丢弃。反向点取几何候选（未经幅度过滤），避免级联丢弃。
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.zigzag import PivotKind

__all__ = [
    "DEFAULT_SWING_SPEC",
    "Swing",
    "SwingSpec",
    "detect_swings",
    "first_pierce_map",
    "swings_visible_at",
]


@dataclass(frozen=True, slots=True)
class SwingSpec:
    """摆动点参数；`smc-v1` 之后不得原地调参。"""

    version: str = "smc-v1"
    left_bars: int = 2
    right_bars: int = 2
    min_amplitude_atr: float = 0.5

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.left_bars < 1:
            raise ValueError("left_bars 必须 >= 1")
        if self.right_bars < 1:
            raise ValueError("right_bars 必须 >= 1")
        if self.min_amplitude_atr < 0.0:
            raise ValueError("min_amplitude_atr 不能为负")


DEFAULT_SWING_SPEC = SwingSpec()


@dataclass(frozen=True, slots=True)
class Swing:
    """一个已确认的摆动点（值对象）。

    Attributes
    ----------
    index : int
        极值所在 K 线位置。
    confirm_index : int
        可知时刻，恒为 `index + right_bars`。
    kind : PivotKind
        高点 `HIGH` 或低点 `LOW`。
    price : float
        高点取 `high[index]`，低点取 `low[index]`。
    amplitude_atr : float
        与之前最近反向摆动点的距离 / `ATR[confirm_index]`。
    """

    index: int
    confirm_index: int
    kind: PivotKind
    price: float
    amplitude_atr: float


def detect_swings(
    df: DataFrame,
    atr: ArrayLike,
    *,
    spec: SwingSpec = DEFAULT_SWING_SPEC,
) -> tuple[Swing, ...]:
    """扫描整段行情，返回所有已确认摆动点。

    Raises
    ------
    ValueError
        `atr` 长度与行情不一致。
    """
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(high.shape[0])
    if atr_arr.shape[0] != n:
        raise ValueError("atr 长度必须与行情一致")
    if n < spec.left_bars + spec.right_bars + 1:
        return ()

    candidates: list[tuple[int, PivotKind, float]] = []
    for i in range(spec.left_bars, n - spec.right_bars):
        if _is_extreme(high, i, spec.left_bars, spec.right_bars, higher=True):
            candidates.append((i, PivotKind.HIGH, float(high[i])))
        if _is_extreme(low, i, spec.left_bars, spec.right_bars, higher=False):
            candidates.append((i, PivotKind.LOW, float(low[i])))

    swings: list[Swing] = []
    last_high: tuple[int, float] | None = None
    last_low: tuple[int, float] | None = None
    for index, kind, price in candidates:
        previous = last_low if kind is PivotKind.HIGH else last_high
        amplitude = _amplitude(previous, price, atr_arr[index + spec.right_bars])
        if amplitude is not None and amplitude >= spec.min_amplitude_atr:
            swings.append(
                Swing(
                    index=index,
                    confirm_index=index + spec.right_bars,
                    kind=kind,
                    price=price,
                    amplitude_atr=amplitude,
                )
            )
        if kind is PivotKind.HIGH:
            last_high = (index, price)
        else:
            last_low = (index, price)
    return tuple(swings)


def swings_visible_at(swings: Sequence[Swing], as_of_index: int) -> tuple[Swing, ...]:
    """只返回 `confirm_index <= as_of_index` 的摆动点。"""
    return tuple(swing for swing in swings if swing.confirm_index <= as_of_index)


def first_pierce_map(
    swings: Sequence[Swing],
    high: ArrayLike,
    low: ArrayLike,
) -> dict[tuple[int, PivotKind], int]:
    """每个摆动点被首次刺破的 K 线位置。

    高点被 `high > price` 刺破，低点被 `low < price` 刺破；只在
    `confirm_index < index` 的 K 线上判定，因此结果与"当时能看见什么"一致。
    未被刺破的摆动点不出现在字典里。键是 `(index, kind)`：同一根 K 线可以同时是高点
    和低点（外包线），只用 `index` 会互相覆盖。

    Raises
    ------
    ValueError
        行情长度不一致。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    n = int(high_arr.shape[0])
    if low_arr.shape[0] != n:
        raise ValueError("high / low 长度必须一致")

    result: dict[tuple[int, PivotKind], int] = {}
    pending_low_prices: list[float] = []
    pending_low_swings: list[Swing] = []
    pending_high_prices: list[float] = []
    pending_high_swings: list[Swing] = []
    cursor = 0
    for index in range(n):
        while cursor < len(swings) and swings[cursor].confirm_index < index:
            swing = swings[cursor]
            if swing.kind is PivotKind.LOW:
                position = bisect_left(pending_low_prices, -swing.price)
                pending_low_prices.insert(position, -swing.price)
                pending_low_swings.insert(position, swing)
            else:
                position = bisect_left(pending_high_prices, swing.price)
                pending_high_prices.insert(position, swing.price)
                pending_high_swings.insert(position, swing)
            cursor += 1

        low_cut = bisect_left(pending_low_prices, -float(low_arr[index]))
        high_cut = bisect_left(pending_high_prices, float(high_arr[index]))
        if low_cut:
            for swing in pending_low_swings[:low_cut]:
                result[(swing.index, swing.kind)] = index
            del pending_low_prices[:low_cut]
            del pending_low_swings[:low_cut]
        if high_cut:
            for swing in pending_high_swings[:high_cut]:
                result[(swing.index, swing.kind)] = index
            del pending_high_prices[:high_cut]
            del pending_high_swings[:high_cut]
    return result


def _is_extreme(
    values: NDArray[np.float64],
    index: int,
    left: int,
    right: int,
    *,
    higher: bool,
) -> bool:
    center = float(values[index])
    for offset in range(1, left + 1):
        neighbour = float(values[index - offset])
        if not (center > neighbour if higher else center < neighbour):
            return False
    for offset in range(1, right + 1):
        neighbour = float(values[index + offset])
        if not (center > neighbour if higher else center < neighbour):
            return False
    return True


def _amplitude(
    previous: tuple[int, float] | None,
    price: float,
    atr_at_confirm: float,
) -> float | None:
    if previous is None:
        return None
    if not isfinite(atr_at_confirm) or atr_at_confirm <= 0.0:
        return None
    return abs(price - previous[1]) / atr_at_confirm
