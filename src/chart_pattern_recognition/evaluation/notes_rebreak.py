"""交易心得 C37 趋势段内 AlphaValue 回调/再突破（纯函数）。

口径见 `.memory/77-preregistration-notes-rebreak.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .notes_alpha_shared import (
    ALPHA_PERIOD,
    ATR_MULTIPLE,
    COST,
    DATA_START,
    DAY_SECONDS,
    SYMBOLS,
    build_segments,
)

MAX_HOLD_BARS = 288
FAST_INTERVAL_BARS = 6
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

REBREAK_ARMS: tuple[str, ...] = (
    "rebreak2_minus_rebreak1",
    "rebreak2_fast_minus_slow",
)

_COMMON: dict[str, object] = {
    "version": "notes-rebreak-v1",
    "family": "notes-rebreak",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "segment_definition": "sign(alpha_trend_trend)",
    "recross_definition": "close_crosses_alpha_in_trend_direction",
    "exit_rule": "first_trend_sign_flip_or_288_bars",
    "max_hold_bars": MAX_HOLD_BARS,
    "fast_interval_bars": FAST_INTERVAL_BARS,
    "entry_price": "recross_bar_close",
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
    "rebreak2_minus_rebreak1": {
        "arm": "rebreak2_minus_rebreak1",
        "pairing": "same_segment_2nd_vs_1st",
        "sample_unit": "symbol_day_mean_paired_diff",
    },
    "rebreak2_fast_minus_slow": {
        "arm": "rebreak2_fast_minus_slow",
        "fast_definition": "interval_1_to_2_le_6_bars",
        "sample_unit": "symbol_day_both_groups_present_mean_diff",
    },
}


def rebreak_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_EXTRA:
        raise ValueError(f"未知 rebreak 臂: {arm}")
    return {**_COMMON, **_ARM_EXTRA[arm]}


def rebreak_spec_hash(arm: str) -> str:
    return spec_hash_of(rebreak_spec(arm))


@dataclass(frozen=True, slots=True)
class SegmentRec:
    symbol: str
    direction: int
    start_idx: int
    end_idx: int
    recross_indices: tuple[int, ...]
    trade1: tuple[float, str] | None
    trade2: tuple[float, str] | None
    gap: int | None
    t1_time: int | None
    t2_time: int | None


@dataclass(frozen=True, slots=True)
class DayDiff:
    timestamp: int
    symbol: str
    diff: float
    n_items: int


@dataclass(frozen=True, slots=True)
class ContrastSummary:
    n: int
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def find_recrosses(
    closes: Sequence[float] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    direction: int,
    start: int,
    end: int,
) -> list[int]:
    """段内严格晚于起点、按趋势方向穿越 alpha 的根索引。"""
    close_arr = np.asarray(closes, dtype=np.float64)
    alpha_arr = np.asarray(alpha, dtype=np.float64)
    hits: list[int] = []
    for idx in range(start + 1, end + 1):
        if idx >= close_arr.size:
            break
        a_now = float(alpha_arr[idx])
        a_prev = float(alpha_arr[idx - 1])
        if not (np.isfinite(a_now) and np.isfinite(a_prev)):
            continue
        c_now = float(close_arr[idx])
        c_prev = float(close_arr[idx - 1])
        if direction == 1:
            if c_now > a_now and c_prev <= a_prev:
                hits.append(idx)
        else:
            if c_now < a_now and c_prev >= a_prev:
                hits.append(idx)
    return hits


def exit_trade(
    closes: Sequence[float] | np.ndarray,
    trend_sign: Sequence[int] | np.ndarray,
    entry_idx: int,
    direction: int,
    *,
    max_hold_bars: int = MAX_HOLD_BARS,
    cost: float = COST,
) -> tuple[float, str] | None:
    close_arr = np.asarray(closes, dtype=np.float64)
    sign_arr = np.asarray(trend_sign, dtype=np.int64)
    n = int(close_arr.size)
    entry = float(close_arr[entry_idx])
    cap = min(entry_idx + max_hold_bars, n - 1)
    for idx in range(entry_idx + 1, cap + 1):
        if int(sign_arr[idx]) != direction:
            return (
                direction * (float(close_arr[idx]) / entry - 1.0) - cost,
                "flip",
            )
    if entry_idx + max_hold_bars <= n - 1:
        return (
            direction * (float(close_arr[entry_idx + max_hold_bars]) / entry - 1.0) - cost,
            "time_cap",
        )
    return None


def segment_records(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    max_hold_bars: int = MAX_HOLD_BARS,
    cost: float = COST,
) -> list[SegmentRec]:
    stamps = np.asarray(times, dtype=np.int64)
    close_arr = np.asarray(closes, dtype=np.float64)
    alpha_arr = np.asarray(alpha, dtype=np.float64)
    trend_arr = np.asarray(trend, dtype=np.int64)
    signs = np.sign(trend_arr).astype(np.int64)
    recs: list[SegmentRec] = []
    for seg in build_segments(trend_arr):
        hits = find_recrosses(
            close_arr, alpha_arr, seg.direction, seg.start_idx, seg.end_idx
        )
        if not hits:
            continue
        t1 = hits[0]
        trade1 = exit_trade(
            close_arr, signs, t1, seg.direction,
            max_hold_bars=max_hold_bars, cost=cost,
        )
        t2: int | None = hits[1] if len(hits) >= 2 else None
        trade2 = (
            exit_trade(
                close_arr, signs, t2, seg.direction,
                max_hold_bars=max_hold_bars, cost=cost,
            )
            if t2 is not None
            else None
        )
        recs.append(
            SegmentRec(
                symbol=symbol,
                direction=seg.direction,
                start_idx=seg.start_idx,
                end_idx=seg.end_idx,
                recross_indices=tuple(hits[:2]),
                trade1=trade1,
                trade2=trade2,
                gap=(t2 - t1) if t2 is not None else None,
                t1_time=int(stamps[t1]),
                t2_time=int(stamps[t2]) if t2 is not None else None,
            )
        )
    return recs


def arm1_day_rows(recs: Sequence[SegmentRec]) -> list[DayDiff]:
    """同段 2nd vs 1st 再突破配对差，按 symbol-day 聚合（时间戳取 t2）。"""
    grouped: dict[tuple[str, int], list[float]] = {}
    for item in recs:
        if item.trade1 is None or item.trade2 is None or item.t2_time is None:
            continue
        day = (item.t2_time // DAY_SECONDS) * DAY_SECONDS
        grouped.setdefault((item.symbol, day), []).append(
            item.trade2[0] - item.trade1[0]
        )
    rows: list[DayDiff] = []
    for (symbol, day), values in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        rows.append(
            DayDiff(
                timestamp=day,
                symbol=symbol,
                diff=float(np.mean(values)),
                n_items=len(values),
            )
        )
    return rows


def arm2_day_rows(
    recs: Sequence[SegmentRec], *, fast_interval_bars: int = FAST_INTERVAL_BARS
) -> list[DayDiff]:
    """同日同时有 fast / slow 的 symbol-day：mean(net2|fast) − mean(net2|slow)。"""
    grouped: dict[tuple[str, int], tuple[list[float], list[float]]] = {}
    for item in recs:
        if item.trade2 is None or item.gap is None or item.t2_time is None:
            continue
        day = (item.t2_time // DAY_SECONDS) * DAY_SECONDS
        key = (item.symbol, day)
        fast_list, slow_list = grouped.setdefault(key, ([], []))
        if item.gap <= fast_interval_bars:
            fast_list.append(item.trade2[0])
        else:
            slow_list.append(item.trade2[0])
    rows: list[DayDiff] = []
    for (symbol, day), (fast_list, slow_list) in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        if not fast_list or not slow_list:
            continue
        rows.append(
            DayDiff(
                timestamp=day,
                symbol=symbol,
                diff=float(np.mean(fast_list) - np.mean(slow_list)),
                n_items=len(fast_list) + len(slow_list),
            )
        )
    return rows


def analyze_contrast(
    rows: Sequence[DayDiff],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> ContrastSummary:
    if not rows:
        raise ValueError("没有 symbol-day 观测，无法统计")
    diffs = np.asarray([item.diff for item in rows], dtype=np.float64)
    stamped = [(item.timestamp, item.diff) for item in rows]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.diff for item in rows if item.timestamp < split_ts]
    holdout = [item.diff for item in rows if item.timestamp >= split_ts]
    return ContrastSummary(
        n=len(rows),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
