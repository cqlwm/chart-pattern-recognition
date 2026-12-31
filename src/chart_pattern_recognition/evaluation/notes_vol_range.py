"""交易心得 C70 / C92 日线波动率定日内边界（纯函数）。

口径见 `.memory/70-preregistration-notes-vol-range.md`。不 import 行情与 server。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from ..core.atr import atr_series
from ..research.evidence import spec_hash_of
from .notes_bracket import (
    COST,
    SYMBOLS,
    Trade,
)

ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
ATR_PERIOD = 14
FALLBACK_TP_PCT = 0.03
TIME_STOP_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

DAY_SECONDS = 86_400

VOL_RANGE_ARMS: tuple[str, ...] = (
    "fixed_3_3",
    "vol_rule_c70",
    "atr_rule_c92",
)

_COMMON: dict[str, object] = {
    "version": "notes-vol-range-v1",
    "family": "notes-vol-range",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_signal": "alpha_trend_is_breakout",
    "entry_price": "signal_bar_close",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "atr_period": ATR_PERIOD,
    "time_stop_bars": TIME_STOP_BARS,
    "same_bar_rule": "stop_first",
    "single_position": True,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}

_ARM_EXTRA: dict[str, dict[str, object]] = {
    "fixed_3_3": {
        "sizing_rule": "fixed_0.03",
        "fallback_tp_pct": FALLBACK_TP_PCT,
    },
    "vol_rule_c70": {
        "sizing_rule": "c70_vol_contraction_half_prev_range_else_fixed",
        "fallback_tp_pct": FALLBACK_TP_PCT,
        "contraction_rule": "prev_day_range_pct < prev2_day_range_pct",
    },
    "atr_rule_c92": {
        "sizing_rule": "c92_prev_atr14_pct",
    },
}


def vol_range_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_EXTRA:
        raise ValueError(f"未知 vol-range 臂: {arm}")
    return {**_COMMON, "arm": arm, **_ARM_EXTRA[arm]}


def vol_range_spec_hash(arm: str) -> str:
    return spec_hash_of(vol_range_spec(arm))


def c70_rate(
    prev_range_pct: float,
    prev2_range_pct: float,
    *,
    fallback: float = FALLBACK_TP_PCT,
) -> float:
    """波动率衰竭（昨日振幅 < 前日振幅）→ 昨日振幅的 50%；否则固定 fallback。"""
    if prev_range_pct < prev2_range_pct:
        return 0.5 * prev_range_pct
    return fallback


def daily_ratio_features(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    *,
    period: int = ATR_PERIOD,
) -> tuple[np.ndarray, np.ndarray]:
    """日线 `range_pct=(high-low)/close` 与 `atr_pct=ATR/close`。"""
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    if not (high_arr.size == low_arr.size == close_arr.size):
        raise ValueError("high / low / close 长度必须一致")
    range_pct = (high_arr - low_arr) / close_arr
    atr = atr_series(high_arr, low_arr, close_arr, period)
    atr_pct = atr / close_arr
    return range_pct, atr_pct


def simulate_dynamic_bracket(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    times: Sequence[int] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    rates_by_day: Mapping[int, tuple[float, float]],
    *,
    symbol: str,
    time_stop_bars: int = TIME_STOP_BARS,
    cost: float = COST,
) -> tuple[list[Trade], int]:
    """单品种单仓动态括号：入场日决定 `(tp_pct, sl_pct)`；无效 rate 跳过信号。"""
    highs = np.asarray(high, dtype=np.float64)
    lows = np.asarray(low, dtype=np.float64)
    closes = np.asarray(close, dtype=np.float64)
    stamps = np.asarray(times, dtype=np.int64)
    breakouts = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(closes.size)
    trades: list[Trade] = []
    unresolved = 0
    idx = 0
    while idx < n:
        if not (bool(breakouts[idx]) and int(trends[idx]) != 0):
            idx += 1
            continue
        day_start = (int(stamps[idx]) // DAY_SECONDS) * DAY_SECONDS
        rate = rates_by_day.get(day_start)
        if rate is None:
            idx += 1
            continue
        tp_pct, sl_pct = rate
        if not (
            math.isfinite(tp_pct)
            and math.isfinite(sl_pct)
            and tp_pct > 0.0
            and sl_pct > 0.0
        ):
            idx += 1
            continue
        direction = 1 if int(trends[idx]) > 0 else -1
        entry_price = float(closes[idx])
        entry_idx = idx
        exit_found = False
        cursor = idx + 1
        while cursor < n:
            bars_held = cursor - entry_idx
            exit_price: float | None = None
            reason = ""
            if direction == 1:
                stop = entry_price * (1.0 - sl_pct)
                target = entry_price * (1.0 + tp_pct)
                if float(lows[cursor]) <= stop:
                    exit_price, reason = stop, "sl"
                elif float(highs[cursor]) >= target:
                    exit_price, reason = target, "tp"
            else:
                stop = entry_price * (1.0 + sl_pct)
                target = entry_price * (1.0 - tp_pct)
                if float(highs[cursor]) >= stop:
                    exit_price, reason = stop, "sl"
                elif float(lows[cursor]) <= target:
                    exit_price, reason = target, "tp"
            if exit_price is None and bars_held >= time_stop_bars:
                exit_price, reason = float(closes[cursor]), "time"
            if exit_price is not None:
                gross = direction * (exit_price / entry_price - 1.0)
                trades.append(
                    Trade(
                        symbol=symbol,
                        entry_time=int(stamps[entry_idx]),
                        exit_time=int(stamps[cursor]),
                        direction=direction,
                        entry_price=entry_price,
                        exit_price=exit_price,
                        net_return=gross - cost,
                        exit_reason=reason,
                        bars_held=bars_held,
                    )
                )
                idx = cursor + 1
                exit_found = True
                break
            cursor += 1
        if not exit_found:
            unresolved += 1
            break
    return trades, unresolved
