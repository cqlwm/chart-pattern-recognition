"""5m 结构锚点与 1m 回调窗口的因果对齐。

口径（详见 `.memory/11-strategy-htf-pullback.md`）：

- 5m 折点与标签只在 `confirm_index` 那根 5m bar **收盘**后才可知；
  对 1m 而言，最早可见时刻是下一根 5m bar 的开盘时间。
- 多头以确认的 HH 为锚点，参考位是该 HH 之前最近确认 LOW 的价格；
  空头以确认的 LL 为锚点，参考位是之前最近确认 HIGH 的价格。
- 锚点窗口从极值所在的 5m bar 开始，到 1m 当前根为止；窗口内的不利极值
  （多头的 `low` 最低点 / 空头的 `high` 最高点）即回调极值。
- 5m 确认一个跌破参考位的 LOW（空头为突破参考位的 HIGH）即失效，
  失效当根起不再输出窗口。
- 可选（V2）：5m 标签状态翻转为 HH+HL（多头镜像 LH+LL）时锚点立即失效，
  不再等待价格越过参考位。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..analysis.labels import PivotLabel, pivot_label
from ..core.atr import atr_series
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator

DEFAULT_EPSILON_ATR = 0.1
DEFAULT_HTF_INTERVAL = 300

_LONG = 1
_SHORT = -1
_TIME = "time"
_HIGH = "high"
_LOW = "low"
_CLOSE = "close"


class AnchorEventKind(IntEnum):
    """锚点事件：开启窗口 / 结构失效。"""

    OPEN = 1
    INVALIDATE = -1


@dataclass(frozen=True, slots=True)
class AnchorEvent:
    """一个 5m 锚点事件；`available_time` 是对 1m 可见的最早时间戳。"""

    kind: AnchorEventKind
    anchor_id: int
    available_time: int
    start_time: int
    reference: float


@dataclass(frozen=True, slots=True)
class PullbackWindow:
    """逐 1m bar 的回调窗口；`anchor_id == -1` 表示没有有效锚点。"""

    anchor_id: NDArray[np.int64]
    extreme: NDArray[np.float64]


def confirmed_labels(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    epsilon_atr: float = DEFAULT_EPSILON_ATR,
) -> list[PivotLabel]:
    """按确认时刻的 ATR 给每个折点打标签；未确认折点为 NA。"""
    atr_arr = np.asarray(atr, dtype=np.float64)
    last_high: float | None = None
    last_low: float | None = None
    labels: list[PivotLabel] = []

    for pivot in pivots:
        confirm = pivot.confirm_index
        if confirm is None:
            labels.append(PivotLabel.NA)
            continue
        if not 0 <= confirm < atr_arr.shape[0]:
            raise ValueError(f"confirm_index={confirm} 越界")

        is_high = pivot.kind is PivotKind.HIGH
        previous = last_high if is_high else last_low
        if previous is None:
            label = PivotLabel.NA
        else:
            label = pivot_label(
                pivot.price,
                previous,
                float(atr_arr[confirm]),
                "high" if is_high else "low",
                epsilon_atr,
            )
        labels.append(label)

        if is_high:
            last_high = pivot.price
        else:
            last_low = pivot.price

    return labels


def build_anchor_events(
    pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    htf_times: ArrayLike,
    *,
    direction: int,
    htf_interval: int = DEFAULT_HTF_INTERVAL,
    invalidate_on_structure_flip: bool = False,
) -> tuple[AnchorEvent, ...]:
    """把 5m 折点序列翻译成锚点开/失效事件（按可知时间升序）。

    `invalidate_on_structure_flip=True` 时，上位周期的最近 HIGH/LOW 标签状态
    一旦翻转为 HH+HL（多头锚点为 LH+LL），当前锚点立即作废——不再只等价格
    越过参考位。用于 V2：避免 15m 已经转为上升结构后仍保留陈旧的 LL 空头锚点。

    Raises
    ------
    ValueError
        标签数与折点数不一致、direction 非 ±1、或 confirm_index 越界。
    """
    if direction not in (_LONG, _SHORT):
        raise ValueError(f"direction 必须为 ±1，实际 {direction}")
    if len(labels) != len(pivots):
        raise ValueError(f"标签数 {len(labels)} 与折点数 {len(pivots)} 不一致")

    times = np.asarray(htf_times, dtype=np.int64)
    if times.ndim != 1:
        raise ValueError("htf_times 必须是一维序列")
    length = times.shape[0]

    events: list[AnchorEvent] = []
    active_id = -1
    active_reference = np.nan
    next_id = 0
    last_low: float | None = None
    last_high: float | None = None
    last_high_label: PivotLabel | None = None
    last_low_label: PivotLabel | None = None

    for pivot, label in zip(pivots, labels, strict=True):
        confirm = pivot.confirm_index
        if confirm is None:
            continue
        if not 0 <= confirm < length or not 0 <= pivot.index < length:
            raise ValueError(f"折点下标越界：confirm={confirm}, index={pivot.index}")

        available = (
            int(times[confirm + 1])
            if confirm + 1 < length
            else int(times[confirm]) + htf_interval
        )
        start_time = int(times[pivot.index])
        invalidated = False

        if direction == _LONG:
            if pivot.kind is PivotKind.HIGH:
                if label is PivotLabel.HH and last_low is not None:
                    active_id = next_id
                    next_id += 1
                    active_reference = last_low
                    events.append(
                        AnchorEvent(
                            AnchorEventKind.OPEN,
                            active_id,
                            available,
                            start_time,
                            active_reference,
                        )
                    )
            else:
                if active_id >= 0 and pivot.price < active_reference:
                    events.append(
                        AnchorEvent(
                            AnchorEventKind.INVALIDATE,
                            active_id,
                            available,
                            start_time,
                            float(active_reference),
                        )
                    )
                    active_id = -1
                    active_reference = np.nan
                    invalidated = True
                last_low = pivot.price

            if pivot.kind is PivotKind.HIGH:
                last_high_label = label
            else:
                last_low_label = label

            if (
                invalidate_on_structure_flip
                and not invalidated
                and active_id >= 0
                and last_high_label is PivotLabel.LH
                and last_low_label is PivotLabel.LL
            ):
                events.append(
                    AnchorEvent(
                        AnchorEventKind.INVALIDATE,
                        active_id,
                        available,
                        start_time,
                        float(active_reference),
                    )
                )
                active_id = -1
                active_reference = np.nan
        else:
            if pivot.kind is PivotKind.LOW:
                if label is PivotLabel.LL and last_high is not None:
                    active_id = next_id
                    next_id += 1
                    active_reference = last_high
                    events.append(
                        AnchorEvent(
                            AnchorEventKind.OPEN,
                            active_id,
                            available,
                            start_time,
                            active_reference,
                        )
                    )
            else:
                if active_id >= 0 and pivot.price > active_reference:
                    events.append(
                        AnchorEvent(
                            AnchorEventKind.INVALIDATE,
                            active_id,
                            available,
                            start_time,
                            float(active_reference),
                        )
                    )
                    active_id = -1
                    active_reference = np.nan
                    invalidated = True
                last_high = pivot.price

            if pivot.kind is PivotKind.LOW:
                last_low_label = label
            else:
                last_high_label = label

            if (
                invalidate_on_structure_flip
                and not invalidated
                and active_id >= 0
                and last_high_label is PivotLabel.HH
                and last_low_label is PivotLabel.HL
            ):
                events.append(
                    AnchorEvent(
                        AnchorEventKind.INVALIDATE,
                        active_id,
                        available,
                        start_time,
                        float(active_reference),
                    )
                )
                active_id = -1
                active_reference = np.nan

    return tuple(events)


def swing_level_series(
    pivots: Sequence[ZigzagPivot],
    htf_times: ArrayLike,
    frame_times: ArrayLike,
    *,
    kind: PivotKind,
    htf_interval: int = DEFAULT_HTF_INTERVAL,
) -> NDArray[np.float64]:
    """逐执行 bar 输出最近一个已确认 HTF 摆动点的价格。

    只使用 `confirm_index` 的下一根 HTF bar 开盘时刻（`available_time`）之前
    已经可知的折点；不可见时为 NaN。折点价格取极值根本身的 `high/low`。

    Raises
    ------
    ValueError
        时间序列不是一维，或 `confirm_index` 越界。
    """
    times = np.asarray(htf_times, dtype=np.int64)
    exec_times = np.asarray(frame_times, dtype=np.int64)
    if times.ndim != 1 or exec_times.ndim != 1:
        raise ValueError("htf_times 与 frame_times 必须是一维序列")

    length = times.shape[0]
    available: list[int] = []
    prices: list[float] = []
    for pivot in pivots:
        if pivot.kind is not kind:
            continue
        confirm = pivot.confirm_index
        if confirm is None:
            continue
        if not 0 <= confirm < length:
            raise ValueError(f"confirm_index={confirm} 越界")
        available.append(
            int(times[confirm + 1])
            if confirm + 1 < length
            else int(times[confirm]) + htf_interval
        )
        prices.append(float(pivot.price))

    result = np.full(exec_times.shape[0], np.nan, dtype=np.float64)
    if not available:
        return result

    order = np.argsort(np.asarray(available, dtype=np.int64))
    ordered_times = np.asarray(available, dtype=np.int64)[order]
    ordered_prices = np.asarray(prices, dtype=np.float64)[order]
    positions = np.searchsorted(ordered_times, exec_times, side="right") - 1
    visible = positions >= 0
    result[visible] = ordered_prices[positions[visible]]
    return result


def htf_swing_levels(
    frame: DataFrame,
    htf: DataFrame,
    *,
    atr_period: int = 8,
    atr_multiple: float = 1.0,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """一次算出逐执行 bar 的 HTF 摆动低/高价格序列。"""
    result = zigzag_indicator(htf, atr_multiple=atr_multiple, period=atr_period)
    htf_times = htf[_TIME].to_numpy(dtype=np.int64)
    frame_times = frame[_TIME].to_numpy(dtype=np.int64)
    low = swing_level_series(
        result.pivots, htf_times, frame_times, kind=PivotKind.LOW
    )
    high = swing_level_series(
        result.pivots, htf_times, frame_times, kind=PivotKind.HIGH
    )
    return low, high


def apply_anchor_events(
    frame: DataFrame,
    events: Sequence[AnchorEvent],
    *,
    direction: int,
) -> PullbackWindow:
    """把锚点事件铺到 1m 序列上，输出逐 bar 的窗口极值。

    Raises
    ------
    ValueError
        direction 非 ±1，或 frame 缺少所需列。
    """
    if direction not in (_LONG, _SHORT):
        raise ValueError(f"direction 必须为 ±1，实际 {direction}")

    times = frame[_TIME].to_numpy(dtype=np.int64)
    low = frame[_LOW].to_numpy(dtype=np.float64)
    high = frame[_HIGH].to_numpy(dtype=np.float64)
    length = times.shape[0]

    anchor_id = np.full(length, -1, dtype=np.int64)
    extreme = np.full(length, np.nan, dtype=np.float64)

    ordered = sorted(events, key=lambda event: event.available_time)
    cursor = 0
    active = -1
    running = np.nan

    for i in range(length):
        while cursor < len(ordered) and ordered[cursor].available_time <= int(times[i]):
            event = ordered[cursor]
            cursor += 1
            if event.kind is AnchorEventKind.OPEN:
                active = event.anchor_id
                start = int(np.searchsorted(times, event.start_time, side="left"))
                start = min(start, i)
                window = low[start : i + 1] if direction == _LONG else high[start : i + 1]
                running = float(window.min()) if direction == _LONG else float(window.max())
            elif event.anchor_id == active:
                active = -1
                running = np.nan

        if active >= 0:
            value = float(low[i]) if direction == _LONG else float(high[i])
            running = min(running, value) if direction == _LONG else max(running, value)
            anchor_id[i] = active
            extreme[i] = running

    return PullbackWindow(anchor_id=anchor_id, extreme=extreme)


def pullback_windows(
    frame: DataFrame,
    htf: DataFrame,
    *,
    atr_period: int = 8,
    atr_multiple: float = 1.0,
    epsilon_atr: float = DEFAULT_EPSILON_ATR,
    invalidate_on_structure_flip: bool = False,
) -> tuple[PullbackWindow, PullbackWindow]:
    """一次算出多头/空头两套回调窗口（共用同一份 5m 折点与标签）。"""
    result = zigzag_indicator(htf, atr_multiple=atr_multiple, period=atr_period)
    atr = atr_series(
        htf[_HIGH].to_numpy(dtype=np.float64),
        htf[_LOW].to_numpy(dtype=np.float64),
        htf[_CLOSE].to_numpy(dtype=np.float64),
        period=atr_period,
    )
    labels = confirmed_labels(result.pivots, atr, epsilon_atr=epsilon_atr)
    htf_times = htf[_TIME].to_numpy(dtype=np.int64)

    long_events = build_anchor_events(
        result.pivots,
        labels,
        htf_times,
        direction=_LONG,
        invalidate_on_structure_flip=invalidate_on_structure_flip,
    )
    short_events = build_anchor_events(
        result.pivots,
        labels,
        htf_times,
        direction=_SHORT,
        invalidate_on_structure_flip=invalidate_on_structure_flip,
    )
    return (
        apply_anchor_events(frame, long_events, direction=_LONG),
        apply_anchor_events(frame, short_events, direction=_SHORT),
    )
