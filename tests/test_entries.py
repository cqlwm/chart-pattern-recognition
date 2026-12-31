"""L4c 入场变体测试：突破、回抽、延续与 AlphaTrend 序列。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from pandas import DataFrame

from chart_pattern_recognition.core.entries import (
    DEFAULT_ENTRY_SPEC,
    EntryMode,
    EntryPlan,
    EntrySpec,
    build_entry_plan,
)
from chart_pattern_recognition.core.patterns import (
    GuideRole,
    PatternDirection,
    PatternGuide,
    PatternKind,
    PatternMatch,
    PatternStatus,
    PatternVertex,
    VertexRole,
)
from chart_pattern_recognition.core.zigzag import PivotKind

HIGH = PivotKind.HIGH
LOW = PivotKind.LOW
ENTRY_INDEX = 25


def _pattern(
    kind: PatternKind = PatternKind.DOUBLE_TOP,
    direction: PatternDirection = PatternDirection.BEARISH,
    neckline: float = 100.0,
    *,
    status: PatternStatus = PatternStatus.CONFIRMED,
    confirmed_at: int | None = ENTRY_INDEX,
) -> PatternMatch:
    if kind is PatternKind.DOUBLE_TOP:
        points = (
            PatternVertex(10, 110.0, VertexRole.FIRST_PEAK, HIGH),
            PatternVertex(14, neckline, VertexRole.NECKLINE, LOW),
            PatternVertex(20, 110.0, VertexRole.SECOND_PEAK, HIGH),
        )
    else:
        points = (
            PatternVertex(10, 90.0, VertexRole.FIRST_TROUGH, LOW),
            PatternVertex(14, neckline, VertexRole.NECKLINE, HIGH),
            PatternVertex(20, 90.0, VertexRole.SECOND_TROUGH, LOW),
        )
    return PatternMatch(
        id=f"{kind}-10-20",
        kind=kind,
        direction=direction,
        status=status,
        forming_reason=None,
        score=0.8,
        start_index=10,
        end_index=20,
        confirmed_at_index=confirmed_at,
        points=points,
        guides=(
            PatternGuide(GuideRole.NECKLINE, 14, neckline, 20, neckline),
        ),
    )


def _frame() -> DataFrame:
    close = np.full(60, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(60, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.ones(60, dtype=np.float64),
        }
    )


def _arrays(
    *,
    alpha: float = 100.5,
    trend: int = -1,
    breakout: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.full(60, alpha, dtype=np.float64),
        np.full(60, trend, dtype=np.float64),
        np.full(60, breakout, dtype=np.bool_),
    )


def _build(
    mode: EntryMode,
    frame: DataFrame,
    alpha: np.ndarray,
    trend: np.ndarray,
    breakout: np.ndarray,
    *,
    spec: EntrySpec = DEFAULT_ENTRY_SPEC,
) -> EntryPlan | None:
    return build_entry_plan(
        _pattern(),
        frame,
        np.ones(60, dtype=np.float64),
        alpha,
        trend,
        breakout,
        mode,
        spec,
    )


def test_breakout_enters_at_confirmation_close() -> None:
    frame = _frame()
    frame.loc[ENTRY_INDEX, "close"] = 99.0
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.BREAKOUT,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is not None
    assert plan.entry_index == ENTRY_INDEX
    assert plan.entry_price == pytest.approx(99.0)
    assert plan.direction == -1
    assert plan.neckline_price == pytest.approx(100.0)


def test_retest_neckline_requires_touch_and_rejection() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is not None
    assert plan.entry_index == 26
    assert plan.entry_price == pytest.approx(99.5)
    assert plan.retest_index == 26
    assert plan.retest_extreme == pytest.approx(98.8)


def test_retest_touch_without_rejection_is_skipped() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [100.2, 99.2, 100.1]
    frame.loc[27, ["high", "low", "close"]] = [100.2, 98.9, 99.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is not None
    assert plan.entry_index == 27


def test_retest_tolerance_allows_near_touch() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [99.8, 98.8, 99.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is not None
    assert plan.entry_index == 26


def test_retest_continuation_uses_retest_extreme() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    frame.loc[27, ["high", "low", "close"]] = [99.2, 98.2, 98.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_CONTINUATION,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is not None
    assert plan.entry_index == 27
    assert plan.entry_price == pytest.approx(98.5)
    assert plan.retest_extreme == pytest.approx(98.8)


def test_retest_continuation_does_not_use_pre_retest_low() -> None:
    frame = _frame()
    # 回抽前的低点不应成为触发位
    frame.loc[26, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    frame.loc[27, ["high", "low", "close"]] = [99.4, 98.9, 99.3]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_CONTINUATION,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is None


def test_retest_window_expires() -> None:
    frame = _frame()
    frame.loc[27, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
        spec=EntrySpec(max_retest_bars=1),
    )

    assert plan is None


def test_alpha_retest_and_resumption_sequence() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [101.2, 100.8, 101.0]
    frame.loc[27, ["high", "low", "close"]] = [100.2, 99.2, 99.5]
    frame.loc[28, ["high", "low", "close"]] = [99.2, 98.2, 98.5]
    alpha, trend, breakout = _arrays()
    trend[26] = 1
    breakout[26] = True
    trend[28] = -1
    breakout[28] = True

    retest = _build(
        EntryMode.ALPHA_RETEST,
        frame,
        alpha,
        trend,
        breakout,
    )
    assert retest is not None
    assert retest.entry_index == 27
    assert retest.entry_price == pytest.approx(99.5)
    assert retest.pullback_index == 26
    assert retest.alpha_loss_index == 27

    resumption = _build(
        EntryMode.ALPHA_RESUMPTION,
        frame,
        alpha,
        trend,
        breakout,
    )
    assert resumption is not None
    assert resumption.entry_index == 28
    assert resumption.entry_price == pytest.approx(98.5)
    assert resumption.resumption_index == 28


def test_alpha_requires_opposite_breakout() -> None:
    frame = _frame()
    frame.loc[27, ["high", "low", "close"]] = [100.2, 99.2, 99.5]
    alpha, trend, breakout = _arrays()

    plan = _build(
        EntryMode.ALPHA_RETEST,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is None


def test_alpha_requires_alpha_loss() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [101.2, 100.8, 101.0]
    frame.loc[27, ["high", "low", "close"]] = [101.0, 100.2, 100.8]
    alpha, trend, breakout = _arrays(alpha=100.5)
    trend[26] = 1
    breakout[26] = True

    plan = _build(
        EntryMode.ALPHA_RETEST,
        frame,
        alpha,
        trend,
        breakout,
        spec=EntrySpec(max_alpha_wait_bars=2),
    )

    assert plan is None


def test_alpha_resumption_requires_same_direction_breakout() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [101.2, 100.8, 101.0]
    frame.loc[27, ["high", "low", "close"]] = [100.2, 99.2, 99.5]
    alpha, trend, breakout = _arrays()
    trend[26] = 1
    breakout[26] = True

    plan = _build(
        EntryMode.ALPHA_RESUMPTION,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert plan is None


def test_long_retest_is_mirrored() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_BOTTOM,
        PatternDirection.BULLISH,
        99.0,
    )
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [99.5, 98.8, 99.2]
    frame.loc[27, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    alpha, trend, breakout = _arrays()

    plan = build_entry_plan(
        pattern,
        frame,
        np.ones(60, dtype=np.float64),
        alpha,
        trend,
        breakout,
        EntryMode.RETEST_NECKLINE,
    )

    assert plan is not None
    assert plan.entry_index == 26
    assert plan.entry_price == pytest.approx(99.2)


def test_forming_pattern_has_no_entry() -> None:
    pattern = _pattern(
        status=PatternStatus.FORMING,
        confirmed_at=None,
    )
    frame = _frame()
    alpha, trend, breakout = _arrays()

    assert (
        build_entry_plan(
            pattern,
            frame,
            np.ones(60, dtype=np.float64),
            alpha,
            trend,
            breakout,
            EntryMode.BREAKOUT,
        )
        is None
    )


def test_array_length_mismatch_raises() -> None:
    frame = _frame()
    alpha, trend, breakout = _arrays()

    with pytest.raises(ValueError, match="长度"):
        build_entry_plan(
            _pattern(),
            frame,
            np.ones(10, dtype=np.float64),
            alpha,
            trend,
            breakout,
            EntryMode.BREAKOUT,
        )


def test_entry_is_idempotent() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    alpha, trend, breakout = _arrays()

    first = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
    )
    second = _build(
        EntryMode.RETEST_NECKLINE,
        frame,
        alpha,
        trend,
        breakout,
    )

    assert first == second
