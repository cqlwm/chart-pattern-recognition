"""交易心得 C63 交易频率与净收益（evaluation/notes_trade_frequency.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_trade_frequency import (
    Trade,
    analyze_frequency,
    daily_pnl,
    simulate_fixed_horizon,
    summarize_horizon,
    trade_frequency_spec_hash,
)

_T0 = 1_736_467_200
_DAY = 86_400
_STEP = 300


def test_spec_hash_stable() -> None:
    assert trade_frequency_spec_hash() == "19d970ca72aa340e"


def test_simulate_fixed_horizon_entry_exit_and_single_position() -> None:
    times = _T0 + np.arange(5, dtype=np.int64) * _STEP
    closes = np.asarray([100.0, 101.0, 102.0, 103.0, 104.0], dtype=np.float64)
    flags = np.asarray([True, True, False, False, False])
    trend = np.ones(5, dtype=np.int64)
    trades, unresolved = simulate_fixed_horizon(
        times, closes, flags, trend, symbol="BTCUSDT", horizon=2
    )
    assert unresolved == 0
    assert len(trades) == 1, "bar1 的突破在持仓中被忽略"
    trade = trades[0]
    assert trade.entry_time == _T0
    assert trade.exit_time == _T0 + 2 * _STEP
    assert trade.bars_held == 2
    gross = trade.direction * (trade.exit_price / trade.entry_price - 1.0)
    assert math.isclose(gross, 0.02)
    assert math.isclose(trade.net_return, 0.02 - 0.0014)


def test_simulate_fixed_horizon_counts_unresolved_at_tail() -> None:
    times = _T0 + np.arange(3, dtype=np.int64) * _STEP
    closes = np.asarray([100.0, 101.0, 102.0], dtype=np.float64)
    flags = np.asarray([False, False, True])
    trades, unresolved = simulate_fixed_horizon(
        times, closes, flags, np.ones(3, dtype=np.int64), symbol="BTCUSDT", horizon=2
    )
    assert trades == [] and unresolved == 1


def test_daily_pnl_sums_by_entry_day_and_fills_zero() -> None:
    day0 = _T0
    day1 = _T0 + _DAY
    trades = [
        Trade("BTCUSDT", day0 + 300, day0 + 900, 1, 100.0, 101.0, 0.0086, "horizon", 2),
        Trade("BTCUSDT", day0 + 1200, day0 + 1800, 1, 100.0, 99.0, -0.0114, "horizon", 2),
        Trade("BTCUSDT", day1 + 300, day1 + 900, 1, 100.0, 102.0, 0.0186, "horizon", 2),
    ]
    rows = daily_pnl(trades, [day0, day1, day1 + _DAY], "BTCUSDT")
    assert len(rows) == 3
    assert math.isclose(rows[0], 0.0086 - 0.0114)
    assert math.isclose(rows[1], 0.0186)
    assert rows[2] == 0.0


def _mk_trades(
    days: list[int], symbol: str, net: float
) -> list[Trade]:
    return [
        Trade(
            symbol=symbol,
            entry_time=day + 300,
            exit_time=day + 1800,
            direction=1,
            entry_price=100.0,
            exit_price=100.0 * (1.0 + net + 0.0014),
            net_return=net,
            exit_reason="horizon",
            bars_held=2,
        )
        for day in days
    ]


def test_analyze_frequency_paired_daily_diff() -> None:
    days = [_T0 + i * _DAY for i in range(40)]
    frequent = _mk_trades(days, "BTCUSDT", -0.001)
    sparse = _mk_trades(days, "BTCUSDT", 0.004)
    summary = analyze_frequency(
        frequent,
        sparse,
        {"BTCUSDT": days},
        split_ts=_T0 + 28 * _DAY,
        n_boot=200,
        seed=0,
    )
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.005)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.005)
    assert math.isclose(summary.holdout_mean, 0.005)


def test_summarize_horizon_metrics() -> None:
    days = [_T0 + i * _DAY for i in range(10)]
    trades = _mk_trades(days[:5], "BTCUSDT", 0.01)
    summary = summarize_horizon(trades, {"BTCUSDT": days}, split_ts=_T0 + 7 * _DAY, n_boot=100)
    assert summary.n_trades == 5
    assert math.isclose(summary.trades_per_symbol_day, 5 / 10)
    assert math.isclose(summary.per_trade_net_mean, 0.01)
    assert math.isclose(summary.per_trade_gross_mean, 0.01 + 0.0014)
    assert math.isclose(summary.daily_net_mean, 5 * 0.01 / 10)
    assert summary.active_day_share == 0.5
