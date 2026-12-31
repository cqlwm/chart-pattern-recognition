"""结构包含统计：四类结构、包含事件、未来结构与突破、聚合口径。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from chart_pattern_recognition.analysis.structure_stats import (
    BreakoutSide,
    ForwardShape,
    StructureStatsSpec,
    WindowShape,
    breakout_outcome,
    classify_window,
    detect_containments,
    measure_forward,
    scan_containments,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.structure_stats_report import (
    BaselineSample,
    ForwardSample,
    aggregate_samples,
    render_markdown,
    spec_hash,
)
from chart_pattern_recognition.research.stats import wilson_interval


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirmed: bool = True,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    if confirmed and confirm_index is None:
        confirm_index = index + 1
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirmed,
        confirm_index=confirm_index,
    )


def _series(
    items: Sequence[tuple[int, float, PivotKind]],
) -> list[ZigzagPivot]:
    return [
        _pivot(index, price, kind)
        for index, price, kind in items
    ]


_UP_EXPANDING = _series(
    [
        (0, 100.0, PivotKind.LOW),
        (5, 120.0, PivotKind.HIGH),
        (10, 90.0, PivotKind.LOW),
        (15, 130.0, PivotKind.HIGH),
    ]
)
_DOWN_EXPANDING = _series(
    [
        (0, 120.0, PivotKind.HIGH),
        (5, 100.0, PivotKind.LOW),
        (10, 130.0, PivotKind.HIGH),
        (15, 90.0, PivotKind.LOW),
    ]
)


def _future_window() -> list[ZigzagPivot]:
    """从 P3(130) 开始的 3 笔未来窗口：L120 / H140 / L130。"""
    return _series(
        [
            (15, 130.0, PivotKind.HIGH),
            (20, 120.0, PivotKind.LOW),
            (25, 140.0, PivotKind.HIGH),
            (30, 130.0, PivotKind.LOW),
        ]
    )


def test_classify_window_rising() -> None:
    window = classify_window(
        _series(
            [
                (0, 100.0, PivotKind.LOW),
                (5, 120.0, PivotKind.HIGH),
                (10, 110.0, PivotKind.LOW),
                (15, 130.0, PivotKind.HIGH),
            ]
        )
    )

    assert window is not None
    assert window.shape is WindowShape.RISING
    assert window.high_first == 120.0
    assert window.high_second == 130.0
    assert window.low_first == 100.0
    assert window.low_second == 110.0
    assert window.confirm_index == 16, "窗口可知时点取末折点 confirm_index"


def test_classify_window_falling() -> None:
    window = classify_window(
        _series(
            [
                (0, 130.0, PivotKind.HIGH),
                (5, 110.0, PivotKind.LOW),
                (10, 120.0, PivotKind.HIGH),
                (15, 90.0, PivotKind.LOW),
            ]
        )
    )

    assert window is not None
    assert window.shape is WindowShape.FALLING
    assert window.high_first == 130.0
    assert window.high_second == 120.0
    assert window.low_first == 110.0
    assert window.low_second == 90.0


def test_classify_window_converging() -> None:
    window = classify_window(
        _series(
            [
                (0, 100.0, PivotKind.LOW),
                (5, 130.0, PivotKind.HIGH),
                (10, 110.0, PivotKind.LOW),
                (15, 120.0, PivotKind.HIGH),
            ]
        )
    )

    assert window is not None
    assert window.shape is WindowShape.CONVERGING


def test_classify_window_expanding_up_stroke() -> None:
    window = classify_window(_UP_EXPANDING)

    assert window is not None
    assert window.shape is WindowShape.EXPANDING
    assert window.high_first == 120.0
    assert window.high_second == 130.0
    assert window.low_first == 100.0
    assert window.low_second == 90.0


def test_classify_window_expanding_down_stroke() -> None:
    window = classify_window(_DOWN_EXPANDING)

    assert window is not None
    assert window.shape is WindowShape.EXPANDING


def test_classify_window_rejects_equal_high_or_low() -> None:
    equal_lows = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 120.0, PivotKind.HIGH),
            (10, 100.0, PivotKind.LOW),
            (15, 130.0, PivotKind.HIGH),
        ]
    )
    equal_highs = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 130.0, PivotKind.HIGH),
            (10, 90.0, PivotKind.LOW),
            (15, 130.0, PivotKind.HIGH),
        ]
    )

    assert classify_window(equal_lows) is None, "持平窗口不归入四类"
    assert classify_window(equal_highs) is None, "持平窗口不归入四类"


def test_classify_window_rejects_invalid_alternation_or_length() -> None:
    same_kind = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 120.0, PivotKind.LOW),
            (10, 110.0, PivotKind.LOW),
            (15, 130.0, PivotKind.HIGH),
        ]
    )

    assert classify_window(same_kind) is None
    assert classify_window(_UP_EXPANDING[:3]) is None
    assert classify_window([*_UP_EXPANDING, _pivot(20, 80.0, PivotKind.LOW)]) is None


def test_scan_containments_up_and_down() -> None:
    up_scan = scan_containments(_UP_EXPANDING)
    down_scan = scan_containments(_DOWN_EXPANDING)

    assert len(up_scan.events) == 1
    up_event = up_scan.events[0]
    assert up_event.direction == 1
    assert up_event.upper == 130.0
    assert up_event.lower == 90.0
    assert up_event.upper_index == 15
    assert up_event.lower_index == 10
    assert up_event.confirm_index == 16
    assert up_event.end_index == 15

    assert len(down_scan.events) == 1
    down_event = down_scan.events[0]
    assert down_event.direction == -1
    assert down_event.upper == 130.0
    assert down_event.lower == 90.0
    assert down_event.upper_index == 10
    assert down_event.lower_index == 15
    assert down_event.confirm_index == 16


def test_scan_containments_keeps_first_non_overlapping_event() -> None:
    pivots = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 120.0, PivotKind.HIGH),
            (10, 90.0, PivotKind.LOW),
            (15, 130.0, PivotKind.HIGH),
            (20, 80.0, PivotKind.LOW),
        ]
    )

    scan = scan_containments(pivots)

    assert scan.windows == 2
    assert scan.expanding == 2
    assert len(scan.events) == 1, "相邻窗口只保留首个不重叠事件"
    assert scan.overlapping_skipped == 1
    assert scan.events[0].direction == 1
    assert detect_containments(pivots) == list(scan.events)


def test_scan_containments_ignores_unconfirmed_and_future_pivots() -> None:
    unconfirmed = [
        *_UP_EXPANDING[:3],
        _pivot(15, 130.0, PivotKind.HIGH, confirmed=False),
    ]
    future = [
        *_UP_EXPANDING[:3],
        _pivot(15, 130.0, PivotKind.HIGH, confirm_index=100),
    ]

    assert scan_containments(unconfirmed).events == ()
    assert scan_containments(future, as_of_index=50).events == ()
    assert len(scan_containments(future, as_of_index=100).events) == 1


def test_measure_forward_rising() -> None:
    event = scan_containments(_UP_EXPANDING).events[0]

    outcome = measure_forward(
        _future_window(),
        atr_value=10.0,
        settled_index=40,
        spec=StructureStatsSpec(horizons=(3,), flat_atr=0.25),
    )

    assert outcome is not None
    assert event.end_index == 15
    assert outcome.strokes == 3
    assert outcome.shape is ForwardShape.RISING
    assert outcome.first_high == 130.0
    assert outcome.last_high == 140.0
    assert outcome.first_low == 120.0
    assert outcome.last_low == 130.0
    assert outcome.net_change_atr == pytest.approx(1.0)
    assert outcome.end_index == 30
    assert outcome.end_confirm_index == 31


def test_measure_forward_range_up_and_down() -> None:
    range_up = _series(
        [
            (15, 130.0, PivotKind.HIGH),
            (20, 120.0, PivotKind.LOW),
            (25, 131.5, PivotKind.HIGH),
            (30, 129.5, PivotKind.LOW),
        ]
    )
    range_down = _series(
        [
            (15, 130.0, PivotKind.HIGH),
            (20, 120.0, PivotKind.LOW),
            (25, 129.0, PivotKind.HIGH),
            (30, 111.0, PivotKind.LOW),
        ]
    )

    up = measure_forward(range_up, atr_value=10.0, settled_index=40)
    down = measure_forward(range_down, atr_value=10.0, settled_index=40)

    assert up is not None
    assert up.shape is ForwardShape.RANGE_UP
    assert up.net_change_atr == pytest.approx(0.55)
    assert down is not None
    assert down.shape is ForwardShape.RANGE_DOWN
    assert down.net_change_atr == pytest.approx(-0.5)


def test_measure_forward_rejects_incomplete_or_unconfirmed() -> None:
    window = _future_window()

    assert measure_forward(window[:3], atr_value=10.0, settled_index=40) is None
    assert measure_forward(window, atr_value=10.0, settled_index=30) is None
    unconfirmed = [*window[:3], _pivot(30, 130.0, PivotKind.LOW, confirmed=False)]
    assert measure_forward(unconfirmed, atr_value=10.0, settled_index=40) is None
    assert measure_forward(window, atr_value=0.0, settled_index=40) is None


def test_breakout_first_side_and_stroke() -> None:
    event = scan_containments(_UP_EXPANDING).events[0]
    window = _future_window()
    close = np.full(40, 120.0)
    close[17] = 131.0
    close[18] = 89.0

    outcome = breakout_outcome(
        event,
        window,
        close=close,
        settled_index=39,
    )

    assert outcome is not None
    assert outcome.first_side is BreakoutSide.UP
    assert outcome.first_index == 17
    assert outcome.first_stroke == 1
    assert outcome.bars_to_first == 1
    assert outcome.up is True
    assert outcome.down is True, "后续反向突破也要记录"


def test_breakout_down_event_and_same_bar() -> None:
    event = scan_containments(_DOWN_EXPANDING).events[0]
    window = _series(
        [
            (15, 90.0, PivotKind.LOW),
            (20, 110.0, PivotKind.HIGH),
            (25, 80.0, PivotKind.LOW),
            (30, 100.0, PivotKind.HIGH),
        ]
    )
    close = np.full(40, 100.0)
    close[16] = 89.0

    outcome = breakout_outcome(event, window, close=close, settled_index=39)

    assert outcome is not None
    assert outcome.first_side is BreakoutSide.DOWN
    assert outcome.first_index == 16
    assert outcome.bars_to_first == 0
    assert outcome.down is True
    assert outcome.up is False


def test_breakout_without_crossing_returns_no_side() -> None:
    event = scan_containments(_UP_EXPANDING).events[0]
    close = np.full(40, 100.0)

    outcome = breakout_outcome(
        event,
        _future_window(),
        close=close,
        settled_index=39,
    )

    assert outcome is not None
    assert outcome.first_side is None
    assert outcome.first_index is None
    assert outcome.first_stroke is None
    assert outcome.bars_to_first is None
    assert outcome.up is False
    assert outcome.down is False


def _sample(
    *,
    symbol: str = "BTCUSDT",
    direction: int = 1,
    horizon: int = 3,
    shape: ForwardShape = ForwardShape.RISING,
    first_side: BreakoutSide | None = BreakoutSide.UP,
    up_breakout: bool = True,
    down_breakout: bool = False,
) -> ForwardSample:
    return ForwardSample(
        symbol=symbol,
        direction=direction,
        horizon=horizon,
        confirm_index=100,
        confirm_time=1_000,
        upper=130.0,
        lower=90.0,
        height_atr=4.0,
        shape=shape,
        net_change_atr=0.5,
        first_side=first_side,
        first_stroke=1 if first_side is not None else None,
        bars_to_first=2 if first_side is not None else None,
        up_breakout=up_breakout,
        down_breakout=down_breakout,
        end_index=120,
        end_time=2_000,
    )


def _baseline(
    *,
    symbol: str = "BTCUSDT",
    kind: PivotKind = PivotKind.HIGH,
    horizon: int = 3,
    shape: ForwardShape = ForwardShape.RISING,
) -> BaselineSample:
    return BaselineSample(
        symbol=symbol,
        pivot_kind=kind,
        horizon=horizon,
        shape=shape,
        net_change_atr=0.1,
    )


def test_wilson_interval_known_values() -> None:
    low, high = wilson_interval(50, 100) or (0.0, 0.0)
    assert low == pytest.approx(0.404, abs=0.002)
    assert high == pytest.approx(0.596, abs=0.002)
    zero_low, zero_high = wilson_interval(0, 10) or (0.0, 0.0)
    assert zero_low == pytest.approx(0.0, abs=0.002)
    assert zero_high == pytest.approx(0.2775, abs=0.002)
    full_low, full_high = wilson_interval(10, 10) or (0.0, 0.0)
    assert full_low == pytest.approx(0.7225, abs=0.002)
    assert full_high == pytest.approx(1.0, abs=0.002)
    assert wilson_interval(0, 0) is None


def test_aggregate_direction_hit_breakout_and_baseline() -> None:
    samples = [
        _sample(shape=ForwardShape.RISING),
        _sample(shape=ForwardShape.RISING),
        _sample(shape=ForwardShape.RANGE_UP),
        _sample(
            shape=ForwardShape.FALLING,
            first_side=BreakoutSide.DOWN,
            up_breakout=False,
            down_breakout=True,
        ),
    ]
    baselines = [
        _baseline(shape=ForwardShape.RISING),
        _baseline(shape=ForwardShape.FALLING),
        _baseline(shape=ForwardShape.FALLING),
        _baseline(shape=ForwardShape.RANGE_DOWN),
    ]

    report = aggregate_samples(
        samples,
        baselines,
        horizons=(3,),
        min_symbol_n=2,
    )

    assert len(report.overall) == 1
    row = report.overall[0]
    assert row.direction == 1
    assert row.horizon == 3
    assert row.n == 4
    assert row.shapes.rising == 2
    assert row.shapes.falling == 1
    assert row.shapes.range_up == 1
    assert row.trend_rate == pytest.approx(0.5)
    assert row.broad_rate == pytest.approx(0.75)
    assert row.breakout_rate == pytest.approx(0.75)
    assert row.opposite_rate == pytest.approx(0.25)
    assert row.first_up == 3
    assert row.first_down == 1
    assert row.baseline_n == 4
    assert row.baseline_trend_rate == pytest.approx(0.25)
    assert row.trend_lift == pytest.approx(0.25)
    assert row.broad_lift == pytest.approx(0.5)
    assert row.positive_symbols == 1
    assert row.eligible_symbols == 1


def test_aggregate_breadth_requires_min_symbol_n() -> None:
    samples = [
        _sample(symbol="BTCUSDT", shape=ForwardShape.RISING),
        _sample(symbol="BTCUSDT", shape=ForwardShape.RISING),
        _sample(symbol="ETHUSDT", shape=ForwardShape.FALLING),
    ]
    baselines = [
        _baseline(symbol="BTCUSDT", shape=ForwardShape.FALLING),
        _baseline(symbol="BTCUSDT", shape=ForwardShape.FALLING),
        _baseline(symbol="ETHUSDT", shape=ForwardShape.FALLING),
    ]

    report = aggregate_samples(
        samples,
        baselines,
        horizons=(3,),
        min_symbol_n=2,
    )

    row = report.overall[0]
    assert row.eligible_symbols == 1, "ETH 只有 3 笔中的 1 笔，低于 min_symbol_n"
    assert row.positive_symbols == 1
    eth = next(item for item in report.by_symbol if item.symbol == "ETHUSDT")
    assert eth.n == 1
    assert eth.trend_rate == pytest.approx(0.0)


def test_aggregate_empty_samples_returns_empty_rows() -> None:
    report = aggregate_samples([], [], horizons=(3, 5))

    assert report.overall == ()
    assert report.by_symbol == ()
    assert report.baselines == ()


def test_spec_hash_is_stable_and_changes_with_flat_atr() -> None:
    spec = StructureStatsSpec(horizons=(3, 5), flat_atr=0.25)
    other = StructureStatsSpec(horizons=(3, 5), flat_atr=0.5)

    assert len(spec_hash(spec, "5m")) == 16
    assert spec_hash(spec, "5m") == spec_hash(spec, "5m")
    assert spec_hash(spec, "5m") != spec_hash(other, "5m")


def test_render_markdown_contains_core_sections() -> None:
    samples = [_sample(shape=ForwardShape.RISING)]
    baselines = [_baseline(shape=ForwardShape.RISING)]
    report = aggregate_samples(samples, baselines, horizons=(3,), min_symbol_n=1)

    text = render_markdown(
        report,
        market="usdm",
        interval="5m",
        generated_at="2026-12-04 00:00 UTC",
        spec=StructureStatsSpec(horizons=(3,), flat_atr=0.25),
        fingerprint="0123456789abcdef",
    )

    assert "包含结构统计" in text
    assert "结构分布" in text
    assert "方向命中" in text
    assert "突破" in text
    assert "基线" in text
    assert "样本窗口重叠" in text
    assert "USDT 永续" in text
