"""折点标签：snapshot 与图表折点共用的叶子枚举与判定。"""

from __future__ import annotations

from enum import StrEnum
from math import isfinite
from typing import Literal


class PivotLabel(StrEnum):
    """折点相对前一个同类折点的位置。"""

    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"
    EQH = "EQH"
    EQL = "EQL"
    NA = "NA"


PivotKindName = Literal["high", "low"]


def pivot_label(
    price: float,
    previous_price: float,
    atr_value: float,
    kind: PivotKindName,
    epsilon_atr: float,
) -> PivotLabel:
    """按 ATR 归一化比较当前折点与前一个同类折点。

    ATR 无效时返回 NA；绝对差在容差内返回 EQH/EQL，否则 high 返回 HH/LH，
    low 返回 HL/LL。该口径与 snapshot 的结构标签保持一致。
    """
    if not isfinite(atr_value) or atr_value <= 0.0:
        return PivotLabel.NA
    delta = (price - previous_price) / atr_value
    if abs(delta) <= epsilon_atr:
        return PivotLabel.EQH if kind == "high" else PivotLabel.EQL
    if kind == "high":
        return PivotLabel.HH if delta > 0.0 else PivotLabel.LH
    return PivotLabel.HL if delta > 0.0 else PivotLabel.LL
