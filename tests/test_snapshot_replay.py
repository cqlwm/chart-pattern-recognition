"""L4.6 回放审计测试：未来污染不得改变 as-of 快照。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.invariance import (
    assert_asof_invariance,
    poison_future,
)
from chart_pattern_recognition.analysis.snapshot import (
    MarketSnapshot,
    SnapshotSpec,
    snapshot_from_frame,
)


def _spec() -> SnapshotSpec:
    return SnapshotSpec(
        version="snapshot-test",
        pivot_lookback=6,
        level_lookback=4,
        pattern_lookback=4,
        epsilon_atr=0.1,
        min_history_bars=5,
        vol_window=20,
    )


def _frame() -> pd.DataFrame:
    n = 80
    base = 100.0 + np.arange(n, dtype=np.float64)
    close = base + np.sin(np.arange(n, dtype=np.float64) / 3.0) * 2.0
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 2.0,
            "low": close - 2.0,
            "close": close,
            "volume": np.full(n, 10.0),
        }
    )


def test_poison_future_keeps_prefix_unchanged() -> None:
    frame = _frame()
    original = frame.copy()
    poisoned = poison_future(frame, 40)

    pd.testing.assert_frame_equal(poisoned.iloc[:41], frame.iloc[:41])
    assert not poisoned.iloc[41:].equals(frame.iloc[41:])
    pd.testing.assert_frame_equal(frame, original)


def test_poison_future_rejects_out_of_range_index() -> None:
    with pytest.raises(ValueError, match="as_of_index"):
        poison_future(_frame(), 80)


def test_causal_snapshot_passes_asof_invariance() -> None:
    assert_asof_invariance(
        _frame(),
        "BTCUSDT",
        "1h",
        indices=[20, 40, 60],
        spec=_spec(),
    )


def test_leaky_snapshot_is_caught() -> None:
    frame = _frame()

    def leaky(source: pd.DataFrame, index: int) -> MarketSnapshot:
        snapshot = snapshot_from_frame(
            source,
            "BTCUSDT",
            "1h",
            as_of_index=index,
            spec=_spec(),
        )
        return replace(snapshot, last_price=float(source["close"].iloc[-1]))

    with pytest.raises(AssertionError, match="as-of 泄漏"):
        assert_asof_invariance(
            frame,
            "BTCUSDT",
            "1h",
            indices=[40],
            spec=_spec(),
            snapshot_at=leaky,
        )


def test_empty_indices_is_a_noop() -> None:
    assert_asof_invariance(
        _frame(),
        "BTCUSDT",
        "1h",
        indices=[],
        spec=_spec(),
    )
