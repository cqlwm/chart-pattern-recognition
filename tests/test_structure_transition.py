"""SHI v2 转移表：分层 × 比例桶 × 后续笔的破位率、查询与序列化。"""

from __future__ import annotations

import math

import pytest

from chart_pattern_recognition.analysis.fib_retrace_stats import (
    FibRetraceEvent,
    StrokePierce,
)
from chart_pattern_recognition.analysis.structure_transition import (
    TransitionSpec,
    build_transition_table,
    survival_probability,
    table_from_dict,
    table_to_dict,
)


def _stroke(horizon: int, pierced: bool | None) -> StrokePierce:
    if pierced is None:
        return StrokePierce(
            horizon=horizon,
            observed=False,
            pierced=None,
            pivot_index=None,
            pivot_price=None,
            segment_start=None,
            segment_end=None,
        )
    return StrokePierce(
        horizon=horizon,
        observed=True,
        pierced=pierced,
        pivot_index=10 * horizon,
        pivot_price=90.0,
        segment_start=10 * horizon,
        segment_end=10 * horizon + 5,
    )


def _down_event(
    *,
    retrace: float = 0.3,
    pierced: tuple[bool | None, ...] = (True, False, True),
    confirm_index: int = 0,
    direction: int = -1,
) -> FibRetraceEvent:
    base_start, base_end = 110.0, 90.0
    return FibRetraceEvent(
        direction=direction,
        base_start_price=base_start,
        base_end_price=base_end,
        retrace_end_price=base_end + retrace * (base_start - base_end),
        ratio=retrace,
        bucket="test",
        confirm_index=confirm_index,
        strokes=tuple(
            _stroke(horizon, value) for horizon, value in enumerate(pierced, 1)
        ),
    )


def test_counts_by_layer_and_bucket() -> None:
    events = [
        _down_event(pierced=(True, False, True)),
        _down_event(pierced=(False, True, False)),
        _down_event(pierced=(True, False, True)),
    ]
    table = build_transition_table(events, [2.0])
    cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    assert cell is not None, "笔幅度 10 ATR、ratio 0.3 应命中一格"
    assert cell.trials == 3, f"应有 3 次观测，实际 {cell.trials}"
    assert cell.successes == 2, f"应有 2 次破位，实际 {cell.successes}"
    assert cell.rate == pytest.approx(2 / 3), f"破位率应为 2/3，实际 {cell.rate}"
    assert table.event_count == 3


def test_boundaries_are_left_closed() -> None:
    # 幅度 20 / ATR 5 = 4.0 落在 [4, 9)；20 / (20/6) = 6.0 同样落在 [4, 9)
    event_four = _down_event(pierced=(True,), confirm_index=0)
    event_six = _down_event(pierced=(False,), confirm_index=1)
    table = build_transition_table(
        [event_four, event_six], [5.0, 20.0 / 6.0], spec=TransitionSpec()
    )
    bins = [
        cell.amplitude_bin
        for cell in table.cells
        if cell.direction == -1 and cell.horizon == 1
    ]
    assert "4~9 ATR" in bins, f"应有 4~9 ATR 层，实际 {bins}"
    assert "9~14 ATR" in bins, f"应有 9~14 ATR 层，实际 {bins}"


def test_ratio_boundary_left_closed() -> None:
    event = _down_event(retrace=0.5, pierced=(True,))
    table = build_transition_table([event], [2.0])
    cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.5, horizon=1)
    assert cell is not None, "ratio 恰为 0.5 应命中 0.5~0.786 桶"
    assert cell.ratio_bin == "0.5~0.786", f"实际 {cell.ratio_bin}"


def test_unobserved_horizon_is_censored() -> None:
    events = [_down_event(pierced=(True, None, None))]
    table = build_transition_table(events, [2.0])
    first = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    second = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=2)
    assert first is not None and first.trials == 1, "第 1 根已观测"
    assert second is not None and second.trials == 0, "第 2 根右截尾不计入分母"
    assert second.rate is None, "无观测时率应为 None"


def test_empty_events_yield_empty_table() -> None:
    table = build_transition_table([], [2.0])
    assert table.event_count == 0
    assert all(cell.trials == 0 for cell in table.cells)
    assert survival_probability(table, amplitude_atr=10.0, ratio=0.3) is None


def test_min_trials_gate_returns_none() -> None:
    spec = TransitionSpec(min_trials=3)
    table = build_transition_table(
        [_down_event(pierced=(True,)), _down_event(pierced=(False,))],
        [2.0],
        spec=spec,
    )
    assert table.survival(
        direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1
    ) is None, "样本低于门槛应拒绝出概率"


def test_directions_are_isolated() -> None:
    down = _down_event(pierced=(True,))
    up = _down_event(pierced=(False,), direction=1)
    table = build_transition_table([down, up], [2.0])
    down_cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    up_cell = table.cell(direction=1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    assert down_cell is not None and down_cell.trials == 1
    assert up_cell is not None and up_cell.trials == 1
    assert down_cell.successes == 1, "下跌笔的破位不应混入上涨笔"
    assert up_cell.successes == 0


def test_survival_is_complement_of_rate() -> None:
    events = [
        _down_event(pierced=(True,)),
        _down_event(pierced=(True,)),
        _down_event(pierced=(False,)),
        _down_event(pierced=(False,)),
    ]
    table = build_transition_table(events, [2.0], spec=TransitionSpec(min_trials=1))
    cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    assert cell is not None
    assert cell.survival == pytest.approx(0.5)
    assert survival_probability(
        table, amplitude_atr=10.0, ratio=0.3
    ) == pytest.approx(0.5)


def test_wilson_interval_edges() -> None:
    events = [_down_event(pierced=(False,)) for _ in range(10)]
    table = build_transition_table(events, [2.0])
    cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=0.3, horizon=1)
    assert cell is not None
    low, high = cell.wilson
    assert low == pytest.approx(0.0, abs=1e-6)
    assert high == pytest.approx(0.2775, rel=1e-3), f"实际 {high}"


def test_table_roundtrip() -> None:
    events = [_down_event(pierced=(True, False, None)) for _ in range(2)]
    table = build_transition_table(events, [2.0])
    restored = table_from_dict(table_to_dict(table))
    assert restored.version == table.version
    assert restored.event_count == table.event_count
    assert len(restored.cells) == len(table.cells)
    for expected, actual in zip(table.cells, restored.cells):
        assert actual.trials == expected.trials
        assert actual.successes == expected.successes
        assert actual.amplitude_bin == expected.amplitude_bin
        assert actual.ratio_bin == expected.ratio_bin


def test_ratio_above_one_lands_in_last_bucket() -> None:
    event = _down_event(retrace=1.4, pierced=(True,))
    table = build_transition_table([event], [2.0])
    cell = table.cell(direction=-1, amplitude_atr=10.0, ratio=1.4, horizon=1)
    assert cell is not None
    assert cell.ratio_bin == ">=1", f"实际 {cell.ratio_bin}"


def test_invalid_spec_rejected() -> None:
    with pytest.raises(ValueError):
        TransitionSpec(amplitude_edges=(4.0, 4.0))
    with pytest.raises(ValueError):
        TransitionSpec(horizons=(1, 3))
    with pytest.raises(ValueError):
        TransitionSpec(min_trials=0)
    with pytest.raises(ValueError):
        TransitionSpec(version="")


def test_nonfinite_atr_is_skipped() -> None:
    event = _down_event(pierced=(True,), confirm_index=1)
    table = build_transition_table([event], [2.0, math.nan])
    assert table.event_count == 0, "ATR 非有限的事件不参与建表"
