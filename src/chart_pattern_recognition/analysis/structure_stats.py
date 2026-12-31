"""基于 Zigzag 折点的三笔结构分类与包含事件。

口径（`structure-containment-v1`）：

- 以连续三笔（四个折点）为一个结构窗口；窗口内必然有两个高点、两个低点。
- 比较两个高点与两个低点的先后变化：
  高点抬高 + 低点抬高 → 上升；高点降低 + 低点降低 → 下降；
  高点降低 + 低点抬高 → 收敛；高点抬高 + 低点降低 → 扩散（包含）。
- 扩散窗口的首尾两笔同向，后一笔的价格区间完全覆盖前一笔，形成包含。
  上升笔包含（`direction=+1`）以上升笔构成，下降笔包含（`direction=-1`）以下降笔构成。
- 事件可知时点 = 包含笔终点折点的 `confirm_index`，不是折点极值 `index`。
- 未来结构只看窗口内首末高点/低点；差异不超过 `flat_atr × ATR` 视为走平，
  落入区间；区间再按首末高低点中点的位移分偏上 / 偏下 / 走平。
- 突破只看**收盘价**严格越过包含结构上沿 / 下沿，影线不算。
- 相邻窗口共享折点时只保留首个不重叠事件，避免同一段结构重复计数。

本模块只做结构事实与统计输入，不产生交易信号、不计算收益。
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "DEFAULT_STRUCTURE_STATS_SPEC",
    "BreakoutOutcome",
    "BreakoutSide",
    "ContainmentEvent",
    "ContainmentScan",
    "ForwardOutcome",
    "ForwardShape",
    "StructureStatsSpec",
    "StructureWindow",
    "WindowShape",
    "breakout_outcome",
    "classify_window",
    "detect_containments",
    "measure_forward",
    "scan_containments",
]


class WindowShape(StrEnum):
    """三笔窗口的四类结构。"""

    RISING = "rising"
    FALLING = "falling"
    CONVERGING = "converging"
    EXPANDING = "expanding"


class ForwardShape(StrEnum):
    """未来 N 笔的结构；区间按净位移再分方向。"""

    RISING = "rising"
    FALLING = "falling"
    CONVERGING = "converging"
    EXPANDING = "expanding"
    RANGE_UP = "range_up"
    RANGE_DOWN = "range_down"
    RANGE_FLAT = "range_flat"


class BreakoutSide(StrEnum):
    """包含结构边界的首次收盘突破方向。"""

    UP = "up"
    DOWN = "down"


@dataclass(frozen=True, slots=True)
class StructureStatsSpec:
    """统计参数；`structure-containment-v1` 之后不得原地调参。"""

    version: str = "structure-containment-v1"
    horizons: tuple[int, ...] = (3, 5, 7, 9)
    flat_atr: float = 0.25

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not self.horizons:
            raise ValueError("horizons 不能为空")
        if any(horizon < 3 or horizon % 2 == 0 for horizon in self.horizons):
            raise ValueError("horizons 必须是 >=3 的奇数")
        if tuple(sorted(set(self.horizons))) != self.horizons:
            raise ValueError("horizons 必须严格递增且不重复")
        if self.flat_atr < 0.0:
            raise ValueError("flat_atr 不能为负")


DEFAULT_STRUCTURE_STATS_SPEC = StructureStatsSpec()


@dataclass(frozen=True, slots=True)
class StructureWindow:
    """四个折点构成的三笔窗口。"""

    pivots: tuple[ZigzagPivot, ZigzagPivot, ZigzagPivot, ZigzagPivot]
    shape: WindowShape
    high_first: float
    high_second: float
    low_first: float
    low_second: float

    @property
    def confirm_index(self) -> int:
        """窗口末折点的可知位置。"""
        value = self.pivots[-1].confirm_index
        if value is None:
            raise ValueError("窗口末折点未确认")
        return value


@dataclass(frozen=True, slots=True)
class ContainmentEvent:
    """一次扩散 / 包含事件。"""

    window: StructureWindow
    direction: int
    upper: float
    lower: float
    upper_index: int
    lower_index: int
    confirm_index: int
    end_index: int


@dataclass(frozen=True, slots=True)
class ContainmentScan:
    """包含事件扫描结果与窗口计数。"""

    events: tuple[ContainmentEvent, ...]
    windows: int
    expanding: int
    unclassified: int
    overlapping_skipped: int


@dataclass(frozen=True, slots=True)
class ForwardOutcome:
    """未来 N 笔窗口的结构事实。"""

    strokes: int
    shape: ForwardShape
    first_high: float
    last_high: float
    first_low: float
    last_low: float
    first_mid: float
    last_mid: float
    net_change_atr: float
    end_index: int
    end_confirm_index: int


@dataclass(frozen=True, slots=True)
class BreakoutOutcome:
    """未来 N 笔价格路径对包含结构边界的收盘突破。"""

    first_side: BreakoutSide | None
    first_index: int | None
    first_stroke: int | None
    bars_to_first: int | None
    up: bool
    down: bool


def classify_window(
    pivots: Sequence[ZigzagPivot],
) -> StructureWindow | None:
    """把一个四折点窗口归入上升 / 下降 / 收敛 / 扩散。

    任一侧持平、折点不交替或长度不是 4 时返回 None。
    """
    if len(pivots) != 4:
        return None
    p0, p1, p2, p3 = pivots
    window_pivots: tuple[
        ZigzagPivot, ZigzagPivot, ZigzagPivot, ZigzagPivot
    ] = (p0, p1, p2, p3)
    if not _alternating(window_pivots):
        return None
    if not p0.index < p1.index < p2.index < p3.index:
        return None
    if any(not isfinite(pivot.price) for pivot in window_pivots):
        return None

    highs = [pivot for pivot in window_pivots if pivot.kind is PivotKind.HIGH]
    lows = [pivot for pivot in window_pivots if pivot.kind is PivotKind.LOW]
    if len(highs) != 2 or len(lows) != 2:
        return None

    high_first = highs[0].price
    high_second = highs[1].price
    low_first = lows[0].price
    low_second = lows[1].price
    high_change = high_second - high_first
    low_change = low_second - low_first

    if high_change > 0.0 and low_change > 0.0:
        shape = WindowShape.RISING
    elif high_change < 0.0 and low_change < 0.0:
        shape = WindowShape.FALLING
    elif high_change < 0.0 and low_change > 0.0:
        shape = WindowShape.CONVERGING
    elif high_change > 0.0 and low_change < 0.0:
        shape = WindowShape.EXPANDING
    else:
        return None

    return StructureWindow(
        pivots=window_pivots,
        shape=shape,
        high_first=high_first,
        high_second=high_second,
        low_first=low_first,
        low_second=low_second,
    )


def scan_containments(
    pivots: Sequence[ZigzagPivot],
    *,
    as_of_index: int | None = None,
) -> ContainmentScan:
    """扫描全部扩散窗口，并只保留首个不重叠事件。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间升序的折点；未确认折点与 `confirm_index > as_of_index`
        的折点会被忽略。
    as_of_index : int, optional
        最后一根可知 K 线下标；给出时避免未来函数。
    """
    visible = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and (as_of_index is None or pivot.confirm_index <= as_of_index)
    ]

    events: list[ContainmentEvent] = []
    windows = 0
    expanding = 0
    unclassified = 0
    overlapping_skipped = 0
    last_end_index: int | None = None

    for start in range(len(visible) - 3):
        windows += 1
        window = classify_window(visible[start : start + 4])
        if window is None:
            unclassified += 1
            continue
        if window.shape is not WindowShape.EXPANDING:
            continue
        expanding += 1
        event = _event_from_window(window)
        if last_end_index is not None and window.pivots[0].index < last_end_index:
            overlapping_skipped += 1
            continue
        events.append(event)
        last_end_index = event.end_index

    return ContainmentScan(
        events=tuple(events),
        windows=windows,
        expanding=expanding,
        unclassified=unclassified,
        overlapping_skipped=overlapping_skipped,
    )


def detect_containments(
    pivots: Sequence[ZigzagPivot],
    *,
    as_of_index: int | None = None,
) -> list[ContainmentEvent]:
    """`scan_containments` 的事件投影。"""
    return list(
        scan_containments(pivots, as_of_index=as_of_index).events
    )


def measure_forward(
    window: Sequence[ZigzagPivot],
    *,
    atr_value: float,
    settled_index: int,
    spec: StructureStatsSpec = DEFAULT_STRUCTURE_STATS_SPEC,
) -> ForwardOutcome | None:
    """测量从事件终点开始的 N 笔未来结构。

    `window` 必须从事件终点折点开始，长度 = N + 1；所有折点都必须已确认，
    且 `confirm_index <= settled_index`。未来结构用窗口内首末高点/低点比较；
    区间按首末高低点中点的位移方向划分。
    """
    if len(window) < 4:
        return None
    if not _alternating(window):
        return None
    if any(
        window[index].index >= window[index + 1].index
        for index in range(len(window) - 1)
    ):
        return None
    if any(
        not pivot.confirmed
        or pivot.confirm_index is None
        or pivot.confirm_index > settled_index
        for pivot in window
    ):
        return None
    if any(not isfinite(pivot.price) for pivot in window):
        return None
    if not isfinite(atr_value) or atr_value <= 0.0:
        return None

    highs = [pivot for pivot in window if pivot.kind is PivotKind.HIGH]
    lows = [pivot for pivot in window if pivot.kind is PivotKind.LOW]
    if len(highs) < 2 or len(lows) < 2:
        return None

    first_high = highs[0].price
    last_high = highs[-1].price
    first_low = lows[0].price
    last_low = lows[-1].price
    high_change = last_high - first_high
    low_change = last_low - first_low
    flat = spec.flat_atr * atr_value
    first_mid = (first_high + first_low) / 2.0
    last_mid = (last_high + last_low) / 2.0
    net_change_atr = (last_mid - first_mid) / atr_value

    if high_change > flat and low_change > flat:
        shape = ForwardShape.RISING
    elif high_change < -flat and low_change < -flat:
        shape = ForwardShape.FALLING
    elif high_change < -flat and low_change > flat:
        shape = ForwardShape.CONVERGING
    elif high_change > flat and low_change < -flat:
        shape = ForwardShape.EXPANDING
    elif net_change_atr > spec.flat_atr:
        shape = ForwardShape.RANGE_UP
    elif net_change_atr < -spec.flat_atr:
        shape = ForwardShape.RANGE_DOWN
    else:
        shape = ForwardShape.RANGE_FLAT

    end_confirm_index = window[-1].confirm_index
    if end_confirm_index is None:
        return None

    return ForwardOutcome(
        strokes=len(window) - 1,
        shape=shape,
        first_high=first_high,
        last_high=last_high,
        first_low=first_low,
        last_low=last_low,
        first_mid=first_mid,
        last_mid=last_mid,
        net_change_atr=net_change_atr,
        end_index=window[-1].index,
        end_confirm_index=end_confirm_index,
    )


def breakout_outcome(
    event: ContainmentEvent,
    window: Sequence[ZigzagPivot],
    *,
    close: ArrayLike,
    settled_index: int,
) -> BreakoutOutcome | None:
    """检查未来 N 笔价格路径是否收盘突破包含结构上/下沿。

    `window` 必须从事件终点折点开始；扫描区间为事件可知根到窗口末折点
    （受 `settled_index` 限制）。收盘严格越过边界才算突破，影线不算。
    """
    if len(window) < 2:
        return None
    if window[0].index != event.end_index:
        return None
    if any(
        window[index].index >= window[index + 1].index
        for index in range(len(window) - 1)
    ):
        return None

    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    if close_arr.size == 0:
        return None
    scan_start = event.confirm_index
    scan_end = min(window[-1].index, settled_index)
    if scan_start < 0 or scan_start > scan_end or scan_end >= close_arr.size:
        return None

    first_side: BreakoutSide | None = None
    first_index: int | None = None
    up = False
    down = False

    for index in range(scan_start, scan_end + 1):
        value = float(close_arr[index])
        if not isfinite(value):
            continue
        if value > event.upper:
            up = True
            if first_side is None:
                first_side = BreakoutSide.UP
                first_index = index
        if value < event.lower:
            down = True
            if first_side is None:
                first_side = BreakoutSide.DOWN
                first_index = index

    if first_side is None or first_index is None:
        return BreakoutOutcome(
            first_side=None,
            first_index=None,
            first_stroke=None,
            bars_to_first=None,
            up=up,
            down=down,
        )

    pivot_indices = [pivot.index for pivot in window]
    stroke = min(
        bisect_right(pivot_indices, first_index),
        len(window) - 1,
    )
    return BreakoutOutcome(
        first_side=first_side,
        first_index=first_index,
        first_stroke=stroke,
        bars_to_first=first_index - scan_start,
        up=up,
        down=down,
    )


def _event_from_window(window: StructureWindow) -> ContainmentEvent:
    highs = [
        pivot for pivot in window.pivots if pivot.kind is PivotKind.HIGH
    ]
    lows = [pivot for pivot in window.pivots if pivot.kind is PivotKind.LOW]
    upper_pivot = highs[1]
    lower_pivot = lows[1]
    direction = 1 if window.pivots[0].kind is PivotKind.LOW else -1
    return ContainmentEvent(
        window=window,
        direction=direction,
        upper=upper_pivot.price,
        lower=lower_pivot.price,
        upper_index=upper_pivot.index,
        lower_index=lower_pivot.index,
        confirm_index=window.confirm_index,
        end_index=window.pivots[3].index,
    )


def _alternating(pivots: Sequence[ZigzagPivot]) -> bool:
    return all(
        pivots[index].kind is not pivots[index + 1].kind
        for index in range(len(pivots) - 1)
    )
