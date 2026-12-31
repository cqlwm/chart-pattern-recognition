"""L4.5c setup 样本测试：触发 → Episode，方向匹配基线。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.setups import (
    DEFAULT_SETUP_SPEC,
    SetupId,
)
from chart_pattern_recognition.analysis.snapshot import pivot_facts_at
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.research.setup_samples import (
    build_setup_dataset,
    facts_until,
    precompute_facts,
)


def _frame(close: Sequence[float]) -> pd.DataFrame:
    values = np.asarray(close, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(values.size, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(values.size, 10.0),
        }
    )


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(index, None, price, kind, True, confirm)


def _dataset(
    close: Sequence[float],
    pivots: list[ZigzagPivot],
):
    frame = _frame(close)
    n = len(frame)
    return build_setup_dataset(
        frame,
        pivots,
        np.full(n, 2.0, dtype=np.float64),
        np.full(n, 100.0, dtype=np.float64),
        symbol="BTCUSDT",
        interval="1h",
    )


def test_trend_pullback_sample_and_baseline() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108, 109, 111]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(8, 100.0, PivotKind.LOW, 9),
        _pivot(10, 112.0, PivotKind.HIGH, 11),
    ]

    dataset = _dataset(close, pivots)
    samples = [
        sample for sample in dataset.samples
        if sample.setup_id is SetupId.TREND_PULLBACK
    ]

    assert len(samples) == 1
    sample = samples[0]
    assert sample.direction == 1
    assert sample.trigger_index == 9
    assert sample.trigger_time == 9 * 3600 + 1_700_000_000
    assert sample.trigger_price == 108.0
    assert sample.episode.confirm_index == 9
    assert sample.episode.direction == 1
    assert sample.episode.r_net is not None
    assert sample.range is None

    baseline = dataset.baselines[(PivotKind.LOW, 1)]
    assert baseline
    assert all(item.episode.direction == 1 for item in baseline)


def test_breakout_short_can_reverse_pivot_direction() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 88, 89, 90]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(8, 90.0, PivotKind.LOW, 9),
        _pivot(10, 112.0, PivotKind.HIGH, 11),
    ]

    dataset = _dataset(close, pivots)
    samples = [
        sample for sample in dataset.samples
        if sample.setup_id is SetupId.RANGE_BREAKOUT
    ]

    assert len(samples) == 1
    sample = samples[0]
    assert sample.pivot_kind is PivotKind.LOW
    assert sample.direction == -1
    assert sample.episode.direction == -1
    assert sample.range is not None
    assert (PivotKind.LOW, -1) in dataset.baselines


def test_one_sample_per_setup_and_trigger_index() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 92, 93, 94]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(8, 90.0, PivotKind.LOW, 9),
        _pivot(10, 112.0, PivotKind.HIGH, 11),
    ]

    dataset = _dataset(close, pivots)
    keys = [
        (sample.setup_id, sample.trigger_index)
        for sample in dataset.samples
    ]

    assert len(keys) == len(set(keys))


def test_unresolved_last_pivot_is_not_a_sample() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(8, 100.0, PivotKind.LOW, 9),
        ZigzagPivot(9, None, 112.0, PivotKind.HIGH, False, None),
    ]

    dataset = _dataset(close, pivots)

    assert all(sample.trigger_index < 9 for sample in dataset.samples)


def test_facts_prefix_matches_pointwise_recompute() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108, 109, 111]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(8, 100.0, PivotKind.LOW, 9),
        _pivot(10, 112.0, PivotKind.HIGH, 11),
    ]
    frame = _frame(close)
    atr = np.full(len(close), 2.0, dtype=np.float64)
    facts, confirm = precompute_facts(
        pivots, frame, atr, DEFAULT_SETUP_SPEC
    )

    for pivot in pivots:
        assert pivot.confirm_index is not None
        expected = pivot_facts_at(
            pivots,
            frame,
            atr,
            as_of_index=pivot.confirm_index,
            epsilon_atr=DEFAULT_SETUP_SPEC.epsilon_atr,
        )
        assert facts_until(facts, confirm, pivot.confirm_index) == expected

