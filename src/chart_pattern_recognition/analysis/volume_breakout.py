"""放量突破已确认 zigzag 摆动点：突破事件与后续同向折线的离开幅度。

口径（与 `.memory/02-domain-model.md` 的 ZigzagPivot 一致）：

- 只使用已确认折点；折点确认当根收盘已在水平另一侧的视为陈旧 level，直接丢弃。
- 每侧只保留最近一个未消费折点作为活跃 level；同侧新折点直接替换旧 level，
  避免一次连续行情反复"突破"多个历史折点、重复计数。
- 突破 = 突破根收盘价首次严格越过活跃 level；同一根消费该 level，
  要等同侧新折点确认才能再次触发。
- 放量 = 突破根成交量 / 前 `lookback` 根均量 >= `volume_multiple`；
  均量不可计算时跳过并计数，但 level 仍被消费。
- 后续同向折线 = 突破根之后第 k 个同向已确认折点；不足 k 个记右截尾。
- 离开幅度 = 同向折点价格相对突破根收盘价的方向化比例（0.05 表示 5%）。

本模块只产出结构事实，不计算收益、不做显著性判断。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "DEFAULT_VOLUME_BREAKOUT_SPEC",
    "ForwardLeg",
    "VolumeBreakoutEvent",
    "VolumeBreakoutScan",
    "VolumeBreakoutSpec",
    "scan_volume_breakouts",
]


@dataclass(frozen=True, slots=True)
class VolumeBreakoutSpec:
    """放量突破口径；`volume-breakout-v1` 之后不得原地调参。"""

    version: str = "volume-breakout-v1"
    lookback: int = 20
    volume_multiple: float = 1.5
    horizons: tuple[int, ...] = (1, 2, 3)

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.lookback < 1:
            raise ValueError("lookback 必须 >= 1")
        if not isfinite(self.volume_multiple) or self.volume_multiple <= 0.0:
            raise ValueError("volume_multiple 必须为正的有限数")
        if not self.horizons:
            raise ValueError("horizons 不能为空")
        if self.horizons != tuple(range(1, len(self.horizons) + 1)):
            raise ValueError("horizons 必须是从 1 开始的连续整数")


DEFAULT_VOLUME_BREAKOUT_SPEC = VolumeBreakoutSpec()


@dataclass(frozen=True, slots=True)
class ForwardLeg:
    """突破后第 k 个同向折点。

    Attributes
    ----------
    horizon : int
        第几根同向折线（1 起）。
    observed : bool
        该折点是否已确认且不晚于 as-of；False 表示右截尾，不计入分母。
    pivot_index : int | None
        同向折点极值根；未观测时为 None。
    pivot_price : float | None
        同向折点价格；未观测时为 None。
    bars : int | None
        突破根到同向折点极值根的 K 线数；未观测时为 None。
    excursion_pct : float | None
        同向离开幅度（极值口径），已按突破方向取正；未观测时为 None。
    confirm_index : int | None
        该同向折点可知的 K 线位置（下一段突破根）；未观测时为 None。
    confirm_price : float | None
        确认根的收盘价；未观测时为 None。
    confirm_excursion_pct : float | None
        确认时价格相对突破根收盘价的方向化离开比例；可能为负。
    """

    horizon: int
    observed: bool
    pivot_index: int | None
    pivot_price: float | None
    bars: int | None
    excursion_pct: float | None
    confirm_index: int | None
    confirm_price: float | None
    confirm_excursion_pct: float | None


@dataclass(frozen=True, slots=True)
class VolumeBreakoutEvent:
    """一次收盘突破已确认 zigzag 摆动点的事件。"""

    direction: int
    index: int
    close: float
    level_price: float
    level_kind: PivotKind
    level_index: int
    level_confirm_index: int
    bars_to_breakout: int
    volume_ratio: float
    is_volume_surge: bool
    legs: tuple[ForwardLeg, ...]


@dataclass(frozen=True, slots=True)
class VolumeBreakoutScan:
    """扫描结果与跳过计数。"""

    events: tuple[VolumeBreakoutEvent, ...]
    skipped_no_volume: int
    skipped_stale: int


def scan_volume_breakouts(
    pivots: Sequence[ZigzagPivot],
    close: ArrayLike,
    volume: ArrayLike,
    *,
    spec: VolumeBreakoutSpec = DEFAULT_VOLUME_BREAKOUT_SPEC,
    as_of_index: int | None = None,
) -> VolumeBreakoutScan:
    """扫描全部收盘突破事件，并度量后续同向折线的离开幅度。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间升序的 zigzag 折点；未确认折点由本函数按 as-of 过滤。
    close, volume : ArrayLike
        与行情等长的收盘价 / 成交量序列。
    spec : VolumeBreakoutSpec
        均量窗口、放量倍数与后续折线数。
    as_of_index : int, optional
        最后一根已收盘 K 线；缺省为 `len(close) - 2`。

    Raises
    ------
    ValueError
        收盘价与成交量长度不一致、为空形状不一致，或 `as_of_index` 越界。
    """
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    volume_arr = np.asarray(volume, dtype=np.float64).reshape(-1)
    if close_arr.shape[0] != volume_arr.shape[0]:
        raise ValueError("close / volume 长度必须一致")
    n = int(close_arr.shape[0])
    if n == 0:
        return VolumeBreakoutScan((), 0, 0)

    settled = n - 2
    if as_of_index is not None:
        if not 0 <= as_of_index < n:
            raise ValueError(f"as_of_index 超出范围: {as_of_index}")
        settled = as_of_index
    if settled < 0:
        return VolumeBreakoutScan((), 0, 0)

    known = sorted(
        (
            pivot
            for pivot in pivots
            if pivot.confirmed
            and pivot.confirm_index is not None
            and 0 <= pivot.confirm_index <= settled
        ),
        key=lambda pivot: (_confirm_index(pivot), pivot.index),
    )

    pending_highs: list[ZigzagPivot] = []
    pending_lows: list[ZigzagPivot] = []
    events: list[VolumeBreakoutEvent] = []
    skipped_no_volume = 0
    skipped_stale = 0
    cursor = 0

    for index in range(settled + 1):
        close_value = float(close_arr[index])
        while cursor < len(known) and _confirm_index(known[cursor]) <= index:
            pivot = known[cursor]
            cursor += 1
            if pivot.kind is PivotKind.HIGH:
                if close_value > pivot.price:
                    skipped_stale += 1
                    continue
                pending_highs = [pivot]
            else:
                if close_value < pivot.price:
                    skipped_stale += 1
                    continue
                pending_lows = [pivot]

        crossed_highs = [
            pivot for pivot in pending_highs if close_value > pivot.price
        ]
        crossed_lows = [
            pivot for pivot in pending_lows if close_value < pivot.price
        ]
        if not crossed_highs and not crossed_lows:
            continue

        direction = _resolve_direction(close_value, crossed_highs, crossed_lows)
        if direction > 0:
            pending_highs = []
        else:
            pending_lows = []

        ratio = _volume_ratio(volume_arr, index, spec.lookback)
        if ratio is None:
            skipped_no_volume += 1
            continue

        level = (
            max(crossed_highs, key=lambda pivot: pivot.price)
            if direction > 0
            else min(crossed_lows, key=lambda pivot: pivot.price)
        )
        confirm_index = _confirm_index(level)
        legs = _forward_legs(
            known,
            close=close_arr,
            index=index,
            direction=direction,
            close_value=close_value,
            spec=spec,
        )
        events.append(
            VolumeBreakoutEvent(
                direction=direction,
                index=index,
                close=close_value,
                level_price=float(level.price),
                level_kind=level.kind,
                level_index=level.index,
                level_confirm_index=confirm_index,
                bars_to_breakout=index - confirm_index,
                volume_ratio=ratio,
                is_volume_surge=ratio >= spec.volume_multiple,
                legs=legs,
            )
        )

    return VolumeBreakoutScan(
        events=tuple(events),
        skipped_no_volume=skipped_no_volume,
        skipped_stale=skipped_stale,
    )


def _confirm_index(pivot: ZigzagPivot) -> int:
    value = pivot.confirm_index
    if value is None:
        raise ValueError("折点缺少 confirm_index")
    return int(value)


def _resolve_direction(
    close_value: float,
    crossed_highs: Sequence[ZigzagPivot],
    crossed_lows: Sequence[ZigzagPivot],
) -> int:
    """同柱双向穿越时（极端跳空）取穿越更深的一侧。"""
    if crossed_highs and not crossed_lows:
        return 1
    if crossed_lows and not crossed_highs:
        return -1
    up_penetration = close_value - max(pivot.price for pivot in crossed_highs)
    down_penetration = min(pivot.price for pivot in crossed_lows) - close_value
    return 1 if up_penetration >= down_penetration else -1


def _volume_ratio(
    volume: NDArray[np.float64],
    index: int,
    lookback: int,
) -> float | None:
    if index < lookback:
        return None
    window = volume[index - lookback : index]
    if window.size == 0 or not bool(np.all(np.isfinite(window))):
        return None
    average = float(window.mean())
    bar_volume = float(volume[index])
    if not isfinite(average) or average <= 0.0:
        return None
    if not isfinite(bar_volume) or bar_volume < 0.0:
        return None
    return bar_volume / average


def _forward_legs(
    known: Sequence[ZigzagPivot],
    *,
    close: NDArray[np.float64],
    index: int,
    direction: int,
    close_value: float,
    spec: VolumeBreakoutSpec,
) -> tuple[ForwardLeg, ...]:
    expected = PivotKind.HIGH if direction > 0 else PivotKind.LOW
    forward = sorted(
        (
            pivot
            for pivot in known
            if pivot.index > index and pivot.kind is expected
        ),
        key=lambda pivot: pivot.index,
    )

    legs: list[ForwardLeg] = []
    for horizon in spec.horizons:
        position = horizon - 1
        if position >= len(forward):
            legs.append(_unobserved(horizon))
            continue
        pivot = forward[position]
        confirm_index = _confirm_index(pivot)
        confirm_price = float(close[confirm_index])
        legs.append(
            ForwardLeg(
                horizon=horizon,
                observed=True,
                pivot_index=pivot.index,
                pivot_price=float(pivot.price),
                bars=pivot.index - index,
                excursion_pct=_excursion(
                    float(pivot.price), close_value, direction
                ),
                confirm_index=confirm_index,
                confirm_price=confirm_price,
                confirm_excursion_pct=_excursion(
                    confirm_price, close_value, direction
                ),
            )
        )
    return tuple(legs)


def _excursion(value: float, start: float, direction: int) -> float:
    if direction > 0:
        return (value - start) / start
    return (start - value) / start


def _unobserved(horizon: int) -> ForwardLeg:
    return ForwardLeg(
        horizon=horizon,
        observed=False,
        pivot_index=None,
        pivot_price=None,
        bars=None,
        excursion_pct=None,
        confirm_index=None,
        confirm_price=None,
        confirm_excursion_pct=None,
    )
