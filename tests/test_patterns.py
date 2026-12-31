"""L4a 规则形态识别测试。

全部手工构造折点、ATR 与收盘价，不跑指标、不触网：
几何谓词、状态机、时点、去重与边界都在这一层固定。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from chart_pattern_recognition.core.patterns import (
    PATTERN_NAMES,
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternSpec,
    PatternStatus,
    PatternVertex,
    VertexRole,
    dedupe_patterns,
    detect_patterns,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot

HIGH = PivotKind.HIGH
LOW = PivotKind.LOW


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirmed: bool = True,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    if confirmed:
        resolved = index + 1 if confirm_index is None else confirm_index
    else:
        resolved = None
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=resolved,
    )


def _series(
    length: int = 60,
    *,
    atr: float = 1.0,
    close: float = 100.0,
) -> tuple[np.ndarray, np.ndarray]:
    return (
        np.full(length, atr, dtype=np.float64),
        np.full(length, close, dtype=np.float64),
    )


def _only(matches: Sequence[PatternMatch], kind: PatternKind) -> PatternMatch:
    hits = [match for match in matches if match.kind is kind]
    assert len(hits) == 1, f"期望恰好一条 {kind}，实际 {[m.kind for m in matches]}"
    return hits[0]


def _hs_top(
    *,
    settled: int = 40,
    last_confirmed: bool = True,
    last_confirm_index: int | None = None,
) -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(10, 110.0, HIGH),
        _pivot(14, 100.0, LOW),
        _pivot(20, 120.0, HIGH),
        _pivot(26, 100.0, LOW),
        _pivot(
            30,
            110.0,
            HIGH,
            confirmed=last_confirmed,
            confirm_index=last_confirm_index,
        ),
    ]
    atr, close = _series(length=120)
    close[31] = 98.0
    return pivots, atr, close


def _double_top() -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(4, 90.0, LOW),
        _pivot(10, 110.0, HIGH),
        _pivot(14, 100.0, LOW),
        _pivot(20, 110.0, HIGH),
    ]
    atr, close = _series()
    close[21] = 98.0
    return pivots, atr, close


def _triangle(
    *,
    last_confirmed: bool = True,
    last_confirm_index: int | None = None,
) -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(5, 120.0, HIGH),
        _pivot(10, 100.0, LOW),
        _pivot(15, 115.0, HIGH),
        _pivot(20, 105.0, LOW),
        _pivot(25, 110.0, HIGH),
        _pivot(
            30,
            105.5,
            LOW,
            confirmed=last_confirmed,
            confirm_index=last_confirm_index,
        ),
    ]
    atr, close = _series()
    close[31] = 111.0
    return pivots, atr, close


def _rising_wedge() -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(5, 100.0, HIGH),
        _pivot(10, 90.0, LOW),
        _pivot(15, 106.0, HIGH),
        _pivot(20, 98.0, LOW),
        _pivot(25, 110.0, HIGH),
        _pivot(30, 107.0, LOW),
    ]
    atr, close = _series()
    close[31] = 106.0
    return pivots, atr, close


def _falling_wedge() -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(5, 110.0, HIGH),
        _pivot(10, 100.0, LOW),
        _pivot(15, 104.0, HIGH),
        _pivot(20, 96.0, LOW),
        _pivot(25, 100.0, HIGH),
        _pivot(30, 95.0, LOW),
    ]
    atr, close = _series()
    close[31] = 98.0
    return pivots, atr, close


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_head_shoulders_top_matches_with_points_and_neckline() -> None:
    pivots, atr, close = _hs_top()

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.HEAD_SHOULDERS_TOP,
    )

    assert match.start_index == 10 and match.end_index == 30
    assert match.status is PatternStatus.CONFIRMED
    assert match.forming_reason is None
    assert match.direction is PatternDirection.BEARISH
    assert match.confirmed_at_index == 31
    assert [point.index for point in match.points] == [10, 14, 20, 26, 30]
    assert [point.role for point in match.points] == [
        VertexRole.LEFT_SHOULDER,
        VertexRole.NECKLINE,
        VertexRole.HEAD,
        VertexRole.NECKLINE,
        VertexRole.RIGHT_SHOULDER,
    ]
    assert [point.kind for point in match.points] == [HIGH, LOW, HIGH, LOW, HIGH]
    assert len(match.guides) == 1
    neckline = match.guides[0]
    assert neckline.role is GuideRole.NECKLINE
    assert neckline.start_index == 14 and neckline.start_price == 100.0
    assert neckline.end_index == 31 and neckline.end_price == 100.0
    assert 0.0 <= match.score <= 1.0


def test_head_shoulders_bottom_is_mirrored() -> None:
    pivots = [
        _pivot(10, 100.0, LOW),
        _pivot(14, 110.0, HIGH),
        _pivot(20, 90.0, LOW),
        _pivot(26, 110.0, HIGH),
        _pivot(30, 100.0, LOW),
    ]
    atr, close = _series()
    close[31] = 112.0

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.HEAD_SHOULDERS_BOTTOM,
    )

    assert match.direction is PatternDirection.BULLISH
    assert match.status is PatternStatus.CONFIRMED
    assert match.confirmed_at_index == 31


def test_double_top_matches_with_horizontal_neckline() -> None:
    pivots, atr, close = _double_top()

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=30),
        PatternKind.DOUBLE_TOP,
    )

    assert match.direction is PatternDirection.BEARISH
    assert match.status is PatternStatus.CONFIRMED
    assert match.start_index == 10 and match.end_index == 20
    assert match.confirmed_at_index == 21
    assert [point.role for point in match.points] == [
        VertexRole.FIRST_PEAK,
        VertexRole.NECKLINE,
        VertexRole.SECOND_PEAK,
    ]
    assert match.guides[0].role is GuideRole.NECKLINE
    assert match.guides[0].start_price == 100.0
    assert match.guides[0].end_price == 100.0


def test_double_bottom_is_mirrored() -> None:
    pivots = [
        _pivot(4, 120.0, HIGH),
        _pivot(10, 100.0, LOW),
        _pivot(14, 110.0, HIGH),
        _pivot(20, 100.0, LOW),
    ]
    atr, close = _series()
    close[21] = 112.0

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=30),
        PatternKind.DOUBLE_BOTTOM,
    )

    assert match.direction is PatternDirection.BULLISH
    assert match.status is PatternStatus.CONFIRMED


def test_symmetric_triangle_breaks_up_as_bullish() -> None:
    pivots, atr, close = _triangle()

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.SYMMETRIC_TRIANGLE,
    )

    assert match.direction is PatternDirection.BULLISH
    assert match.status is PatternStatus.CONFIRMED
    assert {guide.role for guide in match.guides} == {
        GuideRole.UPPER,
        GuideRole.LOWER,
    }
    assert match.guides[0].start_index == 5
    assert match.guides[1].start_index == 10


def test_symmetric_triangle_breaks_down_as_bearish() -> None:
    pivots, atr, close = _triangle()
    close[31] = 104.0

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.SYMMETRIC_TRIANGLE,
    )

    assert match.direction is PatternDirection.BEARISH


def test_rising_wedge_breaks_down_as_bearish() -> None:
    pivots, atr, close = _rising_wedge()

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.RISING_WEDGE,
    )

    assert match.direction is PatternDirection.BEARISH
    assert match.status is PatternStatus.CONFIRMED
    assert {guide.role for guide in match.guides} == {
        GuideRole.UPPER,
        GuideRole.LOWER,
    }


def test_falling_wedge_breaks_up_as_bullish() -> None:
    pivots, atr, close = _falling_wedge()

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.FALLING_WEDGE,
    )

    assert match.direction is PatternDirection.BULLISH
    assert match.status is PatternStatus.CONFIRMED


# ---------------------------------------------------------------------------
# 几何反例
# ---------------------------------------------------------------------------


def test_head_shoulders_rejects_head_without_enough_clearance() -> None:
    pivots, atr, close = _hs_top()
    pivots[2] = _pivot(20, 110.2, HIGH)

    matches = detect_patterns(pivots, atr, close, settled_index=40)

    assert all(m.kind is not PatternKind.HEAD_SHOULDERS_TOP for m in matches)


def test_head_shoulders_scores_unequal_shoulders_instead_of_rejecting() -> None:
    """肩差超过评分参考值只降低评分，不再让形态直接消失。"""
    pivots, atr, close = _hs_top()
    pivots[4] = _pivot(30, 111.5, HIGH)

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.HEAD_SHOULDERS_TOP)
    assert 0.0 < match.score < 1.0, f"肩差 1.5 ATR 应得到中间评分，实际 {match.score}"

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.HEAD_SHOULDERS_TOP for m in strict)


def test_head_shoulders_scores_tilted_neckline_instead_of_rejecting() -> None:
    """颈线倾斜 1.5 ATR 在旧规则下被硬拒，软评分下应保留为候选。"""
    pivots, atr, close = _hs_top()
    pivots[3] = _pivot(26, 101.5, LOW)

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.HEAD_SHOULDERS_TOP)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.HEAD_SHOULDERS_TOP for m in strict)


def test_double_top_scores_unequal_peaks_instead_of_rejecting() -> None:
    pivots, atr, close = _double_top()
    pivots[3] = _pivot(20, 111.0, HIGH)

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.DOUBLE_TOP)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.DOUBLE_TOP for m in strict)


def test_double_top_scores_shallow_trough_instead_of_rejecting() -> None:
    pivots, atr, close = _double_top()
    pivots[2] = _pivot(14, 109.5, LOW)

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.DOUBLE_TOP)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.DOUBLE_TOP for m in strict)


def test_double_top_requires_prior_uptrend() -> None:
    pivots, atr, close = _double_top()

    matches = detect_patterns(pivots[1:], atr, close, settled_index=40)

    assert all(m.kind is not PatternKind.DOUBLE_TOP for m in matches)


def test_double_top_scores_weak_prior_leg_instead_of_rejecting() -> None:
    pivots, atr, close = _double_top()
    pivots[0] = _pivot(4, 109.5, LOW)

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.DOUBLE_TOP)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.DOUBLE_TOP for m in strict)


def test_triangle_scores_insufficient_convergence_instead_of_rejecting() -> None:
    pivots = [
        _pivot(5, 120.0, HIGH),
        _pivot(10, 100.0, LOW),
        _pivot(15, 119.5, HIGH),
        _pivot(20, 100.5, LOW),
        _pivot(25, 119.0, HIGH),
        _pivot(30, 101.0, LOW),
    ]
    atr, close = _series()
    close[31] = 120.0

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.SYMMETRIC_TRIANGLE)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.SYMMETRIC_TRIANGLE for m in strict)


def test_triangle_rejects_non_monotonic_highs() -> None:
    pivots, atr, close = _triangle()
    pivots[2] = _pivot(15, 121.0, HIGH)

    matches = detect_patterns(pivots, atr, close, settled_index=40)

    assert all(m.kind is not PatternKind.SYMMETRIC_TRIANGLE for m in matches)


def test_triangle_and_wedge_are_mutually_exclusive() -> None:
    triangle = _triangle()
    rising = _rising_wedge()

    triangle_matches = detect_patterns(*triangle, settled_index=40)
    rising_matches = detect_patterns(*rising, settled_index=40)

    assert all(
        match.kind
        not in {PatternKind.RISING_WEDGE, PatternKind.FALLING_WEDGE}
        for match in triangle_matches
    )
    assert all(
        match.kind is not PatternKind.SYMMETRIC_TRIANGLE
        for match in rising_matches
    )


def test_wedge_scores_insufficient_convergence_instead_of_rejecting() -> None:
    pivots = [
        _pivot(5, 100.0, HIGH),
        _pivot(10, 90.0, LOW),
        _pivot(15, 104.0, HIGH),
        _pivot(20, 96.0, LOW),
        _pivot(25, 106.0, HIGH),
        _pivot(30, 97.0, LOW),
    ]
    atr, close = _series()
    close[31] = 96.0

    loose = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.0)
    )
    match = _only(loose, PatternKind.RISING_WEDGE)
    assert 0.0 < match.score < 1.0

    strict = detect_patterns(
        pivots, atr, close, settled_index=40, spec=PatternSpec(min_score=0.95)
    )
    assert all(m.kind is not PatternKind.RISING_WEDGE for m in strict)


# ---------------------------------------------------------------------------
# 状态机与时点
# ---------------------------------------------------------------------------


def test_unconfirmed_last_vertex_is_forming() -> None:
    pivots, atr, close = _hs_top(last_confirmed=False)

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.HEAD_SHOULDERS_TOP,
    )

    assert match.status is PatternStatus.FORMING
    assert match.forming_reason is FormingReason.UNCONFIRMED_VERTEX
    assert match.confirmed_at_index is None
    assert match.direction is PatternDirection.BEARISH


def test_ready_structure_without_breakout_is_forming() -> None:
    pivots, atr, _ = _hs_top()
    close = np.full(120, 100.0, dtype=np.float64)

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.HEAD_SHOULDERS_TOP,
    )

    assert match.status is PatternStatus.FORMING
    assert match.forming_reason is FormingReason.NO_BREAKOUT
    assert match.confirmed_at_index is None


def test_stale_unbroken_pattern_is_dropped() -> None:
    pivots, atr, _ = _hs_top()
    close = np.full(120, 100.0, dtype=np.float64)

    matches = detect_patterns(pivots, atr, close, settled_index=95)

    assert all(m.kind is not PatternKind.HEAD_SHOULDERS_TOP for m in matches)


def test_breakout_after_settled_bar_is_not_confirmed() -> None:
    pivots, atr, close = _hs_top()
    close[31] = 100.0
    close[32] = 98.0

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=31),
        PatternKind.HEAD_SHOULDERS_TOP,
    )

    assert match.status is PatternStatus.FORMING
    assert match.forming_reason is FormingReason.NO_BREAKOUT


def test_confirmed_at_is_not_earlier_than_vertex_confirmation() -> None:
    pivots, atr, close = _hs_top(last_confirm_index=35)

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.HEAD_SHOULDERS_TOP,
    )

    assert match.status is PatternStatus.CONFIRMED
    assert match.confirmed_at_index == 35
    assert match.confirmed_at_index > match.end_index


def test_triangle_forming_is_neutral() -> None:
    pivots, atr, close = _triangle(last_confirmed=False)

    match = _only(
        detect_patterns(pivots, atr, close, settled_index=40),
        PatternKind.SYMMETRIC_TRIANGLE,
    )

    assert match.status is PatternStatus.FORMING
    assert match.forming_reason is FormingReason.UNCONFIRMED_VERTEX
    assert match.direction is PatternDirection.NEUTRAL


# ---------------------------------------------------------------------------
# 去重
# ---------------------------------------------------------------------------


def test_overlapping_triangles_are_deduplicated() -> None:
    pivots = [
        _pivot(0, 125.0, HIGH),
        _pivot(2, 95.0, LOW),
        _pivot(5, 120.0, HIGH),
        _pivot(10, 100.0, LOW),
        _pivot(15, 115.0, HIGH),
        _pivot(20, 105.0, LOW),
        _pivot(25, 110.0, HIGH),
        _pivot(30, 109.0, LOW),
    ]
    atr, close = _series()
    close[31] = 111.0

    matches = detect_patterns(pivots, atr, close, settled_index=40)
    triangles = [m for m in matches if m.kind is PatternKind.SYMMETRIC_TRIANGLE]

    assert len(triangles) == 1


def test_double_tops_sharing_one_pivot_are_kept() -> None:
    pivots = [
        _pivot(4, 90.0, LOW),
        _pivot(10, 110.0, HIGH),
        _pivot(14, 100.0, LOW),
        _pivot(20, 110.0, HIGH),
        _pivot(24, 100.0, LOW),
        _pivot(30, 110.0, HIGH),
    ]
    atr, close = _series()
    close.fill(100.0)

    matches = detect_patterns(pivots, atr, close, settled_index=40)
    doubles = [m for m in matches if m.kind is PatternKind.DOUBLE_TOP]

    assert len(doubles) == 2


def _match(
    kind: PatternKind,
    indices: Sequence[int],
    *,
    score: float,
    status: PatternStatus = PatternStatus.CONFIRMED,
) -> PatternMatch:
    points = tuple(
        PatternVertex(
            index=index,
            price=100.0 + index,
            role=VertexRole.HIGH,
            kind=HIGH,
        )
        for index in indices
    )
    return PatternMatch(
        id=f"{kind}-{indices[0]}-{indices[-1]}",
        kind=kind,
        direction=PatternDirection.BEARISH,
        status=status,
        forming_reason=None,
        score=score,
        start_index=indices[0],
        end_index=indices[-1],
        confirmed_at_index=(
            indices[-1] + 1 if status is PatternStatus.CONFIRMED else None
        ),
        points=points,
        guides=(),
    )


def test_cross_kind_containment_keeps_larger_even_when_small_scores_higher() -> None:
    """大结构包含小结构时保留大结构，避免头肩顶被内部双顶替代。"""
    large = _match(
        PatternKind.SYMMETRIC_TRIANGLE,
        [0, 2, 4, 6, 8, 10],
        score=0.6,
    )
    small = _match(
        PatternKind.DOUBLE_TOP,
        [4, 6, 8],
        score=0.8,
    )

    kept = dedupe_patterns([large, small])

    assert [match.id for match in kept] == [large.id]


def test_cross_kind_containment_keeps_larger_when_score_is_close() -> None:
    large = _match(
        PatternKind.SYMMETRIC_TRIANGLE,
        [0, 2, 4, 6, 8, 10],
        score=0.6,
    )
    small = _match(
        PatternKind.DOUBLE_TOP,
        [4, 6, 8],
        score=0.7,
    )

    kept = dedupe_patterns([large, small])

    assert [match.id for match in kept] == [large.id]


def test_cross_kind_containment_prefers_confirmed_over_forming() -> None:
    large = _match(
        PatternKind.SYMMETRIC_TRIANGLE,
        [0, 2, 4, 6, 8, 10],
        score=0.9,
        status=PatternStatus.FORMING,
    )
    small = _match(
        PatternKind.DOUBLE_TOP,
        [4, 6, 8],
        score=0.5,
    )

    kept = dedupe_patterns([large, small])

    assert [match.id for match in kept] == [small.id]


def test_cross_kind_containment_keeps_confirmed_over_forming_small() -> None:
    large = _match(
        PatternKind.SYMMETRIC_TRIANGLE,
        [0, 2, 4, 6, 8, 10],
        score=0.9,
    )
    small = _match(
        PatternKind.DOUBLE_TOP,
        [4, 6, 8],
        score=0.99,
        status=PatternStatus.FORMING,
    )

    kept = dedupe_patterns([large, small])

    assert [match.id for match in kept] == [large.id]


def test_cross_kind_partial_overlap_is_kept() -> None:
    first = _match(
        PatternKind.SYMMETRIC_TRIANGLE,
        [0, 2, 4, 6, 8, 10],
        score=0.6,
    )
    second = _match(
        PatternKind.RISING_WEDGE,
        [4, 6, 8, 10, 12],
        score=0.6,
    )

    kept = dedupe_patterns([first, second])

    assert {match.id for match in kept} == {first.id, second.id}


# ---------------------------------------------------------------------------
# 噪声与输入边界
# ---------------------------------------------------------------------------


def test_leg_amplitude_below_threshold_rejects_window() -> None:
    pivots, atr, close = _hs_top()
    spec = PatternSpec(min_leg_atr=100.0)

    matches = detect_patterns(pivots, atr, close, settled_index=40, spec=spec)

    assert matches == []


def test_leg_duration_below_threshold_rejects_window() -> None:
    pivots, atr, close = _hs_top()
    spec = PatternSpec(min_leg_bars=100)

    matches = detect_patterns(pivots, atr, close, settled_index=40, spec=spec)

    assert matches == []


def test_nan_atr_skips_window() -> None:
    pivots, atr, close = _hs_top()
    atr[30] = np.nan

    matches = detect_patterns(pivots, atr, close, settled_index=40)

    assert all(m.kind is not PatternKind.HEAD_SHOULDERS_TOP for m in matches)


def test_empty_or_short_pivots_return_empty() -> None:
    _, atr, close = _hs_top()

    assert detect_patterns([], atr, close, settled_index=40) == []
    assert detect_patterns(
        [_pivot(10, 110.0, HIGH), _pivot(14, 100.0, LOW)],
        atr,
        close,
        settled_index=40,
    ) == []


def test_negative_settled_index_returns_empty() -> None:
    _, atr, close = _hs_top()

    assert detect_patterns(
        [_pivot(10, 110.0, HIGH), _pivot(14, 100.0, LOW), _pivot(20, 120.0, HIGH)],
        atr,
        close,
        settled_index=-1,
    ) == []


def test_atr_length_must_match_close() -> None:
    pivots, _, close = _hs_top()
    atr = np.full(10, 1.0, dtype=np.float64)

    with pytest.raises(ValueError, match="长度"):
        detect_patterns(pivots, atr, close, settled_index=40)


def test_pivot_kinds_must_alternate() -> None:
    pivots = [
        _pivot(10, 110.0, HIGH),
        _pivot(14, 105.0, HIGH),
        _pivot(20, 120.0, HIGH),
    ]
    atr, close = _series()

    with pytest.raises(ValueError, match="交替"):
        detect_patterns(pivots, atr, close, settled_index=40)


def test_pivot_indices_must_increase() -> None:
    pivots = [
        _pivot(10, 110.0, HIGH),
        _pivot(14, 100.0, LOW),
        _pivot(12, 120.0, HIGH),
    ]
    atr, close = _series()

    with pytest.raises(ValueError, match="递增"):
        detect_patterns(pivots, atr, close, settled_index=40)


def test_pivot_index_must_be_inside_close() -> None:
    pivots = [
        _pivot(10, 110.0, HIGH),
        _pivot(14, 100.0, LOW),
        _pivot(200, 120.0, HIGH),
    ]
    atr, close = _series()

    with pytest.raises(ValueError, match="范围"):
        detect_patterns(pivots, atr, close, settled_index=40)


# ---------------------------------------------------------------------------
# 组合不变量
# ---------------------------------------------------------------------------


def test_catalog_has_unique_chinese_names() -> None:
    names = list(PATTERN_NAMES.values())

    assert set(PATTERN_NAMES) == set(PatternKind)
    assert len(names) == len(set(names))
    assert all(name for name in names)


def test_detection_is_idempotent() -> None:
    pivots, atr, close = _hs_top()

    first = detect_patterns(pivots, atr, close, settled_index=40)
    second = detect_patterns(pivots, atr, close, settled_index=40)

    assert first == second
