"""分层抽样校正：层等权、混杂消除、真实效应保留与边界。"""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.fib_retrace_stats import (
    FibRetraceEvent,
    StrokePierce,
)
from chart_pattern_recognition.evaluation.fib_retrace_report import (
    MatchedCell,
    matched_layers,
    matched_sample_rates,
)


def _stroke(*, pierced: bool) -> StrokePierce:
    return StrokePierce(
        horizon=1,
        observed=True,
        pierced=pierced,
        pivot_index=None,
        pivot_price=None,
        segment_start=None,
        segment_end=None,
    )


def _event(
    *,
    direction: int,
    amplitude: float,
    ratio: float,
    confirm_index: int,
    pierced: bool,
) -> FibRetraceEvent:
    """笔幅度 = `amplitude`（ATR 全为 1），`ratio` 直接给定。"""
    base_start = 100.0
    base_end = base_start - amplitude if direction == -1 else base_start + amplitude
    return FibRetraceEvent(
        direction=direction,
        base_start_price=base_start,
        base_end_price=base_end,
        retrace_end_price=base_end,
        ratio=ratio,
        bucket="",
        confirm_index=confirm_index,
        strokes=(_stroke(pierced=pierced),),
    )


def _bulk(
    direction: int,
    amplitude: float,
    ratio: float,
    count: int,
    pierced: bool,
) -> list[FibRetraceEvent]:
    return [
        _event(
            direction=direction,
            amplitude=amplitude,
            ratio=ratio,
            confirm_index=0,
            pierced=pierced,
        )
        for _ in range(count)
    ]


def _atr(events: list[FibRetraceEvent]) -> NDArray[np.float64]:
    return np.ones(len(events) + 2, dtype=np.float64)


def _rates(cells: tuple[MatchedCell, ...], direction: int) -> dict[str, float | None]:
    return {cell.fib_group: cell.rate for cell in cells if cell.direction == direction}


def test_layer_equal_weight_overrides_sample_count() -> None:
    """两个层样本量 10:100，层等权应给 50%，样本加权会给 ~91%。"""
    events = (
        _bulk(-1, 3.0, 0.3, 10, False)
        + _bulk(-1, 3.0, 0.6, 10, False)
        + _bulk(-1, 3.0, 0.9, 10, False)
        + _bulk(-1, 3.0, 1.2, 10, False)
        + _bulk(-1, 20.0, 0.3, 100, True)
        + _bulk(-1, 20.0, 0.6, 100, True)
        + _bulk(-1, 20.0, 0.9, 100, True)
        + _bulk(-1, 20.0, 1.2, 100, True)
    )
    cells = matched_sample_rates(events, _atr(events), repeats=200, seed=0)
    rates = _rates(cells, -1)
    first = rates["<0.5"]
    assert first is not None
    assert first == pytest.approx(0.5, abs=0.03), f"层等权应得 50%，实际 {first}"


def test_confound_from_amplitude_is_removed() -> None:
    """破率只由笔幅度决定时，校正后两组应收敛到同一水平。"""
    events = (
        _bulk(-1, 3.0, 0.3, 50, True)
        + _bulk(-1, 3.0, 0.6, 50, True)
        + _bulk(-1, 3.0, 0.9, 50, True)
        + _bulk(-1, 3.0, 1.2, 5, True)
        + _bulk(-1, 20.0, 0.3, 5, False)
        + _bulk(-1, 20.0, 0.6, 50, False)
        + _bulk(-1, 20.0, 0.9, 50, False)
        + _bulk(-1, 20.0, 1.2, 50, False)
    )
    cells = matched_sample_rates(events, _atr(events), repeats=200, seed=0)
    rates = _rates(cells, -1)
    small = rates["<0.5"]
    large = rates["≥1"]
    assert small is not None
    assert large is not None
    assert small == pytest.approx(0.5, abs=0.03)
    assert large == pytest.approx(0.5, abs=0.03)
    assert abs(small - large) < 0.03, f"混杂未消除：{small} vs {large}"


