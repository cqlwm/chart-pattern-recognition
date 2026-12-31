"""结构突破事件表的分桶、统计与 flip 基线测试。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.excess_r import Frame
from chart_pattern_recognition.evaluation.structure_breakout_report import (
    Stats,
    bucket_break_distance,
    bucket_since_confirm,
    excess,
    flip_entries,
    summarize,
)


def _pivot(index: int, kind: PivotKind, confirm: int | None) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=10.0,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _frame(n: int) -> Frame:
    values = np.full(n, 10.0, dtype=np.float64)
    return Frame(
        times=np.arange(n, dtype=np.int64),
        high=values.copy(),
        low=values.copy(),
        close=values.copy(),
        atr=np.ones(n, dtype=np.float64),
    )


def test_break_distance_buckets_are_half_open() -> None:
    assert bucket_break_distance(0.0) == "<0.25"
    assert bucket_break_distance(0.249) == "<0.25"
    assert bucket_break_distance(0.25) == "0.25-0.75"
    assert bucket_break_distance(0.749) == "0.25-0.75"
    assert bucket_break_distance(0.75) == ">=0.75"


def test_since_confirm_buckets_include_boundaries() -> None:
    assert bucket_since_confirm(1) == "<=2"
    assert bucket_since_confirm(2) == "<=2"
    assert bucket_since_confirm(3) == "3-10"
    assert bucket_since_confirm(10) == "3-10"
    assert bucket_since_confirm(11) == ">10"


def test_stats_handles_empty_and_two_values() -> None:
    empty = summarize([])
    assert empty == Stats(mean=0.0, se=0.0, n=0), f"空样本应为零，实际 {empty}"

    summary = summarize([1.0, 3.0])
    assert summary.mean == pytest.approx(2.0)
    assert summary.se == pytest.approx(1.0)
    assert summary.n == 2


def test_excess_subtracts_control_and_uses_independent_se() -> None:
    actual = Stats(mean=1.0, se=0.5, n=10)
    control = Stats(mean=0.2, se=0.5, n=40)
    value, low, high = excess(actual, control)

    assert value == pytest.approx(0.8)
    width = 1.96 * (0.5**2 + 0.5**2) ** 0.5
    assert low == pytest.approx(0.8 - width)
    assert high == pytest.approx(0.8 + width)


def test_flip_entries_use_confirm_bar_and_skip_unconfirmed() -> None:
    pivots = (
        _pivot(2, PivotKind.LOW, 5),
        _pivot(8, PivotKind.HIGH, 10),
        _pivot(15, PivotKind.LOW, None),
    )
    rows = flip_entries("ETHUSDT", _frame(20), pivots)

    assert rows == [
        ("ETHUSDT", 5, 1, 5),
        ("ETHUSDT", 10, -1, 10),
    ], f"实际：{rows}"
