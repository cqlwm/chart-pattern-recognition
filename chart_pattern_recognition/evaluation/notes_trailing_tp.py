"""交易心得 C23 多头趋势下跟踪止盈 vs 固定止盈（纯函数）。

口径见 `.memory/79-preregistration-notes-trailing-tp.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .notes_alpha_shared import (
    COST,
    DATA_START,
    SYMBOLS,
)

ATR_PERIOD = 14
EMA_PERIOD = 200
STOP_ATR = 1.0
FIXED_TP_R = 2.0
TRAIL_ATR = 1.0
MAX_HOLD_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
DAY_SECONDS = 86_400

_SPEC: dict[str, object] = {
    "version": "notes-trailing-tp-v1",
    "family": "notes-trailing-tp",
    "arm": "trailing_vs_fixed_2r_bull_regime",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "regime_filter": "4h_close_above_ema200",
    "ema_period": EMA_PERIOD,
    "ema_timeframe": "4h",
    "entry_signal": "alpha_trend_is_breakout_long",
    "entry_price": "signal_bar_close",
    "stop_atr": STOP_ATR,
    "atr_period": ATR_PERIOD,
    "fixed_tp_r": FIXED_TP_R,
    "trail_atr": TRAIL_ATR,
    "max_hold_bars": MAX_HOLD_BARS,
    "same_bar_rule": "stop_first",
    "paired_events": True,
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def trailing_tp_spec() -> dict[str, object]:
    return dict(_SPEC)


def trailing_tp_spec_hash() -> str:
    return spec_hash_of(trailing_tp_spec())


@dataclass(frozen=True, slots=True)
class PairOutcome:
    fixed_net: float
    trail_net: float
    diff: float
    fixed_reason: str
    trail_reason: str


@dataclass(frozen=True, slots=True)
class EventPair:
    timestamp: int
    symbol: str
    fixed_net: float
    trail_net: float
    diff: float
    fixed_reason: str
    trail_reason: str


@dataclass(frozen=True, slots=True)
class DayObs:
    timestamp: int
    symbol: str
    fixed_mean: float
    trail_mean: float
    diff_mean: float
    n_events: int


@dataclass(frozen=True, slots=True)
class TrailingSummary:
    n: int
    mean_fixed: float
    mean_trail: float
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def simulate_pair(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    entry_idx: int,
    atr: float,
    *,
    stop_atr: float = STOP_ATR,
    fixed_tp_r: float = FIXED_TP_R,
    trail_atr: float = TRAIL_ATR,
    max_hold_bars: int = MAX_HOLD_BARS,
    cost: float = COST,
) -> PairOutcome:
    highs = np.asarray(high, dtype=np.float64)
    lows = np.asarray(low, dtype=np.float64)
    closes = np.asarray(close, dtype=np.float64)
    n = int(closes.size)
    if entry_idx < 0 or entry_idx + max_hold_bars >= n:
        raise ValueError("入场后的持有窗口超出数据范围")
    if not (np.isfinite(atr) and atr > 0.0):
        raise ValueError("atr 必须为正的有限值")
    entry = float(closes[entry_idx])
    stop0 = entry - stop_atr * atr
    target = entry + fixed_tp_r * atr
    end_idx = entry_idx + max_hold_bars

    # fixed 2R
    fixed_exit = float(closes[end_idx])
    fixed_reason = "time"
    for j in range(entry_idx + 1, end_idx + 1):
        if float(lows[j]) <= stop0:
            fixed_exit, fixed_reason = stop0, "sl"
            break
        if float(highs[j]) >= target:
            fixed_exit, fixed_reason = target, "tp"
            break
    fixed_net = fixed_exit / entry - 1.0 - cost

    # trailing 1 ATR（止损位只用前一根及之前的高点）
    trail_exit = float(closes[end_idx])
    trail_reason = "time"
    running_max = float(highs[entry_idx])
    for j in range(entry_idx + 1, end_idx + 1):
        stop_level = max(stop0, running_max - trail_atr * atr)
        if float(lows[j]) <= stop_level:
            trail_exit, trail_reason = stop_level, "trail"
            break
        running_max = max(running_max, float(highs[j]))
    trail_net = trail_exit / entry - 1.0 - cost
    return PairOutcome(
        fixed_net=fixed_net,
        trail_net=trail_net,
        diff=trail_net - fixed_net,
        fixed_reason=fixed_reason,
        trail_reason=trail_reason,
    )


def aggregate_days(pairs: Sequence[EventPair]) -> list[DayObs]:
    grouped: dict[tuple[str, int], list[EventPair]] = {}
    for item in pairs:
        day = (item.timestamp // DAY_SECONDS) * DAY_SECONDS
        grouped.setdefault((item.symbol, day), []).append(item)
    days: list[DayObs] = []
    for (symbol, day), items in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        days.append(
            DayObs(
                timestamp=day,
                symbol=symbol,
                fixed_mean=float(np.mean([it.fixed_net for it in items])),
                trail_mean=float(np.mean([it.trail_net for it in items])),
                diff_mean=float(np.mean([it.diff for it in items])),
                n_events=len(items),
            )
        )
    return days


def analyze_trailing(
    days: Sequence[DayObs],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> TrailingSummary:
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
    return TrailingSummary(
        n=len(days),
        mean_fixed=float(np.mean([item.fixed_mean for item in days])),
        mean_trail=float(np.mean([item.trail_mean for item in days])),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
