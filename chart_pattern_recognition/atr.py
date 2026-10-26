"""衍生序列：ATR 与 EMA，L3.5 与 L4.0 共用的叶子工具。

指标层只输出 `alpha_value / trend / is_breakout`，不输出 ATR 与均线，但归一化、
止损距离与 regime 分层都需要它们，所以单独放在这里：只封装第三方 `ta` 库，
不实现任何指标逻辑。

放在叶子位置是为了让 `legs.py` 与 `evaluation/` 都能依赖它，而不互相依赖。
"""

from __future__ import annotations

import numpy as np
import talib as ta
from numpy.typing import ArrayLike, NDArray


def atr_series(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    period: int = 8,
) -> NDArray[np.float64]:
    """计算 ATR，warmup 区为 NaN。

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
        三条序列长度不一致，或 `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)

    if not (high_arr.shape == low_arr.shape == close_arr.shape):
        raise ValueError("high/low/close 长度必须一致")

    return np.asarray(
        ta.ATR(high_arr, low_arr, close_arr, timeperiod=period),
        dtype=np.float64,
    )


def ema_series(
    close: ArrayLike,
    period: int = 200,
) -> NDArray[np.float64]:
    """计算 EMA，warmup 区为 NaN。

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
        `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    close_arr = np.asarray(close, dtype=np.float64)
    return np.asarray(ta.EMA(close_arr, timeperiod=period), dtype=np.float64)
