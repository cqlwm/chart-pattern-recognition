"""交易心得 C63 频繁交易与手续费（纯函数）。

口径见 `.memory/72-preregistration-notes-trade-frequency.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .notes_bracket import COST, Trade

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
FREQUENT_HORIZON_BARS = 6
SPARSE_HORIZON_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
DAY_SECONDS = 86_400

_SPEC: dict[str, object] = {
    "version": "notes-trade-frequency-v1",
    "family": "notes-trade-frequency",
    "arm": "sparse_24h_minus_frequent_30m_daily_pnl",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "signal": "alpha_trend_is_breakout",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "frequent_horizon_bars": FREQUENT_HORIZON_BARS,
    "sparse_horizon_bars": SPARSE_HORIZON_BARS,
    "entry_price": "signal_bar_close",
    "exit_price": "close_at_entry_plus_horizon",
    "sample_unit": "symbol_day_sum_net_1unit_per_trade",
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def trade_frequency_spec() -> dict[str, object]:
    return dict(_SPEC)


def trade_frequency_spec_hash() -> str:
    return spec_hash_of(trade_frequency_spec())


@dataclass(frozen=True, slots=True)
class FrequencySummary:
    n: int
    mean_diff: float
    median_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float


@dataclass(frozen=True, slots=True)
class HorizonSummary:
    n_trades: int
    trades_per_symbol_day: float
    per_trade_gross_mean: float
    gross_ci_low: float
    gross_ci_high: float
    per_trade_net_mean: float
    net_ci_low: float
    net_ci_high: float
    daily_gross_mean: float
    daily_net_mean: float
    active_day_share: float
    total_symbol_days: int


def _gross(trade: Trade) -> float:
    return trade.direction * (trade.exit_price / trade.entry_price - 1.0)


def simulate_fixed_horizon(
    times: Sequence[int] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    is_breakout: Sequence[bool] | np.ndarray,
    trend: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    horizon: int,
    cost: float = COST,
) -> tuple[list[Trade], int]:
    stamps = np.asarray(times, dtype=np.int64)
    prices = np.asarray(closes, dtype=np.float64)
    flags = np.asarray(is_breakout, dtype=bool)
    trends = np.asarray(trend, dtype=np.int64)
    n = int(prices.size)
    if not (stamps.size == flags.size == trends.size == n):
        raise ValueError("times / closes / is_breakout / trend 长度必须一致")
    if horizon <= 0:
        raise ValueError("horizon 必须为正")
    trades: list[Trade] = []
    unresolved = 0
    idx = 0
    while idx < n:
        if not (bool(flags[idx]) and int(trends[idx]) != 0):
            idx += 1
            continue
        if idx + horizon >= n:
            unresolved += 1
            break
        direction = 1 if int(trends[idx]) > 0 else -1
        entry = float(prices[idx])
        exit_price = float(prices[idx + horizon])
        gross = direction * (exit_price / entry - 1.0)
        trades.append(
            Trade(
                symbol=symbol,
                entry_time=int(stamps[idx]),
                exit_time=int(stamps[idx + horizon]),
                direction=direction,
                entry_price=entry,
                exit_price=exit_price,
                net_return=gross - cost,
                exit_reason="horizon",
                bars_held=horizon,
            )
        )
        idx = idx + horizon + 1
    return trades, unresolved


def daily_pnl(
    trades: Sequence[Trade], day_starts: Sequence[int], symbol: str
) -> list[float]:
    sums: dict[int, float] = {}
    for item in trades:
        if item.symbol != symbol:
            continue
        day = (item.entry_time // DAY_SECONDS) * DAY_SECONDS
        sums[day] = sums.get(day, 0.0) + item.net_return
    return [sums.get(day, 0.0) for day in day_starts]


def daily_diff_rows(
    frequent_trades: Sequence[Trade],
    sparse_trades: Sequence[Trade],
    day_map: Mapping[str, Sequence[int]],
) -> list[tuple[str, int, float]]:
    rows: list[tuple[str, int, float]] = []
    for symbol, days in day_map.items():
        freq = daily_pnl(frequent_trades, days, symbol)
        sparse = daily_pnl(sparse_trades, days, symbol)
        for day, slow, fast in zip(days, sparse, freq, strict=True):
            rows.append((symbol, int(day), float(slow - fast)))
    return rows


def analyze_frequency(
    frequent_trades: Sequence[Trade],
    sparse_trades: Sequence[Trade],
    day_map: Mapping[str, Sequence[int]],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> FrequencySummary:
    rows = daily_diff_rows(frequent_trades, sparse_trades, day_map)
    if not rows:
        raise ValueError("没有 symbol-day 观测，无法统计")
    values = np.asarray([row[2] for row in rows], dtype=np.float64)
    stamped = [(row[1], row[2]) for row in rows]
    ci_low, ci_high = block_bootstrap_ci(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    p_value = block_bootstrap_p(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    train = [row[2] for row in rows if row[1] < split_ts]
    holdout = [row[2] for row in rows if row[1] >= split_ts]
    return FrequencySummary(
        n=len(rows),
        mean_diff=float(np.mean(values)),
        median_diff=float(np.median(values)),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        train_mean=float(np.mean(train)) if train else float("nan"),
        holdout_mean=float(np.mean(holdout)) if holdout else float("nan"),
    )


def summarize_horizon(
    trades: Sequence[Trade],
    day_map: Mapping[str, Sequence[int]],
    *,
    split_ts: int,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> HorizonSummary:
    total_symbol_days = sum(len(days) for days in day_map.values())
    active: set[tuple[str, int]] = set()
    daily_net_total = 0.0
    daily_gross_total = 0.0
    for item in trades:
        day = (item.entry_time // DAY_SECONDS) * DAY_SECONDS
        active.add((item.symbol, day))
        daily_net_total += item.net_return
        daily_gross_total += _gross(item)
    grosses = np.asarray([_gross(item) for item in trades], dtype=np.float64)
    nets = np.asarray([item.net_return for item in trades], dtype=np.float64)
    if not trades:
        return HorizonSummary(
            n_trades=0,
            trades_per_symbol_day=0.0,
            per_trade_gross_mean=float("nan"),
            gross_ci_low=float("nan"),
            gross_ci_high=float("nan"),
            per_trade_net_mean=float("nan"),
            net_ci_low=float("nan"),
            net_ci_high=float("nan"),
            daily_gross_mean=0.0,
            daily_net_mean=0.0,
            active_day_share=0.0,
            total_symbol_days=total_symbol_days,
        )
    g_low, g_high = block_bootstrap_ci(
        [(item.entry_time, _gross(item)) for item in trades],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    n_low, n_high = block_bootstrap_ci(
        [(item.entry_time, item.net_return) for item in trades],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    return HorizonSummary(
        n_trades=len(trades),
        trades_per_symbol_day=(
            len(trades) / total_symbol_days if total_symbol_days else 0.0
        ),
        per_trade_gross_mean=float(np.mean(grosses)),
        gross_ci_low=g_low,
        gross_ci_high=g_high,
        per_trade_net_mean=float(np.mean(nets)),
        net_ci_low=n_low,
        net_ci_high=n_high,
        daily_gross_mean=(
            daily_gross_total / total_symbol_days if total_symbol_days else 0.0
        ),
        daily_net_mean=(
            daily_net_total / total_symbol_days if total_symbol_days else 0.0
        ),
        active_day_share=len(active) / total_symbol_days if total_symbol_days else 0.0,
        total_symbol_days=total_symbol_days,
    )
