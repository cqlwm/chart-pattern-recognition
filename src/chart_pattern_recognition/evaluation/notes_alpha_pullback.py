"""交易心得 C24 / C25 AlphaValue 回调状态机（纯函数）。

口径见 `.memory/78-preregistration-notes-alpha-pullback-entry.md`。
不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from .notes_alpha_shared import (
    ALPHA_PERIOD,
    ATR_MULTIPLE,
    COST,
    DATA_START,
    SYMBOLS,
)
from .notes_bracket import Trade

RETEST_WINDOW_BARS = 288
MAX_HOLD_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

PULLBACK_ARMS: tuple[str, ...] = (
    "c24_trend_fail_alpha_break",
    "c25_bounce_fail_rebreak",
)

_COMMON: dict[str, object] = {
    "version": "notes-alpha-pullback-entry-v1",
    "family": "notes-alpha-pullback-entry",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "entry_direction": "opposite_prior_trend_sign",
    "break_definition": "close_crosses_alpha_opposite_to_prior_trend_sign",
    "level_definition": "alpha_value_at_first_break",
    "bounce_rule": "no_close_beyond_level",
    "retest_window_bars": RETEST_WINDOW_BARS,
    "exit_rule": "first_trend_sign_flip_or_288_bars",
    "max_hold_bars": MAX_HOLD_BARS,
    "single_position": True,
    "entry_price": "event_bar_close",
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def pullback_spec(arm: str) -> dict[str, object]:
    if arm not in PULLBACK_ARMS:
        raise ValueError(f"未知 pullback arm: {arm}")
    return {**_COMMON, "arm": arm}


def pullback_spec_hash(arm: str) -> str:
    return spec_hash_of(pullback_spec(arm))


@dataclass(frozen=True, slots=True)
class EntryEvent:
    index: int
    timestamp: int
    symbol: str
    direction: int
    setup: str


@dataclass(frozen=True, slots=True)
class PullbackSummary:
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def _sign(value: int) -> int:
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _primary_break(
    closes: np.ndarray,
    alpha: np.ndarray,
    trends: np.ndarray,
    idx: int,
) -> int:
    """返回方向：+1 表示下破后准备做多（前趋势 -1），-1 表示上破后准备做空（前趋势 +1），0 无。"""
    if idx < 1:
        return 0
    a_now = float(alpha[idx])
    a_prev = float(alpha[idx - 1])
    if not (np.isfinite(a_now) and np.isfinite(a_prev)):
        return 0
    prev_sign = _sign(int(trends[idx - 1]))
    c_now = float(closes[idx])
    c_prev = float(closes[idx - 1])
    if prev_sign == 1 and c_now < a_now and c_prev >= a_prev:
        return -1
    if prev_sign == -1 and c_now > a_now and c_prev <= a_prev:
        return 1
    return 0


def build_c24_events(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
) -> list[EntryEvent]:
    stamps = np.asarray(times, dtype=np.int64)
    close_arr = np.asarray(closes, dtype=np.float64)
    alpha_arr = np.asarray(alpha, dtype=np.float64)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(close_arr.size)
    if not (stamps.size == alpha_arr.size == trends.size == n):
        raise ValueError("输入数组长度必须一致")
    events: list[EntryEvent] = []
    for idx in range(1, n):
        direction = _primary_break(close_arr, alpha_arr, trends, idx)
        if direction != 0:
            events.append(
                EntryEvent(
                    index=idx,
                    timestamp=int(stamps[idx]),
                    symbol=symbol,
                    direction=direction,
                    setup="c24",
                )
            )
    return events


def build_c25_events(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    retest_window_bars: int = RETEST_WINDOW_BARS,
) -> list[EntryEvent]:
    stamps = np.asarray(times, dtype=np.int64)
    close_arr = np.asarray(closes, dtype=np.float64)
    alpha_arr = np.asarray(alpha, dtype=np.float64)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(close_arr.size)
    if not (stamps.size == alpha_arr.size == trends.size == n):
        raise ValueError("输入数组长度必须一致")
    events: list[EntryEvent] = []
    idx = 1
    while idx < n:
        direction = _primary_break(close_arr, alpha_arr, trends, idx)
        if direction == 0:
            idx += 1
            continue
        level = float(alpha_arr[idx])
        entry_idx: int | None = None
        invalid = False
        end = min(idx + retest_window_bars, n - 1)
        for t in range(idx + 1, end + 1):
            c_now = float(close_arr[t])
            a_now = float(alpha_arr[t])
            a_prev = float(alpha_arr[t - 1])
            if direction == -1:
                if c_now > level:
                    invalid = True
                    break
                if (
                    np.isfinite(a_now)
                    and np.isfinite(a_prev)
                    and c_now < a_now
                    and float(close_arr[t - 1]) >= a_prev
                ):
                    entry_idx = t
                    break
            else:
                if c_now < level:
                    invalid = True
                    break
                if (
                    np.isfinite(a_now)
                    and np.isfinite(a_prev)
                    and c_now > a_now
                    and float(close_arr[t - 1]) <= a_prev
                ):
                    entry_idx = t
                    break
        if invalid:
            idx += 1
            continue
        if entry_idx is None:
            idx += 1
            continue
        events.append(
            EntryEvent(
                index=entry_idx,
                timestamp=int(stamps[entry_idx]),
                symbol=symbol,
                direction=direction,
                setup="c25",
            )
        )
        idx = entry_idx + 1
    return events


def build_events(
    arm: str,
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    retest_window_bars: int = RETEST_WINDOW_BARS,
) -> list[EntryEvent]:
    if arm == "c24_trend_fail_alpha_break":
        return build_c24_events(times, closes, alpha, trend, symbol=symbol)
    if arm == "c25_bounce_fail_rebreak":
        return build_c25_events(
            times, closes, alpha, trend,
            symbol=symbol, retest_window_bars=retest_window_bars,
        )
    raise ValueError(f"未知 pullback arm: {arm}")


def simulate_events(
    events: Sequence[EntryEvent],
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    trend_sign: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    max_hold_bars: int = MAX_HOLD_BARS,
    cost: float = COST,
) -> tuple[list[Trade], int]:
    stamps = np.asarray(times, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    signs = np.asarray(trend_sign, dtype=np.int64)
    n = int(prices.size)
    trades: list[Trade] = []
    unresolved = 0
    free_idx = 0
    for event in sorted(events, key=lambda item: item.index):
        if event.index < free_idx:
            continue
        idx = event.index
        if idx < 0 or idx >= n:
            continue
        entry = float(prices[idx])
        cap = min(idx + max_hold_bars, n - 1)
        exit_idx: int | None = None
        reason = ""
        for j in range(idx + 1, cap + 1):
            if int(signs[j]) != event.direction:
                exit_idx, reason = j, "flip"
                break
        if exit_idx is None:
            if idx + max_hold_bars <= n - 1:
                exit_idx, reason = idx + max_hold_bars, "time_cap"
            else:
                unresolved += 1
                break
        exit_price = float(prices[exit_idx])
        gross = event.direction * (exit_price / entry - 1.0)
        trades.append(
            Trade(
                symbol=symbol,
                entry_time=int(stamps[idx]),
                exit_time=int(stamps[exit_idx]),
                direction=event.direction,
                entry_price=entry,
                exit_price=exit_price,
                net_return=gross - cost,
                exit_reason=reason,
                bars_held=exit_idx - idx,
            )
        )
        free_idx = exit_idx + 1
    return trades, unresolved
