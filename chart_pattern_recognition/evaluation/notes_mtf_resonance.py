"""交易心得 C44 多周期共振与最大共振周期（纯函数）。

口径见 `.memory/83-preregistration-notes-mtf-resonance.md`。不 import 行情与 server。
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
)

FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

MTF_ARMS: tuple[str, ...] = ("discord_big_minus_small", "resonance_follow")

_COMMON: dict[str, object] = {
    "version": "notes-mtf-resonance-v1",
    "family": "notes-mtf-resonance",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "1d_decision_5m_window",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "timeframes": ["1d", "4h", "1h"],
    "indicator": "alpha_trend_sign",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "entry_price": "utc_day_open",
    "exit_price": "utc_day_close",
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
    "discord_big_minus_small": {
        "arm": "discord_big_minus_small",
        "condition": "1d_and_1h_signs_disagree",
        "contrast": "1d_direction_minus_1h_direction",
    },
    "resonance_follow": {
        "arm": "resonance_follow",
        "condition": "1d_4h_1h_signs_all_agree",
        "direction": "common_resonance_sign",
    },
}


def mtf_resonance_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_EXTRA:
        raise ValueError(f"未知 MTF 臂: {arm}")
    return {**_COMMON, **_ARM_EXTRA[arm]}


def mtf_resonance_spec_hash(arm: str) -> str:
    return spec_hash_of(mtf_resonance_spec(arm))


@dataclass(frozen=True, slots=True)
class MtfDayObs:
    timestamp: int
    symbol: str
    s_1d: int
    s_4h: int
    s_1h: int
    ret: float


@dataclass(frozen=True, slots=True)
class SubsetObs:
    timestamp: int
    symbol: str
    primary: float
    big: float
    small: float


@dataclass(frozen=True, slots=True)
class SubsetSummary:
    n: int
    mean_primary: float
    mean_big: float
    mean_small: float
    median_primary: float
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


def latest_completed_sign(
    times: Sequence[int] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    at_time: int,
    duration: int,
) -> int:
    stamps = np.asarray(times, dtype=np.int64)
    trends = np.asarray(trend, dtype=np.int64)
    pos = int(np.searchsorted(stamps, at_time - duration, side="right")) - 1
    if pos < 0 or pos >= stamps.size:
        return 0
    return _sign(int(trends[pos]))


def build_day_obs(
    times_5m: Sequence[int] | np.ndarray,
    opens_5m: Sequence[float] | np.ndarray,
    closes_5m: Sequence[float] | np.ndarray,
    times_1d: Sequence[int] | np.ndarray,
    trend_1d: Sequence[int] | np.ndarray,
    times_4h: Sequence[int] | np.ndarray,
    trend_4h: Sequence[int] | np.ndarray,
    times_1h: Sequence[int] | np.ndarray,
    trend_1h: Sequence[int] | np.ndarray,
    day_starts: Sequence[int],
    *,
    symbol: str,
    cost: float = COST,
) -> list[MtfDayObs]:
    stamps = np.asarray(times_5m, dtype=np.int64)
    opens = np.asarray(opens_5m, dtype=np.float64)
    closes = np.asarray(closes_5m, dtype=np.float64)
    obs: list[MtfDayObs] = []
    for day in day_starts:
        day_i = int(day)
        lo = int(np.searchsorted(stamps, day_i, side="left"))
        hi = int(np.searchsorted(stamps, day_i + DAY_SECONDS, side="left"))
        if hi - lo != 288:
            continue
        s1d = latest_completed_sign(times_1d, trend_1d, day_i, DAY_SECONDS)
        s4h = latest_completed_sign(times_4h, trend_4h, day_i, 14_400)
        s1h = latest_completed_sign(times_1h, trend_1h, day_i, 3_600)
        if s1d == 0 or s4h == 0 or s1h == 0:
            continue
        entry = float(opens[lo])
        exit_price = float(closes[hi - 1])
        obs.append(
            MtfDayObs(
                timestamp=day_i,
                symbol=symbol,
                s_1d=s1d,
                s_4h=s4h,
                s_1h=s1h,
                ret=exit_price / entry - 1.0,
            )
        )
    return obs


def discord_obs(obs: Sequence[MtfDayObs], *, cost: float = COST) -> list[SubsetObs]:
    rows: list[SubsetObs] = []
    for item in obs:
        if item.s_1d * item.s_1h == -1:
            big = item.s_1d * item.ret - cost
            small = item.s_1h * item.ret - cost
            rows.append(
                SubsetObs(
                    timestamp=item.timestamp,
                    symbol=item.symbol,
                    primary=big - small,
                    big=big,
                    small=small,
                )
            )
    return rows


def resonance_obs(obs: Sequence[MtfDayObs], *, cost: float = COST) -> list[SubsetObs]:
    rows: list[SubsetObs] = []
    for item in obs:
        if item.s_1d == item.s_4h == item.s_1h and item.s_1d != 0:
            net = item.s_1d * item.ret - cost
            rows.append(
                SubsetObs(
                    timestamp=item.timestamp,
                    symbol=item.symbol,
                    primary=net,
                    big=net,
                    small=net,
                )
            )
    return rows


def analyze_subset(
    rows: Sequence[SubsetObs],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> SubsetSummary:
    if not rows:
        raise ValueError("没有样本，无法统计")
    primary = np.asarray([item.primary for item in rows], dtype=np.float64)
    stamped = [(item.timestamp, item.primary) for item in rows]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.primary for item in rows if item.timestamp < split_ts]
    holdout = [item.primary for item in rows if item.timestamp >= split_ts]
    return SubsetSummary(
        n=len(rows),
        mean_primary=float(np.mean(primary)),
        mean_big=float(np.mean([item.big for item in rows])),
        mean_small=float(np.mean([item.small for item in rows])),
        median_primary=float(np.median(primary)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )
