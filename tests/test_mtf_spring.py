"""1h 失败下破 × 5m 结构确认执行层：上下文、扫单、入场与成交。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.mtf_spring import (
    HtfContext,
    MtfEntry,
    MtfSpringSpec,
    SweepEvent,
    detect_htf_contexts,
    find_choch_entry,
    find_hl_entry,
    find_post_sweep_choch_entry,
    find_sweep,
    simulate_entry,
)
from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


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


def _atr(n: int = 200) -> np.ndarray:
    return np.full(n, 10.0, dtype=np.float64)


def _times(n: int = 200, step: int = 3600) -> np.ndarray:
    return np.arange(n, dtype=np.int64) * step


def _scene() -> tuple[list[ZigzagPivot], np.ndarray, np.ndarray]:
    pivots = [
        _pivot(0, 120.0, PivotKind.LOW, 5),
        _pivot(10, 200.0, PivotKind.HIGH, 15),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(30, 150.0, PivotKind.HIGH, 35),
    ]
    return pivots, _atr(), _times()


def _context() -> HtfContext:
    pivots, atr, times = _scene()
    contexts = detect_htf_contexts(
        "ETHUSDT",
        pivots,
        atr,
        times,
        settled_index=50,
    )
    assert len(contexts) == 1
    return contexts[0]


def _bars(
    n: int = 100,
    *,
    close: np.ndarray | None = None,
    low: np.ndarray | None = None,
) -> pd.DataFrame:
    close_values = np.full(n, 100.0) if close is None else close
    low_values = close_values - 1.0 if low is None else low
    high_values = close_values + 1.0
    times = np.arange(n, dtype=np.int64) * 300
    return pd.DataFrame(
        {
            "time": times,
            "high": high_values,
            "low": low_values,
            "close": close_values,
        }
    )


def test_detects_htf_context() -> None:
    context = _context()

    assert context.p1_low.price == 100.0
    assert context.p2_high.price == 150.0
    assert context.arm_index == 35
    assert context.arm_time == 35 * 3600


def test_rejects_context_when_lh_atr_out_of_range() -> None:
    pivots = [
        _pivot(0, 120.0, PivotKind.LOW, 5),
        _pivot(10, 200.0, PivotKind.HIGH, 15),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(30, 195.0, PivotKind.HIGH, 35),
    ]

    assert (
        detect_htf_contexts(
            "ETHUSDT", pivots, _atr(), _times(), settled_index=50
        )
        == ()
    )


def test_find_sweep_after_arm() -> None:
    context = _context()
    close = np.full(100, 140.0)
    close[36] = 99.0
    times = _times(100)

    sweep = find_sweep(context, close, times)

    assert sweep is not None
    assert sweep.sweep_index == 36
    assert sweep.sweep_close == 99.0
    assert sweep.ready_time == times[36] + 3600


def test_sweep_invalidated_when_price_reclaims_p2() -> None:
    context = _context()
    close = np.full(100, 140.0)
    close[36] = 151.0
    close[37] = 99.0
    times = _times(100)

    assert find_sweep(context, close, times) is None


def test_no_sweep_within_wait_window() -> None:
    context = _context()
    close = np.full(100, 120.0)
    times = _times(100)

    assert find_sweep(context, close, times) is None


def test_choch_entry_after_sweep() -> None:
    context = _context()
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )
    close = np.full(100, 100.0)
    close[10] = 100.0
    close[11] = 105.0
    close[12] = 111.0
    low = np.full(100, 99.0)
    low[10] = 95.0
    bars = _bars(n=100, close=close, low=low)
    # sweep.ready_time 对应 5m times 的 index 10
    bars["time"] = np.arange(100, dtype=np.int64) * 300
    swing = Swing(
        index=6,
        confirm_index=8,
        kind=PivotKind.HIGH,
        price=110.0,
        amplitude_atr=1.0,
    )

    entry = find_choch_entry(sweep, bars, (swing,), _atr())

    assert entry is not None
    assert entry.trigger == "choch"
    assert entry.entry_index == 12
    assert entry.entry_price == 111.0
    assert entry.stop_price == pytest.approx(92.5)
    assert entry.risk_atr == pytest.approx(1.85)


def test_choch_ignores_break_before_sweep_closes() -> None:
    context = _context()
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )
    close = np.full(100, 100.0)
    close[9] = 111.0
    bars = _bars(n=100, close=close)
    swing = Swing(
        index=6,
        confirm_index=8,
        kind=PivotKind.HIGH,
        price=110.0,
        amplitude_atr=1.0,
    )

    entry = find_choch_entry(sweep, bars, (swing,), _atr())

    assert entry is None


def test_choch_skips_when_risk_out_of_bounds() -> None:
    context = _context()
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )
    close = np.full(100, 100.0)
    close[12] = 111.0
    low = np.full(100, 99.0)
    low[10] = 50.0
    bars = _bars(n=100, close=close, low=low)
    swing = Swing(
        index=6,
        confirm_index=8,
        kind=PivotKind.HIGH,
        price=110.0,
        amplitude_atr=1.0,
    )

    assert find_choch_entry(sweep, bars, (swing,), _atr()) is None


def _post_sweep() -> SweepEvent:
    context = _context()
    return SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )


def test_post_choch_uses_first_post_sweep_high() -> None:
    close = np.full(100, 100.0)
    close[15] = 106.0
    low = np.full(100, 99.0)
    low[10] = 95.0
    bars = _bars(n=100, close=close, low=low)
    swings = (
        Swing(5, 7, PivotKind.HIGH, 120.0, 1.0),
        Swing(12, 14, PivotKind.HIGH, 105.0, 1.0),
        Swing(20, 22, PivotKind.HIGH, 108.0, 1.0),
    )

    entry = find_post_sweep_choch_entry(
        _post_sweep(), bars, swings, _atr()
    )

    assert entry is not None
    assert entry.trigger == "post_choch"
    assert entry.entry_index == 15
    assert entry.entry_price == 106.0
    assert entry.level == 105.0
    assert entry.stop_price == pytest.approx(92.5)
    assert entry.risk_atr == pytest.approx(1.35)


def test_post_choch_ignores_pre_sweep_high() -> None:
    close = np.full(100, 100.0)
    close[15] = 130.0
    bars = _bars(n=100, close=close)
    swings = (Swing(5, 7, PivotKind.HIGH, 120.0, 1.0),)

    assert (
        find_post_sweep_choch_entry(_post_sweep(), bars, swings, _atr()) is None
    )


def test_post_choch_without_break_is_skipped() -> None:
    close = np.full(100, 100.0)
    bars = _bars(n=100, close=close)
    swings = (Swing(12, 14, PivotKind.HIGH, 105.0, 1.0),)

    assert (
        find_post_sweep_choch_entry(_post_sweep(), bars, swings, _atr()) is None
    )


def test_post_choch_skips_when_risk_out_of_bounds() -> None:
    close = np.full(100, 100.0)
    close[15] = 106.0
    low = np.full(100, 99.0)
    low[10] = 50.0
    bars = _bars(n=100, close=close, low=low)
    swings = (Swing(12, 14, PivotKind.HIGH, 105.0, 1.0),)

    assert (
        find_post_sweep_choch_entry(_post_sweep(), bars, swings, _atr()) is None
    )


def test_hl_entry_after_sweep() -> None:
    context = _context()
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )
    close = np.full(100, 100.0)
    close[18] = 105.0
    bars = _bars(n=100, close=close)
    pivots = [
        _pivot(5, 90.0, PivotKind.LOW, 8),
        _pivot(8, 110.0, PivotKind.HIGH, 10),
        _pivot(15, 95.0, PivotKind.LOW, 18),
        _pivot(20, 105.0, PivotKind.HIGH, 22),
    ]

    entry = find_hl_entry(sweep, bars, pivots, _atr())

    assert entry is not None
    assert entry.trigger == "hl"
    assert entry.entry_index == 18
    assert entry.entry_price == 105.0
    assert entry.stop_price == pytest.approx(92.5)
    assert entry.risk_atr == pytest.approx(1.25)


def _entry() -> tuple[MtfEntry, pd.DataFrame, np.ndarray]:
    context = _context()
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=0,
        sweep_close=99.0,
        ready_time=3000,
    )
    close = np.full(100, 100.0)
    close[20] = 100.0
    bars = _bars(n=100, close=close)
    entry = MtfEntry(
        sweep=sweep,
        trigger="choch",
        entry_index=20,
        entry_time=20 * 300,
        entry_price=100.0,
        stop_price=90.0,
        risk=10.0,
        risk_atr=1.0,
        level=110.0,
        ltf_low=90.0,
    )
    return entry, bars, np.arange(100, dtype=np.int64) * 300


def test_simulate_entry_target_hit() -> None:
    entry, bars, times = _entry()
    bars.loc[21, "high"] = 121.0
    bars.loc[21, "low"] = 95.0

    trade = simulate_entry(entry, bars, times, reward_r=2.0)

    assert trade.outcome.value == "target"
    assert trade.exit_index == 21
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.cost_r == pytest.approx(100.0 * 0.0014 / 10.0)
    assert trade.r_net == pytest.approx(2.0 - trade.cost_r)


def test_simulate_entry_stop_hit() -> None:
    entry, bars, times = _entry()
    bars.loc[21, "low"] = 89.0

    trade = simulate_entry(entry, bars, times)

    assert trade.outcome.value == "stop"
    assert trade.r_gross == pytest.approx(-1.0)


def test_same_bar_stop_and_target_resolves_to_stop() -> None:
    entry, bars, times = _entry()
    bars.loc[21, "high"] = 121.0
    bars.loc[21, "low"] = 89.0

    trade = simulate_entry(entry, bars, times)

    assert trade.outcome.value == "stop"


def test_spec_validation() -> None:
    with pytest.raises(ValueError):
        MtfSpringSpec(htf_lh_min_atr=8.0, htf_lh_max_atr=4.0)
    with pytest.raises(ValueError):
        MtfSpringSpec(min_risk_atr=3.0, max_risk_atr=1.0)
    with pytest.raises(ValueError):
        MtfSpringSpec(reward_r=0.0)
