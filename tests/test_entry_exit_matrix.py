"""L4c 入场 × 出场矩阵测试：机会计数、fill rate、聚合与切分。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from pandas import DataFrame

from chart_pattern_recognition.core.entries import EntryMode
from chart_pattern_recognition.core.exits import FillReason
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
from chart_pattern_recognition.evaluation.entry_exit_matrix import (
    EntryExitSample,
    MatrixOpportunity,
    MatrixResult,
    aggregate_matrix,
    evaluate_entry_exit_matrix,
    fill_rates,
    split_matrix_by_time,
)
from chart_pattern_recognition.evaluation.pattern_exits import ExitVariant

HIGH = PivotKind.HIGH
LOW = PivotKind.LOW


def _pattern(pattern_id: str = "double_top-10-20") -> PatternMatch:
    return PatternMatch(
        id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
        status=PatternStatus.CONFIRMED,
        forming_reason=None,
        score=0.8,
        start_index=10,
        end_index=20,
        confirmed_at_index=25,
        points=(
            PatternVertex(10, 110.0, VertexRole.FIRST_PEAK, HIGH),
            PatternVertex(14, 100.0, VertexRole.NECKLINE, LOW),
            PatternVertex(20, 110.0, VertexRole.SECOND_PEAK, HIGH),
        ),
        guides=(
            PatternGuide(GuideRole.NECKLINE, 14, 100.0, 20, 100.0),
        ),
    )


def _pivots() -> list[ZigzagPivot]:
    return [
        ZigzagPivot(5, None, 99.5, LOW, True, 6),
        ZigzagPivot(8, None, 98.0, LOW, True, 9),
        ZigzagPivot(12, None, 96.0, LOW, True, 13),
        ZigzagPivot(30, None, 105.0, HIGH, True, 45),
    ]


def _frame() -> DataFrame:
    close = np.full(60, 100.0, dtype=np.float64)
    frame = pd.DataFrame(
        {
            "time": np.arange(60, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.ones(60, dtype=np.float64),
        }
    )
    # 26: 颈线回抽；27: 跌破回抽低点 + alpha 失守；28: 同向 is_breakout
    frame.loc[26, ["high", "low", "close"]] = [100.2, 98.8, 99.5]
    frame.loc[27, ["high", "low", "close"]] = [99.2, 98.2, 98.5]
    frame.loc[28, ["high", "low", "close"]] = [98.4, 97.8, 98.0]
    return frame


def _arrays() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    alpha = np.full(60, 99.0, dtype=np.float64)
    trend = np.full(60, -1, dtype=np.float64)
    breakout = np.zeros(60, dtype=np.bool_)
    trend[26] = 1.0
    trend[27] = 1.0
    breakout[26] = True
    trend[28] = -1.0
    breakout[28] = True
    return alpha, trend, breakout


def _evaluate(frame: DataFrame | None = None) -> MatrixResult:
    frame = frame or _frame()
    alpha, trend, breakout = _arrays()
    return evaluate_entry_exit_matrix(
        frame,
        _pivots(),
        [_pattern()],
        np.ones(60, dtype=np.float64),
        alpha,
        trend,
        breakout,
        symbol="BTCUSDT",
        interval="1h",
    )


def test_all_five_entry_modes_trigger_on_crafted_bars() -> None:
    result = _evaluate()

    assert len(result.opportunities) == 5
    assert all(opportunity.triggered for opportunity in result.opportunities)
    assert len(result.samples) == 15
    assert fill_rates(result) == {
        mode: (1, 1) for mode in EntryMode
    }

    summaries = aggregate_matrix(result)
    assert len(summaries) == 15
    assert all(summary.n == 1 for summary in summaries)
    assert all(summary.fill_rate == pytest.approx(1.0) for summary in summaries)


def test_no_retest_only_breakout_triggers() -> None:
    frame = _frame()
    frame.loc[26, ["high", "low", "close"]] = [100.1, 99.9, 100.5]
    frame.loc[27, ["high", "low", "close"]] = [100.1, 99.9, 100.5]
    frame.loc[28, ["high", "low", "close"]] = [100.1, 99.9, 100.5]
    alpha, trend, breakout = _arrays()
    trend[:] = -1.0
    breakout[:] = False

    result = evaluate_entry_exit_matrix(
        frame,
        _pivots(),
        [_pattern()],
        np.ones(60, dtype=np.float64),
        alpha,
        trend,
        breakout,
        symbol="BTCUSDT",
        interval="1h",
    )

    rates = fill_rates(result)
    assert rates[EntryMode.BREAKOUT] == (1, 1)
    assert rates[EntryMode.RETEST_NECKLINE] == (0, 1)
    assert rates[EntryMode.RETEST_CONTINUATION] == (0, 1)
    assert rates[EntryMode.ALPHA_RETEST] == (0, 1)
    assert rates[EntryMode.ALPHA_RESUMPTION] == (0, 1)
    assert len(result.samples) == 3


def _opportunity(pattern_id: str, time: int) -> MatrixOpportunity:
    return MatrixOpportunity(
        symbol="BTCUSDT",
        interval="1h",
        pattern_id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        entry_mode=EntryMode.BREAKOUT,
        triggered=True,
        pattern_time=time,
    )


def _sample(pattern_id: str, time: int, r_net: float) -> EntryExitSample:
    return EntryExitSample(
        symbol="BTCUSDT",
        interval="1h",
        pattern_id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=-1,
        entry_mode=EntryMode.BREAKOUT,
        exit_mode=ExitVariant.STRUCTURE,
        entry_time=time,
        entry_price=100.0,
        r_gross=r_net,
        r_net=r_net,
        mfe_atr=1.0,
        mae_atr=0.5,
        mfe_capture=0.5,
        tp1_hit=True,
        tp2_hit=False,
        final_reason=FillReason.TP1,
    )


def test_split_matrix_keeps_pattern_whole() -> None:
    result = MatrixResult(
        samples=[
            _sample("p0", 0, 1.0),
            _sample("p0", 0, 0.5),
            _sample("p1", 10, -1.0),
            _sample("p1", 10, -0.5),
        ],
        opportunities=[_opportunity("p0", 0), _opportunity("p1", 10)],
    )

    train, holdout = split_matrix_by_time(result, fraction=0.5)

    assert {sample.pattern_id for sample in train.samples} == {"p0"}
    assert {sample.pattern_id for sample in holdout.samples} == {"p1"}
    assert {opportunity.pattern_id for opportunity in train.opportunities} == {"p0"}
    assert {opportunity.pattern_id for opportunity in holdout.opportunities} == {"p1"}


def test_split_invalid_fraction_raises() -> None:
    with pytest.raises(ValueError, match="fraction"):
        split_matrix_by_time(MatrixResult([], []), fraction=0.0)
