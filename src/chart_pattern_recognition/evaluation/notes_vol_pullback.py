"""交易心得 C45 放量回落时入场（纯函数）。

口径见 `.memory/71-preregistration-notes-vol-pullback.md`。不 import 行情与 server。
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
VOLUME_WINDOW = 20
VOLUME_RATIO_MIN = 2.0
EMA_PERIOD = 200
HORIZON_BARS = 12

DAY_SECONDS = 86_400

VOL_PULLBACK_ARMS: tuple[str, ...] = ("vol_pullback_all", "vol_pullback_uptrend")

_ARM_TREND: dict[str, str] = {
    "vol_pullback_all": "none",
    "vol_pullback_uptrend": "close_above_ema200",
}

_COMMON: dict[str, object] = {
    "version": "notes-vol-pullback-v1",
    "family": "notes-vol-pullback",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "event_definition": "down_bar_and_volume_spike",
    "down_bar": "close < open",
    "volume_window": VOLUME_WINDOW,
    "volume_ratio_min": VOLUME_RATIO_MIN,
    "ema_period": EMA_PERIOD,
    "horizon_bars": HORIZON_BARS,
    "entry_price": "event_bar_close",
    "exit_price": "close_of_entry_plus_horizon",
    "non_overlapping_events": True,
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "baseline": "all_bars_long_same_horizon_same_cost",
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "n_perm": 2000,
    "seed": 0,
    "min_samples": 30,
}


def vol_pullback_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_TREND:
        raise ValueError(f"未知 pullback 臂: {arm}")
    return {**_COMMON, "arm": arm, "trend_filter": _ARM_TREND[arm]}


def vol_pullback_spec_hash(arm: str) -> str:
    return spec_hash_of(vol_pullback_spec(arm))


@dataclass(frozen=True, slots=True)
class PullbackObs:
    timestamp: int
    symbol: str
    index: int
    gross: float
    net: float


@dataclass(frozen=True, slots=True)
class PullbackSummary:
    n: int
    event_mean: float
    event_median: float
    event_win_rate: float
    event_ci_low: float
    event_ci_high: float
    lift: float
    lift_ci_low: float
    lift_ci_high: float
    p_value: float
    train_lift: float
    holdout_lift: float


def volume_spike_flags(
    volume: Sequence[float] | np.ndarray,
    *,
    window: int = VOLUME_WINDOW,
    ratio: float = VOLUME_RATIO_MIN,
) -> np.ndarray:
    """`volume[i] >= ratio * mean(volume[i-window .. i-1])`；前 window 根必为 False。"""
    vols = np.asarray(volume, dtype=np.float64)
    n = int(vols.size)
    flags = np.zeros(n, dtype=bool)
    if window <= 0:
        raise ValueError("window 必须为正")
    for idx in range(window, n):
        prior = vols[idx - window : idx]
        mean_prior = float(np.mean(prior))
        if mean_prior > 0.0 and float(vols[idx]) >= ratio * mean_prior:
            flags[idx] = True
    return flags


def pullback_events(
    times: Sequence[int] | np.ndarray,
    opens: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    volumes: Sequence[float] | np.ndarray,
    *,
    symbol: str,
    horizon: int = HORIZON_BARS,
    volume_window: int = VOLUME_WINDOW,
    volume_ratio: float = VOLUME_RATIO_MIN,
    use_uptrend_filter: bool = False,
    ema: Sequence[float] | np.ndarray | None = None,
    cost: float = COST,
) -> list[PullbackObs]:
    stamps = np.asarray(times, dtype=np.int64)
    open_arr = np.asarray(opens, dtype=np.float64)
    close_arr = np.asarray(closes, dtype=np.float64)
    n = int(close_arr.size)
    if not (
        stamps.size == open_arr.size == close_arr.size == np.asarray(volumes).size
    ):
        raise ValueError("times / opens / closes / volumes 长度必须一致")
    flags = volume_spike_flags(volumes, window=volume_window, ratio=volume_ratio)
    ema_arr = None if ema is None else np.asarray(ema, dtype=np.float64)
    if use_uptrend_filter and (ema_arr is None or ema_arr.size != n):
        raise ValueError("use_uptrend_filter=True 时必须提供等长 ema")
    obs: list[PullbackObs] = []
    idx = volume_window
    while idx < n:
        if idx + horizon >= n:
            break
        is_down_bar = float(close_arr[idx]) < float(open_arr[idx])
        if is_down_bar and bool(flags[idx]):
            allowed = True
            if use_uptrend_filter:
                assert ema_arr is not None
                ema_now = float(ema_arr[idx])
                allowed = np.isfinite(ema_now) and float(close_arr[idx]) > ema_now
            if allowed:
                entry = float(close_arr[idx])
                exit_price = float(close_arr[idx + horizon])
                gross = exit_price / entry - 1.0
                obs.append(
                    PullbackObs(
                        timestamp=int(stamps[idx]),
                        symbol=symbol,
                        index=idx,
                        gross=gross,
                        net=gross - cost,
                    )
                )
                idx += horizon
                continue
        idx += 1
    return obs


def baseline_long(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    *,
    horizon: int = HORIZON_BARS,
    cost: float = COST,
) -> tuple[float, int]:
    """窗口内所有根的无条件做多同持有期净收益均值与样本数。"""
    close_arr = np.asarray(closes, dtype=np.float64)
    n = int(close_arr.size)
    if int(np.asarray(times).size) != n:
        raise ValueError("times / closes 长度必须一致")
    if n <= horizon:
        return float("nan"), 0
    entries = close_arr[: n - horizon]
    exits = close_arr[horizon:]
    nets = exits / entries - 1.0 - cost
    return float(np.mean(nets)), int(nets.size)


def analyze_pullback(
    events: Sequence[PullbackObs],
    baseline_mean: float,
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> PullbackSummary:
    if not events:
        raise ValueError("没有事件，无法统计")
    nets = np.asarray([item.net for item in events], dtype=np.float64)
    lifts = nets - baseline_mean
    stamped_net = [(item.timestamp, item.net) for item in events]
    stamped_lift = [(item.timestamp, float(net - baseline_mean)) for item, net in zip(events, nets, strict=True)]
    net_low, net_high = block_bootstrap_ci(
        stamped_net, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    lift_low, lift_high = block_bootstrap_ci(
        stamped_lift, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped_lift, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train_lifts = [
        item.net - baseline_mean for item in events if item.timestamp < split_ts
    ]
    holdout_lifts = [
        item.net - baseline_mean for item in events if item.timestamp >= split_ts
    ]
    return PullbackSummary(
        n=len(events),
        event_mean=float(np.mean(nets)),
        event_median=float(np.median(nets)),
        event_win_rate=float(np.mean(nets > 0.0)),
        event_ci_low=net_low,
        event_ci_high=net_high,
        lift=float(np.mean(lifts)),
        lift_ci_low=lift_low,
        lift_ci_high=lift_high,
        p_value=p_value,
        train_lift=float(np.mean(train_lifts)) if train_lifts else float("nan"),
        holdout_lift=float(np.mean(holdout_lifts)) if holdout_lifts else float("nan"),
    )
