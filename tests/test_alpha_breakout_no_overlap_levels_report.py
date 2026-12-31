"""无重叠确认后的中间腿水平位：触及、收盘突破、趋势时长/幅度。

规则见 `.memory/21-alpha-breakout-no-overlap-levels.md` 的待写口径：
三腿 P0→P1→P2→P3；中间腿 P1→P2，水平位取 P1；
做空看 P1 上方压力（close > P1 为突破），做多看 P1 下方支撑（close < P1 为突破）。
从确认根 B=P3.confirm_index 的下一根开始检测，避免用信号根收盘前的 high/low。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from pandas import DataFrame

from chart_pattern_recognition.core.atr import atr_series
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.alpha_breakout_no_overlap_levels_report import (
    build_level_events,
    distance_bins,
    kaplan_meier,
    prebreak_excursions,
    summarize_cohort,
    summarize_prebreak,
)


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _frame(
    closes: np.ndarray,
    *,
    high_overrides: dict[int, float] | None = None,
    low_overrides: dict[int, float] | None = None,
) -> DataFrame:
    n = int(closes.size)
    high = closes + 0.5
    low = closes - 0.5
    for index, value in (high_overrides or {}).items():
        high[index] = value
    for index, value in (low_overrides or {}).items():
        low[index] = value
    return DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": closes,
            "high": high,
            "low": low,
            "close": closes,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


def _short_pivots(reverse_confirm: int = 55) -> list[ZigzagPivot]:
    """110 → 125 → 80 → 95；无重叠，做空，水平位 P1=125。"""
    return [
        _pivot(9, 110.0, PivotKind.LOW, 10),
        _pivot(19, 125.0, PivotKind.HIGH, 20),
        _pivot(29, 80.0, PivotKind.LOW, 30),
        _pivot(39, 95.0, PivotKind.HIGH, 40),
        _pivot(reverse_confirm - 1, 90.0, PivotKind.LOW, reverse_confirm),
    ]


def _long_pivots(reverse_confirm: int = 55) -> list[ZigzagPivot]:
    """100 → 80 → 120 → 110；无重叠，做多，水平位 P1=80。"""
    return [
        _pivot(9, 100.0, PivotKind.HIGH, 10),
        _pivot(19, 80.0, PivotKind.LOW, 20),
        _pivot(29, 120.0, PivotKind.HIGH, 30),
        _pivot(39, 110.0, PivotKind.LOW, 40),
        _pivot(reverse_confirm - 1, 115.0, PivotKind.HIGH, reverse_confirm),
    ]


def _short_break_frame() -> DataFrame:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    closes[43] = 94.0
    closes[44] = 93.0
    closes[45] = 93.0
    closes[46:] = 130.0
    closes[55:] = 120.0
    return _frame(
        closes,
        high_overrides={40: 95.5, 43: 126.0, 46: 131.0},
        low_overrides={44: 92.5},
    )


def _short_hold_frame() -> DataFrame:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    return _frame(
        closes,
        high_overrides={43: 126.0},
        low_overrides={44: 92.5},
    )


def _atr(frame: DataFrame, period: int = 8) -> float:
    values = atr_series(frame["high"], frame["low"], frame["close"], period=period)
    return float(values[40])


def test_short_no_overlap_break_uses_middle_pivot_as_resistance() -> None:
    frame = _short_break_frame()
    events = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    assert len(events) == 1
    event = events[0]
    atr = _atr(frame)
    assert event.side == "short"
    assert event.no_overlap is True
    assert event.level == pytest.approx(125.0)
    assert event.level_index == 19
    assert event.signal_index == 40
    assert event.signal_close == pytest.approx(95.0)
    assert event.level_side_ok is True
    assert event.level_dist_pct == pytest.approx(30.0 / 95.0)
    assert event.level_dist_atr == pytest.approx(30.0 / atr)
    assert event.touch_index == 43
    assert event.touch_bars == 3
    assert event.break_index == 46
    assert event.break_bars == 6
    assert event.bars_signal_to_break == 6
    assert event.bars_touch_to_break == 3
    assert event.break_censored is False
    assert event.break_before_reverse is True
    assert event.reverse_index == 55
    assert event.trend_end_index == 55
    assert event.trend_bars == 15
    assert event.trend_censored is False
    assert event.trend_return == pytest.approx(120.0 / 95.0 - 1.0)
    assert event.favorable_return == pytest.approx(1.0 - 120.0 / 95.0)
    assert event.mfe_pct == pytest.approx(2.5 / 95.0)
    assert event.mfe_atr == pytest.approx(2.5 / atr)
    assert event.bars_to_mfe == 4
    assert event.mae_pct == pytest.approx(36.0 / 95.0)
    assert event.mae_atr == pytest.approx(36.0 / atr)
    assert event.bars_to_mae == 6


def test_short_no_overlap_hold_is_censored_but_keeps_touch() -> None:
    frame = _short_hold_frame()
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    assert event.touch_index == 43
    assert event.break_index is None
    assert event.break_censored is True
    assert event.bars_signal_to_break == 19
    assert event.bars_touch_to_break == 16
    assert event.break_before_reverse is False
    assert event.trend_end_index == 55
    assert event.trend_bars == 15
    assert event.trend_return == pytest.approx(0.0)


def test_no_touch_is_reported_separately_from_no_break() -> None:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    frame = _frame(closes)
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    assert event.touch_index is None
    assert event.touch_bars is None
    assert event.break_index is None
    assert event.bars_touch_to_break is None
    assert event.bars_signal_to_break == 19
    assert event.level_side_ok is True


def test_reverse_before_break_keeps_trend_censoring_separate() -> None:
    frame = _short_hold_frame()
    [event] = build_level_events(
        frame,
        _short_pivots(reverse_confirm=45),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    assert event.touch_index == 43
    assert event.break_index is None
    assert event.reverse_index == 45
    assert event.trend_end_index == 45
    assert event.trend_bars == 5
    assert event.break_before_reverse is False
    assert event.bars_touch_to_break == 16


def test_signal_bar_high_is_not_used_for_post_signal_touch() -> None:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    closes[46:] = 130.0
    closes[55:] = 120.0
    frame = _frame(
        closes,
        high_overrides={40: 130.0, 41: 125.5, 46: 131.0},
    )
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    assert event.touch_index == 41, "信号根 high 发生在收盘前，不能算信号后的触及"
    assert event.touch_bars == 1
    assert event.bars_to_mae == 6, "信号根 high 也不能进入趋势 MAE"


def test_long_mirror_uses_middle_low_as_support() -> None:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:46] = 110.0
    closes[46:] = 70.0
    closes[55:] = 90.0
    frame = _frame(
        closes,
        high_overrides={44: 120.0},
        low_overrides={43: 79.0, 46: 69.5},
    )
    [event] = build_level_events(
        frame,
        _long_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )

    atr = _atr(frame)
    assert event.side == "long"
    assert event.level == pytest.approx(80.0)
    assert event.level_side_ok is True
    assert event.level_dist_atr == pytest.approx(30.0 / atr)
    assert event.touch_index == 43
    assert event.break_index == 46
    assert event.bars_touch_to_break == 3
    assert event.trend_return == pytest.approx(90.0 / 110.0 - 1.0)
    assert event.favorable_return == pytest.approx(90.0 / 110.0 - 1.0)
    assert event.mfe_pct == pytest.approx(10.0 / 110.0)
    assert event.bars_to_mfe == 4
    assert event.mae_pct == pytest.approx(40.5 / 110.0)
    assert event.bars_to_mae == 6


def test_overlapping_three_legs_are_excluded_only_when_filter_is_on() -> None:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 1725.0
    frame = _frame(closes)
    pivots = [
        _pivot(9, 1729.30, PivotKind.HIGH, 10),
        _pivot(19, 1719.25, PivotKind.LOW, 20),
        _pivot(29, 1750.23, PivotKind.HIGH, 30),
        _pivot(39, 1725.00, PivotKind.LOW, 40),
        _pivot(54, 1730.00, PivotKind.HIGH, 55),
    ]

    assert (
        build_level_events(
            frame,
            pivots,
            symbol="TESTUSDT",
            require_no_overlap=True,
        )
        == []
    )
    events = build_level_events(
        frame,
        pivots,
        symbol="TESTUSDT",
        require_no_overlap=False,
    )
    event = next(item for item in events if item.signal_index == 40)
    assert event.no_overlap is False
    assert event.side == "long"
    assert event.level == pytest.approx(1719.25)
    assert event.level_side_ok is True


def test_event_at_last_bar_is_skipped_and_out_of_range_raises() -> None:
    closes = np.full(60, 95.0, dtype=np.float64)
    frame = _frame(closes)
    pivots = [
        _pivot(9, 110.0, PivotKind.LOW, 10),
        _pivot(19, 125.0, PivotKind.HIGH, 20),
        _pivot(29, 80.0, PivotKind.LOW, 30),
        _pivot(59, 95.0, PivotKind.HIGH, 59),
    ]
    assert (
        build_level_events(
            frame,
            pivots,
            symbol="TESTUSDT",
            require_no_overlap=True,
        )
        == []
    )

    bad = [*pivots[:-1], _pivot(59, 95.0, PivotKind.HIGH, 60)]
    with pytest.raises(ValueError, match="确认根"):
        build_level_events(
            frame,
            bad,
            symbol="TESTUSDT",
            require_no_overlap=True,
        )


def test_kaplan_meier_handles_censoring_and_median() -> None:
    curve = kaplan_meier([1, 2, 3], [True, True, False])

    assert curve.times == (1, 2, 3)
    assert curve.survival == pytest.approx((2.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0))
    assert curve.median == pytest.approx(2.0)
    assert curve.at(1) == pytest.approx(2.0 / 3.0)
    assert curve.at(2) == pytest.approx(1.0 / 3.0)
    assert curve.at(10) == pytest.approx(1.0 / 3.0)


def test_kaplan_meier_all_censored_never_reaches_median() -> None:
    curve = kaplan_meier([1, 2, 3], [False, False, False])

    assert curve.median is None
    assert curve.at(10) == pytest.approx(1.0)
    assert kaplan_meier([], []).median is None
    assert kaplan_meier([], []).at(5) == pytest.approx(1.0)


def test_kaplan_meier_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="长度"):
        kaplan_meier([1, 2], [True])


def test_summarize_cohort_reports_touch_break_and_survival() -> None:
    break_event = build_level_events(
        _short_break_frame(),
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    hold_event = build_level_events(
        _short_hold_frame(),
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    summary = summarize_cohort(
        [break_event, hold_event],
        cohort="f1",
        side="short",
        horizons=(1, 4, 10),
    )

    assert summary.n_total == 2
    assert summary.n == 2
    assert summary.n_touch == 2
    assert summary.touch_rate == pytest.approx(1.0)
    assert summary.n_break == 1
    assert summary.break_rate == pytest.approx(0.5)
    assert summary.break_given_touch == pytest.approx(0.5)
    assert summary.median_bars_to_touch == pytest.approx(3.0)
    assert summary.signal_km.median == pytest.approx(6.0)
    assert summary.touch_km.median == pytest.approx(3.0)
    assert summary.median_trend_bars == pytest.approx(15.0)
    assert summary.breaks_before_reverse == 1
    assert summary.break_before_reverse_rate == pytest.approx(1.0)
    assert summary.signal_survival == pytest.approx((1.0, 1.0, 0.5))
    assert summary.touch_survival == pytest.approx((1.0, 0.5, 0.5))


def test_summary_excludes_level_on_wrong_side() -> None:
    frame = _short_hold_frame()
    event = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    wrong_side = replace(event, level_side_ok=False, level_dist_atr=-1.0)

    summary = summarize_cohort(
        [event, wrong_side],
        cohort="f1",
        side="short",
        horizons=(4,),
    )

    assert summary.n_total == 2
    assert summary.n == 1
    assert summary.n_touch == 1


def test_prebreak_mfe_extends_past_next_reverse_until_level_break() -> None:
    closes = np.full(61, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    closes[58] = 80.0
    closes[59] = 80.0
    closes[60] = 130.0
    frame = _frame(
        closes,
        high_overrides={60: 131.0},
        low_overrides={58: 79.5},
    )
    [event] = build_level_events(
        frame,
        _short_pivots(reverse_confirm=45),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )
    assert event.break_index == 60
    assert event.reverse_index == 45

    [excursion] = prebreak_excursions(frame, [event], cohort="f1")
    assert excursion.mfe_pct == pytest.approx((95.0 - 79.5) / 95.0)
    assert excursion.level_mfe_pct == pytest.approx((125.0 - 79.5) / 95.0)
    assert excursion.bars_to_mfe == 18
    assert excursion.censored is False
    assert excursion.break_index == 60


def test_prebreak_mfe_is_censored_when_level_never_breaks() -> None:
    frame = _short_hold_frame()
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )
    [excursion] = prebreak_excursions(frame, [event], cohort="f1")

    assert excursion.censored is True
    assert excursion.break_index is None
    assert excursion.mfe_pct == pytest.approx(2.5 / 95.0)
    assert excursion.level_mfe_pct == pytest.approx(32.5 / 95.0)
    assert excursion.bars_to_mfe == 4


def test_prebreak_includes_break_bar_intrabar_extreme() -> None:
    closes = np.full(60, 100.0, dtype=np.float64)
    closes[40:] = 95.0
    closes[46:] = 130.0
    closes[55:] = 120.0
    frame = _frame(
        closes,
        high_overrides={46: 131.0},
        low_overrides={46: 90.0},
    )
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )
    [excursion] = prebreak_excursions(frame, [event], cohort="f1")

    assert excursion.mfe_pct == pytest.approx(5.0 / 95.0)
    assert excursion.level_mfe_pct == pytest.approx(35.0 / 95.0)
    assert excursion.bars_to_mfe == 6


def test_prebreak_excludes_wrong_side_events() -> None:
    frame = _short_hold_frame()
    [event] = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )
    wrong_side = replace(event, level_side_ok=False)

    assert prebreak_excursions(frame, [wrong_side], cohort="f1") == []


def test_prebreak_summary_reports_distribution_and_censor_rate() -> None:
    break_event = build_level_events(
        _short_break_frame(),
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    hold_event = build_level_events(
        _short_hold_frame(),
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    excursions = prebreak_excursions(
        _short_break_frame(), [break_event], cohort="f1"
    ) + prebreak_excursions(_short_hold_frame(), [hold_event], cohort="f1")
    summary = summarize_prebreak(excursions, cohort="f1", side="short")
    atr = _atr(_short_break_frame())

    assert summary.n == 2
    assert summary.median_mfe_atr == pytest.approx(2.5 / atr)
    assert summary.p90_mfe_atr == pytest.approx(2.5 / atr)
    assert summary.max_mfe_atr == pytest.approx(2.5 / atr)
    assert summary.median_level_mfe_atr == pytest.approx(32.5 / atr)
    assert summary.median_bars_to_mfe == pytest.approx(4.0)
    assert summary.censored_rate == pytest.approx(0.5)


def test_distance_bins_counts_events_by_level_distance() -> None:
    frame = _short_hold_frame()
    event = build_level_events(
        frame,
        _short_pivots(),
        symbol="TESTUSDT",
        require_no_overlap=True,
    )[0]
    events = [
        replace(event, level_dist_atr=0.5),
        replace(event, level_dist_atr=1.5),
        replace(event, level_dist_atr=3.0),
        replace(event, level_dist_atr=5.0),
    ]

    bins = distance_bins(
        events,
        cohort="f1",
        side="short",
        edges=(0.0, 1.0, 2.0, 4.0, float("inf")),
    )

    assert [row.n for row in bins] == [1, 1, 1, 1]
    assert all(row.insufficient for row in bins)
    assert [row.low for row in bins] == [0.0, 1.0, 2.0, 4.0]
