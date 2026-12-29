"""交易心得 C17/C18 小高点站稳/未站稳回调入场（evaluation/notes_minor_high_hold.py）单元测试。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.evaluation.notes_minor_high_hold import (
    build_hold_events,
    minor_high_spec_hash,
)

_T0 = 1_736_467_200
_STEP = 300


def _times(n: int) -> np.ndarray:
    return _T0 + np.arange(n, dtype=np.int64) * _STEP


def test_spec_hashes_stable() -> None:
    assert minor_high_spec_hash("c17_failed_breakout_short") == "d615bf195e3a9ce2"
    assert minor_high_spec_hash("c18_held_breakout_long") == "625214fd7df63c11"


def _pivot_and_breakout_base(n: int = 24):
    highs = np.full(n, 100.0)
    lows = np.full(n, 99.0)
    closes = np.full(n, 100.0)
    highs[3] = 110.0  # pivot high at p=3，确认于 c=6
    closes[7] = 111.0  # breakout bar b=7
    highs[7] = 111.0
    lows[7] = 100.0
    return highs, lows, closes


def test_c18_held_then_pullback_touch_close_above_enters_long() -> None:
    highs, lows, closes = _pivot_and_breakout_base()
    # b=7；b+1..b+5 = 8..12 全部收盘 >110（站稳）
    for i in range(8, 13):
        highs[i] = 112.0
        lows[i] = 105.0
        closes[i] = 111.0
    # 首次回调：bar13 low<=110 且 close>=110 → 做多
    highs[13] = 111.0
    lows[13] = 109.0
    closes[13] = 110.5
    events, funnel = build_hold_events(
        _times(24), highs, lows, closes, symbol="BTCUSDT", arm="c18_held_breakout_long"
    )
    assert [e.index for e in events] == [13]
    assert events[0].direction == 1
    assert funnel["held"] >= 1 and funnel["entries"] >= 1


def test_c18_invalidated_when_pullback_closes_below_level() -> None:
    highs, lows, closes = _pivot_and_breakout_base()
    for i in range(8, 13):
        highs[i] = 112.0
        lows[i] = 105.0
        closes[i] = 111.0
    highs[13] = 111.0
    lows[13] = 108.0
    closes[13] = 109.0  # 收盘跌破 110 → 失效
    events, funnel = build_hold_events(
        _times(24), highs, lows, closes, symbol="BTCUSDT", arm="c18_held_breakout_long"
    )
    assert events == []
    assert funnel["invalidated"] >= 1


def test_c17_failed_breakout_then_bounce_close_below_enters_short() -> None:
    highs, lows, closes = _pivot_and_breakout_base()
    # 未站稳：bar8 close 109 <= 110 → f=8
    closes[8] = 109.0
    highs[8] = 110.5
    lows[8] = 105.0
    # 反弹到 110 但收在 109.5 <=110 → 做空 bar9
    highs[9] = 110.0
    lows[9] = 105.0
    closes[9] = 109.5
    events, funnel = build_hold_events(
        _times(24), highs, lows, closes, symbol="BTCUSDT", arm="c17_failed_breakout_short"
    )
    assert [e.index for e in events] == [9]
    assert events[0].direction == -1
    assert funnel["failed"] >= 1 and funnel["entries"] >= 1


def test_c17_invalidated_when_bounce_reclaims_level() -> None:
    highs, lows, closes = _pivot_and_breakout_base()
    closes[8] = 109.0
    highs[8] = 110.5
    lows[8] = 105.0
    highs[9] = 112.0
    lows[9] = 105.0
    closes[9] = 111.5  # 收复 110 → 失效
    events, _ = build_hold_events(
        _times(24), highs, lows, closes, symbol="BTCUSDT", arm="c17_failed_breakout_short"
    )
    assert events == []


def test_pullback_window_expiry() -> None:
    highs, lows, closes = _pivot_and_breakout_base(30)
    for i in range(8, 13):
        highs[i] = 112.0
        lows[i] = 105.0
        closes[i] = 111.0
    events, funnel = build_hold_events(
        _times(30), highs, lows, closes,
        symbol="BTCUSDT", arm="c18_held_breakout_long",
        pullback_window_bars=3,
    )
    assert events == []
    assert funnel["expired"] >= 1


def test_requires_enough_bars_after_breakout() -> None:
    highs, lows, closes = _pivot_and_breakout_base(10)  # b=7，b+5=12 超出
    events, funnel = build_hold_events(
        _times(10), highs, lows, closes,
        symbol="BTCUSDT", arm="c18_held_breakout_long",
    )
    assert events == []
    assert funnel["skipped_short_data"] >= 1
