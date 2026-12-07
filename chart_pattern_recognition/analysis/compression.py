"""破位前区间压缩比：短窗口宽度 / 长窗口宽度，窗口严格在破位根之前。

口径见 `.memory/38-preregistration-compression-break.md`（`compression-break-v1`）：

    compression[i] = width(high/low, [i-10, i-1]) / width(high/low, [i-40, i-1])

`width = max(high) - min(low)`。不含破位根 i，避免把突破当根自身算进压缩状态。
`i < long_window` 或长窗口宽度非正 / 非有限时返回 None。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

__all__ = [
    "DEFAULT_COMPRESSION_SPEC",
    "CompressionSpec",
    "compression_ratio",
]


@dataclass(frozen=True, slots=True)
class CompressionSpec:
    """压缩比窗口。"""

    short_window: int = 10
    long_window: int = 40

    def __post_init__(self) -> None:
        if self.short_window < 1:
            raise ValueError("short_window 必须 >= 1")
        if self.long_window <= self.short_window:
            raise ValueError("long_window 必须大于 short_window")


DEFAULT_COMPRESSION_SPEC = CompressionSpec()


def compression_ratio(
    high: ArrayLike,
    low: ArrayLike,
    index: int,
    spec: CompressionSpec = DEFAULT_COMPRESSION_SPEC,
) -> float | None:
    """返回破位根 `index` 之前的压缩比；历史不足或宽度无效时为 None。

    Raises
    ------
    ValueError
        high / low 不是等长一维数组，或 `index` 越界。
    """
    high_arr = _series(high, "high")
    low_arr = _series(low, "low")
    if high_arr.shape != low_arr.shape:
        raise ValueError("high / low 必须等长")
    size = high_arr.shape[0]
    if not 0 <= index < size:
        raise ValueError("index 越界")
    if index < spec.long_window:
        return None

    short_high = float(np.max(high_arr[index - spec.short_window : index]))
    short_low = float(np.min(low_arr[index - spec.short_window : index]))
    long_high = float(np.max(high_arr[index - spec.long_window : index]))
    long_low = float(np.min(low_arr[index - spec.long_window : index]))
    short_width = short_high - short_low
    long_width = long_high - long_low
    if not (isfinite(short_width) and isfinite(long_width)):
        return None
    if short_width < 0.0 or long_width <= 0.0:
        return None
    return short_width / long_width


def _series(values: ArrayLike, name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 必须是一维数组")
    return arr
