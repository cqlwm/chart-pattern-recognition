"""交易心得 C24 / C25 AlphaValue 回调状态机（evaluation/notes_alpha_pullback.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_alpha_pullback import (
    EntryEvent,
    build_c24_events,
    build_c25_events,
    pullback_spec_hash,
    simulate_events,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert pullback_spec_hash("c24_trend_fail_alpha_break") == "77e2da4a91f1cf35"
    assert pullback_spec_hash("c25_bounce_fail_rebreak") == "1f65cf8b7082ce0a"


def _times(n: int) -> list[int]:
    return [_T0 + i * _STEP for i in range(n)]


def test_c24_short_when_uptrend_fails_by_breaking_alpha() -> None:
    # 前一根趋势 +1、收盘在 alpha 上方；当前根收盘跌破 alpha → 做空
    closes = np.asarray([101.0, 99.0], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0], dtype=np.float64)
    trend = np.asarray([1, 1], dtype=np.int64)
    events = build_c24_events(_times(2), closes, alpha, trend, symbol="BTCUSDT")
    assert len(events) == 1
    assert events[0].index == 1
    assert events[0].direction == -1


def test_c24_long_mirror() -> None:
    closes = np.asarray([99.0, 101.0], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0], dtype=np.float64)
    trend = np.asarray([-1, -1], dtype=np.int64)
    events = build_c24_events(_times(2), closes, alpha, trend, symbol="BTCUSDT")
    assert len(events) == 1
    assert events[0].direction == 1


def test_c24_requires_prior_trend_sign_and_cross() -> None:
    # 趋势 warmup=0 → 不算“趋势延续失败”
    closes = np.asarray([101.0, 99.0], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0], dtype=np.float64)
    events = build_c24_events(_times(2), closes, alpha, np.asarray([0, 1]), symbol="BTCUSDT")
    assert events == []
    # 前一根已在 alpha 下方 → 不是“破”而是延续
    closes2 = np.asarray([99.0, 98.0], dtype=np.float64)
    events2 = build_c24_events(_times(2), closes2, alpha, np.asarray([1, 1]), symbol="BTCUSDT")
    assert events2 == []
    # alpha NaN → 跳过
    alpha_nan = np.asarray([100.0, np.nan], dtype=np.float64)
    assert build_c24_events(_times(2), closes, alpha_nan, np.asarray([1, 1]), symbol="BTCUSDT") == []


def test_c25_bounce_fail_then_rebreak_enters() -> None:
    # b=1 首破：close 101→99 下穿 alpha=100，L=100，做空
    # bar2 反弹收在 alpha=98 上方但 close 99 < L=100（未破该点）
    # bar3 重新下穿 alpha=98.5 → 入场做空
    closes = np.asarray([101.0, 99.0, 99.5, 97.5], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0, 98.0, 98.5], dtype=np.float64)
    trend = np.asarray([1, 1, 1, -1], dtype=np.int64)
    events = build_c25_events(_times(4), closes, alpha, trend, symbol="BTCUSDT")
    assert len(events) == 1
    assert events[0].index == 3
    assert events[0].direction == -1


def test_c25_invalidated_when_bounce_closes_beyond_level() -> None:
    closes = np.asarray([101.0, 99.0, 100.5, 97.0], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0, 98.0, 98.5], dtype=np.float64)
    trend = np.asarray([1, 1, 1, -1], dtype=np.int64)
    assert build_c25_events(_times(4), closes, alpha, trend, symbol="BTCUSDT") == []


def test_c25_long_mirror() -> None:
    # 前趋势 -1，首破上穿 alpha=100（99→101），L=100 做多；
    # bar2 回踩收在 alpha=102 下方但 close 100.5 > L=100（未破该点）；bar3 重新上穿 alpha=101 → 做多
    closes = np.asarray([99.0, 101.0, 100.5, 101.5], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0, 102.0, 101.0], dtype=np.float64)
    trend = np.asarray([-1, -1, -1, 1], dtype=np.int64)
    events = build_c25_events(_times(4), closes, alpha, trend, symbol="BTCUSDT")
    assert len(events) == 1
    assert events[0].direction == 1
    assert events[0].index == 3


def test_c25_retest_window_expiry() -> None:
    # 首破在 bar1，但 2 根窗口内没有重新跌破（bar2/3 无下穿）→ 过期
    closes = np.asarray([101.0, 99.0, 99.5, 99.2], dtype=np.float64)
    alpha = np.asarray([100.0, 100.0, 98.0, 98.0], dtype=np.float64)
    trend = np.asarray([1, 1, 1, 1], dtype=np.int64)
    # 无 rebreak；用更小窗口也应为空
    assert build_c25_events(_times(4), closes, alpha, trend, symbol="BTCUSDT", retest_window_bars=2) == []
    # 若窗口放宽到 5 也没有第二次下穿 → 仍为空
    assert build_c25_events(_times(4), closes, alpha, trend, symbol="BTCUSDT", retest_window_bars=5) == []


def test_simulate_events_exit_flip_timecap_single_position() -> None:
    times = _times(8)
    closes = np.asarray([100.0, 101.0, 102.0, 101.0, 100.0, 99.0, 98.0, 97.0], dtype=np.float64)
    sign = np.asarray([-1, -1, 1, 1, 1, 1, 1, 1], dtype=np.int64)
    events = [
        EntryEvent(index=1, timestamp=times[1], symbol="BTCUSDT", direction=1, setup="c24"),
        # 持仓中事件（index 2）应被忽略
        EntryEvent(index=2, timestamp=times[2], symbol="BTCUSDT", direction=1, setup="c24"),
        EntryEvent(index=5, timestamp=times[5], symbol="BTCUSDT", direction=1, setup="c24"),
    ]
    trades, unresolved = simulate_events(
        events, times, closes, sign, symbol="BTCUSDT", max_hold_bars=3, cost=0.0014
    )
    assert unresolved == 1, "index5 入场后 3 根超出数据末端 → unresolved"
    assert len(trades) == 1, "index2 的信号在持仓中被忽略"
    # 第 1 笔：index1 入场 101；sign 恒为 1 不翻转；1+3=4 处时间平仓（close=100）
    assert trades[0].entry_time == times[1]
    assert trades[0].exit_reason == "time_cap"
    assert math.isclose(trades[0].net_return, 100.0 / 101.0 - 1.0 - 0.0014)


def test_simulate_events_flip_exit() -> None:
    times = _times(6)
    closes = np.asarray([100.0, 101.0, 102.0, 103.0, 99.0, 98.0], dtype=np.float64)
    sign = np.asarray([1, 1, 1, 1, -1, -1], dtype=np.int64)
    events = [EntryEvent(index=1, timestamp=times[1], symbol="BTCUSDT", direction=1, setup="c24")]
    trades, unresolved = simulate_events(
        events, times, closes, sign, symbol="BTCUSDT", max_hold_bars=10, cost=0.0014
    )
    assert unresolved == 0 and len(trades) == 1
    assert trades[0].exit_reason == "flip"
    assert trades[0].exit_time == times[4]
    assert math.isclose(trades[0].net_return, 99.0 / 101.0 - 1.0 - 0.0014)
