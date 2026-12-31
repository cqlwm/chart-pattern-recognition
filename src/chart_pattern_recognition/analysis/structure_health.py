"""结构健康度指标（SHI）v1：笔被反向段侵蚀时的状态分级。

口径见 `.memory/33-indicator-structure-health.md`：

- 比例阈值 `0.5 / 0.786 / 1.0` 是几何量，跨品种跨周期固定，不随分布调整。
- 笔幅度 `|base_start - base_end| / atr` 低于 `min_amplitude_atr`（默认 4）判
  `invalid`：小笔在统计上几乎必然被完全收复，不携带结构信息。
- 输出是状态而非信号。`grade` 描述原笔继续延伸的结构前提是否还在，不描述价格方向；
  `failed` 不等于“必然反转”。
- 本版不含 survival 概率；转移表属 v2。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

__all__ = [
    "DEFAULT_STRUCTURE_SPEC",
    "Grade",
    "StructureSpec",
    "StructureState",
    "structure_state",
]


class Grade(StrEnum):
    """结构状态等级；顺序即严重程度递增。"""

    PENDING = "pending"
    INVALID = "invalid"
    HEALTHY = "healthy"
    WATCH = "watch"
    ALERT = "alert"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class StructureSpec:
    """SHI 参数；`shi-v1` 的比例阈值不得原地调整。"""

    version: str = "shi-v1"
    watch_ratio: float = 0.5
    alert_ratio: float = 0.786
    failed_ratio: float = 1.0
    min_amplitude_atr: float = 4.0

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not 0.0 < self.watch_ratio < self.alert_ratio < self.failed_ratio:
            raise ValueError(
                "watch_ratio < alert_ratio < failed_ratio 必须严格递增且为正"
            )
        if self.min_amplitude_atr < 0.0:
            raise ValueError("min_amplitude_atr 不能为负")


DEFAULT_STRUCTURE_SPEC = StructureSpec()


@dataclass(frozen=True, slots=True)
class StructureState:
    """一次结构判定结果。

    Attributes
    ----------
    side : int
        `-1` 表示下跌笔受反弹威胁；`1` 表示上涨笔受回调威胁。
    ratio_live : float
        实时回撤比例，未定型；负值表示原笔已经继续延伸。
    amplitude_atr : float
        被威胁那一笔的幅度，单位 ATR。
    grade : Grade
        结构状态等级。
    survival : float | None
        `P(最终 ratio < failed_ratio | 当前 ratio)`；v1 恒为 None。
    """

    side: int
    ratio_live: float
    amplitude_atr: float
    grade: Grade
    survival: float | None = None


def structure_state(
    *,
    base_start: float,
    base_end: float,
    live_extreme: float,
    atr: float,
    side: int,
    retrace_active: bool = True,
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> StructureState:
    """判定一笔被反向行情侵蚀后的结构状态。

    Parameters
    ----------
    base_start, base_end : float
        被威胁那一笔的起点与端点。`side=-1` 时 `base_start` 为高点、`base_end` 为低点；
        `side=1` 时相反。
    live_extreme : float
        反向段自 `base_end` 起的极值：反弹取最高 `high`，回调取最低 `low`。
    atr : float
        当前根 ATR，必须为正且有限。
    side : int
        `-1` 或 `1`。
    retrace_active : bool
        反向段是否已成立；False 直接判 `pending`，优先于 `invalid`。
    spec : StructureSpec
        比例阈值与噪音门槛。

    Raises
    ------
    ValueError
        `side` 非法、价格或 ATR 非有限、ATR 非正，或
        `base_start/base_end` 与 `side` 不匹配。
    """
    if side not in (-1, 1):
        raise ValueError("side 必须为 -1 或 1")
    if not all(
        isfinite(value) for value in (base_start, base_end, live_extreme, atr)
    ):
        raise ValueError("价格与 atr 必须有限")
    if atr <= 0.0:
        raise ValueError("atr 必须为正且有限")

    span = base_start - base_end if side == -1 else base_end - base_start
    if span <= 0.0:
        raise ValueError("base_start 与 base_end 和 side 不匹配")

    if side == -1:
        ratio = (live_extreme - base_end) / span
    else:
        ratio = (base_end - live_extreme) / span
    amplitude_atr = span / atr

    if not retrace_active:
        grade = Grade.PENDING
    elif amplitude_atr < spec.min_amplitude_atr:
        grade = Grade.INVALID
    elif ratio < spec.watch_ratio:
        grade = Grade.HEALTHY
    elif ratio < spec.alert_ratio:
        grade = Grade.WATCH
    elif ratio < spec.failed_ratio:
        grade = Grade.ALERT
    else:
        grade = Grade.FAILED

    return StructureState(
        side=side,
        ratio_live=ratio,
        amplitude_atr=amplitude_atr,
        grade=grade,
    )
