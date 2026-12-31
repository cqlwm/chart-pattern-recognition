from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.evaluation.alpha_flip_lead import (
    DEFAULT_LEAD_SPEC,
    LeadEvent,
    LeadSpec,
    PrecursorKind,
    Segment,
    alpha_break_index,
    alpha_turn_index,
    analyze,
    barrier_r,
    build_events,
    forward_excursion,
    mfi_gate_index,
    render_markdown,
    summarize_group,
    trend_segments,
)

_TEST_SPEC = LeadSpec(
    atr_period=8,
    atr_multiple=1.0,
    warmup=20,
    horizon=10,
    flip_horizon=5,
    stop_atr=1.0,
    targets=(1.0, 2.0, 3.0),
    cost=0.0014,
    max_controls=3,
    control_gap=2,
    min_samples=5,
)


def _sine_frame(bars: int = 800, period: float = 40.0) -> pd.DataFrame:
    """可产生多次 AlphaTrend 翻转的正弦行情。"""
    index = np.arange(bars, dtype=np.float64)
    close = 100.0 + 5.0 * np.sin(2.0 * math.pi * index / period)
    return pd.DataFrame(
        {
            "time": (index.astype(np.int64) + 1) * 300,
            "open": close,
            "high": close + 0.6,
            "low": close - 0.6,
            "close": close,
            "volume": 100.0 + 30.0 * np.cos(2.0 * math.pi * index / period),
        }
    )


def _event(
    *,
    symbol: str = "BTCUSDT",
    kind: PrecursorKind = PrecursorKind.MFI_GATE,
    event_index: int = 100,
    segment_direction: int = 1,
    flip_index: int | None = 110,
    lead_bars: int | None = 10,
    flip_within: bool = True,
    observable: bool = True,
    extreme_gap_atr: float = 2.0,
    event_to_flip_atr: float = 1.0,
    mfe: float = 1.0,
    mae: float = -1.0,
    net_r: tuple[float, ...] = (0.5, 0.4, 0.3),
) -> LeadEvent:
    direction = -segment_direction
    return LeadEvent(
        symbol=symbol,
        kind=kind,
        event_index=event_index,
        entry_time=event_index * 300,
        segment_direction=segment_direction,
        direction=direction,
        flip_index=flip_index,
        lead_bars=lead_bars,
        flip_within=flip_within,
        observable=observable,
        extreme_gap_atr=extreme_gap_atr,
        event_to_flip_atr=event_to_flip_atr,
        mfe=mfe,
        mae=mae,
        net_r=net_r,
    )


# ---------------------------------------------------------------- 趋势段


def test_trend_segments_split_by_sign_and_skip_zero() -> None:
    segments = trend_segments(np.array([0, 1, 1, -1, -1, 1], dtype=np.int64))

    assert segments == (
        Segment(start=1, end=2, direction=1),
        Segment(start=3, end=4, direction=-1),
        Segment(start=5, end=5, direction=1),
    )


def test_trend_segments_skip_warmup() -> None:
    segments = trend_segments(
        np.array([1, 1, -1, -1, -1], dtype=np.int64), min_index=2
    )

    assert segments == (Segment(start=2, end=4, direction=-1),)


# ---------------------------------------------------------------- 前兆识别


def test_mfi_gate_detects_downward_cross_in_long_segment() -> None:
    mfi = np.array([60.0, 55.0, 45.0, 40.0])

    assert mfi_gate_index(mfi, Segment(0, 3, 1)) == 2


def test_mfi_gate_detects_upward_cross_in_short_segment() -> None:
    mfi = np.array([40.0, 45.0, 55.0, 60.0])

    assert mfi_gate_index(mfi, Segment(0, 3, -1)) == 2


def test_mfi_gate_ignores_na_and_no_cross() -> None:
    mfi = np.array([60.0, 55.0, 52.0])

    assert mfi_gate_index(mfi, Segment(0, 2, 1)) is None
    assert mfi_gate_index(
        np.array([np.nan, 60.0, 45.0]), Segment(0, 2, 1)
    ) == 2


def test_alpha_break_requires_fresh_cross_below_line() -> None:
    close = np.array([100.0, 99.0, 98.0])
    alpha = np.array([95.0, 97.0, 99.0])

    assert alpha_break_index(close, alpha, Segment(0, 2, 1)) == 2


