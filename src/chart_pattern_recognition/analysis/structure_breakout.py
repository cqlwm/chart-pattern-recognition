"""Zigzag 折点结构突破：BOS / CHoCH 状态机（L4.5b 事实层）。

与 `structure_events` 的区别：level 来自 AlphaTrend Zigzag 折点，而不是 5 根分形
摆动点；折点必然交替，且 `confirm_index` 是**下一段的突破根**。因此：

- 第 `i` 根只吸收 `confirm_index < i` 的已确认折点；
- 只保留最近一个已确认高点与最近一个已确认低点作为活跃 level；更早的折点会被
  同侧新折点替换，不参与突破。这样一次下跌不会连续"突破"多个历史低点；
- 每个 level 只消费一次；消费后要等同侧新折点确认才能再次触发；
- 趋势未确定时首次突破记 `BOS`；趋势已确定时顺势为 `BOS`、逆势为 `CHoCH`；
- 收盘突破，影线不算；`buffer_atr` 要求收盘越过 level 至少该 ATR 倍数；
- 结构止损取事件时最近一个反向折点：做多取最近 LOW，做空取最近 HIGH。它不是
  被破 level 本身；若止损落在入场价错误一侧则置空；
- `reclaim_within_bars` 是事后标签（突破后 N 根内收盘是否回到 level 内），只用于
  研究分层，不参与信号。

口径见 `.memory/02-domain-model.md` 的 `ZigzagStructureBreak`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind, ZigzagPivot
from .labels import PivotLabel, pivot_label
from .structure_events import StructureEventKind, TrendBias

__all__ = [
    "DEFAULT_STRUCTURE_BREAK_SPEC",
    "STRUCTURE_BREAK_VERSION",
    "StructureBreakEvent",
    "StructureBreakSpec",
    "detect_structure_breaks",
]

STRUCTURE_BREAK_VERSION = "zigzag-break-v1"


@dataclass(frozen=True, slots=True)
class StructureBreakSpec:
    """结构突破参数；`zigzag-break-v1` 之后不得原地调参。"""

    version: str = STRUCTURE_BREAK_VERSION
    buffer_atr: float = 0.0
    epsilon_atr: float = 0.1
    reclaim_bars: int = 3

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.buffer_atr < 0.0:
            raise ValueError(f"buffer_atr 不能为负，实际 {self.buffer_atr}")
        if self.epsilon_atr < 0.0:
            raise ValueError(f"epsilon_atr 不能为负，实际 {self.epsilon_atr}")
        if self.reclaim_bars < 1:
            raise ValueError(f"reclaim_bars 必须 >= 1，实际 {self.reclaim_bars}")


DEFAULT_STRUCTURE_BREAK_SPEC = StructureBreakSpec()


@dataclass(frozen=True, slots=True)
class StructureBreakEvent:
    """一次 Zigzag 结构突破。

    Attributes
    ----------
    kind : StructureEventKind
        顺势 `BOS` 或逆势 `CHoCH`。
    direction : int
        `+1` 向上突破，`-1` 向下突破。
    index : int
        突破根下标。
    close : float
        突破根收盘价。
    level_price / level_kind / level_index / level_confirm_index
        被破折点的价格、类型、极值根与可知时刻。
    level_label : PivotLabel
        被破折点相对前一个同类已确认折点的标签。
    level_delta_atr : float | None
        被破折点与前一个同类折点的价格差 / ATR；无前一个同类折点时为 None。
    break_distance_atr : float
        收盘越过 level 的距离 / ATR，恒为正。
    bars_since_confirm : int
        突破根距离 level 可知时刻的根数。
    trend_before / trend_after : TrendBias
        突破前后的结构方向。
    structure_stop : float | None
        最近一个反向折点的价格；做多取 LOW，做空取 HIGH。无可用止损时为 None。
    stop_distance_atr : float | None
        入场收盘到结构止损的距离 / ATR。
    reclaim_within_bars : bool | None
        突破后 `reclaim_bars` 根内收盘是否回到 level 内；样本不足时为 None。
    """

    kind: StructureEventKind
    direction: int
    index: int
    close: float
    level_price: float
    level_kind: PivotKind
    level_index: int
    level_confirm_index: int
    level_label: PivotLabel
    level_delta_atr: float | None
    break_distance_atr: float
    bars_since_confirm: int
    trend_before: TrendBias
    trend_after: TrendBias
    structure_stop: float | None
    stop_distance_atr: float | None
    reclaim_within_bars: bool | None


@dataclass(slots=True)
class _Level:
    pivot: ZigzagPivot
    confirm_index: int
    label: PivotLabel
    delta_atr: float | None
    consumed: bool = False


def detect_structure_breaks(
    pivots: Sequence[ZigzagPivot],
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: StructureBreakSpec = DEFAULT_STRUCTURE_BREAK_SPEC,
) -> tuple[StructureBreakEvent, ...]:
    """扫描整段行情，返回所有 Zigzag 结构突破事件。

    Raises
    ------
    ValueError
        `close` 不是一维，或 `atr` 长度与 `close` 不一致。
    """
    close_arr: NDArray[np.float64] = np.asarray(close, dtype=np.float64)
    if close_arr.ndim != 1:
        raise ValueError(f"close 必须一维，实际 {close_arr.ndim} 维")
    atr_arr: NDArray[np.float64] = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(close_arr.shape[0])
    if atr_arr.shape[0] != n:
        raise ValueError("atr 长度必须与 close 一致")
    if n == 0:
        return ()

    confirmed: list[tuple[int, ZigzagPivot]] = []
    for pivot in pivots:
        if not pivot.confirmed or pivot.confirm_index is None:
            continue
        if not (0 <= pivot.index < n and 0 <= pivot.confirm_index < n):
            continue
        confirmed.append((pivot.confirm_index, pivot))
    confirmed.sort(key=lambda item: (item[0], item[1].index))

    last_high: _Level | None = None
    last_low: _Level | None = None
    trend = TrendBias.NEUTRAL
    events: list[StructureBreakEvent] = []
    cursor = 0

    for index in range(n):
        while cursor < len(confirmed) and confirmed[cursor][0] < index:
            confirm_index, pivot = confirmed[cursor]
            cursor += 1
            if pivot.kind is PivotKind.HIGH:
                last_high = _make_level(pivot, confirm_index, last_high, atr_arr, spec)
            else:
                last_low = _make_level(pivot, confirm_index, last_low, atr_arr, spec)

        atr_value = float(atr_arr[index])
        if not (isfinite(atr_value) and atr_value > 0.0):
            continue

        up_margin: float | None = None
        if last_high is not None and not last_high.consumed:
            margin = float(close_arr[index]) - last_high.pivot.price
            if margin > spec.buffer_atr * atr_value:
                up_margin = margin

        down_margin: float | None = None
        if last_low is not None and not last_low.consumed:
            margin = last_low.pivot.price - float(close_arr[index])
            if margin > spec.buffer_atr * atr_value:
                down_margin = margin

        if up_margin is None and down_margin is None:
            continue
        if up_margin is not None and down_margin is not None:
            if up_margin == down_margin:
                continue
            direction = 1 if up_margin > down_margin else -1
        elif up_margin is not None:
            direction = 1
        else:
            direction = -1

        level = last_high if direction > 0 else last_low
        if level is None:
            continue
        level.consumed = True

        kind = _event_kind(direction, trend)
        trend_after = TrendBias.BULLISH if direction > 0 else TrendBias.BEARISH
        structure_stop, stop_distance_atr = _structure_stop(
            last_low if direction > 0 else last_high,
            float(close_arr[index]),
            direction,
            atr_value,
        )
        reclaim = _reclaim(
            close_arr,
            index,
            level.pivot.price,
            direction,
            spec.reclaim_bars,
        )

        events.append(
            StructureBreakEvent(
                kind=kind,
                direction=direction,
                index=index,
                close=float(close_arr[index]),
                level_price=level.pivot.price,
                level_kind=level.pivot.kind,
                level_index=level.pivot.index,
                level_confirm_index=level.confirm_index,
                level_label=level.label,
                level_delta_atr=level.delta_atr,
                break_distance_atr=abs(float(close_arr[index]) - level.pivot.price)
                / atr_value,
                bars_since_confirm=index - level.confirm_index,
                trend_before=trend,
                trend_after=trend_after,
                structure_stop=structure_stop,
                stop_distance_atr=stop_distance_atr,
                reclaim_within_bars=reclaim,
            )
        )
        trend = trend_after

    return tuple(events)


def _make_level(
    pivot: ZigzagPivot,
    confirm_index: int,
    previous: _Level | None,
    atr: NDArray[np.float64],
    spec: StructureBreakSpec,
) -> _Level:
    atr_value = float(atr[pivot.index])
    if previous is None:
        return _Level(
            pivot=pivot,
            confirm_index=confirm_index,
            label=PivotLabel.NA,
            delta_atr=None,
        )
    kind_name: Literal["high", "low"] = (
        "high" if pivot.kind is PivotKind.HIGH else "low"
    )
    label = pivot_label(
        pivot.price,
        previous.pivot.price,
        atr_value,
        kind_name,
        spec.epsilon_atr,
    )
    delta = (
        (pivot.price - previous.pivot.price) / atr_value
        if isfinite(atr_value) and atr_value > 0.0
        else None
    )
    return _Level(
        pivot=pivot,
        confirm_index=confirm_index,
        label=label,
        delta_atr=delta,
    )


def _event_kind(direction: int, trend: TrendBias) -> StructureEventKind:
    if trend is TrendBias.NEUTRAL:
        return StructureEventKind.BOS
    if (trend is TrendBias.BULLISH and direction > 0) or (
        trend is TrendBias.BEARISH and direction < 0
    ):
        return StructureEventKind.BOS
    return StructureEventKind.CHOCH


def _structure_stop(
    level: _Level | None,
    entry: float,
    direction: int,
    atr_value: float,
) -> tuple[float | None, float | None]:
    if level is None:
        return None, None
    stop = level.pivot.price
    risk = entry - stop if direction > 0 else stop - entry
    if risk <= 0.0:
        return None, None
    return stop, risk / atr_value


def _reclaim(
    close: NDArray[np.float64],
    index: int,
    level: float,
    direction: int,
    bars: int,
) -> bool | None:
    if index + bars >= close.shape[0]:
        return None
    window = close[index + 1 : index + 1 + bars]
    if direction > 0:
        return bool(np.any(window < level))
    return bool(np.any(window > level))
