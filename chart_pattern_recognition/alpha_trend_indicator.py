import numpy as np
import talib as ta
from pandas import DataFrame

_high = "high"
_low = "low"
_close = "close"
_volume = "volume"
_datetime = "datetime"
_alpha_value = "alpha_value"
_trend = "trend"
_is_breakout = "is_breakout"
_ema200 = "ema200"
_htf_ema200 = "htf_ema200"
_long_entry = "long_entry"
_long_exit = "long_exit"
_short_entry = "short_entry"
_short_exit = "short_exit"
_long_entry_event = "long_entry_event"
_short_entry_event = "short_entry_event"
_ema_period = 200


def alpha_trend_indicator(
    df: DataFrame,
    atr_multiple: float = 1.0,
    period: int = 8,
) -> DataFrame:
    df = df.copy()
    high, low, close, volume = _extract_ohlcv(df)
    atr_base_low, atr_base_high, mfi = _compute_atr_channel(
        high, low, close, volume, period, atr_multiple
    )
    alpha = _compute_alpha_ratchet(atr_base_low, atr_base_high, mfi, period)
    trend, is_breakout = _compute_trend_counter(alpha)

    df[_alpha_value] = alpha
    df[_trend] = trend
    df[_is_breakout] = is_breakout

    return df


def _extract_ohlcv(df: DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """提取 high/low/close/volume 四个 numpy 数组（float64）。"""
    return (
        df[_high].to_numpy(dtype=np.float64),
        df[_low].to_numpy(dtype=np.float64),
        df[_close].to_numpy(dtype=np.float64),
        df[_volume].to_numpy(dtype=np.float64),
    )


def _compute_atr_channel(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    period: int,
    atr_multiple: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """计算 ATR 通道（下轨/上轨）与 MFI。"""
    atr = ta.ATR(high, low, close, timeperiod=period)
    atr_range = atr * atr_multiple
    atr_base_low = low - atr_range
    atr_base_high = high + atr_range
    mfi = ta.MFI(high, low, close, volume, timeperiod=period)
    return atr_base_low, atr_base_high, mfi


def _compute_alpha_ratchet(
    atr_base_low: np.ndarray,
    atr_base_high: np.ndarray,
    mfi: np.ndarray,
    period: int,
) -> np.ndarray:
    """棘轮迭代：看涨阶段锁下轨低点、看跌阶段锁上轨高点。前 period 根为 NaN。"""
    n = len(atr_base_low)
    alpha = np.full(n, np.nan)
    if period < n:
        alpha[period] = (
            atr_base_low[period] if mfi[period] >= 50 else atr_base_high[period]
        )
        for i in range(period + 1, n):
            if mfi[i] >= 50:
                alpha[i] = max(alpha[i - 1], atr_base_low[i])
            else:
                alpha[i] = min(alpha[i - 1], atr_base_high[i])
    return alpha


def _compute_trend_counter(alpha: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """累积计数信号（trend）与突破根标记（is_breakout）。

    - alpha 较 2 根前更高 → 买入计数 +1；更低 → 卖出计数 -1（体现趋势加速）
    - 方向切换时重置为 ±1，并标记该根为突破根
    - alpha 为 NaN（warmup 区域）时计数为 0
    """
    n = len(alpha)
    trend = np.zeros(n, dtype=np.int64)
    is_breakout = np.zeros(n, dtype=bool)
    direction = 0  # 0=无方向, 1=买入, -1=卖出
    counter = 0

    for i in range(n):
        if np.isnan(alpha[i]):
            trend[i] = 0
            continue

        prev_alpha = (
            alpha[i - 2] if i >= 2 else np.nan
        )  # shift(2)，i<2 时 NaN 比较恒 False
        if alpha[i] > prev_alpha:
            if direction == 1:
                counter += 1
            else:
                direction = 1
                counter = 1
                is_breakout[i] = True
        elif alpha[i] < prev_alpha:
            if direction == -1:
                counter -= 1
            else:
                direction = -1
                counter = -1
                is_breakout[i] = True

        trend[i] = counter

    return trend, is_breakout

