"""折点标签：snapshot 与 range 共用的叶子枚举。"""

from __future__ import annotations

from enum import StrEnum


class PivotLabel(StrEnum):
    """折点相对前一个同类折点的位置。"""

    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"
    EQH = "EQH"
    EQL = "EQL"
    NA = "NA"
