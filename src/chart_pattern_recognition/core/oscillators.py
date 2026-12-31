"""振荡器叶子模块：MFI 与 RSI，供背离事实层与策略层使用。

与 `atr.py` 同为叶子位置：算术实现在纯 Python 的 `indicators.py`，本模块只做入参
校验与类型适配，让 `analysis/` 与 `evaluation/` 都能依赖它而不互相依赖。

放在叶子位置的另一个原因：AlphaTrend 内部也算了 MFI（period=8），但那是 L1 的
方向判定输入，不对外输出。背离用的是**独立周期**的 MFI 序列，两者不是同一个量，
因此不复用 `alpha_trend_indicator` 的中间结果。
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .indicators import money_flow_index, relative_strength_index

__all__ = ["mfi_series", "rsi_series"]


def _finite_series(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """转成一维 float64 数组，并拒绝非有限值。"""
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列，实际 {array.ndim} 维")
    if not bool(np.isfinite(array).all()):
        raise ValueError(f"{name} 含非有限值（NaN/Inf），指标计算不做隐式填充")
    return array


def mfi_series(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    period: int = 14,
) -> NDArray[np.float64]:
    """计算 MFI（资金流量指标），warmup 区为 NaN。

    口径见 `indicators.money_flow_index`：典型价变动落在 1e-14 相对死区内时整根
    资金流按 0 计；窗口内没有任何资金流时返回 0（退化值，不是中性 50）。

    Parameters
    ----------
    high, low, close, volume : ArrayLike
        等长的行情序列。
    period : int, optional
        MFI 周期，默认 14。刻意不同于 AlphaTrend 的 8，避免与 L1 的方向判定同量。

    Returns
    -------
    NDArray[np.float64]
        与输入等长，取值 [0, 100]；前 `period` 根为 NaN。空输入返回空数组。

    Raises
    ------
    ValueError
        四条序列长度不一致、维度非法、含 NaN/Inf，或 `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    high_arr = _finite_series(high, "high")
    low_arr = _finite_series(low, "low")
    close_arr = _finite_series(close, "close")
    volume_arr = _finite_series(volume, "volume")

    if not (
        high_arr.shape == low_arr.shape == close_arr.shape == volume_arr.shape
    ):
        raise ValueError("high/low/close/volume 长度必须一致")

    return money_flow_index(high_arr, low_arr, close_arr, volume_arr, period)


def rsi_series(close: ArrayLike, period: int = 14) -> NDArray[np.float64]:
    """计算 Wilder RSI，warmup 区为 NaN（首个有效值在 ``index = period``）。

    算术口径见 `indicators.relative_strength_index`：种子取第 `1..period` 根涨跌的简单平均，
    全平种子返回 0.0、纯涨返回 100.0（与 TA-Lib 0.8.2 一致，误差 ≤1e-12）。

    Parameters
    ----------
    close : ArrayLike
        收盘价一维序列。
    period : int, optional
        RSI 周期，需 ≥ 2（TA-Lib 同要求），默认 14。

    Returns
    -------
    NDArray[np.float64]
        与输入等长，取值 [0, 100]；空输入返回空数组。

    Raises
    ------
    ValueError
        `close` 非一维、含 NaN/Inf，或 `period` < 2。
    """
    if period < 2:
        raise ValueError(f"period 必须 >= 2，实际 {period}")
    close_arr = _finite_series(close, "close")
    return relative_strength_index(close_arr, period)
