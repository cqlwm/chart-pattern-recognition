"""缠论笔（Bi）的纯函数测试。

口径见 `.memory/55-chanlun-indicator-spec.md`：

- 笔 = 相邻 AlphaTrendZigzag 折点之间的腿；LOW → HIGH 为向上笔，HIGH → LOW 为向下笔。
- 价格取折点价格；确认时点 = 终点折点 `confirm_index`；末笔可 provisional。
- 不实现 K 线包含/分型，不做最小 K 线数过滤。
"""

from __future__ import annotations

import math

import pytest

from chart_pattern_recognition.analysis.chanlun import Bi, BiDirection, build_bis
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirmed: bool = True,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    """构造折点；已确认且未显式给 confirm_index 时，默认放在 index + 3。"""
    if confirmed and confirm_index is None:
        confirm_index = index + 3
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=confirm_index,
    )


def test_two_pivots_build_one_up_bi() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=8),
        _pivot(10, 120.0, PivotKind.HIGH, confirm_index=18),
    ]

    bis = build_bis(pivots)

    assert len(bis) == 1, "两个折点应产生一笔"
    bi = bis[0]
    assert bi.start_index == 0
    assert bi.end_index == 10
    assert bi.start_price == 100.0
    assert bi.end_price == 120.0
    assert bi.direction is BiDirection.UP
    assert bi.confirmed is True
    assert bi.known_index == 18, "已知时点必须取终点折点的 confirm_index"


def test_three_pivots_build_alternating_bis() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(10, 120.0, PivotKind.HIGH),
        _pivot(20, 110.0, PivotKind.LOW),
    ]

    bis = build_bis(pivots)

    assert [bi.direction for bi in bis] == [BiDirection.UP, BiDirection.DOWN]
    assert [(bi.start_index, bi.end_index) for bi in bis] == [(0, 10), (10, 20)]
    assert [bi.start_price for bi in bis] == [100.0, 120.0]
    assert [bi.end_price for bi in bis] == [120.0, 110.0]


def test_last_bi_is_provisional_when_end_pivot_unconfirmed() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(10, 120.0, PivotKind.HIGH),
        _pivot(20, 110.0, PivotKind.LOW, confirmed=False),
    ]

    bis = build_bis(pivots)

    assert len(bis) == 2
    assert bis[0].confirmed is True
    assert bis[0].known_index == 13
    assert bis[1].confirmed is False
    assert bis[1].known_index is None, "未确认笔没有可知时点"


def test_empty_and_single_pivot_return_empty_tuple() -> None:
    assert build_bis([]) == ()
    assert build_bis([_pivot(0, 100.0, PivotKind.LOW)]) == ()


def test_up_bi_requires_end_above_start() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(10, 100.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="向上笔"):
        build_bis(pivots)


def test_down_bi_requires_end_below_start() -> None:
    pivots = [
        _pivot(0, 120.0, PivotKind.HIGH),
        _pivot(10, 120.0, PivotKind.LOW),
    ]

    with pytest.raises(ValueError, match="向下笔"):
        build_bis(pivots)


def test_same_kind_adjacent_pivots_raise() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(10, 90.0, PivotKind.LOW),
    ]

    with pytest.raises(ValueError, match="交替"):
        build_bis(pivots)


def test_non_increasing_indices_raise() -> None:
    pivots = [
        _pivot(10, 100.0, PivotKind.LOW),
        _pivot(5, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="严格递增"):
        build_bis(pivots)


def test_non_finite_price_raises() -> None:
    pivots = [
        _pivot(0, math.nan, PivotKind.LOW),
        _pivot(10, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="有限数"):
        build_bis(pivots)


def test_only_last_pivot_may_be_unconfirmed() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirmed=False),
        _pivot(10, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="最后一个折点"):
        build_bis(pivots)


def test_confirmed_pivot_requires_confirm_index() -> None:
    pivots = [
        ZigzagPivot(
            index=0,
            datetime=None,
            price=100.0,
            kind=PivotKind.LOW,
            confirmed=True,
            confirm_index=None,
        ),
        _pivot(10, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="confirm_index"):
        build_bis(pivots)


def test_unconfirmed_pivot_must_not_have_confirm_index() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirmed=False, confirm_index=5),
        _pivot(10, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="confirm_index"):
        build_bis(pivots)


def test_confirm_index_must_be_after_pivot() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=0),
        _pivot(10, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="confirm_index"):
        build_bis(pivots)


def test_known_index_comes_from_end_pivot_confirm_index() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=7),
        _pivot(10, 120.0, PivotKind.HIGH, confirm_index=12),
    ]

    bis = build_bis(pivots)

    assert bis[0].known_index == 12


def test_build_bis_is_idempotent_and_returns_tuple() -> None:
    pivots = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(10, 120.0, PivotKind.HIGH),
        _pivot(20, 110.0, PivotKind.LOW),
    ]

    first = build_bis(pivots)
    second = build_bis(pivots)

    assert isinstance(first, tuple)
    assert isinstance(first[0], Bi)
    assert first == second
