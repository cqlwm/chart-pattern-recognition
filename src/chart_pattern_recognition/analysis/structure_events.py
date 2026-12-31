"""BOS / CHoCH 结构事件：已确认摆动点的收盘突破。

口径见 `.memory/02-domain-model.md` 的 `StructureEvent`：

- 第 `i` 根只吸收 `confirm_index < i` 的 Swing；确认根当根不可用。
- 摆动点在确认时若已被收盘穿越（高点 `close[confirm_index] > price`，低点镜像），
  属于陈旧 level，直接丢弃。
- 上破 = 收盘高于最近未消费摆动高点；下破镜像。突破后该侧所有被收盘穿越的
  level 一并消费。
- `NEUTRAL` 首次突破记为 `BOS`；趋势已确定时顺势为 `BOS`、逆势为 `CHoCH`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind
from .swings import Swing

__all__ = [
    "DEFAULT_STRUCTURE_SPEC",
    "StructureEvent",
    "StructureEventKind",
    "StructureSpec",
    "TrendBias",
    "detect_structure_events",
    "structure_events_visible_at",
]


class TrendBias(StrEnum):
    """结构方向；与 snapshot 的 `StructureState` 分开，避免语义混用。"""

    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


class StructureEventKind(StrEnum):
    """突破类型：顺势延续 / 逆势反转。"""

    BOS = "bos"
    CHOCH = "choch"


@dataclass(frozen=True, slots=True)
class StructureSpec:
    """结构事件参数；`smc-structure-v1` 之后不得原地调参。"""

    version: str = "smc-structure-v1"

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")


DEFAULT_STRUCTURE_SPEC = StructureSpec()


@dataclass(frozen=True, slots=True)
class StructureEvent:
    """一次 BOS / CHoCH 突破。

    Attributes
    ----------
    kind : StructureEventKind
        顺势 `BOS` 或逆势 `CHoCH`。
    index : int
        突破根下标。
    close : float
        突破根收盘价。
    level_price : float
        被破摆动点的价格。
    level_kind : PivotKind
        被破摆动点的高/低类型。
    level_index : int
        被破摆动点的极值根。
    level_confirm_index : int
        被破摆动点的可知时刻，恒小于 `index`。
    trend_before / trend_after : TrendBias
        突破前后的结构方向。
    """

    kind: StructureEventKind
    index: int
    close: float
    level_price: float
    level_kind: PivotKind
    level_index: int
    level_confirm_index: int
    trend_before: TrendBias
    trend_after: TrendBias


def detect_structure_events(
    swings: Sequence[Swing],
    open: ArrayLike,
    close: ArrayLike,
    *,
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> tuple[StructureEvent, ...]:
    """扫描整段行情，返回所有 BOS / CHoCH 事件。

    Raises
    ------
    ValueError
        `open` 与 `close` 长度不一致、非一维或为空。
    """
    open_arr = np.asarray(open, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    if open_arr.shape[0] != close_arr.shape[0]:
        raise ValueError("open / close 长度必须一致")
    n = int(close_arr.shape[0])
    if n == 0:
        return ()

    ordered = sorted(swings, key=lambda swing: (swing.confirm_index, swing.index))
    pending_highs: list[Swing] = []
    pending_lows: list[Swing] = []
    trend = TrendBias.NEUTRAL
    events: list[StructureEvent] = []
    cursor = 0

    for index in range(n):
        while (
            cursor < len(ordered)
            and ordered[cursor].confirm_index < index
        ):
            swing = ordered[cursor]
            cursor += 1
            if not 0 <= swing.index < n:
                continue
            if swing.kind is PivotKind.HIGH:
                if _is_stale_high(swing, close_arr):
                    continue
                pending_highs.append(swing)
            else:
                if _is_stale_low(swing, close_arr):
                    continue
                pending_lows.append(swing)

        close_value = float(close_arr[index])
        crossed_highs = [swing for swing in pending_highs if close_value > swing.price]
        crossed_lows = [swing for swing in pending_lows if close_value < swing.price]
        if not crossed_highs and not crossed_lows:
            continue

        if crossed_highs and crossed_lows:
            direction = _resolve_direction(
                float(open_arr[index]),
                close_value,
                crossed_highs,
                crossed_lows,
            )
            if direction == 0:
                pending_highs = _remove_swings(pending_highs, crossed_highs)
                pending_lows = _remove_swings(pending_lows, crossed_lows)
                continue
        elif crossed_highs:
            direction = 1
        else:
            direction = -1

        if direction > 0:
            level = max(crossed_highs, key=lambda swing: (swing.index, swing.confirm_index))
        else:
            level = max(crossed_lows, key=lambda swing: (swing.index, swing.confirm_index))

        kind = _event_kind(direction, trend)
        event = StructureEvent(
            kind=kind,
            index=index,
            close=close_value,
            level_price=level.price,
            level_kind=level.kind,
            level_index=level.index,
            level_confirm_index=level.confirm_index,
            trend_before=trend,
            trend_after=(
                TrendBias.BULLISH if direction > 0 else TrendBias.BEARISH
            ),
        )
        events.append(event)
        trend = event.trend_after
        pending_highs = _remove_swings(pending_highs, crossed_highs)
        pending_lows = _remove_swings(pending_lows, crossed_lows)

    return tuple(events)


def structure_events_visible_at(
    events: Sequence[StructureEvent],
    as_of_index: int,
) -> tuple[StructureEvent, ...]:
    """只返回 `index <= as_of_index` 的事件。"""
    return tuple(event for event in events if event.index <= as_of_index)


def _is_stale_high(swing: Swing, close: np.ndarray) -> bool:
    confirm = swing.confirm_index
    return 0 <= confirm < close.shape[0] and bool(close[confirm] > swing.price)


def _is_stale_low(swing: Swing, close: np.ndarray) -> bool:
    confirm = swing.confirm_index
    return 0 <= confirm < close.shape[0] and bool(close[confirm] < swing.price)


def _resolve_direction(
    open_value: float,
    close_value: float,
    crossed_highs: Sequence[Swing],
    crossed_lows: Sequence[Swing],
) -> int:
    """同柱双向突破的方向；0 表示穿透完全相等。"""
    body = close_value - open_value
    if body > 0.0:
        return 1
    if body < 0.0:
        return -1
    up_penetration = max(close_value - swing.price for swing in crossed_highs)
    down_penetration = max(swing.price - close_value for swing in crossed_lows)
    if up_penetration > down_penetration:
        return 1
    if down_penetration > up_penetration:
        return -1
    return 0


def _event_kind(direction: int, trend: TrendBias) -> StructureEventKind:
    if direction > 0 and trend is TrendBias.BEARISH:
        return StructureEventKind.CHOCH
    if direction < 0 and trend is TrendBias.BULLISH:
        return StructureEventKind.CHOCH
    return StructureEventKind.BOS


def _remove_swings(pending: Sequence[Swing], crossed: Sequence[Swing]) -> list[Swing]:
    keys = {(swing.index, swing.kind) for swing in crossed}
    return [
        swing
        for swing in pending
        if (swing.index, swing.kind) not in keys
    ]
