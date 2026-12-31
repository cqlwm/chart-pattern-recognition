"""策略：高周期 AlphaTrend 定方向 + 本周期回调后顺势金字塔。

规则（预注册见 `.memory/17-preregistration-htf-pyramid-oos.md`）
----------------------------------------------------------------
1. 上位周期 AlphaTrend(8, 1.0) 的 `trend` 符号定方向；只使用最后一根
   **已收盘**的 HTF bar（`close_time <= 本周期 bar 开盘`）。
2. 本周期 `is_breakout` 的方向与 HTF 一致才允许入场。
3. 首层必须处于回调：多头收盘在 EMA 下方、空头收盘在 EMA 上方；可再要求
   距本轮 HTF 极值至少 `pullback_atr × ATR`。
4. 加仓只在比上一次成交价更有利时发生（多头更高、空头更低），每轮最多
   `max_layers` 层。
5. HTF 符号翻转时全部平仓；翻转当根不开新仓；层数与参考价在新一轮重置。

信号只使用当根及以前的收盘价与已收盘 HTF bar，没有前视；撮合仍由
`engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ...core.atr import atr_series, ema_series
from ..contracts import (
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
    frame_close,
    frame_high,
    frame_low,
    frame_times,
)

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"


def align_htf_sign(
    ltf_times: NDArray[np.int64],
    htf_times: NDArray[np.int64],
    htf_trend: NDArray[np.int64],
    htf_seconds: int,
) -> NDArray[np.int64]:
    """把 HTF 趋势符号映射到本周期；只用 `close_time <= ltf_time` 的最后一根。

    `htf_times` 是 bar 开盘时间，`htf_seconds` 是 HTF 周期长度。返回
    `+1/-1/0`（0 表示尚无已收盘的 HTF bar 或 HTF `trend` 为 0）。

    Raises
    ------
    ValueError
        HTF 时间与趋势长度不一致，或 `htf_seconds <= 0`。
    """
    if len(htf_times) != len(htf_trend):
        raise ValueError(
            f"HTF time/trend 必须等长，实际 {len(htf_times)}/{len(htf_trend)}"
        )
    if htf_seconds <= 0:
        raise ValueError(f"htf_seconds 必须为正，实际 {htf_seconds}")

    sign = np.zeros(len(ltf_times), dtype=np.int64)
    if len(htf_times) == 0:
        return sign
    index = np.searchsorted(htf_times, ltf_times - htf_seconds, side="right") - 1
    valid = index >= 0
    sign[valid] = np.sign(htf_trend[index[valid]]).astype(np.int64)
    return sign


def plan_htf_pyramid(
    *,
    htf_sign: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    ltf_trend: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    ema: NDArray[np.float64],
    atr: NDArray[np.float64],
    max_layers: int = 10,
    pullback_atr: float = 0.0,
) -> SignalFrame:
    """把已对齐的 HTF 符号与本周期指标翻译成金字塔信号。

    Raises
    ------
    ValueError
        输入数组不等长、`max_layers < 1` 或 `pullback_atr < 0`。
    """
    n = len(close)
    lengths = {
        len(htf_sign),
        len(breakout),
        len(ltf_trend),
        n,
        len(high),
        len(low),
        len(ema),
        len(atr),
    }
    if len(lengths) != 1:
        raise ValueError(f"输入数组必须等长，实际长度 {sorted(lengths)}")
    if max_layers < 1:
        raise ValueError(f"max_layers 必须 >= 1，实际 {max_layers}")
    if pullback_atr < 0.0:
        raise ValueError(f"pullback_atr 不能为负，实际 {pullback_atr}")

    previous = np.zeros(n, dtype=np.int64)
    if n:
        previous[1:] = htf_sign[:-1]
    flip = (htf_sign != 0) & (previous != 0) & (htf_sign != previous)

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    exit_long = flip & (htf_sign < 0)
    exit_short = flip & (htf_sign > 0)

    layers = 0
    last_price = np.nan
    cycle_high = -np.inf
    cycle_low = np.inf

    for i in range(n):
        if flip[i]:
            layers = 0
            last_price = np.nan
            cycle_high = float(high[i])
            cycle_low = float(low[i])
            continue

        side = int(htf_sign[i])
        if side == 0:
            continue
        cycle_high = max(cycle_high, float(high[i]))
        cycle_low = min(cycle_low, float(low[i]))

        if not breakout[i] or int(np.sign(ltf_trend[i])) != side:
            continue
        if layers >= max_layers:
            continue

        if layers == 0:
            if not _in_pullback(
                side,
                float(close[i]),
                float(ema[i]),
                cycle_high,
                cycle_low,
                float(atr[i]),
                pullback_atr,
            ):
                continue
        elif np.isfinite(last_price):
            if side > 0 and close[i] <= last_price:
                continue
            if side < 0 and close[i] >= last_price:
                continue

        if side > 0:
            entry_long[i] = True
        else:
            entry_short[i] = True
        layers += 1
        last_price = float(close[i])

    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.MARK_OPEN,
    )


def _in_pullback(
    side: int,
    price: float,
    ema: float,
    cycle_high: float,
    cycle_low: float,
    atr: float,
    minimum_atr: float,
) -> bool:
    """首层是否处于回调；`minimum_atr > 0` 时要求距本轮极值的回撤深度。"""
    if not np.isfinite(ema):
        return False
    if side > 0:
        if price >= ema:
            return False
        if minimum_atr > 0.0:
            if not np.isfinite(atr) or atr <= 0.0:
                return False
            return (cycle_high - price) >= minimum_atr * atr
        return True
    if price <= ema:
        return False
    if minimum_atr > 0.0:
        if not np.isfinite(atr) or atr <= 0.0:
            return False
        return (price - cycle_low) >= minimum_atr * atr
    return True


class AlphaHtfPyramid:
    """HTF AlphaTrend 方向 + LTF 回调金字塔策略。"""

    id: str = "alpha_htf_pyramid"
    name: str = "HTF AlphaTrend 回调金字塔"
    description: str = (
        "上位周期 AlphaTrend 符号定方向；本周期同向反转、首层在 EMA 回调处建仓，"
        "只在更有利价格加仓，最多 max_layers 层；上位周期翻转全部平仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-htf-pyramid"
    hypothesis_id: str = "ALPHA_HTF_PYRAMID"
    lifecycle: Lifecycle = Lifecycle.RETIRED
    intervals: tuple[str, ...] = ("5m", "15m", "1h", "4h")
    requires_htf: bool = True
    exit_mode: ExitMode = ExitMode.DYNAMIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="atr_period",
            label="ATR/MFI 周期",
            kind="int",
            default=8,
            min=2,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="atr_multiple",
            label="ATR 倍数",
            kind="float",
            default=1.0,
            min=0.2,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(
            name="htf_minutes",
            label="上位周期分钟",
            kind="int",
            default=60,
            min=5,
            max=1440,
            step=5,
        ),
        ParamSpec(
            name="ema_period",
            label="回调 EMA 周期",
            kind="int",
            default=200,
            min=2,
            max=500,
            step=1,
        ),
        ParamSpec(
            name="max_layers",
            label="单边最多层数",
            kind="int",
            default=10,
            min=1,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="pullback_atr",
            label="距极值最小回撤(ATR)",
            kind="float",
            default=0.0,
            min=0.0,
            max=10.0,
            step=0.5,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        if htf is None:
            raise ValueError("alpha_htf_pyramid 需要上位周期上下文：请通过 htf 传入")
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])
        htf_minutes = int(params["htf_minutes"])
        ema_period = int(params["ema_period"])
        max_layers = int(params["max_layers"])
        pullback_atr = float(params["pullback_atr"])
        if htf_minutes <= 0:
            raise ValueError(f"htf_minutes 必须为正，实际 {htf_minutes}")

        ltf_out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        htf_out = alpha_trend_indicator(htf, atr_multiple=multiple, period=period)
        close = frame_close(frame)
        high = frame_high(frame)
        low = frame_low(frame)
        htf_sign = align_htf_sign(
            frame_times(frame),
            frame_times(htf),
            htf_out[_TREND_COLUMN].to_numpy(dtype=np.int64),
            htf_minutes * 60,
        )

        return plan_htf_pyramid(
            htf_sign=htf_sign,
            breakout=ltf_out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_),
            ltf_trend=ltf_out[_TREND_COLUMN].to_numpy(dtype=np.int64),
            close=close,
            high=high,
            low=low,
            ema=ema_series(close, ema_period),
            atr=atr_series(high, low, close, period),
            max_layers=max_layers,
            pullback_atr=pullback_atr,
        )
