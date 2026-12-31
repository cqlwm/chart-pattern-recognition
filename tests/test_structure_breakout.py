"""Zigzag 结构突破事实层测试：BOS/CHoCH、level 消费、因果、缓冲与标签。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.structure_breakout import (
    STRUCTURE_BREAK_VERSION,
    StructureBreakSpec,
    detect_structure_breaks,
)
from chart_pattern_recognition.analysis.structure_events import (
    StructureEventKind,
    TrendBias,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    kind: PivotKind,
    price: float,
    confirm: int,
    *,
    confirmed: bool = True,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=confirm if confirmed else None,
    )


def _close(
    n: int,
    default: float = 9.0,
    overrides: dict[int, float] | None = None,
) -> np.ndarray:
    values = np.full(n, default, dtype=np.float64)
    for index, value in (overrides or {}).items():
        values[index] = value
    return values


def _atr(n: int, default: float = 1.0) -> np.ndarray:
    return np.full(n, default, dtype=np.float64)


def test_first_break_without_prior_trend_is_bos_up() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 4), _pivot(6, PivotKind.LOW, 8.0, 8))
    events = detect_structure_breaks(
        pivots, _close(12, overrides={8: 11.0}), _atr(12)
    )

    assert len(events) == 1, f"应只有一个事件，实际 {events}"
    event = events[0]
    assert event.kind is StructureEventKind.BOS
    assert event.direction == 1
    assert event.index == 8
    assert event.level_price == 10.0
    assert event.level_confirm_index == 4
    assert event.trend_before is TrendBias.NEUTRAL
    assert event.trend_after is TrendBias.BULLISH
    assert event.bars_since_confirm == 4
    assert event.break_distance_atr == pytest.approx(1.0)
    assert event.level_label is PivotLabel.NA
    assert event.level_delta_atr is None
    assert event.structure_stop is None
    assert event.stop_distance_atr is None


def test_close_below_last_low_after_bos_up_is_choch_down() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 4), _pivot(6, PivotKind.LOW, 8.0, 8))
    events = detect_structure_breaks(
        pivots, _close(12, overrides={8: 11.0, 9: 7.5}), _atr(12)
    )

    assert [event.kind for event in events] == [
        StructureEventKind.BOS,
        StructureEventKind.CHOCH,
    ], f"实际事件：{events}"
    event = events[1]
    assert event.direction == -1
    assert event.index == 9
    assert event.level_price == 8.0
    assert event.trend_before is TrendBias.BULLISH
    assert event.trend_after is TrendBias.BEARISH
    assert event.bars_since_confirm == 1
    assert event.structure_stop == 10.0
    assert event.stop_distance_atr == pytest.approx(2.5)


def test_consumed_level_does_not_fire_again_until_new_pivot() -> None:
    pivots = (
        _pivot(2, PivotKind.HIGH, 10.0, 4),
        _pivot(6, PivotKind.LOW, 8.0, 8),
        _pivot(10, PivotKind.HIGH, 9.0, 12),
        _pivot(13, PivotKind.LOW, 6.0, 15),
    )
    events = detect_structure_breaks(
        pivots,
        _close(17, overrides={8: 11.0, 9: 7.5, 10: 7.4, 16: 5.5}),
        _atr(17),
    )

    assert [event.index for event in events] == [8, 9, 16], f"实际事件：{events}"
    assert [event.kind for event in events] == [
        StructureEventKind.BOS,
        StructureEventKind.CHOCH,
        StructureEventKind.BOS,
    ]
    assert events[2].level_price == 6.0
    assert events[2].trend_before is TrendBias.BEARISH


def test_older_low_is_not_an_active_level_after_choch() -> None:
    pivots = (
        _pivot(0, PivotKind.LOW, 5.0, 2),
        _pivot(2, PivotKind.HIGH, 10.0, 4),
        _pivot(6, PivotKind.LOW, 8.0, 8),
    )
    events = detect_structure_breaks(
        pivots,
        _close(11, overrides={8: 11.0, 9: 7.5, 10: 4.5}),
        _atr(11),
    )

    assert [event.index for event in events] == [8, 9], f"实际事件：{events}"
    assert all(event.level_price != 5.0 for event in events)


def test_pivot_is_not_usable_on_its_confirm_bar() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 5),)
    events = detect_structure_breaks(
        pivots, _close(9, overrides={5: 11.0, 6: 11.0}), _atr(9)
    )

    assert [event.index for event in events] == [6], f"实际事件：{events}"
    assert events[0].bars_since_confirm == 1


def test_buffer_requires_close_beyond_level_by_margin() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 4),)
    events = detect_structure_breaks(
        pivots,
        _close(12, overrides={8: 10.3, 9: 10.6}),
        _atr(12),
        spec=StructureBreakSpec(buffer_atr=0.5),
    )

    assert [event.index for event in events] == [9], f"实际事件：{events}"
    assert events[0].break_distance_atr == pytest.approx(0.6)


def test_broken_high_label_and_delta_use_previous_same_kind_pivot() -> None:
    pivots = (
        _pivot(2, PivotKind.HIGH, 10.0, 4),
        _pivot(6, PivotKind.LOW, 8.0, 8),
        _pivot(10, PivotKind.HIGH, 12.0, 12),
        _pivot(14, PivotKind.LOW, 9.5, 16),
        _pivot(18, PivotKind.HIGH, 13.0, 20),
    )
    events = detect_structure_breaks(
        pivots, _close(23, default=9.8, overrides={21: 14.0}), _atr(23)
    )

    assert len(events) == 1, f"应只有一个事件，实际 {events}"
    event = events[0]
    assert event.level_price == 13.0
    assert event.level_label is PivotLabel.HH
    assert event.level_delta_atr == pytest.approx(1.0)
    assert event.structure_stop == 9.5
    assert event.stop_distance_atr == pytest.approx(4.5)


def test_choch_up_after_bearish_bos_labels_lower_high() -> None:
    pivots = (
        _pivot(2, PivotKind.HIGH, 10.0, 4),
        _pivot(6, PivotKind.LOW, 8.0, 7),
        _pivot(10, PivotKind.HIGH, 9.0, 12),
    )
    events = detect_structure_breaks(
        pivots, _close(15, default=7.5, overrides={8: 7.0, 13: 9.5}), _atr(15)
    )

    assert [event.kind for event in events] == [
        StructureEventKind.BOS,
        StructureEventKind.CHOCH,
    ], f"实际事件：{events}"
    event = events[1]
    assert event.trend_before is TrendBias.BEARISH
    assert event.trend_after is TrendBias.BULLISH
    assert event.level_label is PivotLabel.LH
    assert event.level_delta_atr == pytest.approx(-1.0)


def test_structure_stop_is_none_when_it_is_on_the_wrong_side() -> None:
    pivots = (_pivot(0, PivotKind.LOW, 17.0, 2), _pivot(2, PivotKind.HIGH, 10.0, 4))
    events = detect_structure_breaks(
        pivots, _close(8, default=17.5, overrides={5: 16.0}), _atr(8)
    )

    assert len(events) == 1, f"应只有一个事件，实际 {events}"
    assert events[0].structure_stop is None
    assert events[0].stop_distance_atr is None


def test_unconfirmed_pivot_is_ignored() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 0, confirmed=False),)
    events = detect_structure_breaks(
        pivots, _close(10, overrides={8: 11.0}), _atr(10)
    )

    assert events == ()


def test_reclaim_is_none_when_sample_ends_too_early() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 4),)
    events = detect_structure_breaks(
        pivots, _close(9, overrides={8: 11.0}), _atr(9)
    )

    assert len(events) == 1
    assert events[0].reclaim_within_bars is None


def test_reclaim_flag_marks_close_back_inside_window() -> None:
    pivots = (_pivot(2, PivotKind.HIGH, 10.0, 4),)
    events = detect_structure_breaks(
        pivots,
        _close(12, overrides={8: 11.0, 9: 9.9}),
        _atr(12),
        spec=StructureBreakSpec(reclaim_bars=3),
    )

    assert len(events) == 1
    assert events[0].reclaim_within_bars is True


def test_validation_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError, match="close 必须一维"):
        detect_structure_breaks((), np.ones((2, 2)), np.ones(4))
    with pytest.raises(ValueError, match="atr 长度必须与 close 一致"):
        detect_structure_breaks((), np.ones(4), np.ones(3))
    with pytest.raises(ValueError, match="buffer_atr 不能为负"):
        StructureBreakSpec(buffer_atr=-0.1)
    with pytest.raises(ValueError, match="reclaim_bars 必须 >= 1"):
        StructureBreakSpec(reclaim_bars=0)
    with pytest.raises(ValueError, match="version 不能为空"):
        StructureBreakSpec(version="")


def test_version_is_frozen() -> None:
    assert STRUCTURE_BREAK_VERSION == "zigzag-break-v1"
