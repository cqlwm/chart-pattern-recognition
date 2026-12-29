"""交易心得 C23 多头趋势下跟踪止盈 vs 固定止盈（evaluation/notes_trailing_tp.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_trailing_tp import (
    DayObs,
    PairOutcome,
    analyze_trailing,
    simulate_pair,
    trailing_tp_spec_hash,
)


def test_spec_hash_stable() -> None:
    assert trailing_tp_spec_hash() == "f7c4875fe148e047"


def _pair(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    *,
    atr: float = 2.0,
    max_hold: int = 3,
) -> PairOutcome:
    return simulate_pair(
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        0,
        atr,
        max_hold_bars=max_hold,
        cost=0.0014,
    )


def test_fixed_tp_hits_before_trailing_exit() -> None:
    # entry=100, ATR=2 → SL=98, fixed TP=104, trail dist=2
    highs = [100.0, 105.0, 105.0, 105.0]
    lows = [100.0, 100.0, 101.0, 101.0]
    closes = [100.0, 104.0, 101.0, 101.0]
    out = _pair(highs, lows, closes, max_hold=3)
    assert out.fixed_reason == "tp"
    assert math.isclose(out.fixed_net, 0.04 - 0.0014)
    assert out.trail_reason == "trail"
    assert math.isclose(out.trail_net, 0.03 - 0.0014)  # bar2 stop=105-2=103
    assert math.isclose(out.diff, -0.01)


def test_trailing_lets_winner_run_past_fixed_target() -> None:
    highs = [100.0, 105.0, 110.0, 110.0]
    lows = [100.0, 100.0, 104.0, 108.0]
    closes = [100.0, 104.5, 109.0, 108.5]
    out = _pair(highs, lows, closes, max_hold=3)
    assert out.fixed_reason == "tp"
    assert math.isclose(out.fixed_net, 0.04 - 0.0014)
    # bar3 止损=max(98, running_max 110 - 2)=108 → 8%
    assert out.trail_reason == "trail"
    assert math.isclose(out.trail_net, 0.08 - 0.0014)
    assert math.isclose(out.diff, 0.04)


def test_both_time_stop_when_neither_hits() -> None:
    highs = [100.0, 100.5, 100.5, 100.5]
    lows = [100.0, 99.5, 99.5, 99.5]
    closes = [100.0, 100.0, 100.0, 100.0]
    out = _pair(highs, lows, closes, max_hold=3)
    assert out.fixed_reason == "time" and out.trail_reason == "time"
    assert math.isclose(out.fixed_net, -0.0014)
    assert math.isclose(out.trail_net, -0.0014)
    assert math.isclose(out.diff, 0.0)


def test_initial_stop_same_for_both_when_price_drops_immediately() -> None:
    highs = [100.0, 99.0, 99.0, 99.0]
    lows = [100.0, 97.5, 97.5, 97.5]
    closes = [100.0, 98.0, 98.0, 98.0]
    out = _pair(highs, lows, closes, max_hold=3)
    assert out.fixed_reason == "sl" and out.trail_reason == "trail"
    assert math.isclose(out.fixed_net, -0.02 - 0.0014)
    assert math.isclose(out.trail_net, -0.02 - 0.0014)
    assert math.isclose(out.diff, 0.0)


def test_same_bar_fixed_stop_first() -> None:
    highs = [100.0, 105.0, 100.0, 100.0]
    lows = [100.0, 97.0, 100.0, 100.0]
    closes = [100.0, 100.0, 100.0, 100.0]
    out = _pair(highs, lows, closes, max_hold=3)
    assert out.fixed_reason == "sl"
    assert math.isclose(out.fixed_net, -0.02 - 0.0014)


def test_analyze_trailing_stats() -> None:
    days = [DayObs(1_736_467_200 + i * 86_400, "BTCUSDT", 0.01, 0.02, 0.01, 1) for i in range(40)]
    summary = analyze_trailing(days, split_ts=1_736_467_200 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.01)
    assert math.isclose(summary.mean_fixed, 0.01)
    assert math.isclose(summary.mean_trail, 0.02)
    assert summary.ci_low > 0 and summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.01)
    assert math.isclose(summary.holdout_mean, 0.01)
