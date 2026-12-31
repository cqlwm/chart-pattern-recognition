"""FVG（Fair Value Gap）事实层。

三根 K 线的无重叠缺口：

- 看涨：`low[i] > high[i-2]`，区间 `[high[i-2], low[i]]`；
- 看跌：`high[i] < low[i-2]`，区间 `[high[i], low[i-2]]`。

只负责几何、失效与年龄，不计算收益。失效定义为形成后第一根收盘越过缺口
远端（看涨 `close < gap_low`，看跌 `close > gap_high`）；年龄按 HTF 根数计。
4h 与 15m 的因果映射由 `map_ltf_to_htf_bar` 负责：同一时刻收盘的 HTF 不可用。
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
from numpy.typing import NDArray


class FvgSide(IntEnum):
    """缺口方向：看涨 +1，看跌 −1。"""

    BULLISH = 1
    BEARISH = -1


@dataclass(frozen=True, slots=True)
class Fvg:
    """一个已形成的 FVG；`expires_index` 是开区间上界。"""

    side: FvgSide
    formed_index: int
    expires_index: int
    gap_low: float
    gap_high: float
    height_atr: float

    def contains(self, price: float) -> bool:
        """价格是否落在缺口区间内（含边界）。"""
        return self.gap_low <= price <= self.gap_high


@dataclass(frozen=True, slots=True)
class FvgIndex:
    """同向 FVG 的时间索引；把“区间内最早形成”查询从 O(F) 降到 O(log F + c)。"""

    side: FvgSide
    fvgs: tuple[Fvg, ...]
    formed: tuple[int, ...]

    @classmethod
    def build(cls, fvgs: tuple[Fvg, ...], side: FvgSide) -> FvgIndex:
        selected = sorted(
            (fvg for fvg in fvgs if fvg.side is side),
            key=lambda fvg: fvg.formed_index,
        )
        ordered = tuple(selected)
        return cls(
            side=side,
            fvgs=ordered,
            formed=tuple(fvg.formed_index for fvg in ordered),
        )

    def first_in_range(
        self, *, start_index: int, end_index: int, active_at: int
    ) -> Fvg | None:
        """区间内最早形成、且 `active_at` 时仍有效的 FVG；没有返回 None。

        区间为闭区间；有效性为 `formed_index <= active_at < expires_index`。
        """
        if end_index < start_index:
            return None
        index = bisect_left(self.formed, start_index)
        while index < len(self.fvgs):
            fvg = self.fvgs[index]
            if fvg.formed_index > end_index:
                return None
            if fvg.expires_index > active_at:
                return fvg
            index += 1
        return None


def detect_fvgs(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    *,
    min_gap_atr: float = 0.25,
    max_age_bars: int = 100,
) -> tuple[Fvg, ...]:
    """检测全部三根 FVG，并写入失效/年龄上界。

    `atr` 与 `high/low/close` 等长，使用形成根 `i` 的 ATR 做缺口归一化。
    `expires_index = min(length, i + max_age_bars + 1, 首次失效根)`。
    """
    length = _validate_arrays(high, low, close, atr)
    if min_gap_atr < 0.0:
        raise ValueError(f"min_gap_atr 不能为负，实际 {min_gap_atr}")
    if max_age_bars < 1:
        raise ValueError(f"max_age_bars 必须 >= 1，实际 {max_age_bars}")
    if length < 3:
        return ()

    found: list[Fvg] = []
    for index in range(2, length):
        atr_value = float(atr[index])
        if not np.isfinite(atr_value) or atr_value <= 0.0:
            continue

        bullish = float(low[index]) > float(high[index - 2])
        bearish = float(high[index]) < float(low[index - 2])
        if not (bullish or bearish):
            continue

        if bullish:
            side = FvgSide.BULLISH
            gap_low = float(high[index - 2])
            gap_high = float(low[index])
        else:
            side = FvgSide.BEARISH
            gap_low = float(high[index])
            gap_high = float(low[index - 2])

        height = gap_high - gap_low
        if height < min_gap_atr * atr_value:
            continue

        invalid_index = length
        # 只需扫描到年龄上界 `index + max_age_bars + 1`：最终结果取 min 时与扫到全段末尾严格等价
        scan_stop = min(length, index + max_age_bars + 1)
        for later in range(index + 1, scan_stop):
            later_close = float(close[later])
            if side is FvgSide.BULLISH and later_close < gap_low:
                invalid_index = later
                break
            if side is FvgSide.BEARISH and later_close > gap_high:
                invalid_index = later
                break

        expires = min(length, index + max_age_bars + 1, invalid_index)
        found.append(
            Fvg(
                side=side,
                formed_index=index,
                expires_index=expires,
                gap_low=gap_low,
                gap_high=gap_high,
                height_atr=height / atr_value,
            )
        )
    return tuple(found)


def active_fvgs_by_bar(
    fvgs: tuple[Fvg, ...], bars: int
) -> tuple[tuple[Fvg, ...], ...]:
    """把 FVG 铺到每根 HTF bar 上；`formed_index <= b < expires_index`。

    返回的每个 tuple 按形成顺序排列；`select_fvg` 从后往前取最近的。
    """
    if bars < 0:
        raise ValueError(f"bars 不能为负，实际 {bars}")
    active: list[list[Fvg]] = [[] for _ in range(bars)]
    for fvg in fvgs:
        start = max(0, fvg.formed_index)
        end = min(bars, fvg.expires_index)
        for bar in range(start, end):
            active[bar].append(fvg)
    return tuple(tuple(row) for row in active)


def select_fvg(
    active: tuple[Fvg, ...], side: FvgSide, price: float
) -> Fvg | None:
    """在活动列表里取最近的、同向的、包含价格的 FVG；没有返回 None。"""
    for fvg in reversed(active):
        if fvg.side is side and fvg.contains(price):
            return fvg
    return None


def first_fvg_in_range(
    fvgs: tuple[Fvg, ...],
    side: FvgSide,
    *,
    start_index: int,
    end_index: int,
    active_at: int,
) -> Fvg | None:
    """区间内最早形成、且 `active_at` 时仍有效的同向 FVG；没有返回 None。

    单次查询的便捷入口；需要重复查询时先 `FvgIndex.build` 建索引。
    """
    return FvgIndex.build(fvgs, side).first_in_range(
        start_index=start_index,
        end_index=end_index,
        active_at=active_at,
    )


def map_ltf_to_htf_bar(
    ltf_times: NDArray[np.int64],
    htf_times: NDArray[np.int64],
    *,
    ltf_bar_seconds: int,
    htf_bar_seconds: int,
) -> NDArray[np.int64]:
    """把每个 LTF 根的收盘映射到「严格早于它收盘」的最后一根 HTF 下标。

    HTF 与 LTF 在同一时刻收盘时，HTF 不可用（返回前一根），避免同根前视。
    无可用 HTF 时返回 −1。
    """
    if ltf_bar_seconds <= 0 or htf_bar_seconds <= 0:
        raise ValueError("bar_seconds 必须为正")
    if ltf_times.ndim != 1 or htf_times.ndim != 1:
        raise ValueError("时间序列必须是一维")
    if htf_times.size == 0:
        return np.full(ltf_times.shape[0], -1, dtype=np.int64)
    if np.any(np.diff(htf_times) <= 0):
        raise ValueError("htf_times 必须严格升序")

    htf_close = htf_times + htf_bar_seconds
    ltf_close = ltf_times + ltf_bar_seconds
    positions = np.searchsorted(htf_close, ltf_close, side="left") - 1
    return positions.astype(np.int64)


def _validate_arrays(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
) -> int:
    lengths = {high.shape[0], low.shape[0], close.shape[0], atr.shape[0]}
    if len(lengths) != 1:
        raise ValueError(f"high/low/close/atr 必须等长，实际 {sorted(lengths)}")
    return high.shape[0]
