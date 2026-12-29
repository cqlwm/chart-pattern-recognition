"""交易心得 C34 限价止盈 vs 收盘确认止盈（纯函数）。

口径见 `.memory/69-preregistration-notes-limit-tp.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")

TP_PCT = 0.03
SL_PCT = 0.03
TIME_STOP_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
COST = 2.0 * FEE_SIDE + 2.0 * SLIPPAGE_SIDE
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0

_SPEC: dict[str, object] = {
    "version": "notes-limit-tp-v1",
    "family": "notes-limit-tp",
    "arm": "limit_vs_close_confirm_tp",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "signal": "alpha_trend_is_breakout",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "tp_pct": TP_PCT,
    "sl_pct": SL_PCT,
    "time_stop_bars": TIME_STOP_BARS,
    "limit_arm": "tp_fill_on_high_low_touch",
    "market_arm": "tp_fill_on_close_beyond_level",
    "same_bar_rule": "stop_first",
    "sample_unit": "symbol_day_mean_of_signal_diffs",
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def limit_tp_spec() -> dict[str, object]:
    return dict(_SPEC)


def limit_tp_spec_hash() -> str:
    return spec_hash_of(limit_tp_spec())


@dataclass(frozen=True, slots=True)
class PairOutcome:
    limit_net: float
    close_net: float
    diff: float
    limit_reason: str
    close_reason: str


@dataclass(frozen=True, slots=True)
class SignalPair:
    timestamp: int
    symbol: str
    limit_net: float
    close_net: float
    diff: float
    limit_reason: str
    close_reason: str


@dataclass(frozen=True, slots=True)
class DayObs:
    timestamp: int
    symbol: str
    limit_mean: float
    close_mean: float
    diff_mean: float
    n_signals: int


@dataclass(frozen=True, slots=True)
class LimitTpSummary:
    n: int
    mean_limit: float
    mean_close: float
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def _leg(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    entry_idx: int,
    direction: int,
    mode: str,
    *,
    time_stop_bars: int,
    cost: float,
) -> tuple[float, str]:
    entry = float(closes[entry_idx])
    tp_level = entry * (1.0 + direction * TP_PCT)
    sl_level = entry * (1.0 - direction * SL_PCT)
    end_idx = entry_idx + time_stop_bars
    for idx in range(entry_idx + 1, end_idx + 1):
        if direction == 1:
            hit_sl = float(lows[idx]) <= sl_level
            hit_tp = (
                float(highs[idx]) >= tp_level
                if mode == "limit"
                else float(closes[idx]) >= tp_level
            )
            if hit_sl:
                return -SL_PCT - cost, "sl"
            if hit_tp:
                fill = tp_level if mode == "limit" else float(closes[idx])
                return direction * (fill / entry - 1.0) - cost, "tp"
        else:
            hit_sl = float(highs[idx]) >= sl_level
            hit_tp = (
                float(lows[idx]) <= tp_level
                if mode == "limit"
                else float(closes[idx]) <= tp_level
            )
            if hit_sl:
                return -SL_PCT - cost, "sl"
            if hit_tp:
                fill = tp_level if mode == "limit" else float(closes[idx])
                return direction * (fill / entry - 1.0) - cost, "tp"
    return direction * (float(closes[end_idx]) / entry - 1.0) - cost, "time"


def pair_outcome(
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    entry_idx: int,
    direction: int,
    *,
    time_stop_bars: int = TIME_STOP_BARS,
    cost: float = COST,
) -> PairOutcome:
    high_arr = np.asarray(highs, dtype=np.float64)
    low_arr = np.asarray(lows, dtype=np.float64)
    close_arr = np.asarray(closes, dtype=np.float64)
    n = int(close_arr.size)
    if entry_idx + time_stop_bars >= n:
        raise ValueError("入场后的时间屏障超出数据范围")
    if direction not in (1, -1):
        raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    limit_net, limit_reason = _leg(
        high_arr,
        low_arr,
        close_arr,
        entry_idx,
        direction,
        "limit",
        time_stop_bars=time_stop_bars,
        cost=cost,
    )
    close_net, close_reason = _leg(
        high_arr,
        low_arr,
        close_arr,
        entry_idx,
        direction,
        "close",
        time_stop_bars=time_stop_bars,
        cost=cost,
    )
    return PairOutcome(
        limit_net=limit_net,
        close_net=close_net,
        diff=limit_net - close_net,
        limit_reason=limit_reason,
        close_reason=close_reason,
    )


def simulate_all_pairs(
    times: Sequence[int] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    time_stop_bars: int = TIME_STOP_BARS,
    cost: float = COST,
) -> list[SignalPair]:
    stamps = np.asarray(times, dtype=np.int64)
    high_arr = np.asarray(highs, dtype=np.float64)
    low_arr = np.asarray(lows, dtype=np.float64)
    close_arr = np.asarray(closes, dtype=np.float64)
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(close_arr.size)
    pairs: list[SignalPair] = []
    for idx in range(n):
        if not bool(flags[idx]):
            continue
        direction = 1 if int(trends[idx]) > 0 else (-1 if int(trends[idx]) < 0 else 0)
        if direction == 0:
            continue
        if idx + time_stop_bars >= n:
            continue
        outcome = pair_outcome(
            high_arr,
            low_arr,
            close_arr,
            idx,
            direction,
            time_stop_bars=time_stop_bars,
            cost=cost,
        )
        pairs.append(
            SignalPair(
                timestamp=int(stamps[idx]),
                symbol=symbol,
                limit_net=outcome.limit_net,
                close_net=outcome.close_net,
                diff=outcome.diff,
                limit_reason=outcome.limit_reason,
                close_reason=outcome.close_reason,
            )
        )
    return pairs


def aggregate_days(pairs: Sequence[SignalPair]) -> list[DayObs]:
    grouped: dict[tuple[str, int], list[SignalPair]] = {}
    for item in pairs:
        day_start = (item.timestamp // 86_400) * 86_400
        grouped.setdefault((item.symbol, day_start), []).append(item)
    days: list[DayObs] = []
    for (symbol, day_start), items in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        days.append(
            DayObs(
                timestamp=day_start,
                symbol=symbol,
                limit_mean=float(np.mean([it.limit_net for it in items])),
                close_mean=float(np.mean([it.close_net for it in items])),
                diff_mean=float(np.mean([it.diff for it in items])),
                n_signals=len(items),
            )
        )
    return days


def reason_counts(pairs: Sequence[SignalPair], which: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in pairs:
        reason = item.limit_reason if which == "limit" else item.close_reason
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def analyze_limit_tp(
    days: Sequence[DayObs],
    *,
    split_ts: int,
    block_seconds: int = 30 * 86_400,
    n_boot: int = 2000,
    seed: int = 0,
) -> LimitTpSummary:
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
    return LimitTpSummary(
        n=len(days),
        mean_limit=float(np.mean([item.limit_mean for item in days])),
        mean_close=float(np.mean([item.close_mean for item in days])),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
