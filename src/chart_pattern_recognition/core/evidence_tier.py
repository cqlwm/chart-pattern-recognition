"""证据结论词表。

叶子模块：不 import 任何项目内模块，供 analysis 与 evaluation 双向共用，
避免把枚举绑在某一层造成循环依赖。
"""

from __future__ import annotations

from enum import StrEnum


class EvidenceTier(StrEnum):
    """证据结论。A/B 允许 live，其余只做观察或记录。"""

    REGISTERED = "REGISTERED"
    A = "A"
    B = "B"
    C = "C"
    REJECTED = "REJECTED"
    INSUFFICIENT = "INSUFFICIENT"

    @property
    def live_eligible(self) -> bool:
        """是否达到生成 live 交易卡的门槛。"""
        return self in (EvidenceTier.A, EvidenceTier.B)

    @property
    def concluded(self) -> bool:
        """是否已经给出统计结论（`REGISTERED` 只是登记）。"""
        return self is not EvidenceTier.REGISTERED
