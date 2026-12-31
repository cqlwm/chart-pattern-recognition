"""逐笔筹码分布：沿 ZigZag 折线，统计每一笔区间内的成交量-价格分布。

口径（`leg-chip-distribution-v1`）：
- "一笔" = 相邻 ZigZag 折点的连接（直接复用 `chanlun.bi.build_bis`）；
- 只统计该笔区间 `(start_index, end_index]` 内的 K 线成交量（不含起点
  折点根、含终点折点根，相邻笔不重叠）；
- 笔内不做时间衰减，成交量按与 `chip_distribution` 相同的三角分布
  （峰值 = (H+L+C)/3）分配到对数价格格子，即"这一笔自己堆出的筹码"；
- 折点确认后可见：`known_index` 取笔终点折点的 `confirm_index`，未确认
  末笔为 None（前端可 provisional 展示）。

输出只做描述/展示，不是交易信号，也不进 evidence。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import ZigzagPivot
from .chanlun.bi import build_bis
from .chanlun.model import BiDirection
from .chip_distribution import ChipBin, ChipPeak, volume_profile

__all__ = [
    "DEFAULT_LEG_CHIP_SPEC",
    "LEG_CHIP_VERSION",
    "LegChip",
    "LegChipSpec",
    "build_leg_chips",
]

LEG_CHIP_VERSION = "leg-chip-distribution-v1"


@dataclass(frozen=True, slots=True)
class LegChipSpec:
    """逐笔筹码口径；`leg-chip-distribution-v1` 之后不得原地调参。"""

    version: str = LEG_CHIP_VERSION
    n_bins: int = 48
    peak_cluster_ratio: float = 0.35
    peak_min_share: float = 0.05

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.n_bins < 2:
            raise ValueError("n_bins 必须 >= 2")
        if (
            not isfinite(self.peak_cluster_ratio)
            or not 0.0 < self.peak_cluster_ratio <= 1.0
        ):
            raise ValueError("peak_cluster_ratio 必须在 (0, 1]")
        if not isfinite(self.peak_min_share) or not 0.0 < self.peak_min_share <= 1.0:
            raise ValueError("peak_min_share 必须在 (0, 1]")


DEFAULT_LEG_CHIP_SPEC = LegChipSpec()


@dataclass(frozen=True, slots=True)
class LegChip:
    """一笔的筹码分布（只依赖该笔已走出的 K 线）。"""

    start_index: int
    end_index: int
    start_price: float
    end_price: float
    direction: BiDirection
    confirmed: bool
    known_index: int | None
    total_volume: float
    average_cost: float
    poc: float
    poc_share: float
    peaks: tuple[ChipPeak, ...]
    bins: tuple[ChipBin, ...]


def build_leg_chips(
    pivots: Sequence[ZigzagPivot],
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    spec: LegChipSpec = DEFAULT_LEG_CHIP_SPEC,
) -> tuple[LegChip, ...]:
    """为相邻折点构成的每一笔生成筹码分布；无成交量的笔跳过。

    Raises
    ------
    ValueError
        OHLCV 不等长或非有限值/负成交量/`high < low`/非正价格；
        折点不合法（由 `build_bis` 校验）或折点索引越界。
    """
    bis = build_bis(pivots)
    if not bis:
        return ()
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    volume_arr = np.asarray(volume, dtype=np.float64)
    size = high_arr.shape[0]
    if high_arr.ndim != 1 or any(
        arr.ndim != 1 or arr.shape[0] != size
        for arr in (low_arr, close_arr, volume_arr)
    ):
        raise ValueError("high / low / close / volume 必须等长的一维序列")
    last_index = max(bi.end_index for bi in bis)
    if last_index >= size:
        raise ValueError("笔终点索引越界")

    chips: list[LegChip] = []
    for bi in bis:
        start = bi.start_index + 1
        stop = bi.end_index + 1
        profile = volume_profile(
            high_arr[start:stop],
            low_arr[start:stop],
            close_arr[start:stop],
            volume_arr[start:stop],
            n_bins=spec.n_bins,
            peak_cluster_ratio=spec.peak_cluster_ratio,
            peak_min_share=spec.peak_min_share,
        )
        if profile is None:
            continue
        chips.append(
            LegChip(
                start_index=bi.start_index,
                end_index=bi.end_index,
                start_price=bi.start_price,
                end_price=bi.end_price,
                direction=bi.direction,
                confirmed=bi.confirmed,
                known_index=bi.known_index,
                total_volume=profile.total_volume,
                average_cost=profile.average_cost,
                poc=profile.poc,
                poc_share=profile.poc_share,
                peaks=profile.peaks,
                bins=profile.bins,
            )
        )
    return tuple(chips)