"""ATR / EMA / MFI / MACD 与窗口原语的纯 Python 实现（唯一实现，不依赖第三方技术指标库）。

这些函数是本项目技术指标的唯一算术来源：`atr.py`、`oscillators.py`、
`squeeze_momentum.py` 只是对外公开出口（入参校验 + Series → ndarray 适配）。
TA-Lib 已降为 dev 依赖，仅在 `tests/test_indicators_conformance.py` 里充当参照标准。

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
5. MACD 的 fast/slow 复用 `sma_seeded_ema`；信号线在 line 首个有效值之后重新播种，
   因此不存在用 NaN 参与 EMA 的隐式填充。
6. 窗口原语（Squeeze Momentum 用）：`simple_moving_average / rolling_stdev /
   rolling_max / rolling_min / linear_regression_value` 用 `sliding_window_view`
   逐窗口规约，首个有效值在 index = period - 1，之前为 NaN；`rolling_stdev` 是总体
   标准差（除以 N，Pine `stdev` 口径）；`linear_regression_value` 是 period 根最小二乘
   拟合线在当前根的取值（Pine `linreg(source, period, 0)` / TA-Lib `LINEARREG`），
   period = 1 时退化为输入副本。`true_range` 与 `wilders_atr` 共用同一 TR 口径
   （第 0 根取 `high - low`）。这些原语用向量化规约，与 TA-Lib 的逐位一致不成立，
   只保证数值容差内一致（见 `tests/test_squeeze_momentum.py` 与 conformance 的原语段）。

本机实测（macOS x86_64 wheel，122 个真实数据集 × 8 个周期）：ATR / EMA / MFI 三个
函数与 TA-Lib 0.8.2 逐位一致，0 ulp。MACD 的 warmup 口径与 TA-Lib 官方实现不同，
稳定区收敛，回归与收敛测试见 `tests/test_indicators_macd.py`。参照版本在测试里锁死，
因为 TA-Lib 自身不保证跨版本位稳定：实测 0.8.3 的 EMA 与 0.8.2 最多差 11 ulp
（ATR / MFI 不受影响）。未启用 FMA 的构建另可能差 1 ulp，派生输出仍应不变。
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "linear_regression_value",
    "macd",
    "money_flow_index",
    "relative_strength_index",
    "rolling_max",
    "rolling_min",
    "rolling_stdev",
    "simple_moving_average",
    "sma_seeded_ema",
    "true_range",
    "wilders_atr",
]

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

    tr = true_range(high, low, close)

    seed = 0.0
    for i in range(1, period + 1):
        seed += tr[i]

    previous = seed / period
    atr[period] = previous

    beta = (period - 1) / period
    alpha = 1.0 - beta
    for i in range(period + 1, count):
        previous = math.fma(beta, previous, alpha * tr[i])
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


def macd(
    close: NDArray[np.float64],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """计算 MACD 线、信号线与柱状图；warmup 区为 NaN。

    口径
    ----
    - `line = EMA(close, fast) - EMA(close, slow)`，两个 EMA 都用
      `sma_seeded_ema`，因此 line 从 index = slow - 1 起有效。
    - 信号线在 line 的首个有效值之后重新播种：取 line 有效段的 SMA(signal) 作为
      首个信号值，因此 signal 从 index = slow + signal - 2 起有效。
    - 柱状图 `hist = line - signal`，与 TA-Lib 的 `macdhist` 定义一致。
    - 该 warmup 口径与 TA-Lib 官方 MACD 的 lockstep 双 EMA 种子不同；两者在稳定区
      收敛，缠论背驰只比较稳定区线段。

    Parameters
    ----------
    close : NDArray[np.float64]
        一维收盘价序列。
    fast, slow, signal : int
        快线、慢线、信号线周期；要求 `0 < fast < slow` 且 `signal >= 1`。

    Returns
    -------
    tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]
        `(line, signal_line, hist)`，与输入等长；样本不足时对应区间为 NaN。

    Raises
    ------
    ValueError
        `fast` 不在 `(0, slow)` 内，或 `signal < 1`。
    """
    if not 0 < fast < slow:
        raise ValueError("MACD 需要 0 < fast < slow")
    if signal < 1:
        raise ValueError("signal 必须 >= 1")

    line = sma_seeded_ema(close, period=fast) - sma_seeded_ema(
        close, period=slow
    )
    signal_line = np.full(close.shape, np.nan, dtype=np.float64)
    valid = np.flatnonzero(np.isfinite(line))
    if valid.size >= signal:
        signal_line[valid] = sma_seeded_ema(line[valid], period=signal)
    return line, signal_line, line - signal_line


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


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    """按 Wilder 平均涨跌幅计算 RSI，含 TA-Lib 的零分母退化口径。"""
    if avg_loss == 0.0:
        return 0.0 if avg_gain == 0.0 else 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def relative_strength_index(
    close: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """Wilder 相对强弱指标（RSI），算术口径对齐 TA-Lib ``RSI``。

    - 第 0 根没有前收；种子为第 ``1..period`` 根涨跌额中上涨/下跌幅度的简单平均，
      因此首个有效值在 ``index = period``，前 ``period`` 根为 NaN。
    - 之后按 ``avg = fma((period-1)/period, prev, (1/period) * x)`` 递推（与 ``wilders_atr`` 同风格）。
    - ``avg_loss == 0`` 时：若 ``avg_gain == 0``（种子期全平）返回 ``0.0``，否则返回 ``100.0``。
    - 校验在叶子 ``oscillators.rsi_series`` 完成；本函数要求 ``close`` 为一维有限值序列、``period >= 2``。
    """
    if period < 2:
        raise ValueError(f"RSI period 必须 >= 2，实际 {period}")
    count = close.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period >= count:
        return out

    avg_gain = 0.0
    avg_loss = 0.0
    for i in range(1, period + 1):
        change = float(close[i] - close[i - 1])
        if change > 0.0:
            avg_gain += change
        elif change < 0.0:
            avg_loss -= change
    avg_gain /= period
    avg_loss /= period
    out[period] = _rsi_value(avg_gain, avg_loss)

    beta = (period - 1) / period
    alpha = 1.0 - beta
    for i in range(period + 1, count):
        change = float(close[i] - close[i - 1])
        gain = max(0.0, change)
        loss = -change if change < 0.0 else 0.0
        avg_gain = math.fma(beta, avg_gain, alpha * gain)
        avg_loss = math.fma(beta, avg_loss, alpha * loss)
        out[i] = _rsi_value(avg_gain, avg_loss)

    return out


def true_range(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
) -> NDArray[np.float64]:
    """真实波幅 TR：``max(high-low, |prev_close-high|, |prev_close-low|)``。

    第 0 根没有前收，TR 退化为 ``high - low``。`wilders_atr` 与 Squeeze Momentum
    的肯特纳通道共用这一口径。

    Parameters
    ----------
    high, low, close : NDArray[np.float64]
        等长的一维行情序列，全部为有限值（校验在叶子出口做）。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；空输入返回空数组。
    """
    count = high.shape[0]
    tr = np.empty(count, dtype=np.float64)
    if count == 0:
        return tr
    tr[0] = high[0] - low[0]
    tr[1:] = np.maximum(
        high[1:] - low[1:],
        np.maximum(np.abs(close[:-1] - high[1:]), np.abs(close[:-1] - low[1:])),
    )
    return tr


def _rolling_windows(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """返回形状 ``(count - period + 1, period)`` 的只读滑窗视图（不复制数据）。"""
    return np.asarray(
        np.lib.stride_tricks.sliding_window_view(values, period),
        dtype=np.float64,
    )


def simple_moving_average(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """简单移动平均（Pine ``sma`` 口径）：首个有效值在 index = period - 1。

    Parameters
    ----------
    values : NDArray[np.float64]
        一维浮点序列，全部为有限值。
    period : int
        窗口长度，需 ≥ 1。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 ``period - 1`` 根为 NaN，样本不足 ``period`` 根时全 NaN。

    Raises
    ------
    ValueError
        ``period`` 非正。
    """
    if period < 1:
        raise ValueError(f"period 必须为正，实际 {period}")
    count = values.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return out
    windows = _rolling_windows(values, period)
    out[period - 1 :] = windows.sum(axis=1) / period
    return out


def rolling_stdev(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """滚动总体标准差（除以 N），对应 Pine ``stdev`` / TA-Lib ``STDDEV``。

    Parameters
    ----------
    values : NDArray[np.float64]
        一维浮点序列，全部为有限值。
    period : int
        窗口长度，需 ≥ 1。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 ``period - 1`` 根为 NaN，样本不足 ``period`` 根时全 NaN。

    Raises
    ------
    ValueError
        ``period`` 非正。
    """
    if period < 1:
        raise ValueError(f"period 必须为正，实际 {period}")
    count = values.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return out
    windows = _rolling_windows(values, period)
    means = windows.mean(axis=1, keepdims=True)
    deviations = windows - means
    out[period - 1 :] = np.sqrt((deviations * deviations).mean(axis=1))
    return out


def rolling_max(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """滚动最大值（等价 Pine ``highest``），首个有效值在 index = period - 1。

    Raises
    ------
    ValueError
        ``period`` 非正。
    """
    if period < 1:
        raise ValueError(f"period 必须为正，实际 {period}")
    count = values.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return out
    out[period - 1 :] = _rolling_windows(values, period).max(axis=1)
    return out


def rolling_min(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """滚动最小值（等价 Pine ``lowest``），首个有效值在 index = period - 1。

    Raises
    ------
    ValueError
        ``period`` 非正。
    """
    if period < 1:
        raise ValueError(f"period 必须为正，实际 {period}")
    count = values.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return out
    out[period - 1 :] = _rolling_windows(values, period).min(axis=1)
    return out


def linear_regression_value(
    values: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """滚动最小二乘拟合线在当前根的取值（Pine ``linreg(values, period, 0)``）。

    对每个长度 ``period`` 的窗口以 ``x = 0..period-1`` 拟合直线，返回 ``x = period - 1``
    处的拟合值 ``mean + slope × (period - 1) / 2``；与 TA-Lib ``LINEARREG`` 口径一致。
    首个有效值在 index = period - 1；窗口内含 NaN 时该点输出 NaN。

    Parameters
    ----------
    values : NDArray[np.float64]
        一维浮点序列。
    period : int
        回归窗口长度，需 ≥ 1；``period = 1`` 时返回输入副本。

    Returns
    -------
    NDArray[np.float64]
        与输入等长；前 ``period - 1`` 根为 NaN，样本不足 ``period`` 根时全 NaN。

    Raises
    ------
    ValueError
        ``period`` 非正。
    """
    if period < 1:
        raise ValueError(f"period 必须为正，实际 {period}")
    if period == 1:
        return values.copy()
    count = values.shape[0]
    out = np.full(count, np.nan, dtype=np.float64)
    if period > count:
        return out
    windows = _rolling_windows(values, period)
    positions = np.arange(period, dtype=np.float64)
    centered = positions - (period - 1) / 2.0
    denominator = float((centered * centered).sum())
    means = windows.mean(axis=1)
    slopes = ((windows - means[:, None]) * centered).sum(axis=1) / denominator
    out[period - 1 :] = means + slopes * ((period - 1) / 2.0)
    return out
