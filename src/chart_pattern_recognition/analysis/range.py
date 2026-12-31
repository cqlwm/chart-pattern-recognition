"""Range 结构上下文：形状、位置、宽度与边界触碰。

`RangeContext` 只描述 `state=range` 时的结构，不识别经典形态，也不产生交易信号。
`range_context` 的所有输入必须是 `<= as_of` 的 confirmed 折点、`atr[as_of]` 与
`close[as_of]`；`shape_from_labels` 允许调用方追加显式 provisional 标签（行情概览用），
但不得把 provisional 价格当作 confirmed 区间边界。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import TYPE_CHECKING

from ..core.zigzag import PivotKind
from .labels import PivotLabel

if TYPE_CHECKING:
    from .snapshot import PivotFact


class RangeShape(StrEnum):
    """区间内部的高低点组合。"""

    EXPANDING = "expanding"
    CONTRACTING = "contracting"
    BOX = "box"
    MIXED = "mixed"
    NONE = "none"


class RangeLocation(StrEnum):
    """价格相对区间边界的位置。"""

    NA = "na"
    INSIDE = "inside"
    UPPER_EDGE = "upper_edge"
    LOWER_EDGE = "lower_edge"
    BREAKOUT_UP = "breakout_up"
    BREAKOUT_DOWN = "breakout_down"


@dataclass(frozen=True, slots=True)
class RangeSpec:
    """区间几何参数；snapshot 与 setups 共用。"""

    version: str = "range-v1"
    lookback: int = 8
    boundary_tolerance_atr: float = 0.5
    breakout_buffer_atr: float = 0.25
    min_width_atr: float = 1.0
    shape_min_labels: int = 2

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.lookback < 2:
            raise ValueError("lookback 必须至少为 2")
        if self.boundary_tolerance_atr < 0.0:
            raise ValueError("boundary_tolerance_atr 不能为负")
        if self.breakout_buffer_atr < 0.0:
            raise ValueError("breakout_buffer_atr 不能为负")
        if self.min_width_atr < 0.0:
            raise ValueError("min_width_atr 不能为负")
        if self.shape_min_labels < 2:
            raise ValueError("shape_min_labels 必须至少为 2")


DEFAULT_RANGE_SPEC = RangeSpec()


@dataclass(frozen=True, slots=True)
class RangeContext:
    """一个 as-of 区间的描述。"""

    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: tuple[PivotLabel, ...]


def range_context(
    facts: Sequence[PivotFact],
    atr_at: float,
    close: float,
    spec: RangeSpec = DEFAULT_RANGE_SPEC,
) -> RangeContext:
    """由 confirmed facts 计算区间上下文；不应用 `min_width_atr` 过滤。"""
    recent = tuple(facts[-spec.lookback :])
    labels = tuple(fact.label for fact in recent)
    highs = [fact.price for fact in recent if fact.kind is PivotKind.HIGH]
    lows = [fact.price for fact in recent if fact.kind is PivotKind.LOW]

    if not highs or not lows:
        return RangeContext(
            shape=RangeShape.NONE,
            location=RangeLocation.NA,
            high=None,
            low=None,
            width_atr=None,
            upper_touches=0,
            lower_touches=0,
            label_sequence=labels,
        )

    high = max(highs)
    low = min(lows)
    width = _width_atr(high, low, atr_at)
    shape = _shape(recent, spec)
    location = _location(high, low, close, atr_at, spec)
    upper, lower = _touches(recent, high, low, atr_at, spec)
    return RangeContext(
        shape=shape,
        location=location,
        high=high,
        low=low,
        width_atr=width,
        upper_touches=upper,
        lower_touches=lower,
        label_sequence=labels,
    )


def shape_from_labels(
    facts: Sequence[PivotFact],
    spec: RangeSpec = DEFAULT_RANGE_SPEC,
) -> RangeShape:
    """由调用方给定的折点计算区间形状，可含显式 provisional 标签。

    `range_context` 只接受 confirmed 折点；本函数供行情概览在 confirmed 折点后追加
    一个 provisional 折点时使用。调用方必须保证 provisional 只用于标签，不用于
    区间高低边界。
    """
    return _shape(facts, spec)


def _width_atr(high: float, low: float, atr_at: float) -> float | None:
    if not isfinite(atr_at) or atr_at <= 0.0:
        return None
    width = (high - low) / atr_at
    return width if width > 0.0 else None


def _shape(facts: Sequence[PivotFact], spec: RangeSpec) -> RangeShape:
    high_labels = [
        fact.label
        for fact in facts
        if fact.kind is PivotKind.HIGH and fact.label is not PivotLabel.NA
    ][-spec.shape_min_labels :]
    low_labels = [
        fact.label
        for fact in facts
        if fact.kind is PivotKind.LOW and fact.label is not PivotLabel.NA
    ][-spec.shape_min_labels :]
    if (
        len(high_labels) < spec.shape_min_labels
        or len(low_labels) < spec.shape_min_labels
    ):
        return RangeShape.MIXED

    if all(label is PivotLabel.EQH for label in high_labels) and all(
        label is PivotLabel.EQL for label in low_labels
    ):
        return RangeShape.BOX
    if (
        all(label in {PivotLabel.HH, PivotLabel.EQH} for label in high_labels)
        and any(label is PivotLabel.HH for label in high_labels)
        and all(label in {PivotLabel.LL, PivotLabel.EQL} for label in low_labels)
        and any(label is PivotLabel.LL for label in low_labels)
    ):
        return RangeShape.EXPANDING
    if (
        all(label in {PivotLabel.LH, PivotLabel.EQH} for label in high_labels)
        and any(label is PivotLabel.LH for label in high_labels)
        and all(label in {PivotLabel.HL, PivotLabel.EQL} for label in low_labels)
        and any(label is PivotLabel.HL for label in low_labels)
    ):
        return RangeShape.CONTRACTING
    return RangeShape.MIXED


def _location(
    high: float,
    low: float,
    close: float,
    atr_at: float,
    spec: RangeSpec,
) -> RangeLocation:
    if not isfinite(atr_at) or atr_at <= 0.0:
        return RangeLocation.NA
    tol = spec.boundary_tolerance_atr * atr_at
    buf = spec.breakout_buffer_atr * atr_at
    if close > high + buf:
        return RangeLocation.BREAKOUT_UP
    if close < low - buf:
        return RangeLocation.BREAKOUT_DOWN
    if close >= high - tol:
        return RangeLocation.UPPER_EDGE
    if close <= low + tol:
        return RangeLocation.LOWER_EDGE
    return RangeLocation.INSIDE


def _touches(
    facts: Sequence[PivotFact],
    high: float,
    low: float,
    atr_at: float,
    spec: RangeSpec,
) -> tuple[int, int]:
    if not isfinite(atr_at) or atr_at <= 0.0:
        return 0, 0
    tol = spec.boundary_tolerance_atr * atr_at
    upper = sum(
        1
        for fact in facts
        if fact.kind is PivotKind.HIGH and fact.price >= high - tol
    )
    lower = sum(
        1
        for fact in facts
        if fact.kind is PivotKind.LOW and fact.price <= low + tol
    )
    return upper, lower
