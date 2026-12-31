"""趋势速度测试：高低点斜率、收敛/扩散判定、样本口径与边界。"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from chart_pattern_recognition.analysis.trend_speed import (
    TrendShape,
    TrendSpeedSpec,
    trend_speed,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirmed: bool = True,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=(
            index + 1 if confirmed and confirm_index is None else confirm_index
        ),
    )


def _pivots(
    highs: Sequence[tuple[int, float]],
    lows: Sequence[tuple[int, float]],
) -> list[ZigzagPivot]:
    """按时间把高低点交错成合法折点序列。"""
    merged = [
        (index, price, PivotKind.HIGH) for index, price in highs
    ] + [(index, price, PivotKind.LOW) for index, price in lows]
    merged.sort(key=lambda item: item[0])
    return [
        _pivot(index, price, kind) for index, price, kind in merged
    ]


def test_downtrend_reports_falling_high_and_low_speeds() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 95.0), (20, 90.0)],
        lows=[(5, 80.0), (15, 75.0), (25, 70.0)],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.DOWNTREND
    assert result.high_speed_pct < 0.0
    assert result.low_speed_pct < 0.0
    assert result.high_change_pct == pytest.approx(-10.0)
    assert result.low_change_pct == pytest.approx(-12.5)
    assert result.high_count == 3
    assert result.low_count == 3
    assert result.start_index == 0
    assert result.end_index == 25


def test_uptrend_reports_rising_high_and_low_speeds() -> None:
    pivots = _pivots(
        highs=[(0, 90.0), (10, 95.0), (20, 100.0)],
        lows=[(5, 80.0), (15, 85.0), (25, 90.0)],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.UPTREND
    assert result.high_speed_pct > 0.0
    assert result.low_speed_pct > 0.0
    assert result.width_change_pct is not None
    assert result.width_change_pct > 0.0


def test_converging_reports_high_falling_and_low_rising() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 97.5), (20, 95.0)],
        lows=[(5, 80.0), (15, 82.5), (25, 85.0)],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.CONVERGING
    assert result.high_speed_pct < 0.0
    assert result.low_speed_pct > 0.0
    assert result.width_change_pct is not None
    assert result.width_change_pct < 0.0
    assert result.width_speed_pct is not None
    assert result.width_speed_pct < 0.0


def test_expanding_reports_high_rising_and_low_falling() -> None:
    pivots = _pivots(
        highs=[(0, 90.0), (10, 95.0), (20, 100.0)],
        lows=[(5, 85.0), (15, 82.5), (25, 80.0)],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.EXPANDING
    assert result.high_speed_pct > 0.0
    assert result.low_speed_pct < 0.0
    assert result.width_change_pct is not None
    assert result.width_change_pct > 0.0
    assert result.width_speed_pct is not None
    assert result.width_speed_pct > 0.0


def test_flat_prices_are_mixed() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 100.0), (20, 100.0)],
        lows=[(5, 90.0), (15, 90.0), (25, 90.0)],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.MIXED
    assert result.high_speed_pct == pytest.approx(0.0)
    assert result.low_speed_pct == pytest.approx(0.0)


def test_flat_speed_threshold_can_be_configured() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 100.005), (20, 100.01)],
        lows=[(5, 90.0), (15, 90.0045), (25, 90.009)],
    )

    default = trend_speed(pivots)
    sensitive = trend_speed(pivots, spec=TrendSpeedSpec(flat_speed_pct=0.0001))

    assert default is not None
    assert default.shape is TrendShape.MIXED, "0.0005%/根低于默认 0.001%/根走平阈值"
    assert sensitive is not None
    assert sensitive.shape is TrendShape.UPTREND


def test_speed_matches_log_regression_formula() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 200.0), (20, 400.0)],
        lows=[(5, 50.0), (15, 100.0), (25, 200.0)],
    )

    result = trend_speed(pivots)

    expected = (2.0 ** (1.0 / 10.0) - 1.0) * 100.0
    assert result is not None
    assert result.high_speed_pct == pytest.approx(expected)
    assert result.low_speed_pct == pytest.approx(expected)
    assert result.high_r2 == pytest.approx(1.0)
    assert result.low_r2 == pytest.approx(1.0)
    assert result.width_speed_pct == pytest.approx(expected)


def test_uses_most_recent_coherent_suffix() -> None:
    pivots = _pivots(
        highs=[
            (0, 80.0),
            (10, 90.0),
            (20, 100.0),
            (30, 110.0),
            (40, 105.0),
            (50, 100.0),
            (60, 95.0),
        ],
        lows=[
            (5, 70.0),
            (15, 80.0),
            (25, 90.0),
            (35, 100.0),
            (45, 95.0),
            (55, 90.0),
            (65, 85.0),
        ],
    )

    result = trend_speed(pivots)

    assert result is not None
    assert result.shape is TrendShape.DOWNTREND
    assert result.start_index == 40, "应截到最近的下降结构，而不是混入前面的上升段"
    assert result.end_index == 65
    assert result.high_count == 3
    assert result.low_count == 3


def test_excludes_unconfirmed_and_future_pivots() -> None:
    confirmed = _pivots(
        highs=[(0, 100.0), (10, 95.0), (20, 90.0)],
        lows=[(5, 80.0), (15, 75.0), (25, 70.0)],
    )
    unconfirmed = _pivot(30, 50.0, PivotKind.HIGH, confirmed=False)
    future = _pivot(35, 60.0, PivotKind.LOW, confirm_index=40)

    result = trend_speed([*confirmed, unconfirmed, future], as_of_index=30)

    assert result is not None
    assert result.end_index == 25, "未确认折点与 as-of 之后才可知的折点都不得进入统计"
    assert result.high_count == 3
    assert result.low_count == 3


def test_insufficient_confirmed_points_returns_none() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 95.0)],
        lows=[(5, 80.0), (15, 75.0)],
    )

    assert trend_speed(pivots) is None


def test_non_positive_prices_return_none() -> None:
    pivots = _pivots(
        highs=[(0, 100.0), (10, 95.0), (20, 90.0)],
        lows=[(5, 80.0), (15, 0.0), (25, 70.0)],
    )

    assert trend_speed(pivots) is None