def test_true_fib_effect_survives_stratification() -> None:
    """破率只由 Fib 组决定时，校正后差异应保持 100% vs 0%。"""
    events = (
        _bulk(-1, 3.0, 0.3, 50, True)
        + _bulk(-1, 3.0, 0.6, 50, False)
        + _bulk(-1, 3.0, 0.9, 50, False)
        + _bulk(-1, 3.0, 1.2, 50, False)
        + _bulk(-1, 20.0, 0.3, 50, True)
        + _bulk(-1, 20.0, 0.6, 50, False)
        + _bulk(-1, 20.0, 0.9, 50, False)
        + _bulk(-1, 20.0, 1.2, 50, False)
    )
    cells = matched_sample_rates(events, _atr(events), repeats=200, seed=0)
    rates = _rates(cells, -1)
    deep = rates["<0.5"]
    recovered = rates["≥1"]
    assert deep is not None
    assert recovered is not None
    assert deep == pytest.approx(1.0, abs=0.002)
    assert recovered == pytest.approx(0.0, abs=0.002)


def test_layer_below_min_cell_is_excluded() -> None:
    """层内最小样本量 < min_cell 时整层排除，只剩一层。"""
    events = (
        _bulk(-1, 3.0, 0.3, 3, True)
        + _bulk(-1, 3.0, 0.6, 30, False)
        + _bulk(-1, 3.0, 0.9, 30, False)
        + _bulk(-1, 3.0, 1.2, 30, False)
        + _bulk(-1, 20.0, 0.3, 20, False)
        + _bulk(-1, 20.0, 0.6, 20, False)
        + _bulk(-1, 20.0, 0.9, 20, False)
        + _bulk(-1, 20.0, 1.2, 20, False)
    )
    cells = matched_sample_rates(events, _atr(events), repeats=200, seed=0)
    assert all(cell.layers == 1 for cell in cells if cell.direction == -1)
    rates = _rates(cells, -1)
    assert rates["<0.5"] == pytest.approx(0.0, abs=0.002)


def test_same_seed_is_deterministic() -> None:
    events = (
        _bulk(-1, 3.0, 0.3, 40, True)
        + _bulk(-1, 3.0, 0.6, 40, False)
        + _bulk(-1, 3.0, 0.9, 40, False)
        + _bulk(-1, 3.0, 1.2, 40, True)
        + _bulk(-1, 20.0, 0.3, 40, False)
        + _bulk(-1, 20.0, 0.6, 40, False)
        + _bulk(-1, 20.0, 0.9, 40, False)
        + _bulk(-1, 20.0, 1.2, 40, False)
    )
    first = matched_sample_rates(events, _atr(events), repeats=50, seed=7)
    second = matched_sample_rates(events, _atr(events), repeats=50, seed=7)
    assert first == second


def test_empty_events_returns_empty() -> None:
    cells = matched_sample_rates([], np.ones(3))
    assert cells == ()


def test_zero_repeats_is_rejected() -> None:
    with pytest.raises(ValueError):
        matched_sample_rates([], np.ones(3), repeats=0)


def test_out_of_range_atr_skips_event() -> None:
    events = [_event(direction=-1, amplitude=3.0, ratio=0.3, confirm_index=99, pierced=True)]
    cells = matched_sample_rates(events, np.ones(5))
    assert cells == ()


def test_matched_layers_reports_raw_counts() -> None:
    events = _bulk(-1, 3.0, 0.3, 4, True) + _bulk(-1, 20.0, 1.2, 2, False)
    layers = matched_layers(events, _atr(events))
    by_key = {
        (layer.direction, layer.amplitude_bin, layer.fib_group): layer
        for layer in layers
    }
    deep = by_key[(-1, "<4 ATR", "<0.5")]
    assert (deep.n, deep.broken) == (4, 4)
    recovered = by_key[(-1, "≥14 ATR", "≥1")]
    assert (recovered.n, recovered.broken) == (2, 0)
