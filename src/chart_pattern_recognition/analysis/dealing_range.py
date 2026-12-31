"""Dealing range：最近确认高/低点构成的溢价/折价区间。

口径见 `.memory/02-domain-model.md` 的 `DealingRange`：

- 只取 `confirm_index <= as_of_index` 的摆动点。
- 最近确认高点与最近确认低点构成区间；单边或 `high <= low` 返回 None。
- `zone` 由 as-of 收盘价判定，边界含端点。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from ..core.zigzag import PivotKind
from .swings import Swing

__all__ = [
    "DEFAULT_DEALING_RANGE_SPEC",
    "DealingRange",
    "DealingRangeSpec",
    "DealingZone",
    "dealing_range",
]


class DealingZone(StrEnum):
    """价格在 dealing range 中的位置。"""

    PREMIUM = "premium"
    EQUILIBRIUM = "equilibrium"
    DISCOUNT = "discount"


@dataclass(frozen=True, slots=True)
class DealingRangeSpec:
    """Dealing range 参数；`dealing-range-v1` 之后不得原地调参。"""

    version: str = "dealing-range-v1"
    equilibrium_band: float = 0.05

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not 0.0 <= self.equilibrium_band < 0.5:
            raise ValueError("equilibrium_band 必须满足 0 <= band < 0.5")


DEFAULT_DEALING_RANGE_SPEC = DealingRangeSpec()


@dataclass(frozen=True, slots=True)
class DealingRange:
    """一个 as-of dealing range 事实。"""

    high: float
    low: float
    equilibrium: float
    premium_low: float
    discount_high: float
    zone: DealingZone
    high_index: int
    low_index: int
    high_confirm_index: int
    low_confirm_index: int
    start_index: int
    confirm_index: int
    as_of_index: int
    width_atr: float | None


def dealing_range(
    swings: Sequence[Swing],
    *,
    as_of_index: int,
    close: float,
    atr_at: float,
    spec: DealingRangeSpec = DEFAULT_DEALING_RANGE_SPEC,
) -> DealingRange | None:
    """返回 as-of dealing range；数据不足或区间反向时返回 None。"""
    visible = tuple(
        swing for swing in swings if swing.confirm_index <= as_of_index
    )
    highs = [swing for swing in visible if swing.kind is PivotKind.HIGH]
    lows = [swing for swing in visible if swing.kind is PivotKind.LOW]
    if not highs or not lows:
        return None

    high = max(highs, key=lambda swing: (swing.index, swing.confirm_index))
    low = max(lows, key=lambda swing: (swing.index, swing.confirm_index))
    if high.price <= low.price:
        return None

    width = high.price - low.price
    equilibrium = low.price + width / 2.0
    premium_low = low.price + (0.5 + spec.equilibrium_band) * width
    discount_high = low.price + (0.5 - spec.equilibrium_band) * width
    if close >= premium_low:
        zone = DealingZone.PREMIUM
    elif close <= discount_high:
        zone = DealingZone.DISCOUNT
    else:
        zone = DealingZone.EQUILIBRIUM

    width_atr = (
        width / atr_at
        if isfinite(atr_at) and atr_at > 0.0
        else None
    )
    return DealingRange(
        high=high.price,
        low=low.price,
        equilibrium=equilibrium,
        premium_low=premium_low,
        discount_high=discount_high,
        zone=zone,
        high_index=high.index,
        low_index=low.index,
        high_confirm_index=high.confirm_index,
        low_confirm_index=low.confirm_index,
        start_index=min(high.index, low.index),
        confirm_index=max(high.confirm_index, low.confirm_index),
        as_of_index=as_of_index,
        width_atr=width_atr,
    )
