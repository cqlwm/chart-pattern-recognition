"""BOS/CHoCH 结构事件测试：状态机、因果口径、同柱双破与 as-of 截断。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.structure_events import (
    StructureEventKind,
    TrendBias,
    detect_structure_events,
    structure_events_visible_at,
)
from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.zigzag import PivotKind


def _swing(index: int, kind: PivotKind, price: float, *, right: int = 2) -> Swing:
    return Swing(
        index=index,
        confirm_index=index + right,
        kind=kind,
        price=price,
        amplitude_atr=1.0,
    )


def _prices(
    n: int,
    default: float,
    overrides: dict[int, float] | None = None,
) -> np.ndarray:
    values = np.full(n, default, dtype=np.float64)
    for index, value in (overrides or {}).items():
        values[index] = value
    return values


def test_first_break_without_prior_trend_is_bos() -> None:
    swings = (_swing(2, PivotKind.HIGH, 10.0), _swing(5, PivotKind.LOW, 8.0))
    events = detect_structure_events(
        swings,
        _prices(10, 9.0, {8: 9.0}),
        _prices(10, 9.0, {8: 11.0}),
    )

    assert len(events) == 1, f"应只有一个突破事件，实际 {events}"
    event = events[0]
    assert event.kind is StructureEventKind.BOS
    assert event.index == 8
    assert event.close == 11.0
    assert event.level_price == 10.0
    assert event.level_kind is PivotKind.HIGH
    assert event.level_confirm_index == 4
    assert event.trend_before is TrendBias.NEUTRAL
    assert event.trend_after is TrendBias.BULLISH


def test_uptrend_continuation_break_is_bos() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 10.0),
        _swing(5, PivotKind.LOW, 8.0),
        _swing(9, PivotKind.HIGH, 12.0),
        _swing(12, PivotKind.LOW, 10.0),
    )
    events = detect_structure_events(
        swings,
        _prices(16, 9.0, {8: 9.0, 15: 12.5}),
        _prices(16, 9.0, {8: 11.0, 15: 13.0}),
    )

    assert [event.index for event in events] == [8, 15], f"实际事件：{events}"
    assert events[0].kind is StructureEventKind.BOS
    assert events[1].kind is StructureEventKind.BOS
    assert events[1].trend_before is TrendBias.BULLISH
    assert events[1].trend_after is TrendBias.BULLISH
    assert events[1].level_price == 12.0


def test_close_below_last_low_after_uptrend_is_choch() -> None:
    swings = (_swing(2, PivotKind.HIGH, 10.0), _swing(5, PivotKind.LOW, 8.0))
    events = detect_structure_events(
        swings,
        _prices(13, 9.0, {8: 9.0, 12: 7.5}),
        _prices(13, 9.0, {8: 11.0, 12: 7.0}),
    )

    assert [event.index for event in events] == [8, 12], f"实际事件：{events}"
    assert events[1].kind is StructureEventKind.CHOCH
    assert events[1].trend_before is TrendBias.BULLISH
    assert events[1].trend_after is TrendBias.BEARISH
    assert events[1].level_price == 8.0


def test_choch_then_continuation_is_bos() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 10.0),
        _swing(5, PivotKind.LOW, 8.0),
        _swing(13, PivotKind.LOW, 6.0),
    )
    events = detect_structure_events(
        swings,
        _prices(18, 9.0, {8: 9.0, 12: 7.5, 16: 5.0}),
        _prices(18, 9.0, {8: 11.0, 12: 7.0, 16: 5.5}),
    )

    assert [event.index for event in events] == [8, 12, 16], f"实际事件：{events}"
    assert [event.kind for event in events] == [
        StructureEventKind.BOS,
        StructureEventKind.CHOCH,
        StructureEventKind.BOS,
    ]
    assert events[2].trend_before is TrendBias.BEARISH
    assert events[2].trend_after is TrendBias.BEARISH


def test_stale_high_confirmed_below_close_is_not_used() -> None:
    swings = (_swing(2, PivotKind.HIGH, 10.0),)
    events = detect_structure_events(
        swings,
        _prices(9, 11.0),
        _prices(9, 11.0),
    )

    assert events == (), "确认时收盘已高于该高点，属于陈旧 level，不应产生 BOS"


def test_stale_low_confirmed_above_close_is_not_used() -> None:
    swings = (_swing(2, PivotKind.LOW, 8.0),)
    events = detect_structure_events(
        swings,
        _prices(9, 7.0),
        _prices(9, 7.0),
    )

    assert events == (), "确认时收盘已低于该低点，属于陈旧 level，不应产生 BOS"


def test_close_equal_to_level_at_confirmation_is_kept() -> None:
    swings = (_swing(2, PivotKind.HIGH, 10.0),)
    events = detect_structure_events(
        swings,
        _prices(9, 9.0, {4: 9.0, 8: 9.0}),
        _prices(9, 9.0, {4: 10.0, 8: 11.0}),
    )

    assert [event.index for event in events] == [8], "确认根收盘等于 level 不算陈旧"


def test_swing_confirmed_on_break_bar_is_not_used() -> None:
    swings = (_swing(5, PivotKind.HIGH, 10.0),)
    events = detect_structure_events(
        swings,
        _prices(9, 9.0, {7: 9.0, 8: 9.0}),
        _prices(9, 9.0, {7: 10.0, 8: 11.0}),
    )

    assert [event.index for event in events] == [8], "确认根当根不能使用该摆动点"
    assert events[0].level_confirm_index == 7


def test_close_equal_to_level_is_not_a_break() -> None:
    swings = (_swing(2, PivotKind.HIGH, 10.0),)
    events = detect_structure_events(
        swings,
        _prices(10, 9.0, {8: 10.0, 9: 10.1}),
        _prices(10, 9.0, {8: 10.0, 9: 10.01}),
    )

    assert [event.index for event in events] == [9], "收盘等于 level 不算突破"


def test_future_bars_do_not_change_prior_events() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 10.0),
        _swing(5, PivotKind.LOW, 8.0),
        _swing(13, PivotKind.LOW, 6.0),
    )
    open_full = _prices(18, 9.0, {8: 9.0, 12: 7.5, 16: 5.0})
    close_full = _prices(18, 9.0, {8: 11.0, 12: 7.0, 16: 5.5})
    prefix = 13

    full = detect_structure_events(swings, open_full, close_full)
    truncated = detect_structure_events(
        swings, open_full[:prefix], close_full[:prefix]
    )

    assert truncated == tuple(event for event in full if event.index < prefix)


def test_as_of_visibility_truncates_events() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 10.0),
        _swing(5, PivotKind.LOW, 8.0),
        _swing(13, PivotKind.LOW, 6.0),
    )
    events = detect_structure_events(
        swings,
        _prices(18, 9.0, {8: 9.0, 12: 7.5, 16: 5.0}),
        _prices(18, 9.0, {8: 11.0, 12: 7.0, 16: 5.5}),
    )

    visible = structure_events_visible_at(events, 10)

    assert [event.index for event in visible] == [8]
    assert visible == tuple(event for event in events if event.index <= 10)


def test_empty_swings_returns_empty() -> None:
    events = detect_structure_events((), _prices(5, 9.0), _prices(5, 9.0))

    assert events == ()


def test_open_close_length_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        detect_structure_events((), _prices(5, 9.0), _prices(4, 9.0))


def test_level_confirm_index_always_before_event_index() -> None:
    swings = (
        _swing(2, PivotKind.HIGH, 10.0),
        _swing(5, PivotKind.LOW, 8.0),
        _swing(13, PivotKind.LOW, 6.0),
    )
    events = detect_structure_events(
        swings,
        _prices(18, 9.0, {8: 9.0, 12: 7.5, 16: 5.0}),
        _prices(18, 9.0, {8: 11.0, 12: 7.0, 16: 5.5}),
    )

    assert events, "前置条件：需要至少一个事件"
    assert all(event.level_confirm_index < event.index for event in events)
