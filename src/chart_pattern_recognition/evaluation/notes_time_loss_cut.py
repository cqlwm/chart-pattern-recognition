"""交易心得 C52 被套时 24h 平仓（纯函数）。

口径见 `.memory/73-preregistration-notes-time-loss-cut.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .notes_bracket import COST

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
TIME_CUT_BARS = 288
MAX_EVAL_BARS = 8640
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
DAY_SECONDS = 86_400

_SPEC: dict[str, object] = {
    "version": "notes-time-loss-cut-v1",
    "family": "notes-time-loss-cut",
    "arm": "cut_losers_at_24h",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_signal": "alpha_trend_is_breakout",
    "entry_price": "signal_bar_close",
    "base_exit": "opposite_is_breakout_flip_at_close",
    "time_cut_bars": TIME_CUT_BARS,
    "cut_condition": "mark_to_market_underwater_at_time_cut",
    "max_eval_bars": MAX_EVAL_BARS,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


_SPEC_V2: dict[str, object] = {
    "version": "notes-time-loss-cut-v2",
    "family": "notes-time-loss-cut",
    "arm": "cut_losers_at_24h_vs_fixed_30d",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_signal": "alpha_trend_is_breakout",
    "entry_price": "signal_bar_close",
    "base_exit": "fixed_30d_hold_at_close",
    "time_cut_bars": TIME_CUT_BARS,
    "cut_condition": "mark_to_market_underwater_at_time_cut",
    "max_eval_bars": MAX_EVAL_BARS,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def time_loss_cut_spec() -> dict[str, object]:
    return dict(_SPEC)


def time_loss_cut_spec_hash() -> str:
    return spec_hash_of(time_loss_cut_spec())


def time_loss_cut_v2_spec() -> dict[str, object]:
    return dict(_SPEC_V2)


def time_loss_cut_v2_spec_hash() -> str:
    return spec_hash_of(time_loss_cut_v2_spec())


@dataclass(frozen=True, slots=True)
class PairOutcome:
    base_net: float
    cut_net: float
    diff: float
    base_reason: str
    cut_reason: str


@dataclass(frozen=True, slots=True)
class EventPair:
    timestamp: int
    symbol: str
    base_net: float
    cut_net: float
    diff: float
    base_reason: str
    cut_reason: str


@dataclass(frozen=True, slots=True)
class DayObs:
    timestamp: int
    symbol: str
    base_mean: float
    cut_mean: float
    diff_mean: float
    n_events: int


@dataclass(frozen=True, slots=True)
class CutSummary:
    n: int
    mean_base: float
    mean_cut: float
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def simulate_event_pair(
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    entry_idx: int,
    direction: int,
    *,
    time_cut_bars: int = TIME_CUT_BARS,
    max_eval_bars: int = MAX_EVAL_BARS,
    cost: float = COST,
    base_mode: str = "opposite_flip",
) -> PairOutcome:
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    n = int(prices.size)
    if direction not in (1, -1):
        raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    if not (flags.size == trends.size == n):
        raise ValueError("is_breakout / trend / closes 长度必须一致")
    if entry_idx < 0 or entry_idx + 1 >= n:
        raise ValueError("入场根之后没有可用 K 线")
    if base_mode not in ("opposite_flip", "fixed_30d"):
        raise ValueError(f"未知 base_mode: {base_mode}")
    end = min(entry_idx + max_eval_bars, n - 1)
    entry = float(prices[entry_idx])

    base_exit = float(prices[end])
    base_reason = "time_cap"
    flip_idx: int | None = None
    if base_mode == "opposite_flip":
        for idx in range(entry_idx + 1, end + 1):
            if bool(flags[idx]) and int(trends[idx]) * direction < 0:
                flip_idx = idx
                base_exit = float(prices[idx])
                base_reason = "flip"
                break

    cut_time = entry_idx + time_cut_bars
    cut_exit = base_exit
    cut_reason = base_reason
    still_open_at_cut = flip_idx is None or flip_idx >= cut_time
    if (
        cut_time <= end
        and still_open_at_cut
        and direction * (float(prices[cut_time]) - entry) < 0.0
    ):
        cut_exit = float(prices[cut_time])
        cut_reason = "time_loss"
    base_net = direction * (base_exit / entry - 1.0) - cost
    cut_net = direction * (cut_exit / entry - 1.0) - cost
    return PairOutcome(
        base_net=base_net,
        cut_net=cut_net,
        diff=cut_net - base_net,
        base_reason=base_reason,
        cut_reason=cut_reason,
    )


def simulate_all_events(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    time_cut_bars: int = TIME_CUT_BARS,
    max_eval_bars: int = MAX_EVAL_BARS,
    cost: float = COST,
    base_mode: str = "opposite_flip",
) -> list[EventPair]:
    stamps = np.asarray(times, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(prices.size)
    pairs: list[EventPair] = []
    for idx in range(n):
        if not bool(flags[idx]):
            continue
        raw = int(trends[idx])
        direction = 1 if raw > 0 else (-1 if raw < 0 else 0)
        if direction == 0 or idx + 1 >= n:
            continue
        outcome = simulate_event_pair(
            flags,
            trends,
            prices,
            idx,
            direction,
            time_cut_bars=time_cut_bars,
            max_eval_bars=max_eval_bars,
            cost=cost,
            base_mode=base_mode,
        )
        pairs.append(
            EventPair(
                timestamp=int(stamps[idx]),
                symbol=symbol,
                base_net=outcome.base_net,
                cut_net=outcome.cut_net,
                diff=outcome.diff,
                base_reason=outcome.base_reason,
                cut_reason=outcome.cut_reason,
            )
        )
    return pairs


def aggregate_days(pairs: Sequence[EventPair]) -> list[DayObs]:
    grouped: dict[tuple[str, int], list[EventPair]] = {}
    for item in pairs:
        day_start = (item.timestamp // DAY_SECONDS) * DAY_SECONDS
        grouped.setdefault((item.symbol, day_start), []).append(item)
    days: list[DayObs] = []
    for (symbol, day_start), items in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        days.append(
            DayObs(
                timestamp=day_start,
                symbol=symbol,
                base_mean=float(np.mean([it.base_net for it in items])),
                cut_mean=float(np.mean([it.cut_net for it in items])),
                diff_mean=float(np.mean([it.diff for it in items])),
                n_events=len(items),
            )
        )
    return days


def analyze_cut(
    days: Sequence[DayObs],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> CutSummary:
    if not days:
        raise ValueError("没有日聚合观测，无法统计")
    diffs = np.asarray([item.diff_mean for item in days], dtype=np.float64)
    stamped = [(item.timestamp, item.diff_mean) for item in days]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.diff_mean for item in days if item.timestamp < split_ts]
    holdout = [item.diff_mean for item in days if item.timestamp >= split_ts]
    return CutSummary(
        n=len(days),
        mean_base=float(np.mean([item.base_mean for item in days])),
        mean_cut=float(np.mean([item.cut_mean for item in days])),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