def test_alpha_break_returns_none_when_close_stays_above_line() -> None:
    close = np.array([100.0, 99.0, 98.0])
    alpha = np.array([95.0, 97.0, 96.0])

    assert alpha_break_index(close, alpha, Segment(0, 2, 1)) is None


def test_alpha_break_short_segment_is_mirrored() -> None:
    close = np.array([100.0, 101.0, 99.0])
    alpha = np.array([105.0, 100.0, 98.0])

    assert alpha_break_index(close, alpha, Segment(0, 2, -1)) == 1


def test_alpha_turn_detects_first_stall_in_long_segment() -> None:
    alpha = np.array([10.0, 11.0, 11.0, 10.5])

    assert alpha_turn_index(alpha, Segment(0, 3, 1)) == 2


def test_alpha_turn_detects_first_stall_in_short_segment() -> None:
    alpha = np.array([10.0, 9.0, 9.0, 9.5])

    assert alpha_turn_index(alpha, Segment(0, 3, -1)) == 2


def test_alpha_turn_returns_none_while_alpha_still_trends() -> None:
    assert alpha_turn_index(np.array([10.0, 10.5, 11.0]), Segment(0, 2, 1)) is None
    assert alpha_turn_index(np.array([10.0, 9.5, 9.0]), Segment(0, 2, -1)) is None


# ---------------------------------------------------------------- 前向尺


def test_forward_excursion_long_and_short_are_mirrored() -> None:
    high = np.array([10.0, 12.0, 11.0])
    low = np.array([9.0, 8.0, 9.0])
    close = np.array([10.0, 11.0, 10.0])
    atr = np.ones(3)

    long_mfe, long_mae = forward_excursion(
        high, low, close, atr, index=0, direction=1, horizon=2
    )
    short_mfe, short_mae = forward_excursion(
        high, low, close, atr, index=0, direction=-1, horizon=2
    )

    assert long_mfe == pytest.approx(2.0)
    assert long_mae == pytest.approx(-2.0)
    assert short_mfe == pytest.approx(2.0)
    assert short_mae == pytest.approx(-2.0)


def test_forward_excursion_at_last_bar_is_zero() -> None:
    high = np.array([10.0, 12.0])
    low = np.array([9.0, 8.0])
    close = np.array([10.0, 11.0])
    atr = np.ones(2)

    assert forward_excursion(
        high, low, close, atr, index=1, direction=1, horizon=5
    ) == (0.0, 0.0)


def test_barrier_r_hits_target_before_stop_after_costs() -> None:
    high = np.array([100.0, 102.0, 104.0])
    low = np.array([100.0, 100.0, 101.0])
    close = np.array([100.0, 101.0, 103.0])
    atr = np.ones(3)

    value = barrier_r(
        high,
        low,
        close,
        atr,
        index=0,
        direction=1,
        stop_atr=1.0,
        target_r=2.0,
        horizon=2,
        cost=0.0014,
    )

    assert value == pytest.approx(2.0 - 0.14)


def test_barrier_r_stop_has_priority_when_same_bar_hits_both() -> None:
    high = np.array([100.0, 102.0])
    low = np.array([100.0, 99.0])
    close = np.array([100.0, 101.0])
    atr = np.ones(2)

    value = barrier_r(
        high,
        low,
        close,
        atr,
        index=0,
        direction=1,
        stop_atr=1.0,
        target_r=2.0,
        horizon=1,
        cost=0.0014,
    )

    assert value == pytest.approx(-1.0 - 0.14)


def test_barrier_r_timeout_marks_to_close() -> None:
    high = np.array([100.0, 100.5])
    low = np.array([100.0, 99.5])
    close = np.array([100.0, 100.2])
    atr = np.ones(2)

    value = barrier_r(
        high,
        low,
        close,
        atr,
        index=0,
        direction=1,
        stop_atr=1.0,
        target_r=3.0,
        horizon=1,
        cost=0.0014,
    )

    assert value == pytest.approx(0.2 - 0.14)


def test_barrier_r_short_target_is_mirrored() -> None:
    high = np.array([100.0, 100.0])
    low = np.array([100.0, 98.0])
    close = np.array([100.0, 99.0])
    atr = np.ones(2)

    value = barrier_r(
        high,
        low,
        close,
        atr,
        index=0,
        direction=-1,
        stop_atr=1.0,
        target_r=2.0,
        horizon=1,
        cost=0.0014,
    )

    assert value == pytest.approx(2.0 - 0.14)


