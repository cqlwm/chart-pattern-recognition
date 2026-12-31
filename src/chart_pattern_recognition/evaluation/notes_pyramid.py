"""交易心得 C73 5m AlphaTrend 分批入场（纯函数）。

口径见 `.memory/76-preregistration-notes-pyramid.md`。不 import 行情与 server。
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
    SYMBOLS,
)

DAY_SECONDS = 86_400
HORIZON_BARS = 288
TRANCHE_COUNT = 3
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

_SPEC: dict[str, object] = {
    "version": "notes-pyramid-v1",
    "family": "notes-pyramid",
    "arm": "split_entry_24h_vs_single",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "signal": "alpha_trend_is_breakout",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "campaign_horizon_bars": HORIZON_BARS,
    "tranche_count": TRANCHE_COUNT,
    "equal_weight": True,
    "direction_rule": "first_signal_direction",
    "add_rule": "any_subsequent_is_breakout_before_exit",
    "single_position": True,
    "non_overlapping_campaigns": True,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def pyramid_spec() -> dict[str, object]:
    return dict(_SPEC)


def pyramid_spec_hash() -> str:
    return spec_hash_of(pyramid_spec())


@dataclass(frozen=True, slots=True)
class CampaignObs:
    timestamp: int
    symbol: str
    single_return: float
    split_return: float
    diff: float
    n_tranches: int


@dataclass(frozen=True, slots=True)
class PyramidDay:
    timestamp: int
    symbol: str
    single_mean: float
    split_mean: float
    diff_mean: float
    n_campaigns: int


@dataclass(frozen=True, slots=True)
class PyramidSummary:
    n: int
    mean_single: float
    mean_split: float
    mean_diff: float
    median_diff: float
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


def simulate_campaigns(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    horizon: int = HORIZON_BARS,
    tranche_count: int = TRANCHE_COUNT,
    cost: float = COST,
) -> list[CampaignObs]:
    stamps = np.asarray(times, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(prices.size)
    if not (stamps.size == prices.size == flags.size == trends.size):
        raise ValueError("输入数组长度必须一致")
    if horizon <= 0 or tranche_count <= 0:
        raise ValueError("horizon 与 tranche_count 必须为正")
    obs: list[CampaignObs] = []
    idx = 0
    while idx < n:
        if not (bool(flags[idx]) and int(trends[idx]) != 0):
            idx += 1
            continue
        if idx + horizon >= n:
            break
        direction = 1 if _sign(int(trends[idx])) > 0 else -1
        exit_price = float(prices[idx + horizon])
        adds: list[int] = []
        for j in range(idx + 1, idx + horizon):
            if bool(flags[j]):
                adds.append(j)
                if len(adds) >= tranche_count - 1:
                    break
        entry_indices = [idx] + adds
        returns: list[float] = []
        for e_idx in entry_indices:
            entry = float(prices[e_idx])
            returns.append(direction * (exit_price / entry - 1.0) - cost)
        single_return = returns[0]
        split_return = sum(returns) / tranche_count
        obs.append(
            CampaignObs(
                timestamp=int(stamps[idx]),
                symbol=symbol,
                single_return=single_return,
                split_return=split_return,
                diff=split_return - single_return,
                n_tranches=len(entry_indices),
            )
        )
        idx = idx + horizon + 1
    return obs


def aggregate_days(obs: Sequence[CampaignObs]) -> list[PyramidDay]:
    grouped: dict[tuple[str, int], list[CampaignObs]] = {}
    for item in obs:
        day = (item.timestamp // DAY_SECONDS) * DAY_SECONDS
        grouped.setdefault((item.symbol, day), []).append(item)
    days: list[PyramidDay] = []
    for (symbol, day), items in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        days.append(
            PyramidDay(
                timestamp=day,
                symbol=symbol,
                single_mean=float(np.mean([it.single_return for it in items])),
                split_mean=float(np.mean([it.split_return for it in items])),
                diff_mean=float(np.mean([it.diff for it in items])),
                n_campaigns=len(items),
            )
        )
    return days


def analyze_pyramid(
    days: Sequence[PyramidDay],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> PyramidSummary:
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
    return PyramidSummary(
        n=len(days),
        mean_single=float(np.mean([item.single_mean for item in days])),
        mean_split=float(np.mean([item.split_mean for item in days])),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
