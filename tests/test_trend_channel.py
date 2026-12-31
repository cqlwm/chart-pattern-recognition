"""趋势通道测试：两点线性线、AlphaTrend 确认与 re-arm 状态机。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.trend_channel import (
    BreakTrigger,
    ChannelRole,
    ChannelSide,
    build_trend_channel,
    latest_channel_lines,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    kind: PivotKind,
    price: float,
    *,
    confirm_index: int,
    confirmed: bool = True,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=confirm_index if confirmed else None,
    )


def _rising_lows() -> tuple[ZigzagPivot, ...]:
    """低点 100@2 → 110@6，斜率 +2.5/根，8 根起可知。"""
    return (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=8),
    )


def _falling_highs() -> tuple[ZigzagPivot, ...]:
    """高点 120@2 → 110@6，斜率 -2.5/根，8 根起可知。"""
    return (
        _pivot(2, PivotKind.HIGH, 120.0, confirm_index=5),
        _pivot(6, PivotKind.HIGH, 110.0, confirm_index=8),
    )


def _closes(
    values: dict[int, float] | None = None,
    length: int = 12,
    fill: float = 200.0,
) -> np.ndarray:
    close = np.full(length, fill, dtype=np.float64)
    for index, value in (values or {}).items():
        close[index] = value
    return close


def _trend(
    values: dict[int, float] | None = None,
    length: int = 12,
    fill: float = -1.0,
) -> np.ndarray:
    trend = np.full(length, fill, dtype=np.float64)
    for index, value in (values or {}).items():
        trend[index] = value
    return trend


def test_rising_lows_form_lower_line() -> None:
    result = build_trend_channel(
        _rising_lows(),
        _closes(),
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert result.version == "trend-channel-v4"
    assert len(result.lines) == 1
    line = result.lines[0]
    assert line.role is ChannelRole.LOWER
    assert (line.first_index, line.first_price) == (2, 100.0)
    assert (line.second_index, line.second_price) == (6, 110.0)
    assert line.slope == pytest.approx(2.5)
    assert line.valid_from == 8
    assert line.valid_until is None
    assert line.value_at(9) == pytest.approx(117.5)


def test_trend_already_bearish_marks_short_at_break() -> None:
    close = _closes({8: 116.0, 9: 114.0, 10: 121.0, 11: 130.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert len(result.breaks) == 1, "同一根穿越只报一次"
    event = result.breaks[0]
    assert event.side is ChannelSide.SHORT
    assert event.role is ChannelRole.LOWER
    assert event.index == 9
    assert event.break_index == 9
    assert event.trigger is BreakTrigger.BREAK
    assert event.price == pytest.approx(114.0)
    assert event.line_price == pytest.approx(117.5)


def test_close_exactly_on_lower_line_is_not_a_break() -> None:
    close = _closes({8: 116.0, 9: 117.5})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=9,
    )

    assert result.breaks == (), "收盘等于线属于线内，必须用严格小于"


def test_line_born_outside_does_not_fire() -> None:
    # 8 根处线值 115，收盘 110 已在线外：出生即破，不补报。
    # 9 根回到线内（120 > 117.5），10 根再次跌破 120 才报。
    close = _closes({8: 110.0, 9: 120.0, 10: 110.0, 11: 110.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert [event.index for event in result.breaks] == [10]


def test_born_broken_confirms_on_later_flip() -> None:
    # 8 根下沿一出现价格就在线外（110 < 115）：不立即标记；
    # 9 根仍在线外且 AlphaTrend 转空 → 在 9 根确认做空。
    close = _closes({8: 110.0, 9: 116.0, 10: 110.0, 11: 110.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend({8: 1.0, 9: -1.0, 10: -1.0, 11: -1.0}),
        settled_index=11,
    )

    assert len(result.breaks) == 1
    event = result.breaks[0]
    assert event.index == 9
    assert event.break_index == 8
    assert event.trigger is BreakTrigger.TREND_CONFIRM
    assert event.price == pytest.approx(116.0)
    assert event.line_price == pytest.approx(115.0)


def test_born_broken_already_bearish_still_needs_flip() -> None:
    close = _closes({8: 110.0, 9: 116.0, 10: 118.0, 11: 118.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert result.breaks == (), "出生即破不在出生根标记，也不因一直同向而补报"


def test_born_broken_reentry_invalidates_candidate() -> None:
    # 8 根出生即破；9 根收盘回到线内 → 候选作废；10 根重新跌破按 break 标记。
    close = _closes({8: 110.0, 9: 118.0, 10: 119.0, 11: 119.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend({8: 1.0, 9: -1.0, 10: -1.0, 11: -1.0}),
        settled_index=11,
    )

    assert [event.index for event in result.breaks] == [10]
    assert result.breaks[0].trigger is BreakTrigger.BREAK
    assert result.breaks[0].break_index == 10


def test_born_broken_upper_confirms_long() -> None:
    # 上沿出生在 8 根（线值 105），收盘 110 已在线外；9 根仍高于线且转多。
    close = _closes({8: 110.0, 9: 106.0, 10: 95.0, 11: 90.0})

    result = build_trend_channel(
        _falling_highs(),
        close,
        alpha_trend=_trend({8: -1.0, 9: 1.0, 10: 1.0, 11: 1.0}),
        settled_index=11,
    )

    assert len(result.breaks) == 1
    event = result.breaks[0]
    assert event.side is ChannelSide.LONG
    assert event.index == 9
    assert event.break_index == 8
    assert event.trigger is BreakTrigger.TREND_CONFIRM


def test_break_rearms_after_close_returns_inside() -> None:
    close = _closes({8: 116.0, 9: 114.0, 10: 130.0, 11: 110.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert [event.index for event in result.breaks] == [9, 11]


def test_falling_lows_do_not_trigger_short() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 90.0, confirm_index=8),
    )
    # 线值 85@8、82.5@9；收盘 90 → 80，几何上破线但斜率向下，不构成上涨趋势。
    close = _closes({8: 90.0, 9: 80.0, 10: 80.0, 11: 80.0})

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert result.lines[0].slope < 0
    assert result.breaks == ()


def test_trend_already_bullish_marks_long_at_break() -> None:
    # 线值 105@8、102.5@9；收盘 100 → 104。
    close = _closes({8: 100.0, 9: 104.0, 10: 95.0, 11: 90.0})

    result = build_trend_channel(
        _falling_highs(),
        close,
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert [line.role for line in result.lines] == [ChannelRole.UPPER]
    assert len(result.breaks) == 1
    event = result.breaks[0]
    assert event.side is ChannelSide.LONG
    assert event.index == 9
    assert event.trigger is BreakTrigger.BREAK
    assert event.line_price == pytest.approx(102.5)


def test_rising_highs_do_not_trigger_long() -> None:
    pivots = (
        _pivot(2, PivotKind.HIGH, 110.0, confirm_index=5),
        _pivot(6, PivotKind.HIGH, 120.0, confirm_index=8),
    )
    # 线值 125@8、127.5@9；收盘 124 → 130，几何升破但高点抬高，不是下跌趋势。
    close = _closes({8: 124.0, 9: 130.0, 10: 130.0, 11: 130.0})

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert result.lines[0].slope > 0
    assert result.breaks == ()


def test_break_without_trend_flip_stays_pending() -> None:
    close = _closes({8: 116.0, 9: 114.0, 10: 118.0, 11: 118.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert result.breaks == (), "AlphaTrend 一直没转空，破线不算卖点"


def test_short_confirms_on_later_bearish_flip() -> None:
    # 9 根跌破后价格守在 120 之下，10 根 AlphaTrend 转空 → 在 10 根标记。
    close = _closes({8: 116.0, 9: 114.0, 10: 118.0, 11: 125.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend({9: 1.0, 10: -1.0, 11: -1.0}),
        settled_index=11,
    )

    assert len(result.breaks) == 1
    event = result.breaks[0]
    assert event.index == 10
    assert event.break_index == 9
    assert event.trigger is BreakTrigger.TREND_CONFIRM
    assert event.price == pytest.approx(118.0)
    assert event.line_price == pytest.approx(117.5), "记录破线当根的线值"


def test_return_inside_invalidates_pending_confirm() -> None:
    # 9 根跌破，10 根收盘回到线内（121 > 120）→ 原突破作废；
    # 11 根再次跌破且 AlphaTrend 已看跌 → 按首次穿越（break）标记。
    close = _closes({8: 116.0, 9: 114.0, 10: 121.0, 11: 120.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend({9: 1.0, 10: -1.0, 11: -1.0}),
        settled_index=11,
    )

    assert [event.index for event in result.breaks] == [11]
    event = result.breaks[0]
    assert event.trigger is BreakTrigger.BREAK
    assert event.break_index == 11


def test_new_line_replaces_pending_confirm() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=8),
        _pivot(8, PivotKind.LOW, 115.0, confirm_index=12),
    )
    # 9 根跌破旧线，12 根新线启用时旧候选被丢弃；新线出生在线内，后续不再破线。
    close = _closes(
        {8: 116.0, 9: 114.0, 10: 118.0, 11: 120.0, 12: 126.0, 13: 128.0},
        length=14,
    )

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend({12: 1.0, 13: -1.0}, length=14, fill=1.0),
        settled_index=13,
    )

    assert result.breaks == ()


def test_all_epoch_lines_are_returned_with_valid_until() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=8),
        _pivot(8, PivotKind.LOW, 115.0, confirm_index=12),
    )
    close = _closes(
        {8: 116.0, 9: 124.0, 10: 126.0, 11: 128.0, 12: 126.0, 13: 128.0},
        length=14,
    )

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=1.0, length=14),
        settled_index=13,
    )

    assert len(result.lines) == 2, "两个低点对产生两条 epoch，都应返回"
    first, second = result.lines
    assert (first.first_index, first.second_index) == (2, 6)
    assert (first.valid_from, first.valid_until) == (8, 11)
    assert (second.first_index, second.second_index) == (6, 8)
    assert (second.valid_from, second.valid_until) == (12, None)


def test_latest_channel_lines_truncates_per_role_only() -> None:
    pivots = (
        _pivot(1, PivotKind.LOW, 100.0, confirm_index=4),
        _pivot(2, PivotKind.HIGH, 120.0, confirm_index=5),
        _pivot(3, PivotKind.LOW, 105.0, confirm_index=6),
        _pivot(4, PivotKind.HIGH, 118.0, confirm_index=7),
        _pivot(5, PivotKind.LOW, 108.0, confirm_index=8),
        _pivot(6, PivotKind.HIGH, 116.0, confirm_index=9),
    )
    close = _closes(length=12)
    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert len(result.lines) == 4
    latest = latest_channel_lines(result.lines, per_role=1)
    assert tuple(line.role for line in latest) == (
        ChannelRole.LOWER,
        ChannelRole.UPPER,
    )
    assert (latest[0].first_index, latest[0].second_index) == (3, 5)
    assert (latest[1].first_index, latest[1].second_index) == (4, 6)

    two = latest_channel_lines(result.lines, per_role=2)
    assert len(two) == 4
    assert tuple(line.role for line in two) == (
        ChannelRole.LOWER,
        ChannelRole.LOWER,
        ChannelRole.UPPER,
        ChannelRole.UPPER,
    )


def test_breaks_from_replaced_lines_are_still_reported() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=8),
        _pivot(8, PivotKind.LOW, 115.0, confirm_index=12),
    )
    # 9 根跌破第一条线（117.5）→ 空头破线；12 根新线启用后旧线不再当前，
    # 但历史破线事件必须保留。
    close = _closes(
        {8: 116.0, 9: 114.0, 10: 118.0, 11: 120.0, 12: 126.0, 13: 128.0},
        length=14,
    )

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=-1.0, length=14),
        settled_index=13,
    )

    assert [event.index for event in result.breaks] == [9]
    assert result.breaks[0].second_index == 6
    assert latest_channel_lines(result.lines, per_role=1)[0].second_index == 8


def test_same_bar_flip_counts_as_break_trigger() -> None:
    close = _closes({8: 116.0, 9: 114.0})

    result = build_trend_channel(
        _rising_lows(),
        close,
        alpha_trend=_trend({8: 1.0, 9: -1.0}),
        settled_index=9,
    )

    assert len(result.breaks) == 1
    assert result.breaks[0].index == 9
    assert result.breaks[0].trigger is BreakTrigger.BREAK


def test_long_confirms_on_later_bullish_flip() -> None:
    # 线值 105@8、102.5@9、100@10；9 根升破后价格守在 100 上方，
    # 10 根 AlphaTrend 转多 → 在 10 根标记。
    close = _closes({8: 100.0, 9: 104.0, 10: 103.0, 11: 95.0})

    result = build_trend_channel(
        _falling_highs(),
        close,
        alpha_trend=_trend({9: -1.0, 10: 1.0, 11: 1.0}),
        settled_index=11,
    )

    assert len(result.breaks) == 1
    event = result.breaks[0]
    assert event.side is ChannelSide.LONG
    assert event.index == 10
    assert event.break_index == 9
    assert event.trigger is BreakTrigger.TREND_CONFIRM
    assert event.line_price == pytest.approx(102.5)


def test_both_roles_are_reported() -> None:
    pivots = (
        _pivot(1, PivotKind.LOW, 100.0, confirm_index=4),
        _pivot(3, PivotKind.HIGH, 120.0, confirm_index=6),
        _pivot(5, PivotKind.LOW, 110.0, confirm_index=8),
        _pivot(7, PivotKind.HIGH, 110.0, confirm_index=10),
    )

    result = build_trend_channel(
        pivots,
        _closes(),
        alpha_trend=_trend(fill=-1.0),
        settled_index=11,
    )

    assert {line.role for line in result.lines} == {
        ChannelRole.LOWER,
        ChannelRole.UPPER,
    }


def test_line_invisible_before_second_confirm_index() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=12),
    )
    close = _closes({8: 50.0, 9: 50.0, 10: 50.0, 11: 50.0})

    result = build_trend_channel(
        pivots,
        close,
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert result.lines == ()
    assert result.breaks == (), "confirm_index=12 的第二低点在 as-of 11 不可见"


def test_unconfirmed_pivots_are_ignored() -> None:
    pivots = _rising_lows() + (
        _pivot(10, PivotKind.LOW, 130.0, confirm_index=99, confirmed=False),
    )

    result = build_trend_channel(
        pivots,
        _closes(),
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert len(result.lines) == 1
    assert result.lines[0].second_index == 6


def test_fewer_than_two_pivots_returns_empty() -> None:
    result = build_trend_channel(
        (_pivot(2, PivotKind.LOW, 100.0, confirm_index=5),),
        _closes(),
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert result.lines == ()
    assert result.breaks == ()


def test_empty_pivots_returns_empty() -> None:
    result = build_trend_channel(
        (),
        _closes(),
        alpha_trend=_trend(fill=1.0),
        settled_index=11,
    )

    assert result.lines == ()
    assert result.breaks == ()


def test_result_is_independent_of_bars_after_settled_index() -> None:
    pivots = _rising_lows()
    close = _closes({8: 116.0, 9: 114.0, 10: 121.0, 11: 130.0})
    trend = _trend(fill=1.0)
    baseline = build_trend_channel(
        pivots,
        close,
        alpha_trend=trend,
        settled_index=9,
    )

    poisoned = close.copy()
    poisoned[10] = 1.0
    poisoned[11] = 1_000_000.0
    poisoned_trend = trend.copy()
    poisoned_trend[10] = -1.0
    poisoned_result = build_trend_channel(
        pivots,
        poisoned,
        alpha_trend=poisoned_trend,
        settled_index=9,
    )

    assert poisoned_result == baseline


def test_rejects_unordered_pivots() -> None:
    pivots = (
        _pivot(6, PivotKind.LOW, 110.0, confirm_index=8),
        _pivot(2, PivotKind.LOW, 100.0, confirm_index=5),
    )

    with pytest.raises(ValueError, match="严格递增"):
        build_trend_channel(
            pivots,
            _closes(),
            alpha_trend=_trend(fill=1.0),
            settled_index=11,
        )


def test_rejects_settled_index_outside_close() -> None:
    with pytest.raises(ValueError, match="settled_index"):
        build_trend_channel(
            _rising_lows(),
            _closes(),
            alpha_trend=_trend(fill=1.0),
            settled_index=12,
        )


def test_rejects_alpha_trend_length_mismatch() -> None:
    with pytest.raises(ValueError, match="alpha_trend"):
        build_trend_channel(
            _rising_lows(),
            _closes(),
            alpha_trend=_trend(fill=1.0, length=5),
            settled_index=11,
        )
