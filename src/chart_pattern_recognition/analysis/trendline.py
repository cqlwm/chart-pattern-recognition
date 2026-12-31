"""基于已确认 zigzag 折点的两点趋势线。

规则（`trendline-v1`，详见 `.memory/07-preregistration-trendline.md`）：

- 支撑线 = 最近两个已确认 LOW；压力线 = 最近两个已确认 HIGH；
- 只保留顺势线：支撑斜率 > 0，压力斜率 < 0；
- 线在第二个锚点确认后才可知，`valid_from = second.confirm_index`；
- 同一角色始终只保留最新一条线，新折点确认后替换旧线；
- 回踩：前一根收盘在线内侧，当前根触及线附近且收盘仍回到内侧；
- 突破：前一根收盘在线内侧，当前根收盘越过线并超过 ATR 缓冲；
- 突破优先于回踩；同一条线的同类事件只触发一次。

只做结构事实，不产生策略信号、不计算收益。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import exp, expm1, isfinite, log

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "DEFAULT_TRENDLINE_SPEC",
    "TrendEvent",
    "TrendEventKind",
    "TrendLine",
    "TrendLineRole",
    "TrendLineSpec",
    "build_trendlines",
    "detect_trend_events",
]


class TrendLineRole(StrEnum):
    """趋势线角色。"""

    SUPPORT = "support"
    RESISTANCE = "resistance"


class TrendEventKind(StrEnum):
    """趋势线事件。"""

    RETEST = "retest"
    BREAK = "break"


@dataclass(frozen=True, slots=True)
class TrendLineSpec:
    """趋势线参数；改动必须提升版本号。"""

    version: str = "trendline-v1"
    min_anchor_bars: int = 5
    max_anchor_bars: int = 300
    max_line_age_bars: int = 120
    touch_atr: float = 0.25
    break_atr: float = 0.25
    min_slope_pct: float = 1e-9

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.min_anchor_bars < 1:
            raise ValueError("min_anchor_bars 必须 >= 1")
        if self.max_anchor_bars < self.min_anchor_bars:
            raise ValueError("max_anchor_bars 不能小于 min_anchor_bars")
        if self.max_line_age_bars < 1:
            raise ValueError("max_line_age_bars 必须 >= 1")
        if self.touch_atr < 0.0 or self.break_atr < 0.0:
            raise ValueError("touch_atr / break_atr 不能为负")
        if self.min_slope_pct < 0.0:
            raise ValueError("min_slope_pct 不能为负")


DEFAULT_TRENDLINE_SPEC = TrendLineSpec()


@dataclass(frozen=True, slots=True)
class TrendLine:
    """两个同类已确认折点确定的对数线性趋势线。"""

    role: TrendLineRole
    first_index: int
    first_price: float
    second_index: int
    second_price: float
    slope: float
    intercept: float
    valid_from: int
    valid_until: int

    @property
    def slope_pct(self) -> float:
        """每根 K 线的百分比斜率。"""
        return expm1(self.slope) * 100.0

    def value_at(self, index: int) -> float:
        """趋势线在 `index` 处的价格。"""
        return exp(self.intercept + self.slope * index)


@dataclass(frozen=True, slots=True)
class TrendEvent:
    """一次回踩或突破事件。"""

    kind: TrendEventKind
    role: TrendLineRole
    direction: int
    index: int
    price: float
    line_price: float
    slope_pct: float
    atr: float
    first_index: int
    second_index: int


def build_trendlines(
    pivots: Sequence[ZigzagPivot],
    *,
    spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC,
) -> tuple[TrendLine, ...]:
    """由已确认折点构造顺势两点趋势线。"""
    _validate_pivots(pivots)
    lines: list[TrendLine] = []
    for kind, role in (
        (PivotKind.LOW, TrendLineRole.SUPPORT),
        (PivotKind.HIGH, TrendLineRole.RESISTANCE),
    ):
        same = [
            pivot
            for pivot in pivots
            if pivot.kind is kind and pivot.confirmed and pivot.confirm_index is not None
        ]
        for first, second in pairwise(same):
            span = second.index - first.index
            if span < spec.min_anchor_bars or span > spec.max_anchor_bars:
                continue
            if first.price <= 0.0 or second.price <= 0.0:
                continue
            slope = (log(second.price) - log(first.price)) / span
            slope_pct = expm1(slope) * 100.0
            if role is TrendLineRole.SUPPORT and slope_pct <= spec.min_slope_pct:
                continue
            if role is TrendLineRole.RESISTANCE and slope_pct >= -spec.min_slope_pct:
                continue
            assert second.confirm_index is not None
            valid_from = max(second.confirm_index, second.index + 1)
            lines.append(
                TrendLine(
                    role=role,
                    first_index=first.index,
                    first_price=first.price,
                    second_index=second.index,
                    second_price=second.price,
                    slope=slope,
                    intercept=log(first.price) - slope * first.index,
                    valid_from=valid_from,
                    valid_until=valid_from + spec.max_line_age_bars,
                )
            )
    lines.sort(key=lambda line: (line.valid_from, line.second_index, line.role.value))
    return tuple(lines)


def detect_trend_events(
    pivots: Sequence[ZigzagPivot],
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC,
) -> tuple[TrendEvent, ...]:
    """扫描回踩与突破事件；只使用触发根及之前的数据。"""
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    if not (
        high_arr.ndim == low_arr.ndim == close_arr.ndim == atr_arr.ndim == 1
        and high_arr.shape == low_arr.shape == close_arr.shape == atr_arr.shape
    ):
        raise ValueError("high/low/close/atr 必须是一维且长度一致")
    n = int(close_arr.shape[0])
    if n < 2:
        return ()
    _validate_pivots(pivots, length=n)

    by_valid: dict[int, list[TrendLine]] = {}
    for line in build_trendlines(pivots, spec=spec):
        if line.valid_from < n:
            by_valid.setdefault(line.valid_from, []).append(line)

    active: dict[TrendLineRole, TrendLine | None] = {
        TrendLineRole.SUPPORT: None,
        TrendLineRole.RESISTANCE: None,
    }
    retest_done: set[tuple[int, int]] = set()
    break_done: set[tuple[int, int]] = set()
    events: list[TrendEvent] = []

    for index in range(n):
        for line in by_valid.get(index, ()):
            active[line.role] = line

        for role in (TrendLineRole.SUPPORT, TrendLineRole.RESISTANCE):
            line = active[role]
            if line is None:
                continue
            if index > line.valid_until:
                active[role] = None
                continue
            if index <= line.second_index:
                continue
            atr_value = float(atr_arr[index])
            if not isfinite(atr_value) or atr_value <= 0.0:
                continue

            key = (line.first_index, line.second_index)
            line_prev = line.value_at(index - 1)
            line_now = line.value_at(index)
            prev_close = float(close_arr[index - 1])
            current_close = float(close_arr[index])

            if key not in break_done:
                if role is TrendLineRole.SUPPORT:
                    broken = (
                        prev_close >= line_prev
                        and current_close < line_now - spec.break_atr * atr_value
                    )
                    direction = -1
                else:
                    broken = (
                        prev_close <= line_prev
                        and current_close > line_now + spec.break_atr * atr_value
                    )
                    direction = 1
                if broken:
                    events.append(
                        _event(
                            TrendEventKind.BREAK,
                            line,
                            direction,
                            index,
                            current_close,
                            line_now,
                            atr_value,
                        )
                    )
                    break_done.add(key)
                    retest_done.add(key)
                    active[role] = None
                    continue

            if key in retest_done:
                continue
            if role is TrendLineRole.SUPPORT:
                retested = (
                    prev_close >= line_prev
                    and float(low_arr[index]) <= line_now + spec.touch_atr * atr_value
                    and current_close >= line_now
                )
                direction = 1
            else:
                retested = (
                    prev_close <= line_prev
                    and float(high_arr[index]) >= line_now - spec.touch_atr * atr_value
                    and current_close <= line_now
                )
                direction = -1
            if retested:
                events.append(
                    _event(
                        TrendEventKind.RETEST,
                        line,
                        direction,
                        index,
                        current_close,
                        line_now,
                        atr_value,
                    )
                )
                retest_done.add(key)

    return tuple(events)


def _event(
    kind: TrendEventKind,
    line: TrendLine,
    direction: int,
    index: int,
    price: float,
    line_price: float,
    atr_value: float,
) -> TrendEvent:
    return TrendEvent(
        kind=kind,
        role=line.role,
        direction=direction,
        index=index,
        price=price,
        line_price=line_price,
        slope_pct=line.slope_pct,
        atr=atr_value,
        first_index=line.first_index,
        second_index=line.second_index,
    )


def _validate_pivots(
    pivots: Sequence[ZigzagPivot],
    *,
    length: int | None = None,
) -> None:
    previous_index = -1
    for pivot in pivots:
        if pivot.index <= previous_index:
            raise ValueError("折点 index 必须严格递增")
        if length is not None and not 0 <= pivot.index < length:
            raise ValueError(f"折点 index 超出范围: {pivot.index}")
        if not isfinite(pivot.price) or pivot.price <= 0.0:
            raise ValueError("折点价格必须为正")
        previous_index = pivot.index
