"""Squeeze Momentum 指标（LazyBear SQZMOM_LB）的纯 Python 实现。

逐式对应 LazyBear 的 Pine 脚本（TradingView 公开版 SQZMOM_LB）：:

    basis  = sma(close, bb_length)
    dev    = multKC * stdev(close, bb_length)             # 原脚本实际用 kc_mult；总体标准差（除以 N）
    sqzOn  = lowerBB > lowerKC and upperBB < upperKC     # BB 完全在 KC 内
    sqzOff = lowerBB < lowerKC and upperBB > upperKC     # BB 完全在 KC 外
    val    = linreg(close - avg(avg(highest(high, kc_length),
                                    lowest(low, kc_length)),
                                sma(close, kc_length)), kc_length, 0)

原脚本把 BB 偏移写成 ``multKC * stdev(...)``，声明的 ``mult``（默认 2.0）实际是死参数。
本实现默认 ``bb_mult=1.5``（即 ``bb_mult == kc_mult``）以逐值对齐原脚本；同时保留
``bb_mult`` 参数允许显式覆写（例如传 2.0 使用声明值），但默认展示/扫描口径以原脚本为准。

算术原语在 `indicators.py`（SMA / 总体标准差 / 滚动极值 / 线性回归端点 / TR），
本模块只做入参校验、拼装与状态判定；叶子位置，不 import 任何上层模块。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .indicators import (
    linear_regression_value,
    rolling_max,
    rolling_min,
    rolling_stdev,
    simple_moving_average,
    true_range,
)

__all__ = [
    "SqueezeMomentum",
    "SqueezeState",
    "bollinger_bands",
    "classify_squeeze",
    "keltner_bands",
    "squeeze_momentum",
    "squeeze_momentum_value",
]


class SqueezeState(IntEnum):
    """逐 bar 挤压状态，对应 Pine 的 sqzOff / noSqz / sqzOn 三态。"""

    OFF = -1
    NONE = 0
    ON = 1


@dataclass(frozen=True, slots=True)
class SqueezeMomentum:
    """Squeeze Momentum 的逐 bar 输出，全部与输入等长。

    ``state`` 是 `SqueezeState` 的 int8 编码数组（numpy 数组存枚举对象不划算），
    比较时直接 ``result.state == SqueezeState.ON`` 即可。
    """

    momentum: NDArray[np.float64]
    state: NDArray[np.int8]
    bb_lower: NDArray[np.float64]
    bb_upper: NDArray[np.float64]
    kc_lower: NDArray[np.float64]
    kc_upper: NDArray[np.float64]


def _finite_series(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """转成一维 float64 数组，并拒绝非有限值。"""
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列，实际 {array.ndim} 维")
    if not bool(np.isfinite(array).all()):
        raise ValueError(f"{name} 含非有限值（NaN/Inf），指标计算不做隐式填充")
    return array


def _band_series(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """轨道序列：允许 NaN（warmup 区），但拒绝 Inf 与高维输入。"""
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列，实际 {array.ndim} 维")
    if bool(np.isinf(array).any()):
        raise ValueError(f"{name} 含无穷值（Inf），指标计算不做隐式填充")
    return array


def _require_positive_int(value: int, name: str) -> int:
    if value < 1:
        raise ValueError(f"{name} 必须为正，实际 {value}")
    return value


def _require_positive_float(value: float, name: str) -> float:
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"{name} 必须为有限正数，实际 {value}")
    return value


def bollinger_bands(
    close: ArrayLike,
    length: int = 20,
    mult: float = 2.0,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """布林带上下轨 ``(lower, upper)``，warmup 区为 NaN。

    中轨 = SMA(close, length)，偏移 = mult × 总体标准差（Pine ``stdev``，除以 N）。
    首个有效值在 index = length - 1。

    Raises
    ------
    ValueError
        序列维度非法或含 NaN/Inf，``length`` 非正，或 ``mult`` 非有限正数。
    """
    _require_positive_int(length, "length")
    _require_positive_float(mult, "mult")
    close_arr = _finite_series(close, "close")
    basis = simple_moving_average(close_arr, length)
    dev = mult * rolling_stdev(close_arr, length)
    return basis - dev, basis + dev


def keltner_bands(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    length: int = 20,
    mult: float = 1.5,
    *,
    use_true_range: bool = True,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """肯特纳通道上下轨 ``(lower, upper)``，warmup 区为 NaN。

    中轨 = SMA(close, length)，半宽 = mult × SMA(range, length)；
    ``use_true_range=True`` 时 range 为真实波幅 TR，否则为 ``high - low``。
    首个有效值在 index = length - 1。

    Raises
    ------
    ValueError
        三条序列长度不一致、维度非法或含 NaN/Inf，``length`` 非正，或 ``mult`` 非有限正数。
    """
    _require_positive_int(length, "length")
    _require_positive_float(mult, "mult")
    high_arr = _finite_series(high, "high")
    low_arr = _finite_series(low, "low")
    close_arr = _finite_series(close, "close")
    if not (high_arr.shape == low_arr.shape == close_arr.shape):
        raise ValueError("high/low/close 长度必须一致")
    middle = simple_moving_average(close_arr, length)
    if use_true_range:
        span = true_range(high_arr, low_arr, close_arr)
    else:
        span = high_arr - low_arr
    half_width = mult * simple_moving_average(span, length)
    return middle - half_width, middle + half_width


def classify_squeeze(
    bb_lower: ArrayLike,
    bb_upper: ArrayLike,
    kc_lower: ArrayLike,
    kc_upper: ArrayLike,
) -> NDArray[np.int8]:
    """逐 bar 判定挤压状态，返回 `SqueezeState` 的 int8 编码数组。

    BB 完全在 KC 内（``bb_lower > kc_lower`` 且 ``bb_upper < kc_upper``）→ ON；
    完全在外（两个不等号同时反向）→ OFF；其余（部分重叠、边界相等、任一轨道为 NaN
    的 warmup 区）→ NONE。NaN 表示「不可判定」而不是错误：轨道数组的 warmup 区本就为 NaN。

    Raises
    ------
    ValueError
        四条轨道长度不一致、维度非法，或含无穷值。
    """
    bb_lower_arr = _band_series(bb_lower, "bb_lower")
    bb_upper_arr = _band_series(bb_upper, "bb_upper")
    kc_lower_arr = _band_series(kc_lower, "kc_lower")
    kc_upper_arr = _band_series(kc_upper, "kc_upper")
    if not (
        bb_lower_arr.shape
        == bb_upper_arr.shape
        == kc_lower_arr.shape
        == kc_upper_arr.shape
    ):
        raise ValueError("bb_lower/bb_upper/kc_lower/kc_upper 长度必须一致")

    state = np.full(bb_lower_arr.shape, int(SqueezeState.NONE), dtype=np.int8)
    valid = (
        np.isfinite(bb_lower_arr)
        & np.isfinite(bb_upper_arr)
        & np.isfinite(kc_lower_arr)
        & np.isfinite(kc_upper_arr)
    )
    squeeze_on = valid & (bb_lower_arr > kc_lower_arr) & (bb_upper_arr < kc_upper_arr)
    squeeze_off = valid & (bb_lower_arr < kc_lower_arr) & (bb_upper_arr > kc_upper_arr)
    state[squeeze_on] = int(SqueezeState.ON)
    state[squeeze_off] = int(SqueezeState.OFF)
    return state


def squeeze_momentum_value(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    length: int = 20,
) -> NDArray[np.float64]:
    """去趋势动量 ``val``：混合中枢偏离序列的 length 根线性回归当前值，warmup 区为 NaN。

    逐式对应 Pine::

        avg(avg(highest(high, length), lowest(low, length)), sma(close, length))
        linreg(close - 上述中枢, length, 0)

    其中 ``avg(avg(highest, lowest), sma)`` 是「唐奇安中值 + SMA」的等权均值。
    中枢序列从 index = length - 1 起有效，回归再要 length 个有效点，因此首个有效值在
    index = 2 × length - 2。

    Raises
    ------
    ValueError
        三条序列长度不一致、维度非法或含 NaN/Inf，或 ``length`` 非正。
    """
    _require_positive_int(length, "length")
    high_arr = _finite_series(high, "high")
    low_arr = _finite_series(low, "low")
    close_arr = _finite_series(close, "close")
    if not (high_arr.shape == low_arr.shape == close_arr.shape):
        raise ValueError("high/low/close 长度必须一致")
    highest = rolling_max(high_arr, length)
    lowest = rolling_min(low_arr, length)
    donchian_mid = (highest + lowest) / 2.0
    reference = (donchian_mid + simple_moving_average(close_arr, length)) / 2.0
    return linear_regression_value(close_arr - reference, length)


def squeeze_momentum(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    *,
    bb_length: int = 20,
    bb_mult: float = 1.5,
    kc_length: int = 20,
    kc_mult: float = 1.5,
    use_true_range: bool = True,
) -> SqueezeMomentum:
    """Squeeze Momentum 指标：BB 相对 KC 的压缩状态 + 去趋势回归动量。

    默认参数逐值对齐 LazyBear 原脚本的实际计算：``bb_mult=kc_mult=1.5`` 作用于布林带
    （原脚本声明了 ``mult=2.0`` 但实际未使用，见模块 docstring）。

    Parameters
    ----------
    high, low, close : ArrayLike
        等长且全部有限的一维行情序列。
    bb_length, kc_length : int, optional
        布林带 / 肯特纳通道周期，默认 20；需为正。
    bb_mult, kc_mult : float, optional
        布林带标准差倍数（默认 1.5，对齐原脚本）/ 肯特纳通道波幅倍数（默认 1.5）；需为有限正数。
    use_true_range : bool, optional
        肯特纳通道的 range 是否用真实波幅 TR（默认 True）；False 时用 ``high - low``。

    Returns
    -------
    SqueezeMomentum
        与输入等长的一维数组：``momentum / state / bb_lower / bb_upper / kc_lower / kc_upper``。

    Raises
    ------
    ValueError
        三条序列长度不一致、维度非法或含 NaN/Inf；或周期非正、倍数非有限正数。
    """
    _require_positive_int(bb_length, "bb_length")
    _require_positive_int(kc_length, "kc_length")
    _require_positive_float(bb_mult, "bb_mult")
    _require_positive_float(kc_mult, "kc_mult")
    high_arr = _finite_series(high, "high")
    low_arr = _finite_series(low, "low")
    close_arr = _finite_series(close, "close")
    if not (high_arr.shape == low_arr.shape == close_arr.shape):
        raise ValueError("high/low/close 长度必须一致")

    bb_lower, bb_upper = bollinger_bands(close_arr, bb_length, bb_mult)
    kc_lower, kc_upper = keltner_bands(
        high_arr,
        low_arr,
        close_arr,
        kc_length,
        kc_mult,
        use_true_range=use_true_range,
    )
    return SqueezeMomentum(
        momentum=squeeze_momentum_value(high_arr, low_arr, close_arr, kc_length),
        state=classify_squeeze(bb_lower, bb_upper, kc_lower, kc_upper),
        bb_lower=bb_lower,
        bb_upper=bb_upper,
        kc_lower=kc_lower,
        kc_upper=kc_upper,
    )