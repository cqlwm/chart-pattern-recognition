"""破位后回抽守住 level 的事实层：状态机、取消与无前视。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.retest import (
    RetestEvent,
    detect_retests,
)
from chart_pattern_recognition.analysis.structure_breakout import StructureBreakEvent
from chart_pattern_recognition.analysis.structure_events import (
    StructureEventKind,
    TrendBias,
)
from chart_pattern_recognition.core.zigzag import PivotKind


def _break(
    index: int,
    direction: int,
    level: float,
    close: float,
    *,
    kind: StructureEventKind = StructureEventKind.BOS,
) -> StructureBreakEvent:
    return StructureBreakEvent(
        kind=kind,
        direction=direction,
        index=index,
        close=close,
        level_price=level,
        level_kind=PivotKind.HIGH if direction > 0 else PivotKind.LOW,
        level_index=max(0, index - 5),
        level_confirm_index=max(0, index - 1),
        level_label=PivotLabel.HH if direction > 0 else PivotLabel.LL,
        level_delta_atr=1.0,
        break_distance_atr=abs(close - level),
        bars_since_confirm=1,
        trend_before=TrendBias.BULLISH,
        trend_after=TrendBias.BULLISH,
        structure_stop=level - direction,
        stop_distance_atr=1.0,
        reclaim_within_bars=False,
    )


def _arrays(
    close: list[float],
    *,
    high: dict[int, float] | None = None,
    low: dict[int, float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    close_arr = np.asarray(close, dtype=np.float64)
    high_arr = close_arr + 0.5
    low_arr = close_arr - 0.5
    for index, value in (high or {}).items():
        high_arr[index] = value
    for index, value in (low or {}).items():
        low_arr[index] = value
    return high_arr, low_arr, close_arr


def test_bullish_retest_fills_on_wick_touch_and_close_above() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 103.0, 101.0, 104.0, 105.0],
        high={2: 103.6},
        low={2: 101.2, 3: 99.0},
    )
    events = detect_retests(
        [_break(1, 1, 100.0, 102.0)],
        high,
        low,
        close,
        np.ones(6),
        window_bars=4,
    )

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, RetestEvent)
    assert event.index == 3
    assert event.lag == 2
    assert event.entry == pytest.approx(101.0)
    assert event.level_price == pytest.approx(100.0)
    assert event.direction == 1
    assert event.entry_diff_atr == pytest.approx(-1.0)


def test_bearish_retest_fills_on_wick_touch_and_close_below() -> None:
    high, low, close = _arrays(
        [100.0, 98.0, 97.0, 99.0, 96.0, 95.0],
        high={2: 99.2, 3: 101.0},
        low={2: 96.8},
    )
    events = detect_retests(
        [_break(1, -1, 100.0, 98.0)],
        high,
        low,
        close,
        np.ones(6),
        window_bars=4,
    )

    assert len(events) == 1
    assert events[0].index == 3
    assert events[0].entry == pytest.approx(99.0)
    assert events[0].entry_diff_atr == pytest.approx(-1.0)


def test_close_through_level_cancels_before_later_retest() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 99.0, 101.0, 102.0, 103.0],
        high={2: 102.6, 3: 101.6},
        low={2: 98.0, 3: 99.0},
    )
    events = detect_retests(
        [_break(1, 1, 100.0, 102.0)],
        high,
        low,
        close,
        np.ones(6),
        window_bars=4,
    )

    assert events == ()


def test_expires_without_touch() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 103.0, 104.0, 105.0, 106.0],
        low={2: 101.5, 3: 102.5},
    )
    events = detect_retests(
        [_break(1, 1, 100.0, 102.0)],
        high,
        low,
        close,
        np.ones(6),
        window_bars=3,
    )

    assert events == ()


def test_next_break_cancels_pending_retest() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 101.0, 101.0, 102.0, 103.0],
        low={2: 99.0, 3: 99.0, 4: 99.0},
    )
    first = _break(1, 1, 100.0, 102.0)
    second = _break(2, 1, 101.0, 101.0)
    events = detect_retests(
        [first, second],
        high,
        low,
        close,
        np.ones(6),
        window_bars=4,
    )

    assert len(events) == 1
    assert events[0].source is second
    assert events[0].index == 4


def test_close_equal_level_does_not_fill_and_waits() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 100.0, 101.0, 102.0, 103.0],
        low={2: 99.0, 3: 99.0},
    )
    events = detect_retests(
        [_break(1, 1, 100.0, 102.0)],
        high,
        low,
        close,
        np.ones(6),
        window_bars=4,
    )

    assert len(events) == 1
    assert events[0].index == 3
    assert events[0].lag == 2


def test_entry_diff_atr_positive_when_retest_entry_is_worse() -> None:
    high, low, close = _arrays(
        [100.0, 100.5, 102.0, 101.0, 101.0, 101.0],
        low={2: 99.0},
    )
    atr = np.full(6, 2.0)
    events = detect_retests(
        [_break(1, 1, 100.0, 100.5)],
        high,
        low,
        close,
        atr,
        window_bars=3,
    )

    assert len(events) == 1
    assert events[0].index == 2
    assert events[0].entry == pytest.approx(102.0)
    assert events[0].entry_diff_atr == pytest.approx(0.75)


def test_invalid_atr_returns_none_diff() -> None:
    high, low, close = _arrays(
        [100.0, 102.0, 101.0, 101.0, 101.0, 101.0],
        low={2: 99.0},
    )
    atr = np.ones(6)
    atr[2] = np.nan
    events = detect_retests(
        [_break(1, 1, 100.0, 102.0)],
        high,
        low,
        close,
        atr,
        window_bars=3,
    )

    assert len(events) == 1
    assert events[0].entry_diff_atr is None


def test_break_at_last_bar_cannot_retest() -> None:
    high, low, close = _arrays([100.0, 102.0, 103.0])
    events = detect_retests(
        [_break(2, 1, 100.0, 102.0)],
        high,
        low,
        close,
        np.ones(3),
        window_bars=3,
    )

    assert events == ()


def test_invalid_window_raises() -> None:
    high, low, close = _arrays([100.0, 102.0, 101.0])
    with pytest.raises(ValueError):
        detect_retests(
            [_break(1, 1, 100.0, 102.0)],
            high,
            low,
            close,
            np.ones(3),
            window_bars=0,
        )


def test_mismatched_arrays_raise() -> None:
    close = np.asarray([100.0, 102.0, 101.0])
    with pytest.raises(ValueError):
        detect_retests(
            [_break(1, 1, 100.0, 102.0)],
            close,
            close[:-1],
            close,
            np.ones(3),
            window_bars=3,
        )
