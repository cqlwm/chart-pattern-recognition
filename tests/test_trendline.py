"""趋势线测试：锚点选择、方向过滤、回踩/突破事件与因果边界。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.trendline import (
    TrendEventKind,
    TrendLineRole,
    TrendLineSpec,
    build_trendlines,
    detect_trend_events,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=index + 1 if confirm_index is None else confirm_index,
    )


def _pivots() -> list[ZigzagPivot]:
    """上升支撑：L0=100, L10=110；中间用高点交替。"""
    return [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=1),
        _pivot(5, 120.0, PivotKind.HIGH, confirm_index=6),
        _pivot(10, 110.0, PivotKind.LOW, confirm_index=11),
        _pivot(15, 125.0, PivotKind.HIGH, confirm_index=16),
    ]


def _arrays(n: int = 25) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    close = np.full(n, 130.0, dtype=np.float64)
    high = close + 1.0
    low = close - 1.0
    atr = np.ones(n, dtype=np.float64)
    return high, low, close, atr


def test_builds_rising_support_line_and_sets_valid_from() -> None:
    lines = build_trendlines(_pivots())

    assert len(lines) == 1, "只应保留上升支撑线；上升高点不构成下降压力线"
    line = lines[0]
    assert line.role is TrendLineRole.SUPPORT
    assert line.first_index == 0 and line.second_index == 10
    assert line.valid_from == 11, "第二个锚点确认后才能使用这条线"
    assert line.slope_pct > 0.0
    assert line.value_at(20) == pytest.approx(121.0)
    assert line.value_at(0) == pytest.approx(100.0)


def test_rejects_lines_against_trend_direction() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(5, 90.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 100.0, PivotKind.HIGH),
    ]

    assert build_trendlines(pivots) == (), "下降低点不是上升支撑，上升高点不是下降压力"


def test_rejects_too_close_or_too_far_anchors() -> None:
    close = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(4, 101.0, PivotKind.LOW),
    ]
    far = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(301, 130.0, PivotKind.LOW),
    ]

    assert build_trendlines(close) == ()
    assert build_trendlines(far) == ()


def test_support_retest_emits_long_after_second_confirm() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    close[19] = 122.5
    low[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) + 1.0
    high[20] = close[20] + 1.0

    events = detect_trend_events(_pivots(), high, low, close, atr)

    assert len(events) == 1
    event = events[0]
    assert event.kind is TrendEventKind.RETEST
    assert event.role is TrendLineRole.SUPPORT
    assert event.direction == 1
    assert event.index == 20
    assert event.price == pytest.approx(float(close[20]))


def test_retest_requires_previous_close_inside() -> None:
    pivots = [
        _pivot(0, 120.0, PivotKind.HIGH, confirm_index=1),
        _pivot(5, 100.0, PivotKind.LOW, confirm_index=6),
        _pivot(10, 110.0, PivotKind.HIGH, confirm_index=11),
    ]
    high, low, close, atr = _arrays(21)
    line = build_trendlines(pivots)[0]
    close[19] = line.value_at(19) + 1.0
    high[19] = close[19] + 1.0
    high[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) - 1.0
    low[20] = close[20] - 1.0

    assert detect_trend_events(pivots, high, low, close, atr) == (), (
        "前一根收盘已在压力线上方，属于 reclaim，不是回踩"
    )


def test_break_of_support_emits_short_with_atr_buffer() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    close[19] = line.value_at(19) + 1.0
    line_price = line.value_at(20)
    close[20] = line_price - 0.5
    low[20] = line_price - 1.0
    high[20] = line_price - 0.2

    events = detect_trend_events(_pivots(), high, low, close, atr)

    assert len(events) == 1
    event = events[0]
    assert event.kind is TrendEventKind.BREAK
    assert event.direction == -1
    assert event.index == 20


def test_break_requires_buffer_beyond_line() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    close[19] = line.value_at(19) + 1.0
    line_price = line.value_at(20)
    close[20] = line_price - 0.1
    low[20] = line_price - 0.2
    high[20] = line_price - 0.05

    assert detect_trend_events(_pivots(), high, low, close, atr) == ()


def test_new_second_anchor_replaces_old_line() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=1),
        _pivot(5, 120.0, PivotKind.HIGH, confirm_index=6),
        _pivot(10, 110.0, PivotKind.LOW, confirm_index=11),
        _pivot(15, 125.0, PivotKind.HIGH, confirm_index=16),
        _pivot(20, 111.0, PivotKind.LOW, confirm_index=21),
    ]
    high, low, close, atr = _arrays(40)
    old = build_trendlines(pivots[:4])[0]
    low[25] = old.value_at(25) - 0.2
    close[25] = old.value_at(25) + 1.0
    high[25] = close[25] + 1.0

    events = detect_trend_events(pivots, high, low, close, atr)

    assert events == (), "新低点确认后应改用 L10-L20，旧线不得再触发"


def test_line_expires_after_max_age() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    low[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) + 1.0
    high[20] = close[20] + 1.0

    events = detect_trend_events(
        _pivots(),
        high,
        low,
        close,
        atr,
        spec=TrendLineSpec(max_line_age_bars=5),
    )

    assert events == (), "valid_from=11，max_age=5 后线在 16 就过期"


def test_invalid_atr_skips_event() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    low[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) + 1.0
    high[20] = close[20] + 1.0
    atr[20] = 0.0

    assert detect_trend_events(_pivots(), high, low, close, atr) == ()


def test_future_pivots_do_not_change_earlier_events() -> None:
    high, low, close, atr = _arrays(60)
    line = build_trendlines(_pivots())[0]
    low[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) + 1.0
    high[20] = close[20] + 1.0
    early = detect_trend_events(_pivots(), high, low, close, atr)

    extended = [
        *_pivots(),
        _pivot(40, 130.0, PivotKind.HIGH, confirm_index=41),
        _pivot(45, 115.0, PivotKind.LOW, confirm_index=46),
    ]
    later = detect_trend_events(extended, high, low, close, atr)

    before = tuple(event for event in later if event.index < 30)
    assert before == early


def test_rejects_mismatched_array_lengths() -> None:
    high, low, close, _ = _arrays()
    with pytest.raises(ValueError, match="长度"):
        detect_trend_events(
            _pivots(), high, low, close, np.ones(10, dtype=np.float64)
        )


def test_event_value_object_is_frozen() -> None:
    high, low, close, atr = _arrays()
    line = build_trendlines(_pivots())[0]
    low[20] = line.value_at(20) + 0.2
    close[20] = line.value_at(20) + 1.0
    high[20] = close[20] + 1.0
    events = detect_trend_events(_pivots(), high, low, close, atr)

    assert events == detect_trend_events(_pivots(), high, low, close, atr)
    with pytest.raises(AttributeError):
        events[0].index = 99  # type: ignore[misc]
