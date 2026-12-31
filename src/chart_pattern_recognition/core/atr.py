"""衍生序列：ATR 与 EMA，L3.5 与 L4.0 共用的叶子工具。

指标层只输出 `alpha_value / trend / is_breakout`，不输出 ATR 与均线，但归一化、
止损距离与 regime 分层都需要它们，所以单独放在这里。算术实现在纯 Python 的
`indicators.py`，本模块只做入参校验与类型适配——TA-Lib 已降为 dev 依赖，仅用于
测试对照。

放在叶子位置是为了让 `legs.py` 与 `evaluation/` 都能依赖它，而不互相依赖。
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .indicators import sma_seeded_ema, wilders_atr

__all__ = ["atr_series", "ema_series"]


def _finite_series(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """转成一维 float64 数组，并拒绝非有限值。"""
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列，实际 {array.ndim} 维")
    if not bool(np.isfinite(array).all()):
        raise ValueError(f"{name} 含非有限值（NaN/Inf），指标计算不做隐式填充")
    return array


def atr_series(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    period: int = 8,
) -> NDArray[np.float64]:
    """计算 ATR，warmup 区为 NaN。

    口径见 `indicators.wilders_atr`：种子是 `TR[1..period]` 的简单平均，
    首个有效值在 index = period，因此前 `period` 根为 NaN。

    Parameters
    ----------
    high, low, close : ArrayLike
        等长的行情序列。
    period : int, optional
        ATR 周期，需与 AlphaTrend 的 `period` 一致。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 `period` 根为 NaN。

    Raises
    ------
    ValueError
        三条序列长度不一致、维度非法、含 NaN/Inf，或 `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    high_arr = _finite_series(high, "high")
    low_arr = _finite_series(low, "low")
    close_arr = _finite_series(close, "close")

    if not (high_arr.shape == low_arr.shape == close_arr.shape):
        raise ValueError("high/low/close 长度必须一致")

    return wilders_atr(high_arr, low_arr, close_arr, period)


def ema_series(
    close: ArrayLike,
    period: int = 200,
) -> NDArray[np.float64]:
    """计算 EMA，warmup 区为 NaN。

    口径见 `indicators.sma_seeded_ema`：种子是前 `period` 根的简单平均，
    首个有效值在 index = period - 1，因此前 `period - 1` 根为 NaN。

    Parameters
    ----------
    close : ArrayLike
        收盘价序列。
    period : int, optional
        均线周期，默认 200（与 regime 分层口径一致）。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 `period - 1` 根为 NaN。

    Raises
    ------
    ValueError
        序列维度非法、含 NaN/Inf，或 `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    close_arr = _finite_series(close, "close")
    return sma_seeded_ema(close_arr, period)