def test_barrier_r_returns_nan_for_invalid_atr() -> None:
    arrays = np.array([100.0, 101.0])

    value = barrier_r(
        arrays,
        arrays,
        arrays,
        np.array([0.0, 1.0]),
        index=0,
        direction=1,
        stop_atr=1.0,
        target_r=2.0,
        horizon=1,
        cost=0.0,
    )

    assert math.isnan(value)


# ---------------------------------------------------------------- 事件构建


def test_build_events_produces_all_precursor_kinds() -> None:
    events = build_events(_sine_frame(), "BTCUSDT", _TEST_SPEC)

    kinds = {event.kind for event in events}
    assert PrecursorKind.MFI_GATE in kinds
    assert PrecursorKind.ALPHA_BREAK in kinds
    assert PrecursorKind.ALPHA_TURN in kinds
    assert PrecursorKind.FLIP in kinds
    assert PrecursorKind.CONTROL in kinds


def test_build_events_flip_events_match_breakout_bars() -> None:
    frame = _sine_frame()
    out = alpha_trend_indicator(frame, atr_multiple=1.0, period=8)
    breakout = out["is_breakout"].to_numpy(dtype=np.bool_)

    flips = [
        event
        for event in build_events(frame, "BTCUSDT", _TEST_SPEC)
        if event.kind == PrecursorKind.FLIP
    ]

    assert len(flips) > 5
    for event in flips:
        assert breakout[event.event_index], "翻转参考必须落在突破根"
        assert event.lead_bars == 0
        assert event.event_to_flip_atr == pytest.approx(0.0)
        assert event.direction == -event.segment_direction


def test_build_events_precursor_lead_bars_are_consistent() -> None:
    events = build_events(_sine_frame(), "BTCUSDT", _TEST_SPEC)

    for event in events:
        if event.kind in (
            PrecursorKind.MFI_GATE,
            PrecursorKind.ALPHA_BREAK,
            PrecursorKind.ALPHA_TURN,
        ):
            assert event.lead_bars is not None
            assert event.lead_bars >= 1
            assert event.flip_index is not None
            assert event.lead_bars == event.flip_index - event.event_index
            if event.flip_within:
                assert event.lead_bars <= _TEST_SPEC.flip_horizon


def test_build_events_event_features_are_not_contaminated_by_future_bars() -> None:
    frame = _sine_frame()
    events = build_events(frame, "BTCUSDT", _TEST_SPEC)
    target = next(
        event
        for event in events
        if event.kind == PrecursorKind.ALPHA_TURN and event.event_index < 700
    )

    mutated = frame.copy()
    cutoff = target.event_index + 20
    mutated.loc[cutoff:, ["open", "high", "low", "close"]] *= 3.0
    mutated.loc[cutoff:, "volume"] *= 5.0
    rebuilt = build_events(mutated, "BTCUSDT", _TEST_SPEC)
    same = [
        event
        for event in rebuilt
        if event.kind == target.kind and event.event_index == target.event_index
    ]

    assert same, "同一前兆事件应仍被识别"
    assert same[0].extreme_gap_atr == pytest.approx(target.extreme_gap_atr)
    assert same[0].entry_time == target.entry_time


def test_build_events_controls_stay_off_precursor_bars() -> None:
    events = build_events(_sine_frame(), "BTCUSDT", _TEST_SPEC)
    by_symbol: dict[str, list[LeadEvent]] = {}
    for event in events:
        by_symbol.setdefault(event.symbol, []).append(event)

    for symbol, group in by_symbol.items():
        controls = [event for event in group if event.kind == PrecursorKind.CONTROL]
        precursors = [
            event
            for event in group
            if event.kind
            in (
                PrecursorKind.MFI_GATE,
                PrecursorKind.ALPHA_BREAK,
                PrecursorKind.ALPHA_TURN,
            )
        ]
        for control in controls:
            for precursor in precursors:
                distance = abs(control.event_index - precursor.event_index)
                assert distance == 0 or distance > _TEST_SPEC.control_gap, (
                    f"{symbol} 的对照 {control.event_index} 距前兆 "
                    f"{precursor.event_index} 太近"
                )


# ---------------------------------------------------------------- 汇总


