"""交易心得 C70 / C92 日线波动率定日内边界单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_bracket import (
    analyze_trades,
    exit_reason_counts,
)
from chart_pattern_recognition.evaluation.notes_vol_range import (
    c70_rate,
    daily_ratio_features,
    simulate_dynamic_bracket,
    vol_range_spec_hash,
)

_T0 = 1_736_467_200  # 2025-01-11 00:00 UTC
_DAY = 86_400
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert vol_range_spec_hash("fixed_3_3") == "3da55ccfdf6e2020"
    assert vol_range_spec_hash("vol_rule_c70") == "33e115d6b8c4ce68"
    assert vol_range_spec_hash("atr_rule_c92") == "44371a1e5cab89c6"


def test_c70_rate_contraction_and_fallback() -> None:
    assert math.isclose(c70_rate(0.02, 0.03), 0.01), "振幅收缩 → 取昨日振幅的 50%"
    assert math.isclose(c70_rate(0.04, 0.03), 0.03), "未收缩 → 回落到 3%"
    assert math.isclose(c70_rate(0.03, 0.03), 0.03), "持平不算衰竭"


def test_daily_ratio_features_range_and_atr_warmup() -> None:
    n = 20
    high = np.full(n, 102.0)
    low = np.full(n, 100.0)
    close = np.full(n, 101.0)
    range_pct, atr_pct = daily_ratio_features(high, low, close, period=14)
    assert math.isclose(float(range_pct[0]), 2.0 / 101.0)
    assert np.isnan(atr_pct[13]), "ATR 前 14 根为 NaN（index 0..13）"
    assert math.isfinite(float(atr_pct[14]))
    assert math.isclose(float(atr_pct[14]), 2.0 / 101.0, rel_tol=1e-9)


def test_dynamic_bracket_uses_rate_of_entry_day() -> None:
    # 入场日 T0 的 rate=1%：bar1 high=101.5 触 101 → tp 成交
    highs = np.asarray([100.0, 101.5, 100.0, 100.0], dtype=np.float64)
    lows = np.asarray([100.0, 99.5, 99.5, 99.5], dtype=np.float64)
    closes = np.asarray([100.0, 100.5, 100.0, 100.0], dtype=np.float64)
    times = _T0 + np.arange(4, dtype=np.int64) * _STEP
    flags = np.asarray([True, False, False, False])
    trend = np.asarray([1, 1, 1, 1], dtype=np.int64)
    rates = {_T0: (0.01, 0.01)}
    trades, unresolved = simulate_dynamic_bracket(
        highs, lows, closes, times, flags, trend, rates, symbol="BTCUSDT", time_stop_bars=288
    )
    assert unresolved == 0 and len(trades) == 1
    assert trades[0].exit_reason == "tp"
    assert math.isclose(trades[0].net_return, 0.01 - 0.0014)
    assert trades[0].bars_held == 1


def test_dynamic_bracket_skips_signal_when_day_rate_missing_or_invalid() -> None:
    highs = np.asarray([100.0, 101.0, 100.0], dtype=np.float64)
    lows = np.asarray([100.0, 99.0, 99.0], dtype=np.float64)
    closes = np.asarray([100.0, 100.0, 100.0], dtype=np.float64)
    times = _T0 + np.arange(3, dtype=np.int64) * _STEP
    flags = np.asarray([True, False, False])
    trend = np.asarray([1, 1, 1], dtype=np.int64)
    assert simulate_dynamic_bracket(
        highs, lows, closes, times, flags, trend, {}, symbol="BTCUSDT"
    )[0] == []
    assert simulate_dynamic_bracket(
        highs, lows, closes, times, flags, trend, {_T0: (float("nan"), 0.03)}, symbol="BTCUSDT"
    )[0] == []
    assert simulate_dynamic_bracket(
        highs, lows, closes, times, flags, trend, {_T0: (0.0, 0.03)}, symbol="BTCUSDT"
    )[0] == []


def test_dynamic_bracket_same_bar_stop_first_and_time_stop() -> None:
    # rate=3%；bar1 high=104 low=96 同根双触发 → 止损；净值 = -3% - cost
    highs = np.asarray([100.0, 104.0, 100.0, 100.0], dtype=np.float64)
    lows = np.asarray([100.0, 96.0, 100.0, 100.0], dtype=np.float64)
    closes = np.asarray([100.0, 100.0, 100.0, 100.0], dtype=np.float64)
    times = _T0 + np.arange(4, dtype=np.int64) * _STEP
    flags = np.asarray([True, False, False, False])
    trend = np.asarray([1, 1, 1, 1], dtype=np.int64)
    trades, _ = simulate_dynamic_bracket(
        highs, lows, closes, times, flags, trend, {_T0: (0.03, 0.03)},
        symbol="BTCUSDT", time_stop_bars=3,
    )
    assert trades[0].exit_reason == "sl"
    assert math.isclose(trades[0].net_return, -0.03 - 0.0014)

    # 无触价 → 时间屏障；rate 用入场日，不受后续日 map 影响
    trades_t, _ = simulate_dynamic_bracket(
        np.full(5, 100.0), np.full(5, 100.0), np.full(5, 100.0), _T0 + np.arange(5) * _STEP,
        np.asarray([True, False, False, False, False]), np.ones(5, dtype=np.int64),
        {_T0: (0.05, 0.05)}, symbol="BTCUSDT", time_stop_bars=3,
    )
    assert trades_t[0].exit_reason == "time"
    assert trades_t[0].bars_held == 3


def test_analyze_trades_and_reason_counts_shared_with_bracket() -> None:
    from chart_pattern_recognition.evaluation.notes_bracket import Trade

    trades = [
        Trade("BTCUSDT", _T0 + i * 86_400, _T0 + i * 86_400 + 300, 1, 100.0, 101.0,
              0.01 - 0.0014, "tp", 1)
        for i in range(40)
    ]
    summary = analyze_trades(trades, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40 and summary.ci_low > 0 and summary.p_value < 0.05
    assert exit_reason_counts(trades) == {"tp": 40}
