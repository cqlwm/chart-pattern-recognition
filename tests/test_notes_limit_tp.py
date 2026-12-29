"""交易心得 C34 限价止盈 vs 收盘确认止盈（evaluation/notes_limit_tp.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_limit_tp import (
    aggregate_days,
    analyze_limit_tp,
    limit_tp_spec_hash,
    pair_outcome,
    reason_counts,
    simulate_all_pairs,
)

_COST = 0.0014
_T0 = 1_736_467_200


def _pair(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    *,
    direction: int = 1,
    entry_idx: int = 0,
    time_stop_bars: int = 3,
):
    return pair_outcome(
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        entry_idx,
        direction,
        time_stop_bars=time_stop_bars,
        cost=_COST,
    )


def test_limit_tp_spec_hash_stable() -> None:
    assert limit_tp_spec_hash() == "97abe4dfe03e5c76"


def test_limit_fills_on_wick_while_close_arm_waits_for_sl() -> None:
    # 入场 100；bar1 high=103.5 触 TP 但 close=100.5 未越过；bar2 low=96.5 触 SL
    highs = [100.0, 103.5, 100.5, 100.5]
    lows = [100.0, 99.0, 96.5, 100.0]
    closes = [100.0, 100.5, 98.0, 100.0]
    out = _pair(highs, lows, closes, time_stop_bars=3)
    assert out.limit_reason == "tp"
    assert math.isclose(out.limit_net, 0.03 - _COST)
    assert out.close_reason == "sl"
    assert math.isclose(out.close_net, -0.03 - _COST)
    assert math.isclose(out.diff, 0.06)


def test_close_arm_fills_beyond_tp_at_close_price() -> None:
    # bar1 收在 103.5（越过 TP 3%），close 臂按 103.5 成交，限价臂只拿 103
    highs = [100.0, 104.0, 100.0, 100.0]
    lows = [100.0, 99.0, 99.0, 99.0]
    closes = [100.0, 103.5, 100.0, 100.0]
    out = _pair(highs, lows, closes, time_stop_bars=3)
    assert out.limit_reason == "tp" and out.close_reason == "tp"
    assert math.isclose(out.limit_net, 0.03 - _COST)
    assert math.isclose(out.close_net, 0.035 - _COST)
    assert math.isclose(out.diff, -0.005)


def test_same_bar_stop_first_in_both_arms() -> None:
    highs = [100.0, 104.0, 100.0, 100.0]
    lows = [100.0, 96.0, 100.0, 100.0]
    closes = [100.0, 100.0, 100.0, 100.0]
    out = _pair(highs, lows, closes, time_stop_bars=3)
    assert out.limit_reason == "sl" and out.close_reason == "sl"
    assert math.isclose(out.limit_net, -0.03 - _COST)
    assert math.isclose(out.diff, 0.0)


def test_short_side_wick_and_close_confirmation() -> None:
    highs = [100.0, 100.5, 103.5, 100.0]
    lows = [100.0, 96.5, 99.0, 99.0]
    closes = [100.0, 99.0, 103.0, 100.0]
    out = _pair(highs, lows, closes, direction=-1, time_stop_bars=3)
    assert out.limit_reason == "tp"
    assert math.isclose(out.limit_net, 0.03 - _COST)
    # close 臂：bar1 close 99 未到 97；bar2 close 103 越过止损 103 → 止损
    assert out.close_reason == "sl"
    assert math.isclose(out.close_net, -0.03 - _COST)


def test_time_stop_when_neither_level_hit() -> None:
    highs = [100.0, 100.5, 100.5, 100.5]
    lows = [100.0, 99.5, 99.5, 99.5]
    closes = [100.0, 100.0, 100.2, 100.1]
    out = _pair(highs, lows, closes, time_stop_bars=3)
    assert out.limit_reason == "time" and out.close_reason == "time"
    assert math.isclose(out.limit_net, 0.001 - _COST)
    assert math.isclose(out.close_net, 0.001 - _COST)


def test_simulate_all_pairs_requires_full_horizon() -> None:
    n = 50
    highs = np.full(n, 100.5)
    lows = np.full(n, 99.5)
    closes = np.full(n, 100.0)
    flags = np.zeros(n, dtype=bool)
    flags[10] = True  # 10 + 288 >= 50 → 不可用
    times = _T0 + np.arange(n, dtype=np.int64) * 300
    pairs = simulate_all_pairs(
        times,
        highs,
        lows,
        closes,
        flags,
        np.ones(n, dtype=np.int64),
        symbol="BTCUSDT",
        time_stop_bars=288,
        cost=_COST,
    )
    assert pairs == []

    # 足以覆盖 horizon 时产生一条事件
    n2 = 300
    highs2 = np.full(n2, 100.5)
    lows2 = np.full(n2, 99.5)
    closes2 = np.full(n2, 100.0)
    flags2 = np.zeros(n2, dtype=bool)
    flags2[10] = True
    times2 = _T0 + np.arange(n2, dtype=np.int64) * 300
    pairs2 = simulate_all_pairs(
        times2,
        highs2,
        lows2,
        closes2,
        flags2,
        np.ones(n2, dtype=np.int64),
        symbol="BTCUSDT",
        time_stop_bars=288,
        cost=_COST,
    )
    assert len(pairs2) == 1
    assert pairs2[0].limit_reason == "time"


def test_aggregate_days_and_reason_counts() -> None:
    from chart_pattern_recognition.evaluation.notes_limit_tp import SignalPair

    pairs = [
        SignalPair(_T0 + 300, "BTCUSDT", 0.01, 0.005, 0.005, "tp", "time"),
        SignalPair(_T0 + 600, "BTCUSDT", -0.02, 0.0, -0.02, "sl", "time"),
        SignalPair(_T0 + 86_400 + 300, "BTCUSDT", 0.01, 0.01, 0.0, "tp", "tp"),
        SignalPair(_T0 + 300, "ETHUSDT", 0.02, 0.01, 0.01, "tp", "time"),
    ]
    days = aggregate_days(pairs)
    assert len(days) == 3
    btc_day0 = next(item for item in days if item.symbol == "BTCUSDT")
    assert btc_day0.n_signals == 2
    assert math.isclose(btc_day0.diff_mean, (0.005 - 0.02) / 2)
    assert math.isclose(btc_day0.limit_mean, (0.01 - 0.02) / 2)
    assert reason_counts(pairs, "limit") == {"tp": 3, "sl": 1}
    assert reason_counts(pairs, "close") == {"time": 3, "tp": 1}


def test_analyze_limit_tp_stats() -> None:
    from chart_pattern_recognition.evaluation.notes_limit_tp import DayObs

    days = [
        DayObs(
            timestamp=_T0 + i * 86_400,
            symbol="BTCUSDT",
            limit_mean=0.01,
            close_mean=0.005,
            diff_mean=0.005,
            n_signals=2,
        )
        for i in range(40)
    ]
    summary = analyze_limit_tp(days, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.005)
    assert math.isclose(summary.mean_limit, 0.01)
    assert math.isclose(summary.mean_close, 0.005)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.005)
    assert math.isclose(summary.holdout_mean, 0.005)
