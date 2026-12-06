"""SHI v2 walk-forward：滚动折切分、单调性检测与 G4 放行聚合。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.fib_retrace_stats import (
    FibRetraceEvent,
    StrokePierce,
)
from chart_pattern_recognition.analysis.structure_transition import (
    build_transition_table,
)
from chart_pattern_recognition.evaluation.shi_walkforward import (
    monotonic_violations,
    walk_forward,
)


def _stroke(horizon: int, pierced: bool | None) -> StrokePierce:
    if pierced is None:
        return StrokePierce(horizon, False, None, None, None, None, None)
    return StrokePierce(horizon, True, pierced, 10 * horizon, 90.0, 10, 15)


def _down_event(
    *,
    retrace: float = 0.3,
    pierced: tuple[bool | None, ...] = (True, False, True),
    confirm_index: int = 0,
) -> FibRetraceEvent:
    base_start, base_end = 110.0, 90.0
    return FibRetraceEvent(
        direction=-1,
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


def test_walkforward_expands_training_window() -> None:
    events = [_down_event(pierced=(True,)) for _ in range(60)]
    report = walk_forward(events, [2.0], folds=3)
    assert len(report.folds) == 2, f"3 折应产生 2 个测试折，实际 {len(report.folds)}"
    assert report.folds[0].train_events == 20, f"实际 {report.folds[0].train_events}"
    assert report.folds[1].train_events == 40, f"实际 {report.folds[1].train_events}"
    assert report.folds[0].test_events == 20
    assert report.total_folds == 2


def test_walkforward_rejects_short_history() -> None:
    with pytest.raises(ValueError):
        walk_forward([_down_event() for _ in range(30)], [2.0], folds=5)


def test_monotonic_violations_flags_increasing_rate() -> None:
    # 四个 ratio 桶依次 0 / 0.5 / 1 / 1，破位率应递减，这里递增 → 2 对违例
    events: list[FibRetraceEvent] = []
    for retrace, outcomes in (
        (0.1, (False, False)),
        (0.6, (True, False)),
        (0.9, (True, True)),
        (1.2, (True, True)),
    ):
        for outcome in outcomes:
            events.append(_down_event(retrace=retrace, pierced=(outcome,)))
    table = build_transition_table(events, [2.0])
    violations, pairs = monotonic_violations(table, min_trials=1)
    assert pairs == 3, f"3 个相邻对应可检查，实际 {pairs}"
    assert violations == 2, f"应检出 2 对违例，实际 {violations}"


def test_monotonic_violations_accepts_decreasing_rate() -> None:
    events: list[FibRetraceEvent] = []
    for retrace, outcomes in (
        (0.1, (True, True)),
        (0.6, (True, False)),
        (0.9, (False, False)),
        (1.2, (False, False)),
    ):
        for outcome in outcomes:
            events.append(_down_event(retrace=retrace, pierced=(outcome,)))
    table = build_transition_table(events, [2.0])
    violations, pairs = monotonic_violations(table, min_trials=1)
    assert pairs == 3
    assert violations == 0, f"单调递减不应有违例，实际 {violations}"


def test_monotonic_violations_skips_thin_cells() -> None:
    events = [_down_event(retrace=0.1, pierced=(True,)) for _ in range(1)]
    table = build_transition_table(events, [2.0])
    violations, pairs = monotonic_violations(table, min_trials=20)
    assert (violations, pairs) == (0, 0), "分母不足的格不参与单调性检查"


def test_walkforward_report_fields() -> None:
    events = [_down_event(pierced=(True, False)) for _ in range(150)]
    report = walk_forward(events, [2.0], folds=5)
    assert len(report.folds) == 4
    assert all(fold.evaluated >= 0 for fold in report.folds)
    assert 0.0 <= report.violation_ratio <= 1.0
    assert isinstance(report.g4_passed, bool)
