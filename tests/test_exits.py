"""L4c 交易计划测试：结构止损、分层止盈、保本与跟踪退出。

全部手工构造 PatternMatch 与 K 线，不跑指标、不触网。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray
from pandas import DataFrame

from chart_pattern_recognition.core.exits import (
    ExitMode,
    ExitPlan,
    ExitSpec,
    FillReason,
    TrailMode,
    build_exit_plan,
    build_fixed_atr_plan,
    simulate_exit,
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
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot

HIGH = PivotKind.HIGH
LOW = PivotKind.LOW
ENTRY_INDEX = 25


def _pattern(
    kind: PatternKind,
    direction: PatternDirection,
    neckline: float,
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


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm_index: int,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm_index,
    )


def _short_pivots() -> list[ZigzagPivot]:
    return [
        _pivot(5, 99.5, LOW, 6),
        _pivot(8, 98.0, LOW, 9),
        _pivot(12, 96.0, LOW, 13),
        # 入场后才确认的低点，不得作为 TP1/TP2
        _pivot(20, 97.0, LOW, 40),
        _pivot(30, 105.0, HIGH, 45),
    ]


def _long_pivots() -> list[ZigzagPivot]:
    return [
        _pivot(5, 100.5, HIGH, 6),
        _pivot(8, 102.0, HIGH, 9),
        _pivot(12, 104.0, HIGH, 13),
        # 入场后才确认的高点，不得作为 TP1/TP2
        _pivot(20, 103.0, HIGH, 40),
        _pivot(30, 90.0, LOW, 45),
    ]


def _frame(length: int = 60) -> DataFrame:
    close = np.full(length, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.ones(length, dtype=np.float64),
        }
    )


def _arrays(
    length: int = 60,
    *,
    alpha: float = 100.0,
    trend: int = -1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.full(length, alpha, dtype=np.float64),
        np.full(length, trend, dtype=np.int64),
        np.zeros(length, dtype=np.bool_),
    )


def _short_plan() -> tuple[
    ExitPlan,
    DataFrame,
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.int64],
    NDArray[np.bool_],
]:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, trend, breakout = _arrays(alpha=101.5, trend=-1)
    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        _short_pivots(),
        alpha,
    )
    assert plan is not None
    return plan, frame, atr, alpha, trend, breakout


# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------


def test_short_plan_uses_structure_and_atr_floor() -> None:
    plan, *_ = _short_plan()

    assert plan.mode is ExitMode.STRUCTURE_LADDER
    assert plan.direction == -1
    assert plan.entry_index == ENTRY_INDEX
    assert plan.entry_price == 100.0
    assert plan.neckline_price == 100.0
    # 颈线 + 1 ATR = 101；alpha + 0.1 ATR = 101.6，取较宽者
    assert plan.stop_price == pytest.approx(101.6)
    # 最近前低 99.5，但至少 1 ATR -> 99
    assert plan.tp1_price == pytest.approx(99.0)
    # 下一结构 98.0 与 1.8 ATR = 98.2，取较近者
    assert plan.tp2_price == pytest.approx(98.2)
    assert plan.tp1_fraction == pytest.approx(0.5)
    assert plan.tp2_fraction == pytest.approx(0.3)
    assert plan.runner_fraction == pytest.approx(0.2)
    assert plan.boundary_index == 45


def test_prior_pivot_confirmed_after_entry_is_ignored() -> None:
    plan, *_ = _short_plan()

    # 97.0 的低点 confirm_index=40 > entry=25，不能作为 TP1
    assert plan.tp1_price == pytest.approx(99.0)
    assert plan.tp1_price != pytest.approx(97.0)


def test_long_plan_is_mirrored() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_BOTTOM,
        PatternDirection.BULLISH,
        99.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=98.5, trend=1)

    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        _long_pivots(),
        alpha,
    )

    assert plan is not None
    assert plan.direction == 1
    # 颈线 - 1 ATR = 98；alpha - 0.1 ATR = 98.4，取较宽者
    assert plan.stop_price == pytest.approx(98.0)
    # 最近前高 100.5，但至少 1 ATR -> 101
    assert plan.tp1_price == pytest.approx(101.0)
    # 下一结构 102 与 1.8 ATR = 101.8，取较近者
    assert plan.tp2_price == pytest.approx(101.8)


def test_no_prior_structure_falls_back_to_atr_targets() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=101.5)

    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        [_pivot(30, 105.0, HIGH, 45)],
        alpha,
    )

    assert plan is not None
    assert plan.tp1_price == pytest.approx(99.0)
    assert plan.tp2_price == pytest.approx(98.2)


def test_stop_is_capped_at_max_atr() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=105.0)

    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        _short_pivots(),
        alpha,
    )

    assert plan is not None
    # alpha + 0.1 ATR = 105.1，被 max_stop_atr=2 截断为 102
    assert plan.stop_price == pytest.approx(102.0)


def test_forming_pattern_has_no_plan() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
        status=PatternStatus.FORMING,
        confirmed_at=None,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=101.5)

    assert (
        build_exit_plan(pattern, frame, atr, _short_pivots(), alpha) is None
    )


def test_exit_plan_accepts_later_entry_index() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    frame.loc[27, "close"] = 99.0
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=101.5)

    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        _short_pivots(),
        alpha,
        entry_index=27,
    )

    assert plan is not None
    assert plan.entry_index == 27
    assert plan.entry_price == pytest.approx(99.0)
    assert plan.tp1_price == pytest.approx(98.0)


def test_exit_plan_rejects_entry_before_confirmation() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=101.5)

    assert (
        build_exit_plan(
            pattern,
            frame,
            atr,
            _short_pivots(),
            alpha,
            entry_index=20,
        )
        is None
    )


def test_fixed_atr_plan_is_single_target() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)

    plan = build_fixed_atr_plan(
        pattern,
        frame,
        atr,
        _short_pivots(),
        tp_atr=2.0,
        sl_atr=1.0,
    )

    assert plan is not None
    assert plan.mode is ExitMode.FIXED_ATR
    assert plan.stop_price == pytest.approx(101.0)
    assert plan.tp1_price == pytest.approx(98.0)
    assert plan.tp2_price is None
    assert plan.tp1_fraction == pytest.approx(1.0)
    assert plan.runner_fraction == pytest.approx(0.0)
    assert plan.trail_mode is TrailMode.NONE


# ---------------------------------------------------------------------------
# 成交模拟
# ---------------------------------------------------------------------------


def test_ladder_fills_tp1_tp2_then_breakeven() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()
    frame.loc[27, ["high", "low", "close"]] = [100.8, 98.9, 99.2]
    frame.loc[28, ["high", "low", "close"]] = [99.8, 98.1, 98.5]
    frame.loc[29, ["high", "low", "close"]] = [100.3, 98.8, 100.1]

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert [(fill.fraction, fill.index, fill.price, fill.reason) for fill in result.fills] == [
        (0.5, 27, 99.0, FillReason.TP1),
        (0.3, 28, 98.2, FillReason.TP2),
        (0.2, 29, 100.0, FillReason.BREAKEVEN),
    ]
    assert result.r_gross == pytest.approx(1.04)
    assert result.r_net == pytest.approx(0.90)
    assert result.mfe_atr == pytest.approx(1.9)
    assert result.mae_atr == pytest.approx(0.8)
    assert result.exit_index == 29
    assert result.final_reason is FillReason.BREAKEVEN
    assert sum(fill.fraction for fill in result.fills) == pytest.approx(1.0)


def test_stop_wins_when_same_bar_hits_stop_and_targets() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()
    frame.loc[26, ["high", "low", "close"]] = [101.7, 98.0, 99.0]

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert len(result.fills) == 1
    fill = result.fills[0]
    assert fill.fraction == pytest.approx(1.0)
    assert fill.index == 26
    assert fill.price == pytest.approx(101.6)
    assert fill.reason is FillReason.STOP
    assert result.r_gross == pytest.approx(-1.6)
    assert result.r_net == pytest.approx(-1.74)
    assert result.final_reason is FillReason.STOP


def test_tp1_and_tp2_can_fill_on_same_bar() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()
    frame.loc[26, ["high", "low", "close"]] = [100.8, 98.0, 98.4]
    frame.loc[27, ["high", "low", "close"]] = [100.2, 99.0, 100.1]

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert [(fill.fraction, fill.reason) for fill in result.fills] == [
        (0.5, FillReason.TP1),
        (0.3, FillReason.TP2),
        (0.2, FillReason.BREAKEVEN),
    ]
    assert result.r_gross == pytest.approx(1.04)


def test_timeout_exits_at_boundary_close() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert len(result.fills) == 1
    fill = result.fills[0]
    assert fill.index == 45
    assert fill.price == pytest.approx(100.0)
    assert fill.reason is FillReason.TIMEOUT
    assert result.r_gross == pytest.approx(0.0)
    assert result.r_net == pytest.approx(-0.14)
    assert result.final_reason is FillReason.TIMEOUT


def test_alpha_breakout_exits_runner() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()
    frame.loc[27, ["high", "low", "close"]] = [100.8, 98.9, 99.2]
    frame.loc[28, ["high", "low", "close"]] = [99.8, 98.1, 98.5]
    frame.loc[29, ["high", "low", "close"]] = [99.6, 98.8, 99.0]
    trend[29] = 1
    breakout[29] = True

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert [(fill.fraction, fill.reason) for fill in result.fills] == [
        (0.5, FillReason.TP1),
        (0.3, FillReason.TP2),
        (0.2, FillReason.TRAIL),
    ]
    assert result.fills[-1].price == pytest.approx(99.0)
    assert result.final_reason is FillReason.TRAIL


def test_long_ladder_is_mirrored() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_BOTTOM,
        PatternDirection.BULLISH,
        99.0,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, trend, breakout = _arrays(alpha=98.5, trend=1)
    plan = build_exit_plan(
        pattern,
        frame,
        atr,
        _long_pivots(),
        alpha,
    )
    assert plan is not None
    frame.loc[27, ["high", "low", "close"]] = [101.2, 100.2, 101.0]
    frame.loc[28, ["high", "low", "close"]] = [101.9, 100.2, 101.6]
    frame.loc[29, ["high", "low", "close"]] = [100.3, 99.6, 99.8]

    result = simulate_exit(
        plan,
        frame,
        atr,
        alpha,
        trend,
        breakout,
    )

    assert [(fill.fraction, fill.price, fill.reason) for fill in result.fills] == [
        (0.5, 101.0, FillReason.TP1),
        (0.3, 101.8, FillReason.TP2),
        (0.2, 100.0, FillReason.BREAKEVEN),
    ]
    assert result.r_gross == pytest.approx(1.04)


def test_simulation_is_idempotent() -> None:
    plan, frame, atr, alpha, trend, breakout = _short_plan()
    frame.loc[27, ["high", "low", "close"]] = [100.8, 98.9, 99.2]

    first = simulate_exit(plan, frame, atr, alpha, trend, breakout)
    second = simulate_exit(plan, frame, atr, alpha, trend, breakout)

    assert first == second


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_invalid_fractions_raise() -> None:
    with pytest.raises(ValueError, match="份额"):
        ExitSpec(tp1_fraction=0.6, tp2_fraction=0.6, runner_fraction=0.2)


def test_negative_max_hold_raises() -> None:
    with pytest.raises(ValueError, match="max_hold_bars"):
        ExitSpec(max_hold_bars=0)


def test_max_stop_atr_must_be_positive() -> None:
    with pytest.raises(ValueError, match="max_stop_atr"):
        ExitSpec(max_stop_atr=0.0)


def test_array_length_mismatch_raises() -> None:
    plan, frame, _, alpha, trend, breakout = _short_plan()
    atr = np.ones(10, dtype=np.float64)

    with pytest.raises(ValueError, match="长度"):
        simulate_exit(plan, frame, atr, alpha, trend, breakout)


def test_no_entry_index_returns_none() -> None:
    pattern = _pattern(
        PatternKind.DOUBLE_TOP,
        PatternDirection.BEARISH,
        100.0,
        confirmed_at=None,
    )
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha, _, _ = _arrays(alpha=101.5)

    assert (
        build_exit_plan(pattern, frame, atr, _short_pivots(), alpha) is None
    )
