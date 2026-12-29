"""交易心得 C41 极值/突破时间统计（evaluation/notes_time_stats.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_time_stats import (
    analyze_event_type,
    chi_square_stat,
    extract_day_events,
    monte_carlo_p,
    time_stats_spec_hash,
)

_T0 = 1_736_467_200  # 2025-01-11 00:00 UTC
_DAY = 86_400
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert time_stats_spec_hash("high_time") == "aee3f039b020693f"
    assert time_stats_spec_hash("low_time") == "9fe8638feedd2777"
    assert time_stats_spec_hash("up_break_time") == "ad7cf5542ea6e722"
    assert time_stats_spec_hash("down_break_time") == "b02ee199b71ecd98"


def test_extract_day_events_complete_day_and_breakouts() -> None:
    n_days = 2
    times = _T0 + np.arange(n_days * 288, dtype=np.int64) * _STEP
    highs = np.full(n_days * 288, 105.0)
    lows = np.full(n_days * 288, 95.0)
    # 第 0 日：high=110（bar 0），low=90（bar 0）→ 作为前一日参考
    highs[0] = 110.0
    lows[0] = 90.0
    # 第 1 日（index 288..575）：bar 100(index 388) high=120（最高），bar 200(index 488) low=80（最低）
    highs[288 + 100] = 120.0
    lows[288 + 200] = 80.0
    # 上破 110：首次 index 288+10；下破 90：首次 index 288+20
    highs[288 + 10] = 111.0
    lows[288 + 20] = 89.0
    day1_h = 110.0
    day1_l = 90.0
    events = extract_day_events(
        times, highs, lows,
        np.asarray([_T0], dtype=np.int64),
        np.asarray([day1_h]),
        np.asarray([day1_l]),
    )
    # 第 0 日也是完整日：其 high/low 均在 bar0，但前一日（未提供）无 break 事件
    assert events["high_time"] == [int(times[0]), int(times[288 + 100])]
    assert events["low_time"] == [int(times[0]), int(times[288 + 200])]
    assert events["up_break_time"] == [int(times[288 + 10])]
    assert events["down_break_time"] == [int(times[288 + 20])]


def test_extract_day_events_skips_incomplete_day() -> None:
    # 只有 287 根的天 → 整天跳过
    times = _T0 + np.arange(287, dtype=np.int64) * _STEP
    highs = np.full(287, 105.0)
    lows = np.full(287, 95.0)
    events = extract_day_events(
        times, highs, lows,
        np.asarray([_T0 - _DAY], dtype=np.int64),
        np.asarray([110.0]),
        np.asarray([90.0]),
    )
    assert all(v == [] for v in events.values())


def test_chi_square_and_monte_carlo_p() -> None:
    counts = np.full(24, 100.0)
    assert math.isclose(chi_square_stat(counts), 0.0)
    concentrated = np.zeros(24)
    concentrated[0] = 2400.0
    stat = chi_square_stat(concentrated)
    assert stat > 1000.0
    p = monte_carlo_p(stat, 2400, n_sim=200, seed=0)
    assert p < 0.02
    p_flat = monte_carlo_p(0.0, 2400, n_sim=200, seed=0)
    assert p_flat == 1.0


def test_analyze_event_type_top_hours_and_stability() -> None:
    # 80 天集中在 hour 8（train 40 天）与 hour 8（holdout 40 天），另有少量分散
    ts_train = [_T0 + d * _DAY + 8 * 3600 for d in range(40) for _ in range(3)]
    ts_hold = [_T0 + (400 + d) * _DAY + 8 * 3600 for d in range(40) for _ in range(3)]
    extra = [_T0 + d * _DAY + 15 * 3600 for d in range(10)]
    summary = analyze_event_type(ts_train + ts_hold + extra, split_ts=_T0 + 300 * _DAY)
    assert summary.n == 250
    assert summary.top_hour == 8
    assert summary.counts[8] == 240
    assert summary.top3_hours[0] == 8
    assert summary.overlap_top3 >= 2
    assert summary.p_value < 0.05
    assert summary.wilson_low <= summary.top_share <= summary.wilson_high
