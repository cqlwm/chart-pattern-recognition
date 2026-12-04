"""振荡器叶子模块：MFI，供背离事实层使用。

与 `atr.py` 同为叶子位置：只封装第三方 `ta` 库，不实现任何指标逻辑，
让 `analysis/` 与 `evaluation/` 都能依赖它而不互相依赖。

放在叶子位置的另一个原因：AlphaTrend 内部也算了 MFI（period=8），但那是 L1 的
方向判定输入，不对外输出。背离用的是**独立周期**的 MFI 序列，两者不是同一个量，
因此不复用 `alpha_trend_indicator` 的中间结果。
"""

from __future__ import annotations

import numpy as np
import talib as ta
from numpy.typing import ArrayLike, NDArray

__all__ = ["mfi_series"]


def mfi_series(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    period: int = 14,
) -> NDArray[np.float64]:
    """计算 MFI（资金流量指标），warmup 区为 NaN。

    Parameters
    ----------
    high, low, close, volume : ArrayLike
        等长的行情序列。
    period : int, optional
        MFI 周期，默认 14。刻意不同于 AlphaTrend 的 8，避免与 L1 的方向判定同量。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 `period` 根为 NaN。空输入返回空数组。

    Raises
    ------
    ValueError
        四条序列长度不一致，或 `period` 非正。
    """
    if period <= 0:
        raise ValueError(f"period 必须为正，实际 {period}")

    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    volume_arr = np.asarray(volume, dtype=np.float64)

    if not (
        high_arr.shape == low_arr.shape == close_arr.shape == volume_arr.shape
    ):
        raise ValueError("high/low/close/volume 长度必须一致")

    if high_arr.size == 0:
        return np.asarray([], dtype=np.float64)

    return np.asarray(
        ta.MFI(high_arr, low_arr, close_arr, volume_arr, timeperiod=period),
        dtype=np.float64,
    )
