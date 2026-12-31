"""Fib 回撤统计：分桶边界、事件构造、刺破判定、右截尾与 as-of。"""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.fib_retrace_stats import (
    DEFAULT_FIB_RETRACE_SPEC,
    FibRetraceSpec,
    bucket_for_ratio,
    scan_fib_retraces,
    spec_hash,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot, ZigzagSegment


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int | None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _down_scene(
    *,
    retrace_high: float = 105.0,
    first_low: float = 98.0,
    second_low: float = 96.0,
) -> tuple[list[ZigzagSegment], NDArray[np.float64], NDArray[np.float64]]:
    """三腿下降笔事件 + 后续两根同向笔（第三根缺失，用于右截尾）。

    段：HIGH(110) / LOW(100) / HIGH(r) / LOW(first) / HIGH(103) / LOW(second)。
    """
    segments = [
        ZigzagSegment(0, 4, _pivot(2, 110.0, PivotKind.HIGH, 5)),
        ZigzagSegment(5, 10, _pivot(8, 100.0, PivotKind.LOW, 11)),
        ZigzagSegment(11, 17, _pivot(15, retrace_high, PivotKind.HIGH, 18)),
        ZigzagSegment(18, 24, _pivot(22, first_low, PivotKind.LOW, 25)),
        ZigzagSegment(25, 28, _pivot(27, 103.0, PivotKind.HIGH, 29)),
        ZigzagSegment(29, 34, _pivot(32, second_low, PivotKind.LOW, 35)),
    ]
    n = 40
    low = np.full(n, 101.0)
    high = np.full(n, 106.0)
    high[2] = 110.0
    low[8] = 100.0
    high[15] = retrace_high
    low[22] = first_low
    high[27] = 103.0
    low[32] = second_low
    return segments, low, high


def _up_scene(
    *,
    retrace_low: float = 104.0,
    first_high: float = 112.0,
    second_high: float = 116.0,
    third_high: float = 120.0,
) -> tuple[list[ZigzagSegment], NDArray[np.float64], NDArray[np.float64]]:
    """三腿上涨笔事件 + 后续三根同向笔。

    段：LOW(100) / HIGH(110) / LOW(r) / HIGH(first) / LOW(105) / HIGH(second)
    / LOW(107) / HIGH(third)。
    """
    segments = [
        ZigzagSegment(5, 10, _pivot(8, 100.0, PivotKind.LOW, 11)),
        ZigzagSegment(11, 17, _pivot(15, 110.0, PivotKind.HIGH, 18)),
        ZigzagSegment(18, 24, _pivot(22, retrace_low, PivotKind.LOW, 25)),
        ZigzagSegment(25, 28, _pivot(27, first_high, PivotKind.HIGH, 29)),
        ZigzagSegment(29, 34, _pivot(32, 105.0, PivotKind.LOW, 35)),
        ZigzagSegment(35, 38, _pivot(37, second_high, PivotKind.HIGH, 39)),
        ZigzagSegment(39, 42, _pivot(41, 107.0, PivotKind.LOW, 43)),
        ZigzagSegment(43, 46, _pivot(45, third_high, PivotKind.HIGH, 47)),
    ]
    n = 50
    low = np.full(n, 101.0)
    high = np.full(n, 106.0)
    low[8] = 100.0
    high[15] = 110.0
    low[22] = retrace_low
    high[27] = first_high
    low[32] = 105.0
    high[37] = second_high
    low[41] = 107.0
    high[45] = third_high
    return segments, low, high


def test_bucket_boundaries() -> None:
    assert bucket_for_ratio(-0.01, DEFAULT_FIB_RETRACE_SPEC.levels) == "<0~0"
    assert bucket_for_ratio(0.0, DEFAULT_FIB_RETRACE_SPEC.levels) == "0~0.236"
    assert bucket_for_ratio(0.2359, DEFAULT_FIB_RETRACE_SPEC.levels) == "0~0.236"
    assert bucket_for_ratio(0.236, DEFAULT_FIB_RETRACE_SPEC.levels) == "0.236~0.382"
    assert bucket_for_ratio(0.5, DEFAULT_FIB_RETRACE_SPEC.levels) == "0.5~0.618"
    assert bucket_for_ratio(0.785, DEFAULT_FIB_RETRACE_SPEC.levels) == "0.618~0.786"
    assert bucket_for_ratio(0.786, DEFAULT_FIB_RETRACE_SPEC.levels) == "0.786~1"
    assert bucket_for_ratio(1.0, DEFAULT_FIB_RETRACE_SPEC.levels) == ">=1"
    assert bucket_for_ratio(1.61, DEFAULT_FIB_RETRACE_SPEC.levels) == ">=1"


def test_downtrend_first_stroke_pierces() -> None:
    segments, low, high = _down_scene(first_low=98.0)
    scan = scan_fib_retraces(segments, high, low)

    assert len(scan.events) == 4, "6 条腿 → i=1..4 共 4 个事件"
    event = scan.events[0]
    assert event.direction == -1
    assert event.base_start_price == 110.0
    assert event.base_end_price == 100.0
    assert event.retrace_end_price == 105.0
    assert event.ratio == pytest.approx(0.5), "反弹幅度用反弹笔终点，不是确认时刻价格"
    assert event.bucket == "0.5~0.618"
    assert event.confirm_index == 18, "可知时点取反弹笔的 confirm_index"

    assert event.strokes[0].observed is True
    assert event.strokes[0].pierced is True, "第 1 根下降笔段内 low=98 < 100"
    assert event.strokes[0].pivot_index == 22
    assert event.strokes[0].segment_start == 18
    assert event.strokes[0].segment_end == 24

    assert event.strokes[1].observed is True
    assert event.strokes[1].pierced is True
    assert event.strokes[2].observed is False, "第 3 根同向笔不存在，右截尾"
    assert event.strokes[2].pierced is None


def test_downtrend_second_stroke_pierces_after_first_holds() -> None:
    segments, low, high = _down_scene(first_low=100.5, second_low=96.0)
    scan = scan_fib_retraces(segments, high, low)

    event = scan.events[0]
    assert event.strokes[0].observed is True
    assert event.strokes[0].pierced is False, "第 1 根段内 low 最小 100.5 >= 100"
    assert event.strokes[1].observed is True
    assert event.strokes[1].pierced is True, "第 2 根段内 low=96 < 100"


def test_uptrend_mirror_first_stroke_pierces() -> None:
    segments, low, high = _up_scene(first_high=112.0)
    scan = scan_fib_retraces(segments, high, low)

    assert len(scan.events) == 6, "8 条腿 → i=1..6 共 6 个事件"
    event = scan.events[0]
    assert event.direction == 1
    assert event.base_start_price == 100.0
    assert event.base_end_price == 110.0
    assert event.retrace_end_price == 104.0
    assert event.ratio == pytest.approx(0.6), "回调幅度 = (110-104)/(110-100)"
    assert event.bucket == "0.5~0.618"

    assert event.strokes[0].observed is True
    assert event.strokes[0].pierced is True, "第 1 根上涨笔段内 high=112 > 110"
    assert event.strokes[1].observed is True
    assert event.strokes[1].pierced is True, "第 2 根段内 high=116 > 110"
    assert event.strokes[2].observed is True
    assert event.strokes[2].pierced is True


def test_pierce_uses_intra_leg_extreme_not_just_pivot() -> None:
    """段内某根影线穿过端点即算刺破；pivot 必须落在该段内。"""
    segments, low, high = _up_scene(first_high=111.0)
    # 把第 1 根上涨笔段内的第 26 根 high 拉到 113，pivot 仍在 27
    high[26] = 113.0
    scan = scan_fib_retraces(segments, high, low)

    assert scan.events[0].strokes[0].pierced is True


def test_unconfirmed_future_stroke_is_censored() -> None:
    segments, low, high = _down_scene()
    last = segments[3]
    segments[3] = ZigzagSegment(
        last.start_index,
        last.end_index,
        _pivot(last.pivot.index, last.pivot.price, last.pivot.kind, None),
    )
    scan = scan_fib_retraces(segments, high, low)

    event = scan.events[0]
    assert event.strokes[0].observed is False, "未确认的后续笔不得计入"
    assert event.strokes[1].observed is False


def test_as_of_does_not_shift_future_index() -> None:
    """as_of 截断后续笔时必须记未观测，不能错位成下一根。"""
    segments, low, high = _down_scene()
    scan = scan_fib_retraces(segments, high, low, as_of_index=20)

    event = scan.events[0]
    assert event.confirm_index == 18
    assert event.strokes[0].observed is False, "第 1 根 confirm_index=25 > 20"
    assert event.strokes[1].observed is False


def test_as_of_hides_unconfirmed_event() -> None:
    segments, low, high = _down_scene()
    scan = scan_fib_retraces(segments, high, low, as_of_index=10)
    assert scan.events == (), "反弹笔 confirm_index=18 > 10，事件尚不可知"


def test_empty_segments_returns_empty() -> None:
    low = np.array([100.0, 101.0])
    high = np.array([102.0, 103.0])
    scan = scan_fib_retraces([], high, low)
    assert scan.events == ()


def test_zero_amplitude_is_skipped() -> None:
    segments, low, high = _down_scene()
    segments[1] = ZigzagSegment(
        5, 10, _pivot(8, 110.0, PivotKind.LOW, 11)
    )
    scan = scan_fib_retraces(segments, high, low)
    assert scan.skipped_zero_amplitude == 1, "前一笔幅度为 0 时无法算比例，该事件跳过"


def test_nonfinite_price_is_skipped() -> None:
    segments, low, high = _down_scene()
    segments[2] = ZigzagSegment(
        11, 17, _pivot(15, float("nan"), PivotKind.HIGH, 18)
    )
    scan = scan_fib_retraces(segments, high, low)
    assert scan.skipped_nonfinite == 3, "NaN 腿同时污染以它为前一笔/本体/反弹笔的三个事件"


def test_spec_rejects_misordered_levels() -> None:
    with pytest.raises(ValueError):
        FibRetraceSpec(levels=(0.0, 0.5, 0.382, 1.0))
    with pytest.raises(ValueError):
        FibRetraceSpec(levels=())
    with pytest.raises(ValueError):
        FibRetraceSpec(horizons=(1, 2, 4))


def test_spec_hash_changes_with_levels() -> None:
    base = spec_hash(DEFAULT_FIB_RETRACE_SPEC)
    tweaked = spec_hash(FibRetraceSpec(levels=(0.0, 0.236, 0.382, 0.5, 0.618, 0.786)))
    assert len(base) == 16
    assert base != tweaked
