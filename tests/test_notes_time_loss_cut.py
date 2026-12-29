"""交易心得 C52 被套 24h 平仓（evaluation/notes_time_loss_cut.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_time_loss_cut import (
    DayObs,
    aggregate_days,
    analyze_cut,
    simulate_all_events,
    simulate_event_pair,
    time_loss_cut_spec_hash,
    time_loss_cut_v2_spec_hash,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hash_stable() -> None:
    assert time_loss_cut_spec_hash() == "e1ccee8a29addd3a"
    assert time_loss_cut_v2_spec_hash() == "06429aa77854b28e"


def test_cut_does_nothing_when_position_in_profit_at_24h() -> None:
    closes = np.asarray([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])
    flags = np.asarray([True, False, False, True, False, False])
    trend = np.asarray([1, 1, 1, -1, -1, -1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=2, max_eval_bars=5
    )
    # 24h 时点（bar2）浮盈；基准在 bar3 反向翻转离场 → 两臂相同
    assert out.base_reason == "flip" and out.cut_reason == "flip"
    assert math.isclose(out.base_net, 0.03 - 0.0014)
    assert math.isclose(out.cut_net, out.base_net)
    assert math.isclose(out.diff, 0.0)


def test_no_cut_when_base_flip_already_exited_before_24h() -> None:
    # 回归：基准在 bar1 已反向翻转离场（99），24h 时点（bar2）价格虽更低，但仓位早已平掉
    closes = np.asarray([100.0, 99.0, 95.0, 90.0, 88.0])
    flags = np.asarray([True, True, False, False, False])
    trend = np.asarray([1, -1, -1, -1, -1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=2, max_eval_bars=4
    )
    assert out.base_reason == "flip" and out.cut_reason == "flip"
    assert math.isclose(out.base_net, -0.01 - 0.0014)
    assert math.isclose(out.cut_net, out.base_net)
    assert math.isclose(out.diff, 0.0)


def test_cut_locks_loss_when_underwater_even_if_price_rebounds() -> None:
    closes = np.asarray([100.0, 99.0, 98.0, 105.0, 106.0])
    flags = np.asarray([True, False, False, True, False])
    trend = np.asarray([1, 1, 1, -1, -1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=2, max_eval_bars=4
    )
    assert out.cut_reason == "time_loss"
    assert math.isclose(out.cut_net, -0.02 - 0.0014)
    assert out.base_reason == "flip"
    assert math.isclose(out.base_net, 0.05 - 0.0014)
    assert math.isclose(out.diff, -0.07)


def test_cut_avoids_deeper_loss_when_price_keeps_falling() -> None:
    closes = np.asarray([100.0, 98.0, 97.0, 95.0, 90.0])
    flags = np.asarray([True, False, False, False, False])
    trend = np.asarray([1, 1, 1, 1, 1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=2, max_eval_bars=4
    )
    assert out.cut_reason == "time_loss"
    assert math.isclose(out.cut_net, -0.03 - 0.0014)
    assert out.base_reason == "time_cap"
    assert math.isclose(out.base_net, -0.10 - 0.0014)
    assert math.isclose(out.diff, 0.07)


def test_fixed_30d_base_cuts_underwater_at_24h_even_with_early_flip() -> None:
    # v2 基准固定持满窗口；即使中途有反向翻转也不离场
    closes = np.asarray([100.0, 99.0, 95.0, 90.0, 88.0])
    flags = np.asarray([True, True, False, False, False])
    trend = np.asarray([1, -1, -1, -1, -1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=2, max_eval_bars=4, base_mode="fixed_30d"
    )
    assert out.base_reason == "time_cap"
    assert math.isclose(out.base_net, -0.12 - 0.0014)
    assert out.cut_reason == "time_loss"
    assert math.isclose(out.cut_net, -0.05 - 0.0014)
    assert math.isclose(out.diff, 0.07)


def test_short_side_cut_when_price_above_entry() -> None:
    closes = np.asarray([100.0, 101.0, 102.0, 103.0, 104.0])
    flags = np.asarray([True, False, False, True, False])
    trend = np.asarray([-1, -1, -1, 1, 1])
    out = simulate_event_pair(
        flags, trend, closes, 0, -1, time_cut_bars=2, max_eval_bars=4
    )
    # 空头在 bar2 浮亏（102>100）→ 按 102 平仓；基准 bar3 反向翻转按 103 平仓
    assert out.cut_reason == "time_loss"
    assert math.isclose(out.cut_net, -0.02 - 0.0014)
    assert out.base_reason == "flip"
    assert math.isclose(out.base_net, -0.03 - 0.0014)


def test_no_cut_when_time_cut_beyond_end() -> None:
    closes = np.asarray([100.0, 99.0, 98.0, 97.0])
    flags = np.asarray([True, False, False, False])
    trend = np.asarray([1, 1, 1, 1])
    out = simulate_event_pair(
        flags, trend, closes, 0, 1, time_cut_bars=10, max_eval_bars=3
    )
    assert out.base_reason == "time_cap" and out.cut_reason == "time_cap"
    assert math.isclose(out.diff, 0.0)


def test_simulate_all_events_and_aggregate_days() -> None:
    # 6 根：bar0 做多信号，bar2 时点浮亏，bar3 反向翻转
    closes = np.asarray([100.0, 99.0, 98.0, 105.0, 106.0, 107.0])
    flags = np.asarray([True, False, False, True, False, False])
    trend = np.asarray([1, 1, 1, -1, -1, -1])
    times = _T0 + np.arange(6, dtype=np.int64) * _STEP
    pairs = simulate_all_events(
        times, closes, flags, trend, symbol="BTCUSDT", time_cut_bars=2, max_eval_bars=5
    )
    assert len(pairs) == 2, "bar0 多单与 bar3 空单各成一条事件"
    assert pairs[0].timestamp == _T0
    assert pairs[1].timestamp == _T0 + 3 * _STEP

    # 用更简单的手工 DayObs 测聚合/统计接口
    days = [
        DayObs(_T0, "BTCUSDT", 0.01, 0.02, 0.01, 1),
        DayObs(_T0 + 86_400, "BTCUSDT", 0.00, 0.01, 0.01, 2),
    ]
    summary = analyze_cut(days, split_ts=_T0 + 86_400, n_boot=50, seed=0)
    assert summary.n == 2
    assert math.isclose(summary.mean_diff, 0.01)
    assert math.isclose(summary.mean_base, 0.005)
    assert math.isclose(summary.mean_cut, 0.015)


def test_aggregate_days_groups_same_day() -> None:
    from chart_pattern_recognition.evaluation.notes_time_loss_cut import EventPair

    pairs = [
        EventPair(_T0 + 300, "BTCUSDT", 0.01, 0.02, 0.01, "flip", "time_loss"),
        EventPair(_T0 + 900, "BTCUSDT", -0.01, 0.01, 0.02, "flip", "flip"),
        EventPair(_T0 + 86_400, "BTCUSDT", 0.00, 0.00, 0.00, "time_cap", "time_cap"),
    ]
    days = aggregate_days(pairs)
    assert len(days) == 2
    assert days[0].n_events == 2
    assert math.isclose(days[0].diff_mean, 0.015)
    assert math.isclose(days[0].base_mean, 0.0)
    assert math.isclose(days[0].cut_mean, 0.015)
