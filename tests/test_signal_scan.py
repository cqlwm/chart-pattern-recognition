"""图表信号扫描：setup 与 H3 的统一翻译。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.signal_scan import (
    SignalLevelBasis,
    SignalSource,
    scan_setup_signals,
    scan_signals,
    scan_zone_signals,
)
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot


def _frame(close: list[float]) -> pd.DataFrame:
    values = np.asarray(close, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(values.size, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
        }
    )


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(index, None, price, kind, True, confirm)


def _setup_case() -> tuple[pd.DataFrame, list[ZigzagPivot]]:
    close = [100.0, 90.0, 100.0, 100.0, 95.0, 100.0, 100.0, 110.0, 100.0, 108.0]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 100.0, PivotKind.LOW, 9),
    ]
    return _frame(close), pivots


def _zone_frame() -> pd.DataFrame:
    """宽幅下探定腿低，窄幅上推，回撤到 40%。"""
    bars: list[tuple[float, float, float]] = [
        (100.0, 101.0, 99.0),
        (100.0, 101.0, 99.0),
        (100.0, 101.0, 99.0),
        (96.0, 96.4, 95.0),
        (100.0, 100.4, 99.6),
    ]
    close = 102.0
    while close <= 110.0:
        bars.append((close, close + 0.2, close - 0.2))
        close = round(close + 0.4, 2)
    for value in (107.0, 105.0, 104.2, 104.0):
        bars.append((value, value + 0.2, value - 0.2))
    return pd.DataFrame(
        {
            "time": np.arange(len(bars), dtype=np.int64) * 3600,
            "open": [bar[0] for bar in bars],
            "high": [bar[1] for bar in bars],
            "low": [bar[2] for bar in bars],
            "close": [bar[0] for bar in bars],
        }
    )


def test_scan_setup_signals_emits_trend_pullback() -> None:
    frame, pivots = _setup_case()
    atr = np.full(len(frame), 2.0)
    ema = np.full(len(frame), 100.0)

    signals = scan_setup_signals(frame, pivots, atr, ema)

    assert len(signals) == 1, f"应该只触发一次，实际 {len(signals)}"
    signal = signals[0]
    assert signal.signal_id == "S1_TREND_PULLBACK"
    assert signal.source is SignalSource.SETUP
    assert signal.direction == 1
    assert signal.index == 9
    assert signal.time == 9 * 3600
    assert signal.price == pytest.approx(108.0)
    assert signal.basis is SignalLevelBasis.BARRIER
    assert signal.entry == pytest.approx(108.0)
    assert signal.stop == pytest.approx(108.0 - 1.0 * 2.0)
    assert signal.target == pytest.approx(108.0 + 2.0 * 2.0)


def test_scan_zone_signals_carries_entry_stop_target() -> None:
    frame = _zone_frame()
    atr = np.full(len(frame), 2.0)

    signals = scan_zone_signals(
        frame,
        atr,
        np.ones(len(frame), dtype=bool),
        np.ones(len(frame), dtype=bool),
    )

    assert len(signals) == 1
    signal = signals[0]
    assert signal.signal_id == "H3_ZONE_ENTRY"
    assert signal.source is SignalSource.HYPOTHESIS
    assert signal.entry is not None
    assert signal.stop is not None and signal.target is not None
    assert signal.stop < signal.entry < signal.target
    assert signal.basis is SignalLevelBasis.RULE


def test_scan_signals_skips_h3_without_htf() -> None:
    frame, pivots = _setup_case()
    atr = np.full(len(frame), 2.0)
    ema = np.full(len(frame), 100.0)

    signals = scan_signals(frame, pivots, atr, ema)

    assert all(signal.source is SignalSource.SETUP for signal in signals)


def test_scan_signals_is_sorted_and_unique() -> None:
    frame, pivots = _setup_case()
    atr = np.full(len(frame), 2.0)
    ema = np.full(len(frame), 100.0)

    signals = scan_signals(frame, pivots, atr, ema)

    times = [signal.time for signal in signals]
    assert times == sorted(times)
    assert len(signals) == len({(item.signal_id, item.index) for item in signals})
