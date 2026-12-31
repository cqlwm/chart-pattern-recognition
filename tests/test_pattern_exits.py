"""L4c 形态出场评估测试：样本生成、聚合与时间切分。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from pandas import DataFrame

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
from chart_pattern_recognition.evaluation.pattern_exits import (
    ExitVariant,
    PatternExitSample,
    aggregate,
    evaluate_pattern_exits,
    split_by_time,
)

HIGH = PivotKind.HIGH
LOW = PivotKind.LOW


def _pattern() -> PatternMatch:
    return PatternMatch(
        id="double_top-10-20",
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
        # 入场后才确认，不能作为目标
        ZigzagPivot(20, None, 97.0, LOW, True, 40),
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
    frame.loc[27, ["high", "low", "close"]] = [100.8, 98.9, 99.2]
    frame.loc[28, ["high", "low", "close"]] = [99.8, 98.1, 98.5]
    frame.loc[29, ["high", "low", "close"]] = [100.3, 98.8, 100.1]
    return frame


def _samples() -> list[PatternExitSample]:
    frame = _frame()
    atr = np.ones(60, dtype=np.float64)
    alpha = np.full(60, 101.5, dtype=np.float64)
    trend = np.full(60, -1, dtype=np.int64)
    breakout = np.zeros(60, dtype=np.bool_)
    return evaluate_pattern_exits(
        frame,
        _pivots(),
        [_pattern()],
        atr,
        alpha,
        trend,
        breakout,
        symbol="BTCUSDT",
        interval="1h",
    )


def test_evaluate_returns_three_variants() -> None:
    samples = _samples()

    assert len(samples) == 3
    assert {sample.mode for sample in samples} == {
        ExitVariant.FIXED_1R,
        ExitVariant.FIXED_2R,
        ExitVariant.STRUCTURE,
    }
    structure = next(
        sample for sample in samples if sample.mode is ExitVariant.STRUCTURE
    )
    assert structure.kind is PatternKind.DOUBLE_TOP
    assert structure.direction == -1
    assert structure.tp1_hit
    assert structure.tp2_hit
    assert structure.final_reason is FillReason.BREAKEVEN
    assert structure.r_net == pytest.approx(0.90)
    assert structure.mfe_capture == pytest.approx(1.04 / 1.9)
    assert structure.mfe_capture >= 0.0

    fixed_1r = next(
        sample for sample in samples if sample.mode is ExitVariant.FIXED_1R
    )
    assert fixed_1r.tp1_hit
    assert not fixed_1r.tp2_hit
    assert fixed_1r.final_reason is FillReason.TP1

    fixed_2r = next(
        sample for sample in samples if sample.mode is ExitVariant.FIXED_2R
    )
    assert not fixed_2r.tp1_hit
    assert fixed_2r.final_reason is FillReason.TIMEOUT
    assert fixed_2r.mfe_capture == pytest.approx(0.0)


def test_aggregate_groups_by_kind_and_mode() -> None:
    summaries = aggregate(_samples())

    assert len(summaries) == 3
    structure = next(
        summary
        for summary in summaries
        if summary.mode is ExitVariant.STRUCTURE
    )
    assert structure.n == 1
    assert structure.tp1_rate == pytest.approx(1.0)
    assert structure.tp2_rate == pytest.approx(1.0)
    assert structure.reasons == {"breakeven": 1}
    assert not structure.sufficient

    fixed_2r = next(
        summary
        for summary in summaries
        if summary.mode is ExitVariant.FIXED_2R
    )
    assert fixed_2r.tp1_rate == pytest.approx(0.0)
    assert fixed_2r.reasons == {"timeout": 1}


def test_aggregate_empty_returns_empty() -> None:
    assert aggregate([]) == []


def _sample(
    pattern_id: str,
    entry_time: int,
    *,
    mode: ExitVariant = ExitVariant.STRUCTURE,
    r_net: float = 0.5,
) -> PatternExitSample:
    return PatternExitSample(
        symbol="BTCUSDT",
        interval="1h",
        pattern_id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=-1,
        entry_time=entry_time,
        mode=mode,
        r_gross=r_net,
        r_net=r_net,
        mfe_atr=1.0,
        mae_atr=0.5,
        mfe_capture=0.5,
        tp1_hit=True,
        tp2_hit=False,
        final_reason=FillReason.TP1,
    )


def test_split_by_time_keeps_pattern_whole() -> None:
    samples: list[PatternExitSample] = []
    for i in range(4):
        for mode in ExitVariant:
            samples.append(
                _sample(f"p{i}", i, mode=mode, r_net=float(i))
            )

    train, holdout = split_by_time(samples, fraction=0.5)

    train_ids = {sample.pattern_id for sample in train}
    holdout_ids = {sample.pattern_id for sample in holdout}
    assert train_ids == {"p0", "p1"}
    assert holdout_ids == {"p2", "p3"}
    assert not (train_ids & holdout_ids)


def test_split_invalid_fraction_raises() -> None:
    with pytest.raises(ValueError, match="fraction"):
        split_by_time([_sample("p0", 0)], fraction=1.0)
