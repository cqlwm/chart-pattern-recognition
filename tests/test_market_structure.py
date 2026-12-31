"""MSF v1 P0：原始笔、三笔结构、重叠区、结构突破与级别代理。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.market_structure import (
    FactStatus,
    LegDegree,
    MarketStructureSpec,
    build_raw_legs,
    build_structures,
    detect_structure_breakouts,
    leg_degree,
)
from chart_pattern_recognition.analysis.structure_events import StructureEventKind
from chart_pattern_recognition.analysis.structure_stats import WindowShape
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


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
    if not confirmed:
        confirm_index = None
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
    return [_pivot(index, price, kind) for index, price, kind in items]


def _atr(size: int = 40, value: float = 5.0) -> np.ndarray:
    return np.full(size, value, dtype=np.float64)


# U-D-U 上升结构：100 → 130 → 110 → 140，末折点可知于 19。
_UP_PIVOTS = [
    _pivot(0, 100.0, PivotKind.LOW, confirm_index=4),
    _pivot(5, 130.0, PivotKind.HIGH, confirm_index=9),
    _pivot(10, 110.0, PivotKind.LOW, confirm_index=14),
    _pivot(15, 140.0, PivotKind.HIGH, confirm_index=19),
]


def test_build_raw_legs_sets_direction_and_atr_amplitude() -> None:
    pivots = _UP_PIVOTS[:2]
    atr = _atr()
    atr[9] = 4.0  # 归一化只认 confirm_index 的 ATR，不认极值根

    legs = build_raw_legs(pivots, atr)

    assert len(legs) == 1
    leg = legs[0]
    assert leg.direction == 1
    assert leg.start_index == 0
    assert leg.end_index == 5
    assert leg.known_at == 9
    assert leg.amplitude_price == pytest.approx(30.0)
    assert leg.amplitude_atr == pytest.approx(7.5), "30 / ATR[9]=4"
    assert leg.bars == 5
    assert leg.slope_atr_per_bar == pytest.approx(1.5)
    assert leg.status is FactStatus.CONFIRMED
    assert leg.degree is LegDegree.MEDIUM


def test_build_raw_legs_labels_relative_to_previous_same_kind_pivot() -> None:
    legs = build_raw_legs(_UP_PIVOTS, _atr())

    assert legs[0].end_label is PivotLabel.NA, "没有前一个同类折点"
    assert legs[1].end_label is PivotLabel.HL, "低点 110 高于前低 100"
    assert legs[2].end_label is PivotLabel.HH, "高点 140 高于前高 130"
    assert [leg.direction for leg in legs] == [1, -1, 1]


def test_build_raw_legs_marks_last_unconfirmed_leg_provisional() -> None:
    pivots = [
        *_UP_PIVOTS[:3],
        _pivot(15, 140.0, PivotKind.HIGH, confirmed=False),
    ]

    legs = build_raw_legs(pivots, _atr())

    provisional = legs[-1]
    assert provisional.status is FactStatus.PROVISIONAL
    assert provisional.known_at is None
    assert provisional.amplitude_price == pytest.approx(30.0)
    assert provisional.amplitude_atr is None, "未确认时没有已知 ATR 锚点"
    assert provisional.slope_atr_per_bar is None
    assert provisional.end_label is PivotLabel.NA
    assert provisional.degree is None


def test_build_raw_legs_returns_empty_for_short_input() -> None:
    assert build_raw_legs([], np.asarray([], dtype=np.float64)) == ()
    assert build_raw_legs(_UP_PIVOTS[:1], _atr()) == ()


def test_build_raw_legs_rejects_non_alternating_or_unordered_pivots() -> None:
    same_kind = [
        _pivot(0, 100.0, PivotKind.LOW),
        _pivot(5, 120.0, PivotKind.LOW),
    ]
    unordered = [
        _pivot(5, 100.0, PivotKind.LOW),
        _pivot(0, 120.0, PivotKind.HIGH),
    ]

    with pytest.raises(ValueError, match="交替"):
        build_raw_legs(same_kind, _atr())
    with pytest.raises(ValueError, match="递增"):
        build_raw_legs(unordered, _atr())


def test_build_raw_legs_rejects_out_of_range_or_malformed_pivots() -> None:
    out_of_range = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=4),
        _pivot(50, 120.0, PivotKind.HIGH, confirm_index=60),
    ]
    missing_confirm = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=4),
        ZigzagPivot(
            index=5,
            datetime=None,
            price=120.0,
            kind=PivotKind.HIGH,
            confirmed=True,
            confirm_index=None,
        ),
    ]

    with pytest.raises(ValueError, match="越界"):
        build_raw_legs(out_of_range, _atr())
    with pytest.raises(ValueError, match="confirm_index"):
        build_raw_legs(missing_confirm, _atr())


def test_build_structures_direction_high_low_and_known_at() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())

    assert len(structures) == 1
    structure = structures[0]
    assert structure.shape is WindowShape.RISING
    assert structure.direction == 1
    assert structure.bias == 1
    assert structure.structure_high == 140.0
    assert structure.structure_low == 100.0
    assert structure.known_at == 19
    assert structure.status is FactStatus.CONFIRMED
    assert structure.start_index == 0
    assert structure.end_index == 15
    assert [leg.known_at for leg in structure.legs] == [9, 14, 19]


def test_build_structures_marks_unconfirmed_window_provisional() -> None:
    pivots = [
        *_UP_PIVOTS[:3],
        _pivot(15, 140.0, PivotKind.HIGH, confirmed=False),
    ]

    structures = build_structures(pivots, _atr())

    assert len(structures) == 1
    assert structures[0].status is FactStatus.PROVISIONAL
    assert structures[0].known_at is None
    assert structures[0].overlap is not None
    assert structures[0].overlap.width_atr is None


def test_overlap_is_common_range_of_three_legs() -> None:
    structure = build_structures(_UP_PIVOTS, _atr())[0]
    overlap = structure.overlap

    assert overlap is not None
    assert overlap.low == 110.0
    assert overlap.high == 130.0
    assert overlap.width == pytest.approx(20.0)
    assert overlap.width_atr == pytest.approx(4.0)
    assert overlap.ratio == pytest.approx(0.5)


def test_structure_skips_flat_window() -> None:
    flat = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 130.0, PivotKind.HIGH),
            (10, 100.0, PivotKind.LOW),
            (15, 140.0, PivotKind.HIGH),
        ]
    )

    assert build_structures(flat, _atr()) == (), "持平窗口不归入结构"


def test_leg_degree_buckets_and_rejects_negative() -> None:
    assert leg_degree(None) is None
    assert leg_degree(0.0) is LegDegree.MINOR
    assert leg_degree(3.5) is LegDegree.MINOR
    assert leg_degree(4.0) is LegDegree.SMALL
    assert leg_degree(5.5) is LegDegree.SMALL
    assert leg_degree(6.0) is LegDegree.MEDIUM
    assert leg_degree(8.5) is LegDegree.MEDIUM
    assert leg_degree(9.0) is LegDegree.LARGE
    assert leg_degree(13.5) is LegDegree.LARGE
    assert leg_degree(14.0) is LegDegree.MAJOR

    with pytest.raises(ValueError, match="负"):
        leg_degree(-1.0)


def test_break_up_is_bos_and_records_distance() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 141.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1
    event = events[0]
    assert event.kind is StructureEventKind.BOS
    assert event.direction == 1
    assert event.index == 20
    assert event.close == pytest.approx(141.0)
    assert event.level_price == 140.0
    assert event.level_kind is PivotKind.HIGH
    assert event.break_distance_atr == pytest.approx(0.2)
    assert event.bars_since_known == 1
    assert event.reclaim_within_bars is True, "随后收盘回到 140 下方"


def test_break_down_is_choch() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 99.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1
    event = events[0]
    assert event.kind is StructureEventKind.CHOCH
    assert event.direction == -1
    assert event.level_price == 100.0
    assert event.level_kind is PivotKind.LOW
    assert event.break_distance_atr == pytest.approx(0.2)


def test_break_kind_follows_shape_bias_not_first_leg() -> None:
    falling = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=4),
        _pivot(5, 140.0, PivotKind.HIGH, confirm_index=9),
        _pivot(10, 90.0, PivotKind.LOW, confirm_index=14),
        _pivot(15, 130.0, PivotKind.HIGH, confirm_index=19),
    ]
    structures = build_structures(falling, _atr())
    assert structures[0].direction == 1, "U-D-U 的第一笔方向仍是上涨"
    assert structures[0].bias == -1, "LH+LL 的形状趋势为下跌"

    down_close = np.full(30, 120.0, dtype=np.float64)
    down_close[20] = 89.0
    down_events = detect_structure_breakouts(
        structures, down_close, _atr(down_close.shape[0])
    )
    assert down_events[0].kind is StructureEventKind.BOS, "顺形状趋势的下跌突破"

    up_close = np.full(30, 120.0, dtype=np.float64)
    up_close[20] = 141.0
    up_events = detect_structure_breakouts(
        structures, up_close, _atr(up_close.shape[0])
    )
    assert up_events[0].kind is StructureEventKind.CHOCH, "逆形状趋势的上破"


def test_neutral_structure_break_is_bos() -> None:
    expanding = [
        _pivot(0, 100.0, PivotKind.LOW, confirm_index=4),
        _pivot(5, 130.0, PivotKind.HIGH, confirm_index=9),
        _pivot(10, 90.0, PivotKind.LOW, confirm_index=14),
        _pivot(15, 140.0, PivotKind.HIGH, confirm_index=19),
    ]
    structures = build_structures(expanding, _atr())
    assert structures[0].bias == 0

    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 89.0

    events = detect_structure_breakouts(
        structures, close, _atr(close.shape[0])
    )

    assert len(events) == 1
    assert events[0].kind is StructureEventKind.BOS, "无趋势时按约定记 BOS"


def test_breakdown_ignores_closes_before_known_at() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[18] = 141.0  # 末折点尚未确认，属于前视

    assert detect_structure_breakouts(structures, close, _atr(close.shape[0])) == ()


def test_breakdown_is_consumed_after_first_break() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 141.0
    close[22] = 99.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1, "同一结构只产生一次突破事件"
    assert events[0].index == 20


def test_boundary_equality_is_not_a_break() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 140.0

    assert detect_structure_breakouts(structures, close, _atr(close.shape[0])) == ()


def test_buffer_requires_margin_beyond_threshold() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[20] = 141.0  # 0.2 ATR
    close[21] = 143.0  # 0.6 ATR
    spec = MarketStructureSpec(buffer_atr=0.5)

    events = detect_structure_breakouts(
        structures, close, _atr(close.shape[0]), spec=spec
    )

    assert len(events) == 1
    assert events[0].index == 21
    assert events[0].break_distance_atr == pytest.approx(0.6)


def test_breakdown_expires_at_next_structure() -> None:
    pivots = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 130.0, PivotKind.HIGH),
            (10, 110.0, PivotKind.LOW),
            (15, 140.0, PivotKind.HIGH),
            (20, 120.0, PivotKind.LOW),
            (25, 150.0, PivotKind.HIGH),
            (30, 130.0, PivotKind.LOW),
        ]
    )
    pivots = [
        _pivot(p.index, p.price, p.kind, confirm_index=p.index + 4)
        for p in pivots
    ]
    structures = build_structures(pivots, _atr())
    close = np.full(40, 130.0, dtype=np.float64)
    close[35] = 151.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1
    assert events[0].structure.start_index == 15, "旧结构已过期，事件归属新结构"
    assert events[0].index == 35


def test_breakdown_skips_overlapping_windows() -> None:
    pivots = _series(
        [
            (0, 100.0, PivotKind.LOW),
            (5, 130.0, PivotKind.HIGH),
            (10, 110.0, PivotKind.LOW),
            (15, 140.0, PivotKind.HIGH),
            (20, 120.0, PivotKind.LOW),
            (25, 150.0, PivotKind.HIGH),
            (30, 130.0, PivotKind.LOW),
        ]
    )
    pivots = [
        _pivot(p.index, p.price, p.kind, confirm_index=p.index + 4)
        for p in pivots
    ]
    structures = build_structures(pivots, _atr())
    close = np.full(40, 130.0, dtype=np.float64)
    close[25] = 141.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1, "重叠窗口不能对同一突破重复计数"
    assert events[0].structure.start_index == 0
    assert events[0].index == 25


def test_breakdown_ignores_provisional_structures() -> None:
    pivots = [
        *_UP_PIVOTS[:3],
        _pivot(15, 140.0, PivotKind.HIGH, confirmed=False),
    ]
    structures = build_structures(pivots, _atr())
    close = np.full(30, 120.0, dtype=np.float64)
    close[25] = 141.0

    assert detect_structure_breakouts(structures, close, _atr(close.shape[0])) == ()


def test_breakdown_reclaim_is_none_without_enough_future_bars() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())
    close = np.full(22, 120.0, dtype=np.float64)
    close[21] = 141.0

    events = detect_structure_breakouts(structures, close, _atr(close.shape[0]))

    assert len(events) == 1
    assert events[0].reclaim_within_bars is None


def test_breakdown_rejects_bad_arrays() -> None:
    structures = build_structures(_UP_PIVOTS, _atr())

    with pytest.raises(ValueError, match="一维"):
        detect_structure_breakouts(structures, np.zeros((2, 2)), _atr())
    with pytest.raises(ValueError, match="长度"):
        detect_structure_breakouts(structures, np.zeros(10), _atr())
