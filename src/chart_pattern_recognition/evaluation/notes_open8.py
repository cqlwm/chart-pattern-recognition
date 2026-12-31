"""交易心得 C76 8 点入场逻辑（纯函数）。

口径见 `.memory/80-preregistration-notes-open8-entry.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence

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

HOLD_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
HOUR_4 = 14_400
HOUR_1 = 3_600
DAY_SECONDS = 86_400

OPEN8_ARMS: tuple[str, ...] = ("open8_shanghai", "open8_utc")

_ARM_TZ: dict[str, str] = {
    "open8_shanghai": "Asia/Shanghai",
    "open8_utc": "UTC",
}

_ARM_UTC_OFFSET: dict[str, int] = {
    "open8_shanghai": 0,        # 08:00 Asia/Shanghai == 00:00 UTC
    "open8_utc": 8 * 3_600,     # 08:00 UTC
    "open8_shanghai_v2": 0,
    "open8_utc_v2": 8 * 3_600,
}

_COMMON: dict[str, object] = {
    "version": "notes-open8-v1",
    "family": "notes-open8-entry",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_clock": "08:00",
    "signal_4h": "alpha_trend_trend_positive",
    "signal_1h": "latest_completed_bar_is_breakout_long",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "entry_price": "entry_bar_open",
    "hold_bars": HOLD_BARS,
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def open8_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_TZ:
        raise ValueError(f"未知 open8 臂: {arm}")
    return {**_COMMON, "arm": arm, "entry_timezone": _ARM_TZ[arm]}


def open8_spec_hash(arm: str) -> str:
    return spec_hash_of(open8_spec(arm))


_V2_COMMON: dict[str, object] = {
    **_COMMON,
    "version": "notes-open8-v2",
    "signal_1h": "long_breakout_within_last_12_completed_1h_bars_and_trend_positive",
    "lookback_1h_bars": 12,
}

_V2_ARMS: tuple[str, ...] = ("open8_shanghai_v2", "open8_utc_v2")
_V2_TZ: dict[str, str] = {
    "open8_shanghai_v2": "Asia/Shanghai",
    "open8_utc_v2": "UTC",
}


def open8_v2_spec(arm: str) -> dict[str, object]:
    if arm not in _V2_TZ:
        raise ValueError(f"未知 open8 v2 臂: {arm}")
    return {**_V2_COMMON, "arm": arm, "entry_timezone": _V2_TZ[arm]}


def open8_v2_spec_hash(arm: str) -> str:
    return spec_hash_of(open8_v2_spec(arm))


def day_entry_times(day_starts: Sequence[int], arm: str) -> list[int]:
    """每个 UTC 日对应的入场 UTC 时间戳（08:00 在各自时区）。"""
    if arm not in _ARM_UTC_OFFSET:
        raise ValueError(f"未知 open8 臂: {arm}")
    offset = _ARM_UTC_OFFSET[arm]
    return [int(day) + offset for day in day_starts]


def completed_bar_index(
    times: Sequence[int] | np.ndarray, at_time: int, duration: int
) -> int:
    """`at_time` 时刻最近一根已收盘（`time + duration <= at_time`）的索引；无则 -1。"""
    stamps = np.asarray(times, dtype=np.int64)
    pos = int(np.searchsorted(stamps, at_time - duration, side="right")) - 1
    if pos < 0 or pos >= stamps.size:
        return -1
    return pos


def signal_ok_at(
    at_time: int,
    times_4h: Sequence[int] | np.ndarray,
    trend_4h: Sequence[int] | np.ndarray,
    times_1h: Sequence[int] | np.ndarray,
    is_breakout_1h: Sequence[bool] | np.ndarray,
    trend_1h: Sequence[int] | np.ndarray,
    *,
    lookback_1h_bars: int = 1,
) -> bool:
    i4 = completed_bar_index(times_4h, at_time, HOUR_4)
    if i4 < 0:
        return False
    trends4 = np.asarray(trend_4h, dtype=np.int64)
    if int(trends4[i4]) <= 0:
        return False
    i1 = completed_bar_index(times_1h, at_time, HOUR_1)
    if i1 < 0:
        return False
    flags1 = np.asarray(is_breakout_1h, dtype=bool)
    trends1 = np.asarray(trend_1h, dtype=np.int64)
    if int(trends1[i1]) <= 0:
        return False
    start = max(0, i1 - lookback_1h_bars + 1)
    for j in range(start, i1 + 1):
        if bool(flags1[j]) and int(trends1[j]) > 0:
            return True
    return False


def build_open8_trades(
    times_5m: Sequence[int] | np.ndarray,
    opens_5m: Sequence[float] | np.ndarray,
    closes_5m: Sequence[float] | np.ndarray,
    times_4h: Sequence[int] | np.ndarray,
    trend_4h: Sequence[int] | np.ndarray,
    times_1h: Sequence[int] | np.ndarray,
    is_breakout_1h: Sequence[bool] | np.ndarray,
    trend_1h: Sequence[int] | np.ndarray,
    entry_times: Sequence[int],
    *,
    symbol: str,
    hold_bars: int = HOLD_BARS,
    cost: float = COST,
    lookback_1h_bars: int = 1,
) -> list[Trade]:
    stamps5 = np.asarray(times_5m, dtype=np.int64)
    opens = np.asarray(opens_5m, dtype=np.float64)
    closes = np.asarray(closes_5m, dtype=np.float64)
    n = int(closes.size)
    trades: list[Trade] = []
    for ts in entry_times:
        pos = int(np.searchsorted(stamps5, ts, side="left"))
        if pos >= n or int(stamps5[pos]) != int(ts):
            continue
        if not signal_ok_at(
            int(ts),
            times_4h,
            trend_4h,
            times_1h,
            is_breakout_1h,
            trend_1h,
            lookback_1h_bars=lookback_1h_bars,
        ):
            continue
        if pos + hold_bars >= n:
            continue
        entry = float(opens[pos])
        exit_price = float(closes[pos + hold_bars])
        trades.append(
            Trade(
                symbol=symbol,
                entry_time=int(ts),
                exit_time=int(stamps5[pos + hold_bars]),
                direction=1,
                entry_price=entry,
                exit_price=exit_price,
                net_return=exit_price / entry - 1.0 - cost,
                exit_reason="horizon",
                bars_held=hold_bars,
            )
        )
    return trades
