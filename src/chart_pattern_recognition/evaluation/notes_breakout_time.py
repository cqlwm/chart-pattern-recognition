"""交易心得 C42 突破时间胜率（纯函数）。

口径见 `.memory/68-preregistration-notes-breakout-time.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")

FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
COST = 2.0 * FEE_SIDE + 2.0 * SLIPPAGE_SIDE
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
HORIZON_BARS = 12

HOURS: tuple[int, ...] = tuple(range(24))
DAY_SECONDS = 86_400

_COMMON: dict[str, object] = {
    "version": "notes-breakout-time-v1",
    "family": "notes-breakout-time",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "signal": "alpha_trend_is_breakout",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "sample": "first_signal_per_symbol_utc_hour",
    "horizon_bars": HORIZON_BARS,
    "entry_price": "signal_bar_close",
    "exit_price": "close_of_entry_plus_horizon",
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def breakout_time_spec(hour: int) -> dict[str, object]:
    if hour not in HOURS:
        raise ValueError(f"hour 必须在 0..23，实际 {hour}")
    return {**_COMMON, "arm": f"hour_{hour:02d}", "hour_utc": hour}


def breakout_time_spec_hash(hour: int) -> str:
    return spec_hash_of(breakout_time_spec(hour))


@dataclass(frozen=True, slots=True)
class TimeObs:
    timestamp: int
    symbol: str
    hour: int
    direction: int
    gross: float
    net: float


@dataclass(frozen=True, slots=True)
class TimeSummary:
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


def first_signal_per_hour_indices(
    times: Sequence[int] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
) -> list[int]:
    """每个 (UTC 日, UTC 小时) 只保留第一根 `is_breakout` 的索引。"""
    stamps = np.asarray(times, dtype=np.int64)
    flags = np.asarray(is_breakout, dtype=bool)
    seen: set[tuple[int, int]] = set()
    indices: list[int] = []
    for idx in range(int(stamps.size)):
        if not bool(flags[idx]):
            continue
        ts = int(stamps[idx])
        key = (ts // DAY_SECONDS, (ts % DAY_SECONDS) // 3600)
        if key in seen:
            continue
        seen.add(key)
        indices.append(idx)
    return indices


def forward_obs(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    indices: Sequence[int],
    *,
    symbol: str,
    horizon: int = HORIZON_BARS,
    cost: float = COST,
) -> list[TimeObs]:
    stamps = np.asarray(times, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(prices.size)
    if int(stamps.size) != n or int(trends.size) != n:
        raise ValueError("times / closes / trend 长度必须一致")
    out: list[TimeObs] = []
    for idx in indices:
        if idx < 0 or idx + horizon >= n:
            continue
        direction = _sign(int(trends[idx]))
        if direction == 0:
            continue
        entry = float(prices[idx])
        exit_price = float(prices[idx + horizon])
        if entry <= 0.0:
            continue
        gross = direction * (exit_price / entry - 1.0)
        ts = int(stamps[idx])
        out.append(
            TimeObs(
                timestamp=ts,
                symbol=symbol,
                hour=(ts % DAY_SECONDS) // 3600,
                direction=direction,
                gross=gross,
                net=gross - cost,
            )
        )
    return out


def analyze_time_bucket(
    obs: Sequence[TimeObs],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> TimeSummary:
    if not obs:
        raise ValueError("没有观测，无法统计")
    nets = np.asarray([item.net for item in obs], dtype=np.float64)
    stamped = [(item.timestamp, item.net) for item in obs]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.net for item in obs if item.timestamp < split_ts]
    holdout = [item.net for item in obs if item.timestamp >= split_ts]
    return TimeSummary(
        n=len(obs),
        mean_net=float(np.mean(nets)),
        median_net=float(np.median(nets)),
        win_rate=float(np.mean(nets > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
