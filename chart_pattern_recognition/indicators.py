"""ATR / EMA / MFI 的纯 Python 实现（唯一实现，不依赖第三方技术指标库）。

三个函数是本项目技术指标的唯一算术来源：`atr.py` 与 `oscillators.py` 只是对外
公开出口（入参校验 + Series → ndarray 适配）。TA-Lib 已降为 dev 依赖，仅在
`tests/test_indicators_conformance.py` 里充当参照标准。

算术契约（改这四处就会失去与参照实现的一致性）
--------------------------------------------
1. 种子：前 `period` 个值从 0.0 起**按输入顺序**累加后除以 `period`。
   `np.mean` 是成对求和、`math.fsum` 是完全精度求和，尾数都会不同。
2. 递推：用 `math.fma` 完成单次舍入的乘加。TA-Lib 的 C 代码在启用 FMA 的构建里
   就是一条 fma 指令；拆成「先乘后加」会多一次舍入。
3. MFI 的滑动窗口**先减出窗值、再加入窗值**。用 cumsum 差分在数学上等价，但
   累加/回减的顺序不同，尾数会漂。
4. MFI 两道特有口径：典型价变动 ≤ 1e-14 × (|tp_i| + |tp_{i-1}|) 时整根 K 线资金流
   按 0 计（死区）；连续 `period` 根零资金流后把累加和强制清零（消除浮点残渣，
   否则窗口即便空了也会留下任意符号的残差）。

本机实测（macOS x86_64 wheel，122 个真实数据集 × 8 个周期）：三个函数与 TA-Lib
0.8.2 逐位一致，0 ulp。参照版本在测试里锁死，因为 TA-Lib 自身不保证跨版本位稳定：
实测 0.8.3 的 EMA 与 0.8.2 最多差 11 ulp（ATR / MFI 不受影响）。未启用 FMA 的构建
另可能差 1 ulp，派生输出仍应不变。
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

__all__ = ["money_flow_index", "sma_seeded_ema", "wilders_atr"]

#: TA-Lib 用于判定「典型价没有变动」的相对死区（ta_utility.h 的 TA_EPSILON）。
_TYPICAL_PRICE_EPSILON = 1e-14


def wilders_atr(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """Wilder 平滑的平均真实波幅（ATR）。

    口径
    ----
    - 真实波幅 TR 取 ``max(high-low, |prev_close-high|, |prev_close-low|)``；
      第 0 根没有前收，TR 退化为 ``high-low``。
    - 种子是 ``TR[1..period]`` 的简单平均，因此**首个有效值在 index = period**，
      比「从第 0 根起算」的常见写法晚一根，前 `period` 根为 NaN。
    - 之后按 ``atr = fma((period-1)/period, atr_prev, (1/period) * tr)`` 递推。

    Parameters
    ----------
    high, low, close : NDArray[np.float64]
        等长的一维行情序列，全部为有限值（校验在 `atr.py` 的出口做）。
    period : int
        周期，需 ≥ 1。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；样本不足 `period + 1` 根时全为 NaN。
    """
    count = high.shape[0]
    atr = np.full(count, np.nan, dtype=np.float64)
    if period >= count:
        return atr

    true_range = np.empty(count, dtype=np.float64)
    true_range[0] = high[0] - low[0]
    true_range[1:] = np.maximum(
        high[1:] - low[1:],
        np.maximum(np.abs(close[:-1] - high[1:]), np.abs(close[:-1] - low[1:])),
    )

    seed = 0.0
    for i in range(1, period + 1):
        seed += true_range[i]

    previous = seed / period
    atr[period] = previous

    beta = (period - 1) / period
    alpha = 1.0 - beta
    for i in range(period + 1, count):
        previous = math.fma(beta, previous, alpha * true_range[i])
        atr[i] = previous

    return atr


def sma_seeded_ema(
    close: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """以简单平均为种子的指数移动平均（EMA），平滑系数 ``k = 2/(period+1)``。

    口径
    ----
    - 种子是前 `period` 根的简单平均，因此**首个有效值在 index = period - 1**，
      前 `period - 1` 根为 NaN（与 pandas ``adjust=False`` 从第一个值起算不同）。
    - 递推为 ``ema = fma(price - ema_prev, k, ema_prev)``，单次舍入。
    - `period = 1` 时 ``k = 1``，输出等于输入。

    Parameters
    ----------
    close : NDArray[np.float64]
        一维收盘价序列，全部为有限值。
    period : int
        周期，需 ≥ 1。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；样本不足 `period` 根时全为 NaN。
    """
    count = close.shape[0]
    ema = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return ema

    seed = 0.0
    for i in range(period):
        seed += close[i]

    previous = seed / period
    ema[period - 1] = previous

    k = 2.0 / (period + 1.0)
    for i in range(period, count):
        previous = math.fma(close[i] - previous, k, previous)
        ema[i] = previous

    return ema


def money_flow_index(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    volume: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """资金流量指标（MFI），0–100，用以量价配合衡量买卖压力。

    口径
    ----
    - 典型价 ``tp = (high + low + close) / 3``，资金流 ``mf = tp * volume``。
    - 方向由 ``tp[i] - tp[i-1]`` 的符号决定；该差值落在相对死区内时整根资金流
      按 0 计（既不计入正流也不计入负流）。死区是 TA-Lib 的既有口径，用于吸收
      报价精度导致的伪变动。
    - 窗口为 `period` 根，滑动时**先减出窗值再加入窗值**；连续 `period` 根零资金
      流后把正负累加和都清零。
    - 输出 ``100 * pos / (pos + neg)``，窗口内没有任何资金流时返回 0（退化值，
      不是中性 50）。
    - 首个有效值在 index = period，前 `period` 根为 NaN。

    Parameters
    ----------
    high, low, close, volume : NDArray[np.float64]
        等长的一维行情序列，全部为有限值。
    period : int
        周期，需 ≥ 1（TA-Lib 自身要求 ≥ 2）。

    Returns
    -------
    NDArray[np.float64]
        与输入等长，取值落在 [0, 100]；样本不足 `period + 1` 根时全为 NaN。
    """
    count = high.shape[0]
    mfi = np.full(count, np.nan, dtype=np.float64)
    if period >= count:
        return mfi

    typical = (high + low + close) / 3.0

    delta = np.empty(count, dtype=np.float64)
    delta[0] = 0.0
    delta[1:] = typical[1:] - typical[:-1]

    scale = np.empty(count, dtype=np.float64)
    scale[0] = np.abs(typical[0])
    scale[1:] = np.abs(typical[1:]) + np.abs(typical[:-1])

    money_flow = np.where(
        np.abs(delta) <= _TYPICAL_PRICE_EPSILON * scale,
        0.0,
        typical * volume,
    )
    zero_flow = money_flow == 0.0
    positive_flow = np.where(delta < 0.0, 0.0, money_flow)
    negative_flow = np.where(delta < 0.0, money_flow, 0.0)

    positive_sum = 0.0
    negative_sum = 0.0
    null_run = 0

    for i in range(1, count):
        if i > period:
            positive_sum -= positive_flow[i - period]
            negative_sum -= negative_flow[i - period]

        positive_sum += positive_flow[i]
        negative_sum += negative_flow[i]

        null_run = null_run + 1 if zero_flow[i] else 0
        if null_run >= period:
            positive_sum = 0.0
            negative_sum = 0.0

        if i < period:
            continue

        total = positive_sum + negative_sum
        if total <= 0.0:
            mfi[i] = 0.0
            continue
        clamped = 0.0 if positive_sum < 0.0 else min(positive_sum, total)
        mfi[i] = 100.0 * (clamped / total)

    return mfi
