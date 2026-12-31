"""交易心得 C90 盈亏比 5:1 + 单笔 1% 风险（纯函数）。

口径见 `.memory/74-preregistration-notes-rr-bracket.md`。不 import 行情与 server。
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
ATR_PERIOD = 14
RISK_ATR = 1.0
TARGET_R = 5.0
TIME_STOP_BARS = 288
RISK_PER_TRADE = 0.01
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
DAY_SECONDS = 86_400

_SPEC: dict[str, object] = {
    "version": "notes-rr-bracket-v1",
    "family": "notes-rr-bracket",
    "arm": "rr5_atr_bracket_1pct_risk",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_signal": "alpha_trend_is_breakout",
    "entry_price": "signal_bar_close",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "atr_period": ATR_PERIOD,
    "risk_atr": RISK_ATR,
    "target_r": TARGET_R,
    "time_stop_bars": TIME_STOP_BARS,
    "same_bar_rule": "stop_first",
    "single_position": True,
    "risk_per_trade": RISK_PER_TRADE,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def rr_bracket_spec() -> dict[str, object]:
    return dict(_SPEC)


def rr_bracket_spec_hash() -> str:
    return spec_hash_of(rr_bracket_spec())


@dataclass(frozen=True, slots=True)
class RRTrade:
    symbol: str
    entry_time: int
    exit_time: int
    direction: int
    entry_price: float
    exit_price: float
    atr_at_entry: float
    risk_pct: float
    cost_r: float
    r_gross: float
    r_net: float
    exit_reason: str
    bars_held: int


@dataclass(frozen=True, slots=True)
class RRSummary:
    n: int
    mean_r: float
    median_r: float
    win_rate: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def simulate_rr_bracket(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    times: Sequence[int] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    atr: Sequence[float] | np.ndarray,
    *,
    symbol: str,
    risk_atr: float = RISK_ATR,
    target_r: float = TARGET_R,
    time_stop_bars: int = TIME_STOP_BARS,
    cost: float = COST,
) -> tuple[list[RRTrade], int]:
    highs = np.asarray(high, dtype=np.float64)
    lows = np.asarray(low, dtype=np.float64)
    closes = np.asarray(close, dtype=np.float64)
    stamps = np.asarray(times, dtype=np.int64)
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    atrs = np.asarray(atr, dtype=np.float64)
    n = int(closes.size)
    if not (
        highs.size == lows.size == closes.size == stamps.size == flags.size
        == trends.size == atrs.size
    ):
        raise ValueError("输入数组长度必须一致")
    trades: list[RRTrade] = []
    unresolved = 0
    idx = 0
    while idx < n:
        if not (bool(flags[idx]) and int(trends[idx]) != 0):
            idx += 1
            continue
        atr_now = float(atrs[idx])
        if not (np.isfinite(atr_now) and atr_now > 0.0):
            idx += 1
            continue
        direction = 1 if int(trends[idx]) > 0 else -1
        entry = float(closes[idx])
        entry_idx = idx
        stop_dist = risk_atr * atr_now
        target_dist = target_r * atr_now
        stop_price = entry - direction * stop_dist
        target_price = entry + direction * target_dist
        exit_found = False
        cursor = idx + 1
        while cursor < n:
            bars_held = cursor - entry_idx
            exit_price: float | None = None
            reason = ""
            if direction == 1:
                if float(lows[cursor]) <= stop_price:
                    exit_price, reason = stop_price, "sl"
                elif float(highs[cursor]) >= target_price:
                    exit_price, reason = target_price, "tp"
            else:
                if float(highs[cursor]) >= stop_price:
                    exit_price, reason = stop_price, "sl"
                elif float(lows[cursor]) <= target_price:
                    exit_price, reason = target_price, "tp"
            if exit_price is None and bars_held >= time_stop_bars:
                exit_price, reason = float(closes[cursor]), "time"
            if exit_price is not None:
                r_gross = direction * (exit_price - entry) / atr_now
                cost_r = entry * cost / atr_now
                trades.append(
                    RRTrade(
                        symbol=symbol,
                        entry_time=int(stamps[entry_idx]),
                        exit_time=int(stamps[cursor]),
                        direction=direction,
                        entry_price=entry,
                        exit_price=exit_price,
                        atr_at_entry=atr_now,
                        risk_pct=stop_dist / entry,
                        cost_r=cost_r,
                        r_gross=r_gross,
                        r_net=r_gross - cost_r,
                        exit_reason=reason,
                        bars_held=bars_held,
                    )
                )
                idx = cursor + 1
                exit_found = True
                break
            cursor += 1
        if not exit_found:
            unresolved += 1
            break
    return trades, unresolved


def analyze_rr(
    trades: Sequence[RRTrade],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> RRSummary:
    if not trades:
        raise ValueError("没有已平仓交易，无法统计")
    net_r = np.asarray([item.r_net for item in trades], dtype=np.float64)
    stamped = [(item.entry_time, item.r_net) for item in trades]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.r_net for item in trades if item.entry_time < split_ts]
    holdout = [item.r_net for item in trades if item.entry_time >= split_ts]
    return RRSummary(
        n=len(trades),
        mean_r=float(np.mean(net_r)),
        median_r=float(np.median(net_r)),
        win_rate=float(np.mean(net_r > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )


def exit_reason_counts(trades: Sequence[RRTrade]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in trades:
        counts[item.exit_reason] = counts.get(item.exit_reason, 0) + 1
    return counts


def equity_stats(
    trades: Sequence[RRTrade], risk_fraction: float = RISK_PER_TRADE
) -> tuple[float, float]:
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for item in trades:
        equity *= max(0.0, 1.0 + risk_fraction * item.r_net)
        peak = max(peak, equity)
        if peak > 0.0:
            max_drawdown = max(max_drawdown, 1.0 - equity / peak)
    return equity, max_drawdown
