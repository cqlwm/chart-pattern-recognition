"""H3 区间入场：4h 多头下的 1h 回调区间买入。

规则见 `.memory/04-evaluation.md` 第二十节，`zone-entry-v1` 已预注册。
纯函数：ATR 与 HTF 掩码由调用方传入，本模块不读盘、不触网、不看未来。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.atr import ema_series

_H1_SECONDS = 3600
_H4_SECONDS = 14400

DEFAULT_FEE = 0.0005
DEFAULT_SLIPPAGE = 0.0002


@dataclass(frozen=True, slots=True)
class ZoneEntrySpec:
    """预注册参数；`zone-entry-v1` 之后不得原地调参。"""

    version: str = "zone-entry-v1"
    depth_min: float = 0.382
    depth_max: float = 0.618
    leg_min_atr: float = 2.0
    leg_max_atr: float = 12.0
    swing_min_atr: float = 1.0
    stop_atr: float = 1.5
    target_leg_mult: float = 1.0

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not 0.0 <= self.depth_min < self.depth_max <= 1.0:
            raise ValueError("depth 区间必须满足 0 <= min < max <= 1")
        if self.leg_min_atr < 0.0 or self.leg_max_atr <= self.leg_min_atr:
            raise ValueError("腿长区间必须满足 0 <= min < max")
        if self.swing_min_atr <= 0.0:
            raise ValueError("swing_min_atr 必须为正")
        if self.stop_atr <= 0.0:
            raise ValueError("stop_atr 必须为正")
        if self.target_leg_mult <= 0.0:
            raise ValueError("target_leg_mult 必须为正")


DEFAULT_ZONE_ENTRY_SPEC = ZoneEntrySpec()


@dataclass(frozen=True, slots=True)
class ZoneSetup:
    """一次区间入场触发。"""

    symbol: str
    interval: str
    trigger_index: int
    trigger_time: int
    leg_high: float
    leg_low: float
    pullback_low: float
    atr: float
    depth: float
    leg_atr: float
    entry_price: float
    stop_price: float
    target_price: float
    risk: float
    r_multiple: float


class ZoneOutcomeKind(StrEnum):
    """屏障结果。"""

    TARGET = "target"
    STOP = "stop"
    OPEN = "open"


@dataclass(frozen=True, slots=True)
class ZoneOutcome:
    """一次触发的屏障结果；R 以入场风险距离归一。"""

    outcome: ZoneOutcomeKind
    exit_index: int
    exit_price: float
    r_gross: float
    r_net: float
    bars_held: int


def htf_trend_mask(
    df: DataFrame,
    *,
    ema_period: int = 200,
    slope_lookback: int = 6,
) -> NDArray[np.bool_]:
    """高周期多头掩码：`close > EMA` 且 EMA 相对 `slope_lookback` 根前上行。"""
    close = df["close"].to_numpy(dtype=np.float64)
    ema = np.asarray(ema_series(close, period=ema_period), dtype=np.float64)
    lookback = np.full(close.shape, np.nan, dtype=np.float64)
    if slope_lookback < len(ema):
        lookback[slope_lookback:] = ema[:-slope_lookback]
    mask = (close > ema) & (ema > lookback) & np.isfinite(ema) & np.isfinite(lookback)
    return np.asarray(mask, dtype=np.bool_)


def align_htf(
    df: DataFrame,
    df_high: DataFrame,
    mask_high: ArrayLike,
) -> NDArray[np.bool_]:
    """把高周期掩码对齐到低周期；只使用**已收盘**的高周期 bar。"""
    mask = np.asarray(mask_high, dtype=np.bool_)
    if mask.shape[0] != len(df_high):
        raise ValueError("高周期掩码长度与高周期行情不一致")

    high_bucket = (df_high["time"].to_numpy(dtype=np.int64) // _H4_SECONDS) * _H4_SECONDS
    lookup = {int(bucket): bool(value) for bucket, value in zip(high_bucket, mask)}
    low_bucket = (df["time"].to_numpy(dtype=np.int64) // _H4_SECONDS) * _H4_SECONDS
    return np.asarray(
        [lookup.get(int(bucket) - _H4_SECONDS, False) for bucket in low_bucket],
        dtype=np.bool_,
    )


def detect_zone_setups(
    df: DataFrame,
    atr: ArrayLike,
    htf_uptrend: ArrayLike,
    trend_uptrend: ArrayLike,
    *,
    symbol: str,
    interval: str,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
) -> tuple[ZoneSetup, ...]:
    """扫描整段行情，返回所有区间入场触发。

    Raises
    ------
    ValueError
        数组长度与行情不一致。
    """
    close = df["close"].to_numpy(dtype=np.float64)
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    time = df["time"].to_numpy(dtype=np.int64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    htf_arr = np.asarray(htf_uptrend, dtype=np.bool_)
    trend_arr = np.asarray(trend_uptrend, dtype=np.bool_)
    n = close.shape[0]
    if atr_arr.shape[0] != n or htf_arr.shape[0] != n or trend_arr.shape[0] != n:
        raise ValueError("atr / htf_uptrend / trend_uptrend 长度必须与行情一致")
    if n < 3:
        return ()

    setups: list[ZoneSetup] = []
    leg_high = float(high[0])
    leg_low = float(low[0])
    pullback_low = float(low[0])
    armed = False

    for i in range(1, n):
        atr_i = float(atr_arr[i])
        if not isfinite(atr_i) or atr_i <= 0.0:
            continue

        if high[i] > leg_high:
            if (leg_high - pullback_low) / atr_i >= spec.swing_min_atr:
                leg_low = pullback_low
            leg_high = float(high[i])
            pullback_low = float(low[i])
            armed = False
            continue

        pullback_low = min(pullback_low, float(low[i]))

        if close[i] < leg_low:
            armed = False
            continue
        if armed:
            continue
        if not bool(htf_arr[i]) or not bool(trend_arr[i]):
            continue

        rng = leg_high - leg_low
        if rng <= 0.0:
            continue
        leg_atr = rng / atr_i
        if not spec.leg_min_atr <= leg_atr <= spec.leg_max_atr:
            continue
        depth = (leg_high - pullback_low) / rng
        if not spec.depth_min <= depth <= spec.depth_max:
            continue

        entry = float(close[i])
        stop = entry - spec.stop_atr * atr_i
        target = leg_high + spec.target_leg_mult * rng
        risk = entry - stop
        if risk <= 0.0 or target <= entry:
            continue

        setups.append(
            ZoneSetup(
                symbol=symbol,
                interval=interval,
                trigger_index=i,
                trigger_time=int(time[i]),
                leg_high=leg_high,
                leg_low=leg_low,
                pullback_low=pullback_low,
                atr=atr_i,
                depth=depth,
                leg_atr=leg_atr,
                entry_price=entry,
                stop_price=stop,
                target_price=target,
                risk=risk,
                r_multiple=(target - entry) / risk,
            )
        )
        armed = True

    return tuple(setups)


def simulate_zone_trade(
    df: DataFrame,
    setup: ZoneSetup,
    *,
    fee: float = DEFAULT_FEE,
    slippage: float = DEFAULT_SLIPPAGE,
) -> ZoneOutcome:
    """从 `trigger_index + 1` 开始逐根判定止损/目标；同根双触发按止损。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    n = close.shape[0]
    start = setup.trigger_index + 1
    if start >= n:
        raise ValueError("触发之后没有 K 线，无法判定")

    outcome = ZoneOutcomeKind.OPEN
    exit_index = n - 1
    exit_price = float(close[-1])
    for i in range(start, n):
        if low[i] <= setup.stop_price:
            outcome = ZoneOutcomeKind.STOP
            exit_index = i
            exit_price = setup.stop_price
            break
        if high[i] >= setup.target_price:
            outcome = ZoneOutcomeKind.TARGET
            exit_index = i
            exit_price = setup.target_price
            break

    r_gross = (exit_price - setup.entry_price) / setup.risk
    cost = setup.entry_price * 2.0 * (fee + slippage) / setup.risk
    return ZoneOutcome(
        outcome=outcome,
        exit_index=exit_index,
        exit_price=exit_price,
        r_gross=r_gross,
        r_net=r_gross - cost,
        bars_held=exit_index - start + 1,
    )
