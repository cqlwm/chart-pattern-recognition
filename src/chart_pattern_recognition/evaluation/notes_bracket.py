"""交易心得 C74 / C75 3% 括号 + 24h 时间屏障（纯函数）。

口径见 `.memory/66-preregistration-notes-bracket.md`。不 import 行情与 server。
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

TP_PCT = 0.03
SL_PCT = 0.03
TIME_STOP_BARS = 288
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0

DAY_SECONDS = 86_400

BRACKET_ARMS: tuple[str, ...] = (
    "bracket_3_3_24h",
    "bracket_3_3_no_timeout",
    "time_24h_only",
)

_COMMON: dict[str, object] = {
    "version": "notes-bracket-v1",
    "family": "notes-bracket",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry_signal": "alpha_trend_is_breakout",
    "entry_price": "signal_bar_close",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "tp_pct": TP_PCT,
    "sl_pct": SL_PCT,
    "time_stop_bars": TIME_STOP_BARS,
    "same_bar_rule": "stop_first",
    "single_position": True,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}

_ARM_FLAGS: dict[str, tuple[bool, bool]] = {
    "bracket_3_3_24h": (True, True),
    "bracket_3_3_no_timeout": (True, False),
    "time_24h_only": (False, True),
}


def bracket_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_FLAGS:
        raise ValueError(f"未知 bracket 臂: {arm}")
    use_bracket, use_time_stop = _ARM_FLAGS[arm]
    return {
        **_COMMON,
        "arm": arm,
        "use_bracket": use_bracket,
        "use_time_stop": use_time_stop,
    }


def bracket_spec_hash(arm: str) -> str:
    return spec_hash_of(bracket_spec(arm))


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    entry_time: int
    exit_time: int
    direction: int
    entry_price: float
    exit_price: float
    net_return: float
    exit_reason: str
    bars_held: int


@dataclass(frozen=True, slots=True)
class TradeSummary:
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


def simulate_bracket(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    times: Sequence[int] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    use_bracket: bool,
    use_time_stop: bool,
    tp_pct: float = TP_PCT,
    sl_pct: float = SL_PCT,
    time_stop_bars: int = TIME_STOP_BARS,
    cost: float = COST,
) -> tuple[list[Trade], int]:
    """单品种单仓模拟；返回 (已平仓交易, 未平仓笔数)。"""
    highs = np.asarray(high, dtype=np.float64)
    lows = np.asarray(low, dtype=np.float64)
    closes = np.asarray(close, dtype=np.float64)
    stamps = np.asarray(times, dtype=np.int64)
    breakouts = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(closes.size)
    trades: list[Trade] = []
    unresolved = 0
    idx = 0
    while idx < n:
        if not (bool(breakouts[idx]) and int(trends[idx]) != 0):
            idx += 1
            continue
        direction = 1 if int(trends[idx]) > 0 else -1
        entry_price = float(closes[idx])
        entry_idx = idx
        exit_found = False
        cursor = idx + 1
        while cursor < n:
            bars_held = cursor - entry_idx
            exit_price: float | None = None
            reason = ""
            if use_bracket:
                if direction == 1:
                    stop = entry_price * (1.0 - sl_pct)
                    target = entry_price * (1.0 + tp_pct)
                    hit_stop = float(lows[cursor]) <= stop
                    hit_target = float(highs[cursor]) >= target
                    if hit_stop:
                        exit_price, reason = stop, "sl"
                    elif hit_target:
                        exit_price, reason = target, "tp"
                else:
                    stop = entry_price * (1.0 + sl_pct)
                    target = entry_price * (1.0 - tp_pct)
                    hit_stop = float(highs[cursor]) >= stop
                    hit_target = float(lows[cursor]) <= target
                    if hit_stop:
                        exit_price, reason = stop, "sl"
                    elif hit_target:
                        exit_price, reason = target, "tp"
            if exit_price is None and use_time_stop and bars_held >= time_stop_bars:
                exit_price, reason = float(closes[cursor]), "time"
            if exit_price is not None:
                gross = direction * (exit_price / entry_price - 1.0)
                trades.append(
                    Trade(
                        symbol=symbol,
                        entry_time=int(stamps[entry_idx]),
                        exit_time=int(stamps[cursor]),
                        direction=direction,
                        entry_price=entry_price,
                        exit_price=exit_price,
                        net_return=gross - cost,
                        exit_reason=reason,
                        bars_held=bars_held,
                    )
                )
                idx = cursor + 1  # 出场当根不立即重新入场
                exit_found = True
                break
            cursor += 1
        if not exit_found:
            unresolved += 1
            break
    return trades, unresolved


def analyze_trades(
    trades: Sequence[Trade],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> TradeSummary:
    if not trades:
        raise ValueError("没有已平仓交易，无法统计")
    nets = np.asarray([item.net_return for item in trades], dtype=np.float64)
    stamped = [(item.entry_time, item.net_return) for item in trades]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [item.net_return for item in trades if item.entry_time < split_ts]
    holdout = [item.net_return for item in trades if item.entry_time >= split_ts]
    return TradeSummary(
        n=len(trades),
        mean_net=float(np.mean(nets)),
        median_net=float(np.median(nets)),
        win_rate=float(np.mean(nets > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )


def exit_reason_counts(trades: Sequence[Trade]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in trades:
        counts[item.exit_reason] = counts.get(item.exit_reason, 0) + 1
    return counts
