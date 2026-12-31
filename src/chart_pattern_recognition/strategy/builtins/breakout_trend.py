"""策略：突破顺势 A（多头）。

规则
----
- 信号（1h 收盘同时满足）：
  1. 收盘价 > 前 `breakout_lookback` 根最高价（不含当根）；
  2. 收盘价 > EMA(`ema_period`)；
  3. EMA 相对 `ema_slope_bars` 根前上行。
- 止损：最近**已确认** swing low − `stop_buffer_atr` × ATR；无 swing 时用前
  `breakout_lookback` 根最低价；结构在入场价上方时以入场价为基准。
- 追踪：每根收盘用同一个结构止损下限抬升，只收紧；从下一根起生效。
- 出场：结构追踪止损 / 入场后 `max_hold_h` 根收盘到期。
- 持仓：`SINGLE`；平仓后 `cooldown_bars` 根内不再入场。
- 只做多：A 分支空头在 2024-11 → 2026-10 的 8 品种上净 −0.071R，故不提供。

口径见 `.memory/05-research-log.md` 的「首笔扫描器回测」：1,112 笔 A 多、
净 +0.118R（holdout +0.095R，弱 edge），成本 14bp；这是扫描器，不是已证实的
生产策略，不得据此上 paper/live。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.swings import DEFAULT_SWING_SPEC, Swing, detect_swings
from ...core.atr import atr_series, ema_series
from ...core.zigzag import PivotKind
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)
from ..errors import InvalidParamsError


def swing_low_path(swings: Sequence[Swing], length: int) -> NDArray[np.float64]:
    """逐根的「最近已确认 swing low」；未确认前为 NaN。

    `swings` 可以无序，内部按 `confirm_index` 排序。
    """
    if length < 0:
        raise ValueError(f"length 不能为负，实际 {length}")
    out = np.full(length, np.nan, dtype=np.float64)
    ordered = sorted(swings, key=lambda swing: swing.confirm_index)
    cursor = 0
    current = np.nan
    for i in range(length):
        while cursor < len(ordered) and ordered[cursor].confirm_index <= i:
            swing = ordered[cursor]
            if swing.kind is PivotKind.LOW:
                current = swing.price
            cursor += 1
        out[i] = current
    return out


def stop_levels(
    *,
    close: NDArray[np.float64],
    prior_low: NDArray[np.float64],
    swing_low: NDArray[np.float64],
    atr: NDArray[np.float64],
    buffer_atr: float,
) -> NDArray[np.float64]:
    """多头结构止损：`min(结构, 收盘) − buffer × ATR`；无结构/ATR 时为 NaN。"""
    lengths = {close.shape[0], prior_low.shape[0], swing_low.shape[0], atr.shape[0]}
    if len(lengths) != 1:
        raise ValueError(f"close/prior_low/swing_low/atr 长度必须一致，实际 {sorted(lengths)}")
    if buffer_atr < 0.0:
        raise InvalidParamsError(f"stop_buffer_atr 不能为负，实际 {buffer_atr}")

    base = np.where(np.isfinite(swing_low), swing_low, prior_low)
    level = np.minimum(base, close)
    stop = level - buffer_atr * atr
    invalid = ~np.isfinite(base) | ~np.isfinite(close) | ~np.isfinite(atr)
    stop[invalid] = np.nan
    return stop


def _require_int(name: str, value: float, minimum: int) -> int:
    parsed = int(value)
    if parsed < minimum:
        raise InvalidParamsError(f"{name} 必须 >= {minimum}，实际 {parsed}")
    return parsed


class BreakoutTrendLong:
    """1h 突破 + EMA200 顺势 + swing 结构追踪的 A 分支多头。"""

    id: str = "breakout_trend_long"
    name: str = "突破顺势 A（多头）"
    description: str = (
        "1h 收盘破前 20 根高点且收盘 > EMA200、EMA200 上行；"
        "止损 = 最近确认 swing low − 0.5 ATR，逐根结构追踪；最长 48 根；"
        "单仓，平仓后冷却 24 根。来自 108 笔复刻的 A 分支多头，弱 edge 扫描器。"
    )
    version: str = "1.0.0"
    family: str = "strategy-breakout-trend-long"
    hypothesis_id: str = "BREAKOUT_TREND_LONG"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1h",)
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="breakout_lookback", label="突破回看根数", kind="int", default=20, min=2, max=200, step=1),
        ParamSpec(name="ema_period", label="EMA 周期", kind="int", default=200, min=10, max=500, step=1),
        ParamSpec(name="ema_slope_bars", label="EMA 上行回看根数", kind="int", default=6, min=1, max=50, step=1),
        ParamSpec(name="atr_period", label="ATR 周期", kind="int", default=14, min=2, max=100, step=1),
        ParamSpec(name="stop_buffer_atr", label="止损缓冲(ATR)", kind="float", default=0.5, min=0.0, max=3.0, step=0.1),
        ParamSpec(name="trail_buffer_atr", label="追踪缓冲(ATR)", kind="float", default=0.5, min=0.0, max=3.0, step=0.1),
        ParamSpec(name="max_hold_h", label="最长持有根数", kind="int", default=48, min=1, max=240, step=1),
        ParamSpec(name="cooldown_bars", label="退出后冷却根数", kind="int", default=24, min=0, max=240, step=1),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        lookback = _require_int("breakout_lookback", params["breakout_lookback"], 2)
        ema_period = _require_int("ema_period", params["ema_period"], 2)
        slope_bars = _require_int("ema_slope_bars", params["ema_slope_bars"], 1)
        atr_period = _require_int("atr_period", params["atr_period"], 2)
        max_hold = _require_int("max_hold_h", params["max_hold_h"], 1)
        cooldown = _require_int("cooldown_bars", params["cooldown_bars"], 0)
        stop_buffer = float(params["stop_buffer_atr"])
        trail_buffer = float(params["trail_buffer_atr"])
        if stop_buffer < 0.0:
            raise InvalidParamsError(f"stop_buffer_atr 不能为负，实际 {stop_buffer}")
        if trail_buffer < 0.0:
            raise InvalidParamsError(f"trail_buffer_atr 不能为负，实际 {trail_buffer}")

        close = frame["close"].to_numpy(dtype=np.float64)
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        n = close.shape[0]
        zeros = np.zeros(n, dtype=np.bool_)

        if n < max(lookback + 1, ema_period, atr_period + 1):
            return SignalFrame(
                entry_long=zeros.copy(),
                entry_short=zeros.copy(),
                exit_long=zeros.copy(),
                exit_short=zeros.copy(),
                barriers=Barriers.empty(n),
                position=PositionPolicy.SINGLE,
                frame_end=FrameEnd.MARK_OPEN,
                cooldown_bars=cooldown,
            )

        atr = atr_series(high, low, close, atr_period)
        ema = ema_series(close, ema_period)
        ema_prev = np.full_like(ema, np.nan)
        ema_prev[slope_bars:] = ema[:-slope_bars]
        prior_high = pd.Series(high).rolling(lookback).max().shift(1).to_numpy(dtype=np.float64)
        prior_low = pd.Series(low).rolling(lookback).min().shift(1).to_numpy(dtype=np.float64)

        trend_up = (
            np.isfinite(ema)
            & np.isfinite(ema_prev)
            & (close > ema)
            & (ema > ema_prev)
        )
        breakout = np.isfinite(prior_high) & (close > prior_high)
        swings = detect_swings(frame, atr, spec=DEFAULT_SWING_SPEC)
        swing_low = swing_low_path(swings, n)
        stop = stop_levels(
            close=close,
            prior_low=prior_low,
            swing_low=swing_low,
            atr=atr,
            buffer_atr=stop_buffer,
        )

        trail = np.full(n, np.nan, dtype=np.float64)
        structured = np.isfinite(swing_low) & np.isfinite(atr)
        trail[structured] = swing_low[structured] - trail_buffer * atr[structured]

        entry = breakout & trend_up & np.isfinite(stop) & (stop < close)
        deadline = np.full(n, -1, dtype=np.int64)
        indices = np.flatnonzero(entry)
        deadline[indices] = np.minimum(indices + max_hold, n - 1)

        return SignalFrame(
            entry_long=entry,
            entry_short=zeros.copy(),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
            barriers=Barriers(
                stop=stop,
                target=np.full(n, np.nan, dtype=np.float64),
                deadline=deadline,
                trail_stop=trail,
            ),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.MARK_OPEN,
            cooldown_bars=cooldown,
        )
