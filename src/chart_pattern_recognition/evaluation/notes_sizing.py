"""交易心得 C80 资金管理规则验证（纯函数）。

口径见 `.memory/64-preregistration-notes-sizing.md`。不 import 行情与 server。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p

SIZING_ARMS: tuple[str, ...] = ("adaptive_vs_matched_constant",)
INITIAL_MULTIPLIER = 1.0
LOSS_FACTOR = 0.5
WIN_FACTOR = 1.5
MAX_MULTIPLIER = 1.0
FLOOR_MULTIPLIER = 0.0
LOW_EXPOSURE_CUTOFF = 0.25

DAY_SECONDS = 86_400

_SIZING_SPEC: dict[str, object] = {
    "version": "notes-sizing-v1",
    "family": "notes-sizing",
    "arm": "adaptive_vs_matched_constant",
    "market": "usdm",
    "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
    "interval": "1d",
    "window_start": "2024-01-02T00:00:00+00:00",
    "window_end": "2026-12-17T23:59:59+00:00",
    "return_definition": "close_to_close_long_only",
    "initial_multiplier": INITIAL_MULTIPLIER,
    "loss_factor": LOSS_FACTOR,
    "win_factor": WIN_FACTOR,
    "max_multiplier": MAX_MULTIPLIER,
    "floor_multiplier": FLOOR_MULTIPLIER,
    "benchmark": "constant_mean_multiplier_ex_post",
    "metric": "daily_log_growth_diff",
    "cost_round_trip": 0.0,
    "fee_side": 0.0005,
    "slippage_side": 0.0002,
    "split_date": "2026-01-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "n_perm": 0,
    "seed": 0,
    "min_samples": 30,
}


def sizing_spec(arm: str) -> dict[str, object]:
    if arm not in SIZING_ARMS:
        raise ValueError(f"未知 sizing 臂: {arm}")
    return dict(_SIZING_SPEC)


def sizing_spec_hash(arm: str) -> str:
    return spec_hash_of(sizing_spec(arm))


@dataclass(frozen=True, slots=True)
class SizingObs:
    timestamp: int
    symbol: str
    ret: float
    multiplier: float
    log_adaptive: float
    log_bench: float
    diff: float


@dataclass(frozen=True, slots=True)
class SizingSummary:
    n: int
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


@dataclass(frozen=True, slots=True)
class EquityMetrics:
    n: int
    final_multiple: float
    max_drawdown: float
    mean_multiplier: float
    share_below_quarter: float


def adaptive_multipliers(returns: Sequence[float]) -> list[float]:
    """规则 A：先记录本笔使用的乘数，再按本笔盈亏更新下一笔乘数。"""
    multiplier = INITIAL_MULTIPLIER
    out: list[float] = []
    for value in returns:
        out.append(multiplier)
        if value > 0.0:
            multiplier = min(MAX_MULTIPLIER, multiplier * WIN_FACTOR)
        elif value < 0.0:
            multiplier = max(FLOOR_MULTIPLIER, multiplier * LOSS_FACTOR)
    return out


def _frame_arrays(frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    times = np.asarray(frame["time"], dtype=np.int64)
    closes = np.asarray(frame["close"], dtype=np.float64)
    return times, closes


def build_sizing_series(frame: pd.DataFrame, symbol: str) -> list[SizingObs]:
    times, closes = _frame_arrays(frame)
    raw: list[tuple[int, float, float]] = []
    multiplier = INITIAL_MULTIPLIER
    for idx in range(1, int(times.size)):
        if int(times[idx] - times[idx - 1]) != DAY_SECONDS:
            continue
        ret = float(closes[idx] / closes[idx - 1] - 1.0)
        raw.append((int(times[idx]), ret, multiplier))
        if ret > 0.0:
            multiplier = min(MAX_MULTIPLIER, multiplier * WIN_FACTOR)
        elif ret < 0.0:
            multiplier = max(FLOOR_MULTIPLIER, multiplier * LOSS_FACTOR)
    if not raw:
        return []
    mean_multiplier = float(np.mean([item[2] for item in raw]))
    obs: list[SizingObs] = []
    for ts, ret, mult in raw:
        growth_adaptive = 1.0 + mult * ret
        growth_bench = 1.0 + mean_multiplier * ret
        if growth_adaptive <= 0.0 or growth_bench <= 0.0:
            raise ValueError(f"{symbol} 在 {ts} 出现权益归零，需单独报告")
        log_adaptive = math.log(growth_adaptive)
        log_bench = math.log(growth_bench)
        obs.append(
            SizingObs(
                timestamp=ts,
                symbol=symbol,
                ret=ret,
                multiplier=mult,
                log_adaptive=log_adaptive,
                log_bench=log_bench,
                diff=log_adaptive - log_bench,
            )
        )
    return obs


def analyze_sizing(
    series: Mapping[str, Sequence[SizingObs]],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> SizingSummary:
    obs = [item for items in series.values() for item in items]
    if not obs:
        raise ValueError("没有观测，无法统计")
    diffs = np.asarray([item.diff for item in obs], dtype=np.float64)
    stamped = [(item.timestamp, item.diff) for item in obs]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.diff for item in obs if item.timestamp < split_ts]
    holdout = [item.diff for item in obs if item.timestamp >= split_ts]
    return SizingSummary(
        n=len(obs),
        mean_diff=float(np.mean(diffs)),
        median_diff=float(np.median(diffs)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )


def policy_metrics(
    returns: Sequence[float],
    multipliers: Sequence[float],
) -> EquityMetrics:
    if len(returns) != len(multipliers):
        raise ValueError("收益与乘数长度必须一致")
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for ret, mult in zip(returns, multipliers, strict=True):
        equity *= max(0.0, 1.0 + mult * ret)
        peak = max(peak, equity)
        if peak > 0.0:
            max_drawdown = max(max_drawdown, 1.0 - equity / peak)
    n = len(multipliers)
    if n == 0:
        return EquityMetrics(0, 1.0, 0.0, 0.0, 0.0)
    mult_arr = np.asarray(multipliers, dtype=np.float64)
    return EquityMetrics(
        n=n,
        final_multiple=equity,
        max_drawdown=max_drawdown,
        mean_multiplier=float(np.mean(mult_arr)),
        share_below_quarter=float(np.mean(mult_arr < LOW_EXPOSURE_CUTOFF)),
    )
