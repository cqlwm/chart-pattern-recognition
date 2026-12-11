"""区间收敛结构：4 点预警 / 6 点确认、顶点到期与突破判定。

测试只手工构造折点与行情数组，不跑 AlphaTrend；几何口径与 `patterns.py`
的对称三角形一致：高点严格递减、低点严格递增、末顶点仍在两条轨道之间。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from chart_pattern_recognition.analysis.convergence import (
    DEFAULT_CONVERGENCE_SPEC,
    ConvergenceDirection,
    ConvergenceLevel,
    ConvergenceState,
    bars_to_apex,
    evaluate_convergence,
    structure_state,
)
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot

_INTERVAL = "1h"
_START = 1_700_000_000
_STEP = 3_600
_BARS = 90


def _times() -> np.ndarray:
    return np.asarray(
        [_START + index * _STEP for index in range(_BARS)], dtype=np.int64
    )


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
        confirm_index=confirm_index if confirm_index is not None else index + 4,
    )


def _six_point() -> list[ZigzagPivot]:
    """3 个递减高点 + 3 个递增低点；宽度 20 → 12。"""
    return [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 108.0, PivotKind.HIGH),
        _pivot(20, 92.0, PivotKind.LOW),
        _pivot(25, 106.0, PivotKind.HIGH),
        _pivot(30, 94.0, PivotKind.LOW),
    ]


def _four_point() -> list[ZigzagPivot]:
    """2 个递减高点 + 2 个递增低点；宽度 20 → 10。"""
    return [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 106.0, PivotKind.HIGH),
        _pivot(20, 96.0, PivotKind.LOW),
    ]


def _series(close_value: float = 100.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    close = np.full(_BARS, close_value, dtype=np.float64)
    atr = np.ones(_BARS, dtype=np.float64)
    return close, atr, _times()


def test_six_point_triangle_is_confirmed_level() -> None:
    close, atr, times = _series()

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=34,
    )

    assert result is not None, "3 高 + 3 低应识别为对称三角形"
    assert result.structure.level is ConvergenceLevel.CONFIRMED_6PT
    assert result.state is ConvergenceState.FORMING
    assert result.direction is None


def test_four_point_triangle_is_warning_level() -> None:
    close, atr, times = _series()

    result = evaluate_convergence(
        _four_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=24,
    )

    assert result is not None, "2 高 + 2 低应识别为形成中预警"
    assert result.structure.level is ConvergenceLevel.WARNING_4PT


def test_anchor_times_are_absolute_epoch_seconds() -> None:
    close, atr, times = _series()

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=34,
    )

    assert result is not None
    anchors = result.structure.anchors
    assert [anchor.time for anchor in anchors] == [
        _START + 5 * _STEP,
        _START + 10 * _STEP,
        _START + 15 * _STEP,
        _START + 20 * _STEP,
        _START + 25 * _STEP,
        _START + 30 * _STEP,
    ]


def test_expanding_highs_are_rejected() -> None:
    close, atr, times = _series()
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 112.0, PivotKind.HIGH),
        _pivot(20, 92.0, PivotKind.LOW),
        _pivot(25, 114.0, PivotKind.HIGH),
        _pivot(30, 94.0, PivotKind.LOW),
    ]

    assert (
        evaluate_convergence(
            pivots, close, atr, times, interval=_INTERVAL, settled_index=34
        )
        is None
    )


def test_flat_highs_are_rejected() -> None:
    close, atr, times = _series()
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 110.0, PivotKind.HIGH),
        _pivot(20, 92.0, PivotKind.LOW),
        _pivot(25, 110.0, PivotKind.HIGH),
        _pivot(30, 94.0, PivotKind.LOW),
    ]

    assert (
        evaluate_convergence(
            pivots, close, atr, times, interval=_INTERVAL, settled_index=34
        )
        is None
    )


def test_last_vertex_outside_the_cone_is_rejected() -> None:
    close, atr, times = _series()
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 106.0, PivotKind.HIGH),
        _pivot(20, 96.0, PivotKind.LOW),
        _pivot(25, 102.0, PivotKind.HIGH),
        _pivot(30, 100.0, PivotKind.LOW),
    ]

    assert (
        evaluate_convergence(
            pivots, close, atr, times, interval=_INTERVAL, settled_index=34
        )
        is None
    )


def test_unconfirmed_pivot_does_not_upgrade_level() -> None:
    close, atr, times = _series()
    pivots = _six_point()
    pivots[-1] = replace(pivots[-1], confirmed=False, confirm_index=None)

    result = evaluate_convergence(
        pivots, close, atr, times, interval=_INTERVAL, settled_index=34
    )

    assert result is not None
    assert result.structure.level is ConvergenceLevel.WARNING_4PT


def test_pivot_confirmed_after_settled_index_is_ignored() -> None:
    close, atr, times = _series()

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=29,
    )

    assert result is not None
    assert result.structure.level is ConvergenceLevel.WARNING_4PT


def test_breakout_up_sets_direction() -> None:
    close, atr, times = _series(104.0)

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=40,
    )

    assert result is not None
    assert result.state is ConvergenceState.BROKEN_OUT
    assert result.direction is ConvergenceDirection.UP
    assert result.upper_price == pytest.approx(103.0)
    assert result.lower_price == pytest.approx(96.0)


def test_breakout_down_sets_direction() -> None:
    close, atr, times = _series(95.0)

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=40,
    )

    assert result is not None
    assert result.state is ConvergenceState.BROKEN_OUT
    assert result.direction is ConvergenceDirection.DOWN


def test_close_inside_the_cone_keeps_forming() -> None:
    close, atr, times = _series(100.0)

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=40,
    )

    assert result is not None
    assert result.state is ConvergenceState.FORMING


def test_near_apex_switches_to_approaching() -> None:
    close, atr, times = _series(100.0)

    result = evaluate_convergence(
        _six_point(),
        close,
        atr,
        times,
        interval=_INTERVAL,
        settled_index=50,
    )

    assert result is not None
    assert result.structure.bars_to_apex <= DEFAULT_CONVERGENCE_SPEC.approach_bars
    assert result.state is ConvergenceState.APPROACHING


def test_structure_past_apex_is_not_returned() -> None:
    close, atr, times = _series(100.0)
    apex_bars = 58
    settled = int(apex_bars) + 2

    assert (
        evaluate_convergence(
            _six_point(), close, atr, times, interval=_INTERVAL, settled_index=settled
        )
        is None
    )


def test_score_is_bounded() -> None:
    close, atr, times = _series()

    result = evaluate_convergence(
        _six_point(), close, atr, times, interval=_INTERVAL, settled_index=34
    )

    assert result is not None
    assert 0.0 <= result.structure.score <= 1.0


def test_weak_convergence_is_rejected() -> None:
    close, atr, times = _series()
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH),
        _pivot(10, 90.0, PivotKind.LOW),
        _pivot(15, 109.5, PivotKind.HIGH),
        _pivot(20, 90.5, PivotKind.LOW),
        _pivot(25, 109.0, PivotKind.HIGH),
        _pivot(30, 91.0, PivotKind.LOW),
    ]

    assert (
        evaluate_convergence(
            pivots, close, atr, times, interval=_INTERVAL, settled_index=34
        )
        is None
    )


def test_structure_state_expires_at_apex() -> None:
    close, atr, times = _series()
    result = evaluate_convergence(
        _six_point(), close, atr, times, interval=_INTERVAL, settled_index=34
    )
    assert result is not None

    state = structure_state(
        result.structure,
        close=100.0,
        now=result.structure.apex_time,
        interval=_INTERVAL,
    )

    assert state is not None
    assert state.state is ConvergenceState.EXPIRED


def test_structure_state_reports_breakout_before_apex() -> None:
    close, atr, times = _series()
    result = evaluate_convergence(
        _six_point(), close, atr, times, interval=_INTERVAL, settled_index=34
    )
    assert result is not None

    state = structure_state(
        result.structure,
        close=104.0,
        now=_START + 40 * _STEP,
        interval=_INTERVAL,
    )

    assert state is not None
    assert state.state is ConvergenceState.BROKEN_OUT
    assert state.direction is ConvergenceDirection.UP


def test_structure_state_returns_none_while_inside_the_cone() -> None:
    close, atr, times = _series()
    result = evaluate_convergence(
        _six_point(), close, atr, times, interval=_INTERVAL, settled_index=34
    )
    assert result is not None

    assert (
        structure_state(
            result.structure,
            close=100.0,
            now=_START + 40 * _STEP,
            interval=_INTERVAL,
        )
        is None
    )


def test_bars_to_apex_counts_forward_bars() -> None:
    now = _START + 34 * _STEP
    apex = _START + 41 * _STEP

    assert bars_to_apex(apex_time=apex, now=now, interval=_INTERVAL) == 7


def test_bars_to_apex_is_negative_after_the_apex() -> None:
    now = _START + 50 * _STEP
    apex = _START + 41 * _STEP

    assert bars_to_apex(apex_time=apex, now=now, interval=_INTERVAL) < 0
