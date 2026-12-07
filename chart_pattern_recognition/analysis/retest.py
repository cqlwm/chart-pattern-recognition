"""破位后的回抽事实层：影线触碰被破 level、收盘守住、随后入场。

口径见 `.memory/37-preregistration-retest-entry.md`（`retest-entry-v1`）：

- 对每个 level 破位事件，从破位根后一根开始扫描；
- 上破：`low <= level` 且 `close > level` → 回抽守住，fill；
- 下破：`high >= level` 且 `close < level` → fill；
- 首次收盘穿回 level → 破位失败，取消；
- 窗口内出现任何新的 level 破位 → 取消；
- 窗口结束仍未 fill → 作废。

只使用 `j` 根及之前的 OHLC，不使用未来数据；`entry_diff_atr` 为
`direction × (fill_close − break_close) / ATR[fill]`，正值表示回抽入场价更差。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from .structure_breakout import StructureBreakEvent
from .structure_events import StructureEventKind

__all__ = ["RetestEvent", "detect_retests"]


@dataclass(frozen=True, slots=True)
class RetestEvent:
    """一次回抽守住事件。

    Attributes
    ----------
    source : StructureBreakEvent
        触发本次回抽的 level 破位事件。
    index : int
        fill 根（回抽守住根）下标。
    lag : int
        fill 根距离破位根的根数，恒 >= 1。
    entry : float
        fill 根收盘价，即回抽入场价。
    level_price : float
        被破 level。
    direction : int
        与破位方向一致：`+1` 上破，`-1` 下破。
    entry_diff_atr : float | None
        回抽入场价相对破位收盘价的 ATR 差，按方向归一；正值 = 更差，
        负值 = 更优。ATR 无效时为 None。
    """

    source: StructureBreakEvent
    index: int
    lag: int
    entry: float
    level_price: float
    direction: int
    entry_diff_atr: float | None

    @property
    def kind(self) -> StructureEventKind:
        """沿用破位事件的 BOS / CHoCH 分类。"""
        return self.source.kind


def detect_retests(
    events: Sequence[StructureBreakEvent],
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    window_bars: int,
) -> tuple[RetestEvent, ...]:
    """扫描全部破位事件，返回回抽守住事件。

    Raises
    ------
    ValueError
        OHLC / ATR 不是等长一维数组、`window_bars < 1`、或事件方向非 ±1。
    """
    high_arr = _series(high, "high")
    low_arr = _series(low, "low")
    close_arr = _series(close, "close")
    atr_arr = _series(atr, "atr")
    if not (
        high_arr.shape == low_arr.shape == close_arr.shape == atr_arr.shape
    ):
        raise ValueError("high / low / close / atr 必须等长")
    if window_bars < 1:
        raise ValueError("window_bars 必须 >= 1")

    event_indices = {event.index for event in events}
    size = close_arr.shape[0]
    found: list[RetestEvent] = []
    for event in events:
        index = event.index
        if not 0 <= index < size - 1:
            continue
        if event.direction not in (-1, 1):
            raise ValueError("事件方向必须是 +1 或 -1")
        level = event.level_price
        limit = min(index + 1 + window_bars, size)
        for j in range(index + 1, limit):
            if j in event_indices:
                break
            if event.direction > 0:
                if close_arr[j] < level:
                    break
                if low_arr[j] <= level and close_arr[j] > level:
                    found.append(_event(event, j, close_arr, atr_arr))
                    break
            else:
                if close_arr[j] > level:
                    break
                if high_arr[j] >= level and close_arr[j] < level:
                    found.append(_event(event, j, close_arr, atr_arr))
                    break
    return tuple(found)


def _event(
    source: StructureBreakEvent,
    index: int,
    close: np.ndarray,
    atr: np.ndarray,
) -> RetestEvent:
    entry = float(close[index])
    value = float(atr[index])
    diff = None
    if isfinite(value) and value > 0.0:
        diff = source.direction * (entry - float(source.close)) / value
    return RetestEvent(
        source=source,
        index=index,
        lag=index - source.index,
        entry=entry,
        level_price=source.level_price,
        direction=source.direction,
        entry_diff_atr=diff,
    )


def _series(values: ArrayLike, name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 必须是一维数组")
    return arr
