"""交易心得 C41 每日极值时间与突破时间统计（纯函数）。

口径见 `.memory/82-preregistration-notes-time-stats.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import wilson_interval

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
DATA_START = "2025-02-01T00:00:00+00:00"
DATA_END = "2026-12-18T23:59:59+00:00"
SPLIT_TS = int(datetime(2026, 5, 1, tzinfo=UTC).timestamp())
DAY_SECONDS = 86_400
BARS_PER_DAY = 288
BUCKETS = 24
N_SIM = 2000
SEED = 0

EVENT_TYPES: tuple[str, ...] = (
    "high_time",
    "low_time",
    "up_break_time",
    "down_break_time",
)

_EVENT_DEF: dict[str, str] = {
    "high_time": "utc_hour_of_daily_high_first_occurrence",
    "low_time": "utc_hour_of_daily_low_first_occurrence",
    "up_break_time": "first_5m_bar_high_gt_prev_day_high",
    "down_break_time": "first_5m_bar_low_lt_prev_day_low",
}

_COMMON: dict[str, object] = {
    "version": "notes-time-stats-v1",
    "family": "notes-time-stats",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": DATA_END,
    "day_boundary": "UTC",
    "min_bars_per_day": BARS_PER_DAY,
    "buckets": BUCKETS,
    "null": "uniform_24h",
    "n_sim": N_SIM,
    "seed": SEED,
    "split_date": "2026-05-01T00:00:00+00:00",
    "min_samples": 30,
    "pass_rules": "p_adj_lt_0.05_and_top_hour_share_ge_1.5x_uniform_and_train_holdout_top3_overlap_ge_2",
}


def time_stats_spec(event: str) -> dict[str, object]:
    if event not in _EVENT_DEF:
        raise ValueError(f"未知事件类型: {event}")
    return {**_COMMON, "arm": event, "event_definition": _EVENT_DEF[event]}


def time_stats_spec_hash(event: str) -> str:
    return spec_hash_of(time_stats_spec(event))


@dataclass(frozen=True, slots=True)
class TimeStatsSummary:
    event: str
    n: int
    counts: tuple[int, ...]
    top_hour: int
    top_share: float
    top_ratio: float
    top3_share: float
    top3_hours: tuple[int, ...]
    chi2: float
    p_value: float
    wilson_low: float
    wilson_high: float
    train_top3: tuple[int, ...]
    holdout_top3: tuple[int, ...]
    overlap_top3: int


def _hour(timestamp: int) -> int:
    return (int(timestamp) % DAY_SECONDS) // 3600


def extract_day_events(
    times: Sequence[int] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    prev_day_times: Sequence[int] | np.ndarray,
    prev_day_highs: Sequence[float] | np.ndarray,
    prev_day_lows: Sequence[float] | np.ndarray,
) -> dict[str, list[int]]:
    """按完整 UTC 日抽取四类事件的时间戳（秒）。"""
    stamps = np.asarray(times, dtype=np.int64)
    high_arr = np.asarray(highs, dtype=np.float64)
    low_arr = np.asarray(lows, dtype=np.float64)
    day_starts = (stamps // DAY_SECONDS) * DAY_SECONDS
    unique_days, counts = np.unique(day_starts, return_counts=True)
    full_days = {
        int(day) for day, cnt in zip(unique_days, counts, strict=True) if int(cnt) == BARS_PER_DAY
    }
    prev_high: dict[int, float] = {}
    prev_low: dict[int, float] = {}
    for t, h, l in zip(
        np.asarray(prev_day_times, dtype=np.int64),
        np.asarray(prev_day_highs, dtype=np.float64),
        np.asarray(prev_day_lows, dtype=np.float64),
        strict=True,
    ):
        prev_high[int(t)] = float(h)
        prev_low[int(t)] = float(l)
    out: dict[str, list[int]] = {event: [] for event in EVENT_TYPES}
    for day in sorted(full_days):
        mask = day_starts == day
        idxs = np.nonzero(mask)[0]
        if int(idxs.size) != BARS_PER_DAY:
            continue
        highs_day = high_arr[idxs]
        lows_day = low_arr[idxs]
        ts_day = stamps[idxs]
        hi_pos = int(np.argmax(highs_day))
        lo_pos = int(np.argmin(lows_day))
        out["high_time"].append(int(ts_day[hi_pos]))
        out["low_time"].append(int(ts_day[lo_pos]))
        ph = prev_high.get(day - DAY_SECONDS)
        pl = prev_low.get(day - DAY_SECONDS)
        if ph is not None:
            up_hits = np.nonzero(highs_day > ph)[0]
            if up_hits.size > 0:
                out["up_break_time"].append(int(ts_day[int(up_hits[0])]))
        if pl is not None:
            down_hits = np.nonzero(lows_day < pl)[0]
            if down_hits.size > 0:
                out["down_break_time"].append(int(ts_day[int(down_hits[0])]))
    return out


def hour_counts(timestamps: Sequence[int]) -> np.ndarray:
    counts = np.zeros(BUCKETS, dtype=np.int64)
    for ts in timestamps:
        counts[_hour(int(ts))] += 1
    return counts


def chi_square_stat(counts: Sequence[float] | np.ndarray) -> float:
    arr = np.asarray(counts, dtype=np.float64)
    n = float(arr.sum())
    if n <= 0.0:
        return 0.0
    expected = n / BUCKETS
    return float(np.sum((arr - expected) ** 2 / expected))


def monte_carlo_p(
    observed: float, n: int, *, n_sim: int = N_SIM, seed: int = SEED
) -> float:
    if n <= 0:
        return 1.0
    rng = np.random.default_rng(seed)
    hits = 0
    expected = n / BUCKETS
    for _ in range(n_sim):
        draws = rng.integers(0, BUCKETS, size=n)
        counts = np.bincount(draws, minlength=BUCKETS).astype(np.float64)
        stat = float(np.sum((counts - expected) ** 2 / expected))
        if stat >= observed - 1e-12:
            hits += 1
    return float((hits + 1) / (n_sim + 1))


def _top_hours(timestamps: Sequence[int], k: int = 3) -> tuple[tuple[int, ...], np.ndarray]:
    counts = hour_counts(timestamps)
    order = sorted(range(BUCKETS), key=lambda h: (-int(counts[h]), h))
    return tuple(order[:k]), counts


def analyze_event_type(
    timestamps: Sequence[int],
    *,
    event: str = "",
    split_ts: int = SPLIT_TS,
    n_sim: int = N_SIM,
    seed: int = SEED,
) -> TimeStatsSummary:
    n = len(timestamps)
    counts = hour_counts(timestamps)
    top_hour = int(np.argmax(counts)) if n else 0
    top_share = float(counts[top_hour] / n) if n else 0.0
    order = sorted(range(BUCKETS), key=lambda h: (-int(counts[h]), h))
    top3_hours = tuple(order[:3])
    top3_share = float(sum(int(counts[h]) for h in order[:3]) / n) if n else 0.0
    stat = chi_square_stat(counts)
    p_value = monte_carlo_p(stat, n, n_sim=n_sim, seed=seed)
    ci = wilson_interval(int(counts[top_hour]), n) if n else None
    wilson_low, wilson_high = ci if ci is not None else (0.0, 0.0)
    train_ts = [t for t in timestamps if int(t) < split_ts]
    hold_ts = [t for t in timestamps if int(t) >= split_ts]
    train_top3, _ = _top_hours(train_ts)
    hold_top3, _ = _top_hours(hold_ts)
    overlap = len(set(train_top3) & set(hold_top3))
    return TimeStatsSummary(
        event=event,
        n=n,
        counts=tuple(int(x) for x in counts),
        top_hour=top_hour,
        top_share=top_share,
        top_ratio=top_share * BUCKETS,
        top3_share=top3_share,
        top3_hours=top3_hours,
        chi2=stat,
        p_value=p_value,
        wilson_low=wilson_low,
        wilson_high=wilson_high,
        train_top3=train_top3,
        holdout_top3=hold_top3,
        overlap_top3=overlap,
    )
