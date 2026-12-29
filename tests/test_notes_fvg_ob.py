"""交易心得 C95/C96 FVG/OB 共振（evaluation/notes_fvg_ob.py）单元测试。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.evaluation.notes_fvg_ob import (
    HtfZone,
    LtfObEvent,
    build_fvg_zone,
    build_htf_ob_zone,
    fvg_ob_spec_hash,
    has_active_overlap,
    select_resonant,
    zones_overlap,
)

_T0 = 1_736_467_200
_H4 = 14_400


def test_spec_hashes_stable() -> None:
    assert fvg_ob_spec_hash("ltf_ob_all") == "510550f9bb79dae6"
    assert fvg_ob_spec_hash("c95_htf_fvg_ltf_ob") == "64689ff79f561282"
    assert fvg_ob_spec_hash("c96_htf_ob_ltf_ob") == "3f38e62970704851"


def test_zones_overlap_inclusive() -> None:
    assert zones_overlap(100.0, 110.0, 110.0, 120.0) is True, "边界接触算重叠"
    assert zones_overlap(100.0, 110.0, 110.1, 120.0) is False
    assert zones_overlap(100.0, 120.0, 105.0, 108.0) is True


def test_fvg_zone_window_and_active_overlap() -> None:
    t4 = np.asarray([_T0, _T0 + _H4, _T0 + 2 * _H4], dtype=np.int64)
    zone = build_fvg_zone(
        formed_index=0, expires_index=2, side=1, low=100.0, high=110.0, times4=t4
    )
    # active [T0+4h, T0+12h)
    assert zone.start_time == t4[0] + _H4
    assert zone.end_time == t4[2] + _H4
    assert has_active_overlap(t4[0] + _H4, 1, 105.0, 108.0, [zone]) is True
    assert has_active_overlap(t4[0] + _H4 - 1, 1, 105.0, 108.0, [zone]) is False
    assert has_active_overlap(t4[2] + _H4, 1, 105.0, 108.0, [zone]) is False
    # 方向不同或价格不重叠 → False
    assert has_active_overlap(t4[0] + _H4, -1, 105.0, 108.0, [zone]) is False
    assert has_active_overlap(t4[0] + _H4, 1, 111.0, 112.0, [zone]) is False
    # expires_index == n4 → 无上界
    zone2 = build_fvg_zone(
        formed_index=0, expires_index=3, side=1, low=100.0, high=110.0, times4=t4
    )
    assert zone2.end_time == 10**18


def test_htf_ob_zone_availability_and_expiry() -> None:
    # break_index=1，之后 closes: bar2=105 有效，bar3=98 跌破 100 失效 → expiry = t4[3]+4h
    t4 = _T0 + np.arange(5, dtype=np.int64) * _H4
    closes = np.asarray([101.0, 102.0, 105.0, 98.0, 99.0])
    zone = build_htf_ob_zone(
        break_index=1, zone_low=100.0, zone_high=110.0, direction=1,
        times4=t4, closes4=closes, max_age_bars=100,
    )
    assert zone is not None
    assert zone.start_time == t4[1] + _H4
    assert zone.end_time == t4[3] + _H4

    # 未跌破 → 受 max_age_bars 限制
    closes2 = np.asarray([101.0, 102.0, 105.0, 106.0, 107.0])
    zone2 = build_htf_ob_zone(
        break_index=1, zone_low=100.0, zone_high=110.0, direction=1,
        times4=t4, closes4=closes2, max_age_bars=2,
    )
    assert zone2 is not None
    assert zone2.end_time == t4[3] + _H4

    # 看跌：收盘升破 zone_high 失效
    closes3 = np.asarray([109.0, 108.0, 111.0, 112.0, 113.0])
    zone3 = build_htf_ob_zone(
        break_index=1, zone_low=100.0, zone_high=110.0, direction=-1,
        times4=t4, closes4=closes3, max_age_bars=100,
    )
    assert zone3 is not None
    assert zone3.end_time == t4[2] + _H4


def test_select_resonant_filters_by_gate_and_direction() -> None:
    event = LtfObEvent(
        index=10, trigger_time=_T0 + 10 * 3600, direction=1,
        zone_low=100.0, zone_high=110.0, symbol="BTCUSDT",
    )
    event_bear = LtfObEvent(
        index=11, trigger_time=_T0 + 11 * 3600, direction=-1,
        zone_low=200.0, zone_high=210.0, symbol="BTCUSDT",
    )
    event_far = LtfObEvent(
        index=12, trigger_time=_T0 + 12 * 3600, direction=1,
        zone_low=300.0, zone_high=310.0, symbol="BTCUSDT",
    )
    fvg_zones = [
        HtfZone(_T0, 10**18, 1, 105.0, 115.0),
        HtfZone(_T0, 10**18, -1, 200.0, 210.0),
    ]
    ob_zones = [
        HtfZone(_T0, 10**18, 1, 100.0, 101.0),
    ]
    events = [event, event_bear, event_far]
    assert select_resonant(events, gate="all", fvg_zones=fvg_zones, ob_zones=ob_zones) == events
    c95 = select_resonant(events, gate="c95", fvg_zones=fvg_zones, ob_zones=ob_zones)
    assert c95 == [event, event_bear]
    c96 = select_resonant(events, gate="c96", fvg_zones=fvg_zones, ob_zones=ob_zones)
    assert c96 == [event]
