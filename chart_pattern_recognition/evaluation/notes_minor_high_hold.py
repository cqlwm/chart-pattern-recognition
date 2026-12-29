"""交易心得 C17 / C18 小高点突破后站稳/未站稳回调入场（纯函数）。

口径见 `.memory/84-preregistration-notes-minor-high-hold.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from ..research.evidence import spec_hash_of
from .notes_alpha_pullback import EntryEvent
from .notes_alpha_shared import COST, DATA_START, SYMBOLS

PIVOT_SIDE_BARS = 3
BREAKOUT_WINDOW_BARS = 60
HOLD_CHECK_BARS = 5
PULLBACK_WINDOW_BARS = 60
MAX_HOLD_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

MINOR_HIGH_ARMS: tuple[str, ...] = (
    "c17_failed_breakout_short",
    "c18_held_breakout_long",
)

_COMMON: dict[str, object] = {
    "version": "notes-minor-high-hold-v1",
    "family": "notes-minor-high-hold",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "pivot_side_bars": PIVOT_SIDE_BARS,
    "pivot_confirm_lag_bars": PIVOT_SIDE_BARS,
    "breakout_definition": "first_close_above_pivot_high",
    "breakout_window_bars": BREAKOUT_WINDOW_BARS,
    "hold_check_bars": HOLD_CHECK_BARS,
    "pullback_window_bars": PULLBACK_WINDOW_BARS,
    "exit_rule": "first_trend_sign_flip_or_288_bars",
    "max_hold_bars": MAX_HOLD_BARS,
    "entry_price": "pullback_bar_close",
    "single_position": True,
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}

_ARM_EXTRA: dict[str, dict[str, object]] = {
    "c17_failed_breakout_short": {
        "arm": "c17_failed_breakout_short",
        "hold_definition": "any_close_back_at_or_below_level_within_5_bars",
        "entry_rule": "after_failure_first_bounce_high_ge_level_and_close_le_level",
    },
    "c18_held_breakout_long": {
        "arm": "c18_held_breakout_long",
        "hold_definition": "all_next_5_closes_above_level",
        "entry_rule": "after_hold_first_pullback_low_le_level_and_close_ge_level",
    },
}


def minor_high_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_EXTRA:
        raise ValueError(f"未知 minor-high arm: {arm}")
    return {**_COMMON, **_ARM_EXTRA[arm]}


def minor_high_spec_hash(arm: str) -> str:
    return spec_hash_of(minor_high_spec(arm))


def _new_funnel() -> dict[str, int]:
    return {
        "pivots": 0,
        "breakouts": 0,
        "held": 0,
        "failed": 0,
        "entries": 0,
        "invalidated": 0,
        "expired": 0,
        "skipped_short_data": 0,
    }


def build_hold_events(
    times: Sequence[int] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    *,
    symbol: str,
    arm: str,
    pivot_side_bars: int = PIVOT_SIDE_BARS,
    breakout_window_bars: int = BREAKOUT_WINDOW_BARS,
    hold_check_bars: int = HOLD_CHECK_BARS,
    pullback_window_bars: int = PULLBACK_WINDOW_BARS,
) -> tuple[list[EntryEvent], dict[str, int]]:
    if arm not in ("c17_failed_breakout_short", "c18_held_breakout_long"):
        raise ValueError(f"未知 arm: {arm}")
    stamps = np.asarray(times, dtype=np.int64)
    high_arr = np.asarray(highs, dtype=np.float64)
    low_arr = np.asarray(lows, dtype=np.float64)
    close_arr = np.asarray(closes, dtype=np.float64)
    n = int(close_arr.size)
    if not (stamps.size == high_arr.size == low_arr.size == n):
        raise ValueError("输入数组长度必须一致")
    k = pivot_side_bars
    funnel = _new_funnel()
    events: list[EntryEvent] = []
    if n <= 2 * k + 1:
        return events, funnel
    for p in range(k, n - k):
        left = high_arr[p - k : p]
        right = high_arr[p + 1 : p + k + 1]
        if not (float(high_arr[p]) > float(np.max(left))):
            continue
        if not (float(high_arr[p]) >= float(np.max(right))):
            continue
        funnel["pivots"] += 1
        level = float(high_arr[p])
        c = p + k
        breakout: int | None = None
        b_end = min(c + breakout_window_bars, n - 1)
        for b in range(c + 1, b_end + 1):
            if float(close_arr[b]) > level:
                breakout = b
                break
        if breakout is None:
            funnel["expired"] += 1
            continue
        funnel["breakouts"] += 1
        b = breakout
        if b + hold_check_bars >= n:
            funnel["skipped_short_data"] += 1
            continue
        fail_idx: int | None = None
        for j in range(b + 1, b + hold_check_bars + 1):
            if float(close_arr[j]) <= level:
                fail_idx = j
                break
        if arm == "c17_failed_breakout_short":
            if fail_idx is None:
                continue
            funnel["failed"] += 1
            f = fail_idx
            entry_idx: int | None = None
            invalid = False
            t_end = min(f + pullback_window_bars, n - 1)
            for t in range(f + 1, t_end + 1):
                if float(high_arr[t]) >= level:
                    if float(close_arr[t]) <= level:
                        entry_idx = t
                    else:
                        invalid = True
                    break
            if entry_idx is not None:
                funnel["entries"] += 1
                events.append(
                    EntryEvent(
                        index=entry_idx,
                        timestamp=int(stamps[entry_idx]),
                        symbol=symbol,
                        direction=-1,
                        setup="c17",
                    )
                )
            elif invalid:
                funnel["invalidated"] += 1
            else:
                funnel["expired"] += 1
        else:
            if fail_idx is not None:
                continue
            funnel["held"] += 1
            s = b + hold_check_bars
            entry_idx = None
            invalid = False
            t_end = min(s + pullback_window_bars, n - 1)
            for t in range(s + 1, t_end + 1):
                if float(low_arr[t]) <= level:
                    if float(close_arr[t]) >= level:
                        entry_idx = t
                    else:
                        invalid = True
                    break
            if entry_idx is not None:
                funnel["entries"] += 1
                events.append(
                    EntryEvent(
                        index=entry_idx,
                        timestamp=int(stamps[entry_idx]),
                        symbol=symbol,
                        direction=1,
                        setup="c18",
                    )
                )
            elif invalid:
                funnel["invalidated"] += 1
            else:
                funnel["expired"] += 1
    return events, funnel
