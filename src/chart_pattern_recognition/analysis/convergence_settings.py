"""区间收敛扫描设置：标的池数量与周期清单。

设置由 API 写入、扫描进程每轮读取，因此只依赖标准库与 `intervals` 的周期清单；
周期按从大到小排序，保证扫描优先级稳定。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..core.intervals import interval_approx_seconds, validate_interval

__all__ = [
    "DEFAULT_SCAN_INTERVALS",
    "MAX_UNIVERSE_SIZE",
    "MIN_UNIVERSE_SIZE",
    "ConvergenceSettings",
    "normalize_intervals",
]

DEFAULT_SCAN_INTERVALS: tuple[str, ...] = ("1d", "4h", "1h", "30m", "15m")
MIN_UNIVERSE_SIZE = 1
MAX_UNIVERSE_SIZE = 1_000


def normalize_intervals(intervals: Sequence[str]) -> tuple[str, ...]:
    """校验、去重并按周期从大到小排序。"""
    if not intervals:
        raise ValueError("intervals 不能为空")
    unique: set[str] = set()
    for interval in intervals:
        validate_interval(interval)
        unique.add(interval)
    return tuple(
        sorted(unique, key=interval_approx_seconds, reverse=True)
    )


@dataclass(frozen=True, slots=True)
class ConvergenceSettings:
    """扫描设置；默认标的池 100、周期与当前监控一致。"""

    universe_size: int = 100
    intervals: tuple[str, ...] = DEFAULT_SCAN_INTERVALS

    def __post_init__(self) -> None:
        if not MIN_UNIVERSE_SIZE <= self.universe_size <= MAX_UNIVERSE_SIZE:
            raise ValueError(
                f"universe_size 必须在 {MIN_UNIVERSE_SIZE}–{MAX_UNIVERSE_SIZE}"
            )
        object.__setattr__(
            self, "intervals", normalize_intervals(self.intervals)
        )
