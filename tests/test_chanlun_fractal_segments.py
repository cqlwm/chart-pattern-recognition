"""实验性分型线段原型：锁定与正式线段不同的边界行为。"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

import pytest

from chart_pattern_recognition.analysis.chanlun import Bi, BiDirection
from chart_pattern_recognition.analysis.chanlun.fractal_segments import (
    FractalKind,
    FractalPoint,
    build_fractal_segments,
    select_extreme_points,
)

DOWN_PRICES = [
    1698.48, 1663.46, 1687.31, 1656.22, 1684.40, 1637.38, 1670.97, 1480.00,
    1625.28, 1564.19, 1665.00, 1534.68, 1597.87, 1300.00, 1419.60, 1378.24,
    1424.10, 1243.20, 1341.40, 1273.13, 1379.36, 1300.16, 1350.53, 1312.65,
    1454.21, 1407.91, 1464.74, 1435.11, 1462.50, 1416.83, 1518.35, 1437.70,
    1485.15, 1441.57, 1476.39,
]

UP_PRICES = [
    1357.64, 1419.60, 1378.24, 1424.10, 1243.20, 1341.40, 1273.13, 1379.36,
    1300.16, 1350.53, 1312.65, 1454.21, 1407.91, 1464.74, 1435.11, 1462.50,
    1416.83, 1518.35, 1437.70, 1485.15, 1441.57, 1476.39, 1423.80, 1457.38,
    1433.00, 1455.21, 1438.66, 1467.20, 1407.00, 1448.23, 1402.65, 1541.74,
    1493.01, 1517.78, 1464.02,
]


def _make_bis(prices: Sequence[float]) -> list[Bi]:
    bis: list[Bi] = []
    for position, (start_price, end_price) in enumerate(pairwise(prices)):
        start_index = position * 10
        end_index = start_index + 10
        direction = (
            BiDirection.UP if end_price > start_price else BiDirection.DOWN
        )
        bis.append(
            Bi(
                start_index=start_index,
                end_index=end_index,
                start_price=start_price,
                end_price=end_price,
                direction=direction,
                confirmed=True,
                known_index=end_index + 1,
            )
        )
    return bis


def test_down_case_prototype_starts_at_first_low() -> None:
    segments = build_fractal_segments(_make_bis(DOWN_PRICES))

    assert len(segments) == 3
    first, second, third = segments
    assert first.direction is BiDirection.UP
    assert first.start_kind is FractalKind.BOTTOM
    assert first.end_kind is FractalKind.TOP
    assert first.start_price == pytest.approx(1480.00)
    assert first.end_price == pytest.approx(1665.00)
    assert second.direction is BiDirection.DOWN
    assert second.end_price == pytest.approx(1243.20)
    assert third.direction is BiDirection.UP
    assert third.end_price == pytest.approx(1464.74)


def test_up_case_prototype_keeps_highest_top() -> None:
    segments = build_fractal_segments(_make_bis(UP_PRICES))

    assert len(segments) == 3
    first, second, third = segments
    assert first.direction is BiDirection.UP
    assert first.start_kind is FractalKind.BOTTOM
    assert first.start_price == pytest.approx(1243.20)
    assert first.end_price == pytest.approx(1518.35)
    assert second.direction is BiDirection.DOWN
    assert second.end_price == pytest.approx(1402.65)
    assert third.direction is BiDirection.UP
    assert third.end_price == pytest.approx(1541.74)


def test_prototype_alternates_top_and_bottom() -> None:
    segments = build_fractal_segments(_make_bis(UP_PRICES))

    for segment in segments:
        assert segment.start_kind is not segment.end_kind
        expected = (
            BiDirection.UP
            if segment.start_kind is FractalKind.BOTTOM
            else BiDirection.DOWN
        )
        assert segment.direction is expected


def test_select_extreme_points_keeps_lowest_bottom() -> None:
    points = [
        FractalPoint(1, 100.0, FractalKind.TOP),
        FractalPoint(2, 50.0, FractalKind.BOTTOM),
        FractalPoint(3, 55.0, FractalKind.BOTTOM),
        FractalPoint(4, 80.0, FractalKind.TOP),
    ]

    selected = select_extreme_points(points)

    assert [point.price for point in selected] == [100.0, 50.0, 80.0]


def test_select_extreme_points_keeps_highest_top() -> None:
    points = [
        FractalPoint(1, 50.0, FractalKind.BOTTOM),
        FractalPoint(2, 90.0, FractalKind.TOP),
        FractalPoint(3, 80.0, FractalKind.TOP),
        FractalPoint(4, 40.0, FractalKind.BOTTOM),
    ]

    selected = select_extreme_points(points)

    assert [point.price for point in selected] == [50.0, 90.0, 40.0]


def test_select_extreme_points_tie_keeps_later() -> None:
    points = [
        FractalPoint(1, 50.0, FractalKind.BOTTOM),
        FractalPoint(2, 50.0, FractalKind.BOTTOM),
    ]

    selected = select_extreme_points(points)

    assert len(selected) == 1
    assert selected[0].index == 2
