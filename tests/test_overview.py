"""L4.5 行情概览测试：事实行、as-of、EMA×zigzag、未来污染。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.key_levels import (
    KeyLevelKind,
    KeyLevelSource,
)
from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.overview import (
    DEFAULT_OVERVIEW_SPEC,
    OVERVIEW_VERSION,
    AlphaTrendState,
    BarDirection,
    FormingLabelStatus,
    OverviewLevelSource,
    OverviewSpec,
    TouchFact,
    aggregate_overview_key_levels,
    build_overview_from_inputs,
    build_timeframe_overview,
    ema_zigzag_intersection,
    overview_levels,
)
from chart_pattern_recognition.analysis.range import (
    RangeLocation,
    RangeShape,
    range_context,
)
from chart_pattern_recognition.analysis.snapshot import (
    PivotFact,
    SnapshotInputs,
    StructureState,
    TrendSide,
    build_snapshot,
)
from chart_pattern_recognition.core.patterns import (
    FormingReason,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _frame(
    closes: list[float] | np.ndarray,
    *,
    highs: list[float] | np.ndarray | None = None,
    lows: list[float] | np.ndarray | None = None,
    trend: list[int] | np.ndarray | None = None,
    is_breakout: list[bool] | np.ndarray | None = None,
) -> pd.DataFrame:
    close = np.asarray(closes, dtype=np.float64)
    n = close.size
    high = close + 1.0 if highs is None else np.asarray(highs, dtype=np.float64)
    low = close - 1.0 if lows is None else np.asarray(lows, dtype=np.float64)
    trend_arr = (
        np.zeros(n, dtype=np.int64)
        if trend is None
        else np.asarray(trend, dtype=np.int64)
    )
    breakout_arr = (
        np.zeros(n, dtype=np.bool_)
        if is_breakout is None
        else np.asarray(is_breakout, dtype=np.bool_)
    )
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 10.0),
            "trend": trend_arr,
            "is_breakout": breakout_arr,
        }
    )


def _inputs(
    frame: pd.DataFrame,
    *,
    pivots: tuple[ZigzagPivot, ...] = (),
    atr: np.ndarray | None = None,
    ema: np.ndarray | None = None,
    alpha: np.ndarray | None = None,
    patterns: tuple[PatternMatch, ...] = (),
) -> SnapshotInputs:
    n = len(frame)
    return SnapshotInputs(
        bars=frame,
        pivots=pivots,
        atr=np.full(n, 2.0) if atr is None else atr,
        ema=np.full(n, 100.0) if ema is None else ema,
        alpha_value=np.full(n, 100.0) if alpha is None else alpha,
        patterns=patterns,
        times=frame["time"].to_numpy(dtype=np.int64),
    )


def _overview(
    frame: pd.DataFrame,
    *,
    pivots: tuple[ZigzagPivot, ...] = (),
    atr: np.ndarray | None = None,
    ema: np.ndarray | None = None,
    alpha: np.ndarray | None = None,
    patterns: tuple[PatternMatch, ...] = (),
    as_of_index: int = 8,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
):
    inputs = _inputs(
        frame,
        pivots=pivots,
        atr=atr,
        ema=ema,
        alpha=alpha,
        patterns=patterns,
    )
    return build_overview_from_inputs(
        inputs,
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=as_of_index,
        spec=spec,
    )


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 115.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(9, None, 100.0, PivotKind.LOW, False, None),
    )


def _pattern(
    *,
    pattern_id: str,
    status: PatternStatus,
    start_index: int,
    end_index: int,
    confirmed_at_index: int | None,
) -> PatternMatch:
    return PatternMatch(
        id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
        status=status,
        forming_reason=(
            None if status is PatternStatus.CONFIRMED else FormingReason.NO_BREAKOUT
        ),
        score=0.8,
        start_index=start_index,
        end_index=end_index,
        confirmed_at_index=confirmed_at_index,
        points=(),
        guides=(),
    )


def _trend_frame(n: int) -> pd.DataFrame:
    """足够长的平滑趋势 + 振荡，用于真实 prepare_inputs 的集成测试。"""
    index = np.arange(n, dtype=np.float64)
    close = 100.0 + 0.05 * index + 5.0 * np.sin(index / 7.0)
    return _frame(
        close,
        highs=close + 1.0,
        lows=close - 1.0,
    )


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_bar_fact_direction_change_and_amplitude() -> None:
    frame = _frame([100.0, 110.0], highs=[101.0, 112.0], lows=[99.0, 108.0])
    overview = _overview(frame, as_of_index=1)

    assert overview.bar.direction is BarDirection.UP
    assert overview.bar.change == pytest.approx(10.0)
    assert overview.bar.change_pct == pytest.approx(0.10)
    assert overview.bar.amplitude_pct == pytest.approx((112.0 - 108.0) / 100.0)
    assert overview.bar.atr == pytest.approx(2.0)
    assert overview.bar.atr_pct == pytest.approx(2.0 / 110.0)


def test_bar_fact_down_and_flat() -> None:
    down = _overview(_frame([110.0, 100.0]), as_of_index=1)
    assert down.bar.direction is BarDirection.DOWN
    assert down.bar.change == pytest.approx(-10.0)

    flat = _overview(_frame([100.0, 100.0]), as_of_index=1)
    assert flat.bar.direction is BarDirection.FLAT
    assert flat.bar.change == pytest.approx(0.0)
    assert flat.bar.change_pct == pytest.approx(0.0)


def test_alpha_trend_fact_state_segment_and_distances() -> None:
    n = 12
    trend = np.zeros(n, dtype=np.int64)
    trend[2:] = 1
    breakout = np.zeros(n, dtype=np.bool_)
    breakout[2] = True
    frame = _frame([100.0] * n, trend=trend, is_breakout=breakout)
    overview = _overview(frame, alpha=np.full(n, 90.0), as_of_index=8)

    fact = overview.alpha_trend
    assert fact.state is AlphaTrendState.BULLISH
    assert fact.alpha_value == pytest.approx(90.0)
    assert fact.side is TrendSide.ABOVE
    assert fact.distance_atr == pytest.approx((100.0 - 90.0) / 2.0)
    assert fact.distance_pct == pytest.approx(0.1)
    assert fact.segment_bars == 7
    assert fact.touch is TouchFact.NONE


def test_zigzag_fact_reports_structure_and_forming_unconfirmed() -> None:
    frame = _frame([100.0] * 12)
    overview = _overview(frame, pivots=_pivots(), as_of_index=9)

    zigzag = overview.zigzag
    assert zigzag.state is StructureState.UPTREND
    assert zigzag.last_high_label is PivotLabel.HH
    assert zigzag.last_low_label is PivotLabel.HL
    assert zigzag.last_confirmed is not None
    assert zigzag.last_confirmed.index == 7
    assert zigzag.forming is not None
    assert zigzag.forming.confirmed is False
    assert zigzag.forming.confirm_index is None
    assert zigzag.forming.label is PivotLabel.NA
    assert zigzag.forming.index == 9
    assert zigzag.forming.price == pytest.approx(100.0)


def test_ema_fact_side_distance_and_intersection() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 100.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0]
    )
    overview = _overview(frame, pivots=_pivots(), as_of_index=8)

    fact = overview.ema200
    assert fact.value == pytest.approx(100.0)
    assert fact.side is TrendSide.ABOVE
    assert fact.distance_atr == pytest.approx((105.0 - 100.0) / 2.0)
    assert fact.distance_pct == pytest.approx((105.0 - 100.0) / 105.0)
    assert fact.zigzag_intersection.segments_checked == 3


def test_build_timeframe_overview_returns_facts_at_last_closed_bar() -> None:
    frame = _trend_frame(320)
    overview = build_timeframe_overview(frame, symbol="BTCUSDT", interval="1h")

    assert overview.as_of_index == len(frame) - 2
    assert overview.last_price == pytest.approx(frame["close"].iloc[-2])
    assert overview.as_of_time == int(frame["time"].iloc[-2])
    assert overview.quality.bars == len(frame) - 1
    assert overview.ema200.value is not None
    assert overview.alpha_trend.state is not AlphaTrendState.UNKNOWN


def test_overview_matches_snapshot_facts_at_same_as_of() -> None:
    frame = _frame([100.0] * 12)
    inputs = _inputs(frame, pivots=_pivots())
    snapshot = build_snapshot(
        inputs, symbol="BTCUSDT", interval="1h", as_of_index=9
    )
    overview = _overview(frame, pivots=_pivots(), as_of_index=9)

    assert overview.last_price == snapshot.last_price
    assert overview.as_of_time == snapshot.as_of_time
    assert overview.zigzag.state is snapshot.structure.state
    assert overview.patterns == snapshot.patterns
    assert overview.quality == snapshot.quality
    assert overview.alpha_trend.alpha_value == snapshot.alpha_value


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_as_of_index_zero_has_no_previous_close() -> None:
    overview = _overview(_frame([100.0]), as_of_index=0)

    assert overview.bar.direction is BarDirection.UNKNOWN
    assert overview.bar.change is None
    assert overview.bar.change_pct is None
    assert overview.bar.amplitude_pct is None


def test_explicit_last_bar_as_of_is_allowed() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    overview = _overview(frame, as_of_index=2)

    assert overview.as_of_index == 2
    assert overview.last_price == pytest.approx(102.0)


def test_overview_as_of_out_of_range_raises() -> None:
    frame = _frame([100.0, 101.0])
    with pytest.raises(ValueError):
        _overview(frame, as_of_index=-1)
    with pytest.raises(ValueError):
        _overview(frame, as_of_index=2)


def test_empty_frame_raises() -> None:
    frame = _frame([])
    with pytest.raises(ValueError):
        build_timeframe_overview(frame, symbol="BTCUSDT", interval="1h")


def test_zero_previous_close_guard() -> None:
    overview = _overview(_frame([0.0, 100.0]), as_of_index=1)

    assert overview.bar.direction is BarDirection.UP
    assert overview.bar.change == pytest.approx(100.0)
    assert overview.bar.change_pct is None
    assert overview.bar.amplitude_pct is None


def test_warmup_reports_unknown_alpha_and_ema_not_faked() -> None:
    frame = _frame([100.0] * 5)
    overview = _overview(
        frame,
        atr=np.full(5, np.nan),
        ema=np.full(5, np.nan),
        alpha=np.full(5, np.nan),
        as_of_index=3,
    )

    assert overview.alpha_trend.state is AlphaTrendState.UNKNOWN
    assert overview.alpha_trend.alpha_value is None
    assert overview.alpha_trend.side is TrendSide.NA
    assert overview.alpha_trend.touch is None
    assert overview.alpha_trend.segment_bars is None
    assert overview.ema200.value is None
    assert overview.ema200.side is TrendSide.NA
    assert overview.bar.atr is None


# ---------------------------------------------------------------------------
# 隔离 / 未来污染
# ---------------------------------------------------------------------------


def test_future_rows_do_not_change_overview() -> None:
    frame = _trend_frame(320)
    base = build_timeframe_overview(
        frame, symbol="BTCUSDT", interval="1h", as_of_index=250
    )

    poisoned = frame.copy()
    poisoned.loc[251:, "high"] = 1e9
    poisoned.loc[251:, "low"] = 1e-9
    poisoned.loc[251:, "close"] = 1e8
    poisoned.loc[251:, "open"] = 1e8
    poisoned.loc[251:, "trend"] = 1
    poisoned.loc[251:, "is_breakout"] = False

    after = build_timeframe_overview(
        poisoned, symbol="BTCUSDT", interval="1h", as_of_index=250
    )
    assert after == base


def test_two_intervals_do_not_share_state() -> None:
    first_frame = _frame([100.0] * 12)
    second_frame = _frame([200.0] * 12)
    first = _overview(first_frame, pivots=_pivots(), as_of_index=9)
    _overview(second_frame, pivots=_pivots(), as_of_index=9)
    rebuilt = _overview(first_frame, pivots=_pivots(), as_of_index=9)
    assert first == rebuilt


# ---------------------------------------------------------------------------
# 一致性 / 优先级
# ---------------------------------------------------------------------------


def test_patterns_are_confirmed_only_and_respect_age() -> None:
    frame = _frame([100.0] * 12)
    patterns = (
        _pattern(
            pattern_id="forming",
            status=PatternStatus.FORMING,
            start_index=6,
            end_index=9,
            confirmed_at_index=None,
        ),
        _pattern(
            pattern_id="confirmed",
            status=PatternStatus.CONFIRMED,
            start_index=4,
            end_index=8,
            confirmed_at_index=8,
        ),
    )
    overview = _overview(
        frame,
        pivots=_pivots(),
        patterns=patterns,
        as_of_index=9,
    )

    assert [pattern.id for pattern in overview.patterns] == ["confirmed"]
    assert all(
        pattern.status is PatternStatus.CONFIRMED for pattern in overview.patterns
    )


def test_alpha_touch_prefers_close_breach_over_wick() -> None:
    n = 12
    bull_trend = np.zeros(n, dtype=np.int64)
    bull_trend[2:] = 1
    bull_breakout = np.zeros(n, dtype=np.bool_)
    bull_breakout[2] = True

    # 多头：影线触及 AlphaValue
    wick = _overview(
        _frame(
            [100.0] * n,
            highs=[101.0] * n,
            lows=[99.0] * 11 + [89.0],
            trend=bull_trend,
            is_breakout=bull_breakout,
        ),
        alpha=np.full(n, 90.0),
        as_of_index=11,
    )
    assert wick.alpha_trend.touch is TouchFact.WICK

    # 多头：收盘跌破，优先于影线
    breach = _overview(
        _frame(
            [100.0] * 11 + [88.0],
            highs=[101.0] * n,
            lows=[99.0] * 11 + [87.0],
            trend=bull_trend,
            is_breakout=bull_breakout,
        ),
        alpha=np.full(n, 90.0),
        as_of_index=11,
    )
    assert breach.alpha_trend.touch is TouchFact.CLOSE_BREACH


def test_alpha_touch_bull_close_breach_and_bear_mirror() -> None:
    n = 12
    bull_trend = np.zeros(n, dtype=np.int64)
    bull_trend[2:] = 1
    bull_breakout = np.zeros(n, dtype=np.bool_)
    bull_breakout[2] = True
    bear_trend = np.zeros(n, dtype=np.int64)
    bear_trend[2:] = -1
    bear_breakout = np.zeros(n, dtype=np.bool_)
    bear_breakout[2] = True

    breach_frame = _frame(
        [100.0] * 11 + [88.0],
        highs=[101.0] * 11 + [101.0],
        lows=[99.0] * 11 + [87.0],
        trend=bull_trend,
        is_breakout=bull_breakout,
    )
    breach = _overview(breach_frame, alpha=np.full(n, 90.0), as_of_index=11)
    assert breach.alpha_trend.touch is TouchFact.CLOSE_BREACH

    bear_wick_frame = _frame(
        [100.0] * 11 + [100.0],
        highs=[101.0] * 11 + [111.0],
        lows=[99.0] * n,
        trend=bear_trend,
        is_breakout=bear_breakout,
    )
    bear_wick = _overview(
        bear_wick_frame, alpha=np.full(n, 110.0), as_of_index=11
    )
    assert bear_wick.alpha_trend.touch is TouchFact.WICK

    bear_breach_frame = _frame(
        [100.0] * 11 + [112.0],
        highs=[101.0] * 11 + [113.0],
        lows=[99.0] * n,
        trend=bear_trend,
        is_breakout=bear_breakout,
    )
    bear_breach = _overview(
        bear_breach_frame, alpha=np.full(n, 110.0), as_of_index=11
    )
    assert bear_breach.alpha_trend.touch is TouchFact.CLOSE_BREACH


def test_alpha_touch_unknown_when_trend_or_alpha_missing() -> None:
    overview = _overview(_frame([100.0] * 12), alpha=np.full(12, np.nan), as_of_index=11)
    assert overview.alpha_trend.touch is None


def test_overview_levels_include_pivot_alpha_ema_without_duplicate_alpha() -> None:
    frame = _frame([100.0] * 12)
    inputs = _inputs(frame, pivots=_pivots())
    snapshot = build_snapshot(
        inputs, symbol="BTCUSDT", interval="1h", as_of_index=9
    )
    levels = overview_levels(
        snapshot, ema_value=100.0, atr_at=2.0, atr_ready=True
    )

    sources = [level.source for level in levels]
    assert sources.count(OverviewLevelSource.ALPHA) == 1
    assert sources.count(OverviewLevelSource.EMA) == 1
    assert len(levels) == 4
    distances = [
        abs(level.distance_atr)
        for level in levels
        if level.distance_atr is not None
    ]
    assert distances == sorted(distances)


def test_overview_levels_empty_without_alpha_or_ema() -> None:
    frame = _frame([100.0] * 12)
    overview = _overview(
        frame,
        atr=np.full(12, np.nan),
        ema=np.full(12, np.nan),
        alpha=np.full(12, np.nan),
        as_of_index=9,
    )
    assert overview.levels == ()


# ---------------------------------------------------------------------------
# 幂等 / 空值
# ---------------------------------------------------------------------------


def test_overview_is_deterministic() -> None:
    frame = _frame([100.0] * 12)
    first = _overview(frame, pivots=_pivots(), as_of_index=9)
    second = _overview(frame, pivots=_pivots(), as_of_index=9)
    assert first == second


def test_empty_patterns_and_levels_are_empty_tuples() -> None:
    frame = _frame([100.0] * 12)
    overview = _overview(
        frame,
        atr=np.full(12, np.nan),
        ema=np.full(12, np.nan),
        alpha=np.full(12, np.nan),
        as_of_index=9,
    )
    assert overview.patterns == ()
    assert overview.levels == ()


# ---------------------------------------------------------------------------
# EMA×zigzag 纯函数
# ---------------------------------------------------------------------------


def _pivot_fact(index: int, price: float) -> PivotFact:
    return PivotFact(
        index=index,
        time=index * 3600,
        price=price,
        kind=PivotKind.HIGH if price >= 100.0 else PivotKind.LOW,
        confirmed=True,
        confirm_index=index + 1,
        label=PivotLabel.NA,
        amplitude_atr=None,
    )


def test_ema_zigzag_intersection_detects_and_reports_last() -> None:
    ema = np.full(9, 100.0)
    times = np.arange(9, dtype=np.int64) * 3600
    pivots = (
        _pivot_fact(0, 90.0),
        _pivot_fact(4, 110.0),
        _pivot_fact(8, 90.0),
    )
    result = ema_zigzag_intersection(ema, times, pivots, max_segments=4)

    assert result.segments_checked == 2
    assert result.crossings == 2
    assert result.last_time == 6 * 3600
    assert result.last_price == pytest.approx(100.0)


def test_ema_zigzag_intersection_skips_nan_ema() -> None:
    ema = np.array([np.nan, np.nan, 100.0, 100.0, 100.0])
    times = np.arange(5, dtype=np.int64)
    pivots = (_pivot_fact(0, 90.0), _pivot_fact(4, 110.0))
    result = ema_zigzag_intersection(ema, times, pivots)

    assert result.segments_checked == 1
    assert result.crossings == 0
    assert result.last_time is None


def test_ema_zigzag_intersection_zero_and_boundary_no_double_count() -> None:
    ema = np.full(5, 100.0)
    times = np.arange(5, dtype=np.int64)
    pivots = (_pivot_fact(0, 90.0), _pivot_fact(4, 110.0))
    result = ema_zigzag_intersection(ema, times, pivots)

    assert result.crossings == 1
    assert result.last_time == 2


def test_ema_zigzag_intersection_fewer_than_two_pivots() -> None:
    result = ema_zigzag_intersection(
        np.full(5, 100.0),
        np.arange(5, dtype=np.int64),
        (_pivot_fact(0, 90.0),),
    )
    assert result.segments_checked == 0
    assert result.crossings == 0
    assert result.last_time is None


def test_ema_zigzag_intersection_caps_segments() -> None:
    ema = np.full(11, np.nan)
    times = np.arange(11, dtype=np.int64)
    pivots = tuple(_pivot_fact(i, 100.0 + i) for i in (0, 2, 4, 6, 8, 10))
    result = ema_zigzag_intersection(ema, times, pivots, max_segments=4)

    assert result.segments_checked == 4
    assert result.crossings == 0


def test_overview_spec_rejects_invalid_intervals() -> None:
    with pytest.raises(ValueError):
        OverviewSpec(intervals=("1h", "1h"))
    with pytest.raises(ValueError):
        OverviewSpec(intervals=("7m",))
    with pytest.raises(ValueError):
        OverviewSpec(bar_limit=100, ema_period=200)


# ---------------------------------------------------------------------------
# Provisional forming label / range shape
# ---------------------------------------------------------------------------


def _expanding_pivots(forming_low: float = 1400.0) -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(1, None, 1700.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 2200.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 1938.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 2386.0, PivotKind.HIGH, True, 9),
        ZigzagPivot(9, None, 1505.0, PivotKind.LOW, True, 11),
        ZigzagPivot(11, None, 2807.0, PivotKind.HIGH, True, 13),
        ZigzagPivot(13, None, forming_low, PivotKind.LOW, False, None),
    )


def _expanding_frame(forming_low: float = 1400.0) -> pd.DataFrame:
    close = np.full(14, 2000.0)
    close[1] = 1700.0
    close[3] = 2200.0
    close[5] = 1938.0
    close[7] = 2386.0
    close[9] = 1505.0
    close[11] = 2807.0
    close[12] = 1500.0
    close[13] = forming_low
    low = close - 1.0
    high = close + 1.0
    low[12] = forming_low + 50.0
    low[13] = forming_low
    high[13] = forming_low + 1.0
    trend = np.zeros(14, dtype=np.int64)
    trend[12:] = -1
    breakout = np.zeros(14, dtype=np.bool_)
    breakout[12] = True
    return _frame(close, highs=high, lows=low, trend=trend, is_breakout=breakout)


def _expanding_overview(forming_low: float = 1400.0):
    return _overview(
        _expanding_frame(forming_low),
        pivots=_expanding_pivots(forming_low),
        atr=np.full(14, 100.0),
        as_of_index=13,
    )


def test_forming_label_guarantees_ll_and_range_expands() -> None:
    overview = _expanding_overview(1400.0)

    fact = overview.zigzag.forming_label
    assert fact.status is FormingLabelStatus.GUARANTEED
    assert fact.label is PivotLabel.LL
    assert fact.delta_atr == pytest.approx(-1.05)
    assert fact.previous_price == pytest.approx(1505.0)
    assert fact.running_price == pytest.approx(1400.0)

    range_fact = overview.zigzag.range
    assert range_fact.shape is RangeShape.EXPANDING
    assert range_fact.provisional is True
    assert range_fact.provisional_label is PivotLabel.LL
    assert range_fact.label_sequence[-1] is PivotLabel.LL
    assert range_fact.high == pytest.approx(2807.0)
    assert range_fact.low == pytest.approx(1505.0)
    assert range_fact.width_atr == pytest.approx((2807.0 - 1505.0) / 100.0)
    assert range_fact.location is RangeLocation.BREAKOUT_DOWN


def test_confirmed_only_range_is_mixed_before_provisional_ll() -> None:
    frame = _expanding_frame(1400.0)
    inputs = _inputs(
        frame,
        pivots=_expanding_pivots(1400.0),
        atr=np.full(14, 100.0),
    )
    snapshot = build_snapshot(
        inputs, symbol="BTCUSDT", interval="1h", as_of_index=13
    )
    base = range_context(
        snapshot.structure.pivots,
        100.0,
        snapshot.last_price,
        DEFAULT_OVERVIEW_SPEC.snapshot_spec.range_spec,
    )

    assert base.shape is RangeShape.MIXED
    assert snapshot.structure.forming is None, "snapshot-v2 仍只收 confirmed 折点"

    overview = build_overview_from_inputs(
        inputs, symbol="BTCUSDT", interval="1h", as_of_index=13
    )
    assert overview.zigzag.forming is not None
    assert overview.zigzag.range.shape is RangeShape.EXPANDING


def test_forming_label_guarantees_hh_mirror() -> None:
    close = np.full(14, 2000.0)
    close[1] = 1700.0
    close[3] = 2200.0
    close[5] = 1938.0
    close[7] = 2386.0
    close[9] = 1505.0
    close[11] = 2807.0
    close[13] = 3000.0
    high = close + 1.0
    low = close - 1.0
    high[12] = 2990.0
    high[13] = 3000.0
    trend = np.zeros(14, dtype=np.int64)
    trend[12:] = 1
    breakout = np.zeros(14, dtype=np.bool_)
    breakout[12] = True
    frame = _frame(close, highs=high, lows=low, trend=trend, is_breakout=breakout)
    pivots = (
        ZigzagPivot(1, None, 1700.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 2200.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 1938.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 2386.0, PivotKind.HIGH, True, 9),
        ZigzagPivot(9, None, 1505.0, PivotKind.LOW, True, 11),
        ZigzagPivot(11, None, 2807.0, PivotKind.HIGH, True, 13),
        ZigzagPivot(13, None, 3000.0, PivotKind.HIGH, False, None),
    )
    overview = _overview(
        frame,
        pivots=pivots,
        atr=np.full(14, 100.0),
        as_of_index=13,
    )

    fact = overview.zigzag.forming_label
    assert fact.status is FormingLabelStatus.GUARANTEED
    assert fact.label is PivotLabel.HH
    assert fact.delta_atr == pytest.approx((3000.0 - 2807.0) / 100.0)


def test_forming_label_borderline_within_epsilon() -> None:
    overview = _expanding_overview(1500.0)

    fact = overview.zigzag.forming_label
    assert fact.status is FormingLabelStatus.BORDERLINE
    assert fact.label is None
    assert fact.delta_atr == pytest.approx(-0.05)
    assert overview.zigzag.range.provisional is False
    assert overview.zigzag.range.shape is RangeShape.MIXED


def test_forming_label_unknown_when_previous_low_not_broken() -> None:
    overview = _expanding_overview(1600.0)

    fact = overview.zigzag.forming_label
    assert fact.status is FormingLabelStatus.UNKNOWN
    assert fact.label is None
    assert fact.delta_atr == pytest.approx((1600.0 - 1505.0) / 100.0)
    assert overview.zigzag.range.provisional is False
    assert overview.zigzag.range.shape is RangeShape.MIXED


# ---------------------------------------------------------------------------
# 关键位表
# ---------------------------------------------------------------------------


def test_overview_version_is_v2() -> None:
    assert OVERVIEW_VERSION == "overview-v2"
    assert DEFAULT_OVERVIEW_SPEC.version == "overview-v2"


def test_overview_key_levels_include_broken_high_flip() -> None:
    frame = _frame(
        [100, 101, 102, 103, 100, 106, 107, 107, 108, 108, 108, 108]
    )
    inputs = _inputs(
        frame,
        pivots=(ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 4),),
    )
    overview = build_overview_from_inputs(
        inputs,
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=9,
    )

    pivot_facts = [
        fact
        for fact in overview.key_levels
        if fact.source is KeyLevelSource.PIVOT
    ]
    assert len(pivot_facts) == 1
    assert pivot_facts[0].kind is KeyLevelKind.POTENTIAL_SUPPORT
    assert pivot_facts[0].price == pytest.approx(105.0)
    assert pivot_facts[0].break_time == 5 * 3600


def test_aggregate_overview_key_levels_uses_5m_reference_price() -> None:
    frame = _frame([100.0] * 12)
    overview_5m = build_overview_from_inputs(
        _inputs(
            frame,
            pivots=(ZigzagPivot(1, None, 98.0, PivotKind.LOW, True, 3),),
        ),
        symbol="BTCUSDT",
        interval="5m",
        as_of_index=9,
    )
    overview_1h = build_overview_from_inputs(
        _inputs(
            frame,
            pivots=(ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),),
            atr=np.full(12, 4.0),
        ),
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=9,
    )

    table = aggregate_overview_key_levels([overview_1h, overview_5m])
    assert table.reference_price == pytest.approx(overview_5m.last_price)

    pivot_rows = {
        row.interval: row
        for row in table.rows
        if row.source is KeyLevelSource.PIVOT
    }
    assert set(pivot_rows) == {"1h", "5m"}
    assert pivot_rows["5m"].distance_atr == pytest.approx((98.0 - 100.0) / 2.0)
    assert pivot_rows["1h"].distance_atr == pytest.approx((90.0 - 100.0) / 4.0)
    assert pivot_rows["5m"].distance_pct == pytest.approx(-0.02)
    assert pivot_rows["1h"].distance_pct == pytest.approx(-0.10)


def test_aggregate_overview_key_levels_without_5m_has_no_distances() -> None:
    frame = _frame([100.0] * 12)
    overview_1h = build_overview_from_inputs(
        _inputs(
            frame,
            pivots=(ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),),
        ),
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=9,
    )

    table = aggregate_overview_key_levels([overview_1h])
    assert table.reference_price is None
    assert table.rows
    assert all(row.distance_pct is None for row in table.rows)
    assert all(row.distance_atr is None for row in table.rows)