def test_summarize_group_flip_rate_uses_observable_denominator() -> None:
    events = [
        _event(observable=True, flip_within=True),
        _event(observable=True, flip_within=False),
        _event(observable=False, flip_within=False),
    ]

    summary = summarize_group(PrecursorKind.MFI_GATE, events, _TEST_SPEC)

    assert summary.n == 3
    assert summary.observable_n == 2
    assert summary.flip_within_n == 1
    assert summary.flip_rate == pytest.approx(0.5)


def test_summarize_group_breadth_counts_positive_symbol_means() -> None:
    events = [
        _event(symbol="A", net_r=(1.0, 0.0, -0.1)),
        _event(symbol="A", net_r=(0.5, 0.0, -0.1)),
        _event(symbol="B", net_r=(-0.2, 0.0, -0.1)),
    ]

    summary = summarize_group(PrecursorKind.MFI_GATE, events, _TEST_SPEC)

    assert summary.net_r_mean[0] == pytest.approx((1.0 + 0.5 - 0.2) / 3.0)
    assert summary.breadth == (1, 0, 0), "只有 A 的 1R 均值为正"
    assert summary.symbols_with_data == 2


def test_summarize_group_empty_is_nan_and_zero_breadth() -> None:
    summary = summarize_group(PrecursorKind.MFI_GATE, [], _TEST_SPEC)

    assert summary.n == 0
    assert math.isnan(summary.flip_rate)
    assert summary.breadth == (0, 0, 0)
    assert summary.symbols_with_data == 0


def test_analyze_builds_groups_comparisons_and_serializable_report() -> None:
    events = [
        _event(kind=PrecursorKind.MFI_GATE, symbol="A", net_r=(0.5, 0.4, 0.3)),
        _event(kind=PrecursorKind.MFI_GATE, symbol="B", net_r=(0.4, 0.3, 0.2)),
        _event(kind=PrecursorKind.ALPHA_BREAK, symbol="A", net_r=(0.2, 0.1, 0.0)),
        _event(kind=PrecursorKind.ALPHA_TURN, symbol="A", net_r=(0.1, 0.0, -0.1)),
        _event(kind=PrecursorKind.FLIP, symbol="A", net_r=(0.3, 0.2, 0.1)),
        _event(kind=PrecursorKind.CONTROL, symbol="A", net_r=(-0.1, -0.2, -0.3)),
        _event(kind=PrecursorKind.CONTROL, symbol="B", net_r=(-0.2, -0.3, -0.4)),
    ]

    report = analyze(events, market="usdm", interval="4h", spec=_TEST_SPEC)

    assert len(report.groups) == len(PrecursorKind)
    assert report.comparisons, "前兆组必须有对照比较"
    assert any(
        comparison.kind == PrecursorKind.FLIP
        for comparison in report.comparisons
    ), "翻转参考组也应与随机对照比较"
    assert json.dumps(report.to_dict(), ensure_ascii=False)
    assert len(report.by_symbol) == 2
    assert len(report.by_direction) == 2


def test_render_markdown_contains_lead_and_outcome_sections() -> None:
    events = [
        _event(kind=PrecursorKind.MFI_GATE, symbol="A", net_r=(0.5, 0.4, 0.3)),
        _event(kind=PrecursorKind.CONTROL, symbol="A", net_r=(-0.1, -0.2, -0.3)),
    ]
    report = analyze(events, market="usdm", interval="4h", spec=_TEST_SPEC)

    markdown = render_markdown(report)

    assert "## 领先性" in markdown
    assert "## 前向结果" in markdown
    assert "## 对照比较" in markdown
    assert "随机对照" in markdown


# ---------------------------------------------------------------- 参数


def test_lead_spec_rejects_non_positive_horizon() -> None:
    with pytest.raises(ValueError):
        LeadSpec(horizon=0)


def test_lead_spec_rejects_empty_targets() -> None:
    with pytest.raises(ValueError):
        LeadSpec(targets=())


def test_default_spec_is_conservative() -> None:
    assert DEFAULT_LEAD_SPEC.targets == (1.0, 2.0, 3.0)
    assert DEFAULT_LEAD_SPEC.cost == pytest.approx(0.0014)
    assert DEFAULT_LEAD_SPEC.flip_horizon < DEFAULT_LEAD_SPEC.horizon
