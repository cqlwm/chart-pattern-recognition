"""交易心得 C99 / C56 EMA200 规则验证（纯函数）。

口径见 `.memory/65-preregistration-notes-ema200.md`。不 import 行情与 server。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .notes_claims import DailyObs

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
EMA_PERIOD = 200
COST = 0.0014
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

DAY_SECONDS = 86_400
BAR_4H_SECONDS = 14_400
BAR_5M_SECONDS = 300
BARS_PER_DAY = 288

EMA_ARMS: tuple[str, ...] = (
    "daily_ema200_dual",
    "ema200_break_long",
    "ema200_break_short",
)

_DAILY_SPEC: dict[str, object] = {
    "version": "notes-ema200-v1",
    "family": "notes-ema200",
    "arm": "daily_ema200_dual",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "1d",
    "htf_interval": "4h",
    "ema_period": EMA_PERIOD,
    "ema_seed": "sma",
    "window_start": "2024-01-02T00:00:00+00:00",
    "window_end": "2026-12-17T23:59:59+00:00",
    "entry": "open",
    "exit": "close",
    "signal": "previous_closed_1d_and_4h_close_vs_ema200_agree",
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-01-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "n_perm": 2000,
    "seed": 0,
    "min_samples": 30,
}

_BREAK_BASE: dict[str, object] = {
    "version": "notes-ema200-v1",
    "family": "notes-ema200",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "ema_period": EMA_PERIOD,
    "ema_seed": "sma",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry": "first_bar_open",
    "baseline_exit": "last_bar_close",
    "exit_rule": "first_bar_close_crossing_ema200_against_position",
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 7,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def ema_spec(arm: str) -> dict[str, object]:
    if arm == "daily_ema200_dual":
        return dict(_DAILY_SPEC)
    if arm in ("ema200_break_long", "ema200_break_short"):
        return {**_BREAK_BASE, "arm": arm}
    raise ValueError(f"未知 EMA 臂: {arm}")


def ema_spec_hash(arm: str) -> str:
    return spec_hash_of(ema_spec(arm))


@dataclass(frozen=True, slots=True)
class BreakOutcome:
    treat_net: float
    baseline_net: float
    diff: float
    triggered: bool
    exit_index: int


@dataclass(frozen=True, slots=True)
class BreakObs:
    timestamp: int
    symbol: str
    treat_net: float
    baseline_net: float
    diff: float
    triggered: bool
    exit_index: int


@dataclass(frozen=True, slots=True)
class BreakSummary:
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    mean_base: float
    mean_diff: float
    ci_low_diff: float
    ci_high_diff: float
    p_value: float
    train_mean: float
    holdout_mean: float
    triggered_n: int
    trigger_share: float


def cross_exit_index(
    closes: Sequence[float],
    emas: Sequence[float],
    direction: int,
) -> int | None:
    """首个逆势穿越 EMA 的收盘根索引；`i` 从 1 开始（不能用入场当根）。"""
    for idx in range(1, len(closes)):
        if direction == 1:
            if closes[idx] < emas[idx] and closes[idx - 1] >= emas[idx - 1]:
                return idx
        elif direction == -1:
            if closes[idx] > emas[idx] and closes[idx - 1] <= emas[idx - 1]:
                return idx
        else:
            raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    return None


def break_arm_outcome(
    opens: Sequence[float],
    closes: Sequence[float],
    emas: Sequence[float],
    direction: int,
) -> BreakOutcome:
    if len(opens) != len(closes) or len(closes) != len(emas):
        raise ValueError("opens / closes / emas 长度必须一致")
    if not closes:
        raise ValueError("至少需要一根 K")
    entry = opens[0]
    last = closes[-1]
    idx = cross_exit_index(closes, emas, direction)
    exit_index = len(closes) - 1 if idx is None else idx
    exit_price = closes[exit_index]
    treat_gross = direction * (exit_price / entry - 1.0)
    base_gross = direction * (last / entry - 1.0)
    treat_net = treat_gross - COST
    base_net = base_gross - COST
    return BreakOutcome(
        treat_net=treat_net,
        baseline_net=base_net,
        diff=treat_net - base_net,
        triggered=idx is not None,
        exit_index=exit_index,
    )


def break_series(
    bars: Mapping[int, tuple[float, float, float, float]],
    emas: Mapping[int, float],
    days: Sequence[int],
    direction: int,
    symbol: str = "",
) -> list[BreakObs]:
    obs: list[BreakObs] = []
    for day_start in days:
        opens: list[float] = []
        closes: list[float] = []
        day_emas: list[float] = []
        ok = True
        for idx in range(BARS_PER_DAY):
            ts = day_start + idx * BAR_5M_SECONDS
            bar = bars.get(ts)
            ema = emas.get(ts)
            if bar is None or ema is None or not math.isfinite(ema):
                ok = False
                break
            opens.append(float(bar[0]))
            closes.append(float(bar[3]))
            day_emas.append(float(ema))
        if not ok:
            continue
        outcome = break_arm_outcome(opens, closes, day_emas, direction)
        obs.append(
            BreakObs(
                timestamp=day_start,
                symbol=symbol,
                treat_net=outcome.treat_net,
                baseline_net=outcome.baseline_net,
                diff=outcome.diff,
                triggered=outcome.triggered,
                exit_index=outcome.exit_index,
            )
        )
    return obs


def break_basket(legs: Mapping[str, Sequence[BreakObs]]) -> list[BreakObs]:
    if not all(symbol in legs for symbol in SYMBOLS):
        return []
    by_ts: dict[int, dict[str, BreakObs]] = {}
    for symbol in SYMBOLS:
        for item in legs[symbol]:
            by_ts.setdefault(item.timestamp, {})[symbol] = item
    basket: list[BreakObs] = []
    for ts in sorted(by_ts):
        day_legs = by_ts[ts]
        if len(day_legs) != len(SYMBOLS):
            continue
        treat = float(np.mean([day_legs[s].treat_net for s in SYMBOLS]))
        base = float(np.mean([day_legs[s].baseline_net for s in SYMBOLS]))
        triggered = any(day_legs[s].triggered for s in SYMBOLS)
        basket.append(
            BreakObs(
                timestamp=ts,
                symbol="BASKET",
                treat_net=treat,
                baseline_net=base,
                diff=treat - base,
                triggered=triggered,
                exit_index=-1,
            )
        )
    return basket


def analyze_breaks(
    obs: Sequence[BreakObs],
    *,
    split_ts: int,
    block_seconds: int = 7 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> BreakSummary:
    if not obs:
        raise ValueError("没有观测，无法统计")
    treats = np.asarray([item.treat_net for item in obs], dtype=np.float64)
    bases = np.asarray([item.baseline_net for item in obs], dtype=np.float64)
    diffs = np.asarray([item.diff for item in obs], dtype=np.float64)
    stamped_treat = [(item.timestamp, item.treat_net) for item in obs]
    stamped_diff = [(item.timestamp, item.diff) for item in obs]
    ci_low, ci_high = block_bootstrap_ci(
        stamped_treat, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    diff_low, diff_high = block_bootstrap_ci(
        stamped_diff, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped_diff, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.treat_net for item in obs if item.timestamp < split_ts]
    holdout = [item.treat_net for item in obs if item.timestamp >= split_ts]
    triggered_n = sum(1 for item in obs if item.triggered)
    return BreakSummary(
        n=len(obs),
        mean_net=float(np.mean(treats)),
        median_net=float(np.median(treats)),
        win_rate=float(np.mean(treats > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        mean_base=float(np.mean(bases)),
        mean_diff=float(np.mean(diffs)),
        ci_low_diff=diff_low,
        ci_high_diff=diff_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
        triggered_n=triggered_n,
        trigger_share=float(triggered_n / len(obs)),
    )


def daily_ema_series(
    frames_1d: Mapping[str, pd.DataFrame],
    frames_4h: Mapping[str, pd.DataFrame],
    *,
    window_start: int,
    window_end: int,
) -> dict[str, list[DailyObs]]:
    """双 EMA 方向：前一已收盘 1d 与 4h 同时位于各自 EMA200 同侧才产生信号。

    输入帧：1d 需 `time/open/close/ema`，4h 需 `time/close/ema`；
    EMA 已由调用方用全量历史因果计算，前 199 根为 NaN。
    """
    out: dict[str, list[DailyObs]] = {}
    for symbol, frame_1d in frames_1d.items():
        frame_4h = frames_4h.get(symbol)
        if frame_4h is None:
            out[symbol] = []
            continue
        t1 = np.asarray(frame_1d["time"], dtype=np.int64)
        o1 = np.asarray(frame_1d["open"], dtype=np.float64)
        c1 = np.asarray(frame_1d["close"], dtype=np.float64)
        e1 = np.asarray(frame_1d["ema"], dtype=np.float64)
        daily_map: dict[int, tuple[float, float, float]] = {}
        for idx in range(int(t1.size)):
            daily_map[int(t1[idx])] = (
                float(o1[idx]),
                float(c1[idx]),
                float(e1[idx]),
            )
        t4 = np.asarray(frame_4h["time"], dtype=np.int64)
        c4 = np.asarray(frame_4h["close"], dtype=np.float64)
        e4 = np.asarray(frame_4h["ema"], dtype=np.float64)
        four_h_times = [int(value) for value in t4]
        obs: list[DailyObs] = []
        for idx in range(int(t1.size)):
            ts = int(t1[idx])
            if ts < window_start or ts >= window_end:
                continue
            prev = daily_map.get(ts - DAY_SECONDS)
            if prev is None or not math.isfinite(prev[2]):
                continue
            pos = bisect_right(four_h_times, ts - BAR_4H_SECONDS) - 1
            if pos < 0:
                continue
            ema4 = float(e4[pos])
            close4 = float(c4[pos])
            if not math.isfinite(ema4):
                continue
            day_close = prev[1]
            day_ema = prev[2]
            if day_close > day_ema and close4 > ema4:
                direction = 1
            elif day_close < day_ema and close4 < ema4:
                direction = -1
            else:
                continue
            open_price = float(o1[idx])
            close_price = float(c1[idx])
            if not (math.isfinite(open_price) and math.isfinite(close_price)):
                continue
            gross = direction * (close_price / open_price - 1.0)
            obs.append(
                DailyObs(
                    timestamp=ts,
                    symbol=symbol,
                    direction=direction,
                    gross=gross,
                    net=gross - COST,
                )
            )
        out[symbol] = obs
    return out
