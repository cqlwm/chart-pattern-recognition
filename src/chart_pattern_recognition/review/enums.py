"""复盘台领域枚举：集中定义，禁止散落字符串。"""

from __future__ import annotations

from enum import StrEnum


class ReviewSide(StrEnum):
    """仓位方向。"""

    LONG = "LONG"
    SHORT = "SHORT"


class ReviewProcess(StrEnum):
    """人工过程判断，与盈亏结果相互独立。"""

    GOOD = "GOOD"
    WRONG = "WRONG"
    UNCLEAR = "UNCLEAR"


class ReviewStatus(StrEnum):
    """复盘状态，由标注字段推导。"""

    PENDING = "PENDING"
    REVIEWED = "REVIEWED"
    SKIPPED = "SKIPPED"


class MetricsSource(StrEnum):
    """指标行情覆盖质量。"""

    COMPUTED = "COMPUTED"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"


class FillCoverage(StrEnum):
    """成交明细覆盖度；Binance 成交流水没有 positionId，只能近似匹配。"""

    FULL = "FULL"
    PARTIAL = "PARTIAL"
    NONE = "NONE"
