from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.cli.triangle import (
    FillMode,
    TargetMode,
    TriangleRule,
    TriangleSpec,
    TriangleTrade,
    build_signals,
    dedupe_by_position,
    simulate,
    summarize,
)
from chart_pattern_recognition.core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    PatternVertex,
    VertexRole,
)
from chart_pattern_recognition.core.zigzag import PivotKind


def _frame() -> pd.DataFrame:
    bars = 20
    close = [104.0] * bars
    close[6] = 104.5
    close[7] = 103.0
    close[8] = 105.0
    close[9] = 103.0
    close[10] = 100.0
    high = [105.0] * bars
    high[7] = 104.0
    high[8] = 107.0
    high[9] = 104.0
    low = [99.0] * bars
    low[8] = 103.0
    low[9] = 102.0
    low[10] = 100.0
    open_ = close.copy()
    open_[7] = 104.0
    open_[9] = 105.0
    return pd.DataFrame(
        {
            "time": [index * 300 for index in range(bars)],
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1.0] * bars,
        }
    )


def _pattern() -> PatternMatch:
    points = (
        PatternVertex(index=0, price=100.0, role=VertexRole.LOW, kind=PivotKind.LOW),
        PatternVertex(index=1, price=110.0, role=VertexRole.HIGH, kind=PivotKind.HIGH),
        PatternVertex(index=2, price=102.0, role=VertexRole.LOW, kind=PivotKind.LOW),
        PatternVertex(index=3, price=108.0, role=VertexRole.HIGH, kind=PivotKind.HIGH),
        PatternVertex(index=4, price=104.0, role=VertexRole.LOW, kind=PivotKind.LOW),
        PatternVertex(index=5, price=106.0, role=VertexRole.HIGH, kind=PivotKind.HIGH),
    )
    return PatternMatch(
        id="triangle-test",
        kind=PatternKind.SYMMETRIC_TRIANGLE,
        direction=PatternDirection.BEARISH,
        status=PatternStatus.CONFIRMED,
        forming_reason=None,
        score=0.8,
        start_index=0,
        end_index=5,
        confirmed_at_index=6,
        points=points,
        guides=(),
    )


def test_second_break_utad_hits_structural_target() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    spec = TriangleSpec(
        rule=TriangleRule.SECOND_BREAK_UTAD,
        target=TargetMode.STRUCTURAL,
        fill=FillMode.LEVEL,
    )
    signals = build_signals("ETHUSDT", frame, [_pattern()], atr, spec)
    assert len(signals) == 1
    signal = signals[0]
    assert signal.entry_index == 9
    assert signal.entry_price == 104.0
    assert signal.stop == 107.0
    assert signal.target == 100.0
    assert signal.risk == 3.0
    assert signal.utad is True

    trade = simulate(signal, frame, spec)
    assert trade.reason.value == "target"
    assert trade.target_hit is True
    assert trade.bars_held == 1
    assert trade.r_net(spec) > 1.2


def test_first_break_is_stopped_by_shakeout() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    spec = TriangleSpec(rule=TriangleRule.FIRST_BREAK, fill=FillMode.LEVEL)
    signals = build_signals("ETHUSDT", frame, [_pattern()], atr, spec)
    assert len(signals) == 1
    trade = simulate(signals[0], frame, spec)
    assert trade.reason.value == "stop"
    assert trade.r_net(spec) < -1.0


def test_close_fill_uses_close_not_level() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    spec = TriangleSpec(fill=FillMode.CLOSE, min_rr=0.5)
    signals = build_signals("ETHUSDT", frame, [_pattern()], atr, spec)
    assert len(signals) == 1
    assert signals[0].entry_price == 103.0


def test_summarize_single_trade_has_nan_ci() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    spec = TriangleSpec()
    signal = build_signals("ETHUSDT", frame, [_pattern()], atr, spec)[0]
    trade = simulate(signal, frame, spec)
    summary = summarize([trade], spec)
    assert summary.n == 1
    assert summary.win_rate == 1.0
    assert summary.target_rate == 1.0
    assert np.isnan(summary.ci_low)
    assert np.isnan(summary.ci_high)


def test_dedupe_by_position_keeps_first_non_overlapping() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    spec = TriangleSpec()
    signal = build_signals("ETHUSDT", frame, [_pattern()], atr, spec)[0]
    first = simulate(signal, frame, spec)
    overlapping = TriangleTrade(
        signal=signal,
        exit_index=first.exit_index,
        exit_price=first.exit_price,
        reason=first.reason,
        target_hit=first.target_hit,
        bars_held=first.bars_held,
    )
    assert dedupe_by_position([first, overlapping]) == [first]
