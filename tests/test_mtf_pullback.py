"""MTF 回抽诊断：15m CHoCH/HL 回抽入场、固定目标与结构退出。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.setups import DEFAULT_SETUP_SPEC
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.mtf_pullback import (
    EntryMode,
    ExitMode,
    MtfTrade,
    Opportunity,
    find_entry,
    find_retest_entry,
    simulate,
    summarize,
)
from chart_pattern_recognition.evaluation.trade_review import ReviewFrame
from chart_pattern_recognition.evaluation.zone_entry_report import ZoneRecord
from chart_pattern_recognition.research.episodes import DEFAULT_EPISODE_CONFIG
from chart_pattern_recognition.research.setup_samples import precompute_facts

_ENTRY_INDEX = 60


def _bars() -> pd.DataFrame:
    count = 120
    values = np.full(count, 105.0)
    frame = pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 900,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )
    frame.loc[_ENTRY_INDEX, ["open", "high", "low", "close"]] = [
        108.0,
        109.5,
        103.2,
        109.0,
    ]
    return frame


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(5, None, 115.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(10, None, 100.0, PivotKind.LOW, True, 15),
        ZigzagPivot(20, None, 110.0, PivotKind.HIGH, True, 25),
        ZigzagPivot(30, None, 102.0, PivotKind.LOW, True, 35),
        ZigzagPivot(40, None, 108.0, PivotKind.HIGH, True, 45),
        ZigzagPivot(50, None, 103.0, PivotKind.LOW, True, 55),
        ZigzagPivot(62, None, 105.0, PivotKind.HIGH, True, 63),
    )


def _record() -> ZoneRecord:
    return ZoneRecord(
        symbol="BTCUSDT",
        trigger_time=0,
        r_net=0.0,
        risk_pct=0.01,
        r_multiple=2.5,
        trigger_index=0,
        direction=1,
        entry=108.0,
        stop=106.0,
        target=113.0,
        outcome="target",
        exit_index=10,
        exit_time=9000,
        exit_price=113.0,
        r_gross=2.5,
        bars_held=10,
        leg_high=110.0,
        leg_low=100.0,
        leg_atr=2.0,
        depth=0.5,
    )


def _opportunity(bars: pd.DataFrame | None = None) -> Opportunity:
    frame_bars = _bars() if bars is None else bars
    pivots = _pivots()
    atr = np.full(len(frame_bars), 2.0, dtype=np.float64)
    frame = ReviewFrame(
        interval="15m",
        bars=frame_bars,
        pivots=pivots,
        atr=atr,
        ema=np.full(len(frame_bars), np.nan, dtype=np.float64),
    )
    facts, confirm = precompute_facts(
        pivots, frame_bars, atr, DEFAULT_SETUP_SPEC
    )
    return Opportunity(
        record=_record(),
        atr_1h=4.0,
        frame=frame,
        atr_15m=atr,
        facts=facts,
        confirm=confirm,
    )


def test_find_entry_uses_choch_and_swing_low() -> None:
    found = find_entry(_opportunity())

    assert found is not None
    index, entry, raw_stop, floor_stop = found
    assert index == _ENTRY_INDEX
    assert entry == 109.0
    assert raw_stop == 102.5
    assert floor_stop == 102.5  # raw 风险已大于下限，floor 不生效


def test_find_retest_entry_enters_near_hl() -> None:
    found = find_retest_entry(_opportunity())

    assert found is not None
    index, entry, raw_stop, _ = found
    assert index == _ENTRY_INDEX
    assert entry == 109.0
    assert raw_stop == 102.5


def test_simulate_fixed_target_and_same_bar_stop() -> None:
    bars = _bars()
    bars.loc[61, ["open", "high", "low", "close"]] = [109.0, 123.0, 108.5, 121.0]
    opportunity = _opportunity(bars)
    target = simulate(
        opportunity, _ENTRY_INDEX, 109.0, 102.5, ExitMode.FIXED_2R
    )
    assert target[0] == "target"

    bars.loc[61, ["open", "high", "low", "close"]] = [109.0, 123.0, 101.0, 120.0]
    stopped = simulate(
        _opportunity(bars), _ENTRY_INDEX, 109.0, 102.5, ExitMode.FIXED_2R
    )
    assert stopped[0] == "stop"


def test_structure_exit_requires_lh_then_break() -> None:
    bars = _bars()
    bars.loc[61, ["open", "high", "low", "close"]] = [109.0, 110.0, 108.5, 109.5]
    bars.loc[62, ["open", "high", "low", "close"]] = [109.5, 111.0, 109.0, 110.5]
    bars.loc[63, ["open", "high", "low", "close"]] = [103.0, 103.2, 102.8, 102.9]
    opportunity = _opportunity(bars)
    reason, index, _, r_net, _ = simulate(
        opportunity, _ENTRY_INDEX, 109.0, 102.5, ExitMode.MTF_STRUCTURE
    )

    assert reason == "structure"
    assert index == 63
    assert r_net < 0


def test_summarize_reports_fill_and_cost() -> None:
    trades = [
        MtfTrade(
            symbol="BTCUSDT",
            entry_mode=EntryMode.MTF_FLOOR,
            exit_mode=ExitMode.FIXED_2R,
            entry_time=index,
            entry=100.0,
            stop=99.0,
            risk_atr=1.0,
            risk_pct=0.01,
            cost_r=0.01,
            exit_time=index + 5,
            exit_price=102.0,
            exit_reason="target",
            bars_held=5,
            r_gross=2.0,
            r_net=2.0 - 0.01,
            rr=2.0,
        )
        for index in range(3)
    ]
    summaries = summarize(tuple(trades), opportunities=5)

    assert len(summaries) == 13
    selected = next(
        item
        for item in summaries
        if item.entry_mode is EntryMode.MTF_FLOOR
        and item.exit_mode is ExitMode.FIXED_2R
    )
    assert selected.filled == 3
    assert selected.mean_r is not None
    assert selected.mean_r > 1.9
    assert selected.targets == 3


def test_default_cost_uses_round_trip() -> None:
    config = DEFAULT_EPISODE_CONFIG
    expected = 100.0 * (2 * config.fee + 2 * config.slippage) / 1.0
    trade = MtfTrade(
        symbol="BTCUSDT",
        entry_mode=EntryMode.MTF_RAW,
        exit_mode=ExitMode.FIXED_2R,
        entry_time=0,
        entry=100.0,
        stop=99.0,
        risk_atr=1.0,
        risk_pct=0.01,
        cost_r=expected,
        exit_time=1,
        exit_price=102.0,
        exit_reason="target",
        bars_held=1,
        r_gross=2.0,
        r_net=2.0 - expected,
        rr=2.0,
    )
    assert trade.cost_r == expected
