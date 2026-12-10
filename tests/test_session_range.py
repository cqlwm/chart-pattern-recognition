"""纽约开盘区间突破：会话时钟、区间、首笔突破与屏障成交。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.session_range import (
    DEFAULT_ORB_SPEC,
    OrbBreakout,
    SessionRange,
    SessionRangeSpec,
    bars_to_session_close,
    detect_session_ranges,
    local_session,
    scan_breakouts,
    simulate_orb_trade,
)

_NY = ZoneInfo("America/New_York")
_BarPath = tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]


def _epoch(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=_NY).timestamp())


def _flat_block(
    start_epoch: int,
    n: int,
    *,
    high: float,
    low: float,
    close: float,
) -> _BarPath:
    times = start_epoch + np.arange(n, dtype=np.int64) * 300
    return (
        times,
        np.full(n, high, dtype=np.float64),
        np.full(n, low, dtype=np.float64),
        np.full(n, close, dtype=np.float64),
    )


def _range_block(
    start_epoch: int,
    *,
    upper: float = 110.0,
    lower: float = 90.0,
) -> _BarPath:
    """12 根 5m 的区间块：第一根给足上下沿，其余收在中间。"""
    times = start_epoch + np.arange(12, dtype=np.int64) * 300
    high = np.full(12, 100.0, dtype=np.float64)
    low = np.full(12, 100.0, dtype=np.float64)
    high[0] = upper
    low[0] = lower
    return times, high, low, np.full(12, 100.0, dtype=np.float64)


def _entry_block(
    start_epoch: int,
    closes: list[float],
    *,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> _BarPath:
    n = len(closes)
    times = start_epoch + np.arange(n, dtype=np.int64) * 300
    close = np.asarray(closes, dtype=np.float64)
    high = close.copy() if highs is None else np.asarray(highs, dtype=np.float64)
    low = close.copy() if lows is None else np.asarray(lows, dtype=np.float64)
    return times, high, low, close


def _join(*blocks: _BarPath) -> _BarPath:
    return (
        np.concatenate([block[0] for block in blocks]),
        np.concatenate([block[1] for block in blocks]),
        np.concatenate([block[2] for block in blocks]),
        np.concatenate([block[3] for block in blocks]),
    )


def test_default_spec_matches_preregistration() -> None:
    spec = DEFAULT_ORB_SPEC

    assert spec.start_minute == 570, "纽约开盘必须是 09:30 ET"
    assert spec.range_minutes == 60
    assert spec.entry_minutes == 90
    assert spec.min_range_bars == 12
    assert spec.max_hold_bars == 60
    assert spec.session_close_minute == 960
    assert (spec.min_risk_atr, spec.max_risk_atr) == (0.5, 3.0)
    assert (spec.fee, spec.slippage) == (0.0005, 0.0002)


def test_spec_validation() -> None:
    with pytest.raises(ValueError):
        SessionRangeSpec(label="")
    with pytest.raises(ValueError):
        SessionRangeSpec(start_minute=1440)
    with pytest.raises(ValueError):
        SessionRangeSpec(range_minutes=7)
    with pytest.raises(ValueError):
        SessionRangeSpec(entry_minutes=0)
    with pytest.raises(ValueError):
        SessionRangeSpec(min_range_bars=13)
    with pytest.raises(ValueError):
        SessionRangeSpec(max_hold_bars=0)
    with pytest.raises(ValueError):
        SessionRangeSpec(min_risk_atr=3.0, max_risk_atr=0.5)
    with pytest.raises(ValueError):
        SessionRangeSpec(fee=-0.1)


def test_local_session_handles_dst() -> None:
    spring = _epoch(2025, 3, 10, 9, 30)
    fall = _epoch(2025, 11, 3, 9, 30)

    assert datetime.fromtimestamp(spring, tz=UTC).hour == 13, "EDT 09:30 = 13:30 UTC"
    assert datetime.fromtimestamp(fall, tz=UTC).hour == 14, "EST 09:30 = 14:30 UTC"

    dates, minutes = local_session(np.asarray([spring, fall], dtype=np.int64))

    assert list(dates) == [date(2025, 3, 10), date(2025, 11, 3)]
    assert minutes.tolist() == [570, 570]


def test_detect_range_uses_max_high_and_min_low() -> None:
    path = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)

    ranges = detect_session_ranges(path[0], path[1], path[2])

    assert len(ranges) == 1
    session_range = ranges[0]
    assert session_range.session_date == date(2025, 1, 15)
    assert session_range.upper == 110.0
    assert session_range.lower == 90.0
    assert session_range.bars == 12
    assert (session_range.start_index, session_range.end_index) == (0, 11)


def test_detect_range_across_dst_ignores_pre_session_bars() -> None:
    pre = _range_block(_epoch(2025, 3, 7, 8, 30), upper=999.0, lower=1.0)
    est = _range_block(_epoch(2025, 3, 7, 9, 30), upper=110.0, lower=90.0)
    edt = _range_block(_epoch(2025, 3, 10, 9, 30), upper=120.0, lower=80.0)

    times, high, low, _ = _join(pre, est, edt)
    ranges = detect_session_ranges(times, high, low)

    assert [item.session_date for item in ranges] == [
        date(2025, 3, 7),
        date(2025, 3, 10),
    ]
    assert [item.upper for item in ranges] == [110.0, 120.0]
    assert [item.lower for item in ranges] == [90.0, 80.0]


def test_detect_range_skips_gap_day() -> None:
    valid = _range_block(_epoch(2025, 1, 15, 9, 30))
    gap_start = _epoch(2025, 1, 16, 9, 30)
    gap_times, gap_high, gap_low, gap_close = _flat_block(
        gap_start,
        11,
        high=100.0,
        low=90.0,
        close=95.0,
    )

    times, high, low, _ = _join(valid, (gap_times, gap_high, gap_low, gap_close))
    ranges = detect_session_ranges(times, high, low)

    assert [item.session_date for item in ranges] == [date(2025, 1, 15)]


def test_first_close_breakout_long() -> None:
    range_block = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), [105.0, 111.0, 120.0])
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, 10.0)

    breakouts = scan_breakouts(times, high, low, close, atr)

    assert len(breakouts) == 1
    breakout = breakouts[0]
    assert breakout.direction == 1
    assert breakout.entry_index == 13
    assert breakout.entry_time == _epoch(2025, 1, 15, 10, 35)
    assert breakout.entry_price == 111.0
    assert breakout.stop_price == 90.0
    assert breakout.risk == pytest.approx(21.0)
    assert breakout.risk_atr == pytest.approx(2.1)


def test_first_close_breakout_short() -> None:
    range_block = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), [95.0, 89.0])
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, 10.0)

    breakouts = scan_breakouts(times, high, low, close, atr)

    assert len(breakouts) == 1
    breakout = breakouts[0]
    assert breakout.direction == -1
    assert breakout.entry_price == 89.0
    assert breakout.stop_price == 110.0
    assert breakout.risk == pytest.approx(21.0)


def test_first_signal_wins_when_both_sides_break() -> None:
    range_block = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), [111.0, 89.0])
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, 10.0)

    breakouts = scan_breakouts(times, high, low, close, atr)

    assert len(breakouts) == 1
    assert breakouts[0].direction == 1, "只做当日第一笔收盘突破"


def test_breakout_after_entry_window_is_ignored() -> None:
    range_block = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)
    closes = [95.0] * 18 + [111.0]
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), closes)
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, 10.0)

    assert scan_breakouts(times, high, low, close, atr) == ()


def test_breakout_at_last_entry_bar_is_kept() -> None:
    range_block = _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0)
    closes = [95.0] * 17 + [111.0]
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), closes)
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, 10.0)

    breakouts = scan_breakouts(times, high, low, close, atr)

    assert len(breakouts) == 1
    assert breakouts[0].entry_time == _epoch(2025, 1, 15, 11, 55)


def _scan_one(
    *,
    upper: float,
    lower: float,
    entry_close: float,
    atr_value: float,
) -> tuple[OrbBreakout, ...]:
    range_block = _range_block(
        _epoch(2025, 1, 15, 9, 30),
        upper=upper,
        lower=lower,
    )
    entry = _entry_block(_epoch(2025, 1, 15, 10, 30), [entry_close])
    times, high, low, close = _join(range_block, entry)
    atr = np.full(times.size, atr_value)
    return scan_breakouts(times, high, low, close, atr)


def test_risk_filter_rejects_too_wide() -> None:
    breakouts = _scan_one(upper=150.0, lower=90.0, entry_close=151.0, atr_value=10.0)

    assert breakouts == (), "risk 61 / ATR 10 = 6.1R，超过 3 ATR"


def test_risk_filter_accepts_exact_lower_bound() -> None:
    breakouts = _scan_one(upper=100.0, lower=95.0, entry_close=100.5, atr_value=11.0)

    assert len(breakouts) == 1
    assert breakouts[0].risk_atr == pytest.approx(0.5)


def test_risk_filter_rejects_just_below_lower_bound() -> None:
    breakouts = _scan_one(upper=100.0, lower=95.0, entry_close=100.5, atr_value=11.1)

    assert breakouts == ()


def test_risk_filter_accepts_exact_upper_bound() -> None:
    breakouts = _scan_one(
        upper=100.0,
        lower=80.0,
        entry_close=100.5,
        atr_value=20.5 / 3.0,
    )

    assert len(breakouts) == 1
    assert breakouts[0].risk_atr == pytest.approx(3.0)


def test_risk_filter_rejects_just_above_upper_bound() -> None:
    breakouts = _scan_one(upper=100.0, lower=80.0, entry_close=100.5, atr_value=6.8)

    assert breakouts == ()


def test_one_breakout_per_day() -> None:
    day_one = _join(
        _range_block(_epoch(2025, 1, 15, 9, 30), upper=110.0, lower=90.0),
        _entry_block(_epoch(2025, 1, 15, 10, 30), [111.0, 120.0]),
    )
    day_two = _join(
        _range_block(_epoch(2025, 1, 16, 9, 30), upper=110.0, lower=90.0),
        _entry_block(_epoch(2025, 1, 16, 10, 30), [89.0, 80.0]),
    )
    times, high, low, close = _join(day_one, day_two)
    atr = np.full(times.size, 10.0)

    breakouts = scan_breakouts(times, high, low, close, atr)

    assert [(item.direction, item.entry_price) for item in breakouts] == [
        (1, 111.0),
        (-1, 89.0),
    ]


@pytest.mark.parametrize("start_minute", [330, 810, 180])
def test_placebo_start_minutes(start_minute: int) -> None:
    spec = SessionRangeSpec(label="placebo", start_minute=start_minute)
    hour, minute = divmod(start_minute, 60)
    path = _range_block(_epoch(2025, 1, 15, hour, minute), upper=120.0, lower=80.0)

    ranges = detect_session_ranges(path[0], path[1], path[2], spec=spec)

    assert len(ranges) == 1
    assert ranges[0].upper == 120.0
    assert ranges[0].lower == 80.0


def test_empty_arrays_return_empty() -> None:
    empty = np.asarray([], dtype=np.int64)
    empty_float = np.asarray([], dtype=np.float64)

    assert local_session(empty)[0].size == 0
    assert detect_session_ranges(empty, empty_float, empty_float) == ()
    assert scan_breakouts(empty, empty_float, empty_float, empty_float, empty_float) == ()


def test_bars_to_session_close() -> None:
    assert bars_to_session_close(_epoch(2025, 1, 15, 10, 30)) == 65
    assert bars_to_session_close(_epoch(2025, 1, 15, 11, 55)) == 48
    assert bars_to_session_close(_epoch(2025, 1, 15, 15, 50)) == 1
    assert bars_to_session_close(_epoch(2025, 1, 15, 15, 55)) == 0
    assert bars_to_session_close(_epoch(2025, 3, 10, 10, 30)) == 65
    assert bars_to_session_close(_epoch(2025, 11, 3, 10, 30)) == 65


def _manual_breakout(
    *,
    direction: int = 1,
    entry_time: int | None = None,
    entry_price: float = 100.5,
    stop_price: float = 90.0,
    risk: float = 10.5,
) -> OrbBreakout:
    session_range = SessionRange(
        session_date=date(2025, 1, 15),
        upper=100.0,
        lower=90.0,
        start_index=0,
        end_index=11,
        bars=12,
    )
    return OrbBreakout(
        range=session_range,
        direction=direction,
        entry_index=12,
        entry_time=_epoch(2025, 1, 15, 10, 30) if entry_time is None else entry_time,
        entry_price=entry_price,
        stop_price=stop_price,
        risk=risk,
        risk_atr=risk / 10.0,
    )


def test_simulate_trade_target_and_cost() -> None:
    breakout = _manual_breakout()
    times = breakout.entry_time - 12 * 300 + np.arange(15, dtype=np.int64) * 300
    high = np.full(15, 100.0, dtype=np.float64)
    low = np.full(15, 95.0, dtype=np.float64)
    close = np.full(15, 100.0, dtype=np.float64)
    high[13] = 122.0
    low[13] = 99.0
    close[13] = 121.0

    trade = simulate_orb_trade(
        "BTCUSDT", breakout, times, high, low, close, reward_r=2.0
    )

    assert trade.outcome is BarrierKind.TARGET
    assert trade.exit_index == 13
    assert trade.exit_price == pytest.approx(121.5)
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.r_net == pytest.approx(2.0 - trade.cost_r)
    assert trade.cost_r == pytest.approx(100.5 * 0.0014 / 10.5)
    assert trade.bars_held == 1


def test_simulate_trade_stop() -> None:
    breakout = _manual_breakout()
    times = breakout.entry_time - 12 * 300 + np.arange(15, dtype=np.int64) * 300
    high = np.full(15, 100.0, dtype=np.float64)
    low = np.full(15, 95.0, dtype=np.float64)
    close = np.full(15, 100.0, dtype=np.float64)
    high[13] = 101.0
    low[13] = 89.0
    close[13] = 91.0

    trade = simulate_orb_trade(
        "BTCUSDT", breakout, times, high, low, close, reward_r=2.0
    )

    assert trade.outcome is BarrierKind.STOP
    assert trade.exit_price == pytest.approx(90.0)
    assert trade.r_gross == pytest.approx(-1.0)


def test_simulate_trade_same_bar_stop_wins() -> None:
    breakout = _manual_breakout()
    times = breakout.entry_time - 12 * 300 + np.arange(15, dtype=np.int64) * 300
    high = np.full(15, 100.0, dtype=np.float64)
    low = np.full(15, 95.0, dtype=np.float64)
    close = np.full(15, 100.0, dtype=np.float64)
    high[13] = 122.0
    low[13] = 89.0

    trade = simulate_orb_trade(
        "BTCUSDT", breakout, times, high, low, close, reward_r=2.0
    )

    assert trade.outcome is BarrierKind.STOP, "同根双触按止损"


def test_simulate_short_trade_target() -> None:
    breakout = _manual_breakout(
        direction=-1,
        entry_price=99.5,
        stop_price=105.0,
        risk=5.5,
    )
    times = breakout.entry_time - 12 * 300 + np.arange(15, dtype=np.int64) * 300
    high = np.full(15, 100.0, dtype=np.float64)
    low = np.full(15, 95.0, dtype=np.float64)
    close = np.full(15, 100.0, dtype=np.float64)
    high[13] = 100.0
    low[13] = 88.0
    close[13] = 89.0

    trade = simulate_orb_trade(
        "BTCUSDT", breakout, times, high, low, close, reward_r=2.0
    )

    assert trade.outcome is BarrierKind.TARGET
    assert trade.exit_price == pytest.approx(88.5)
    assert trade.r_gross == pytest.approx(2.0)


def test_simulate_trade_is_capped_by_session_close() -> None:
    spec = SessionRangeSpec(label="post_ny", start_minute=810)
    entry_time = _epoch(2025, 1, 15, 15, 50)
    breakout = _manual_breakout(
        entry_time=entry_time,
        entry_price=101.0,
        stop_price=90.0,
        risk=11.0,
    )
    times = entry_time - 12 * 300 + np.arange(16, dtype=np.int64) * 300
    high = np.full(16, 101.0, dtype=np.float64)
    low = np.full(16, 99.0, dtype=np.float64)
    close = np.full(16, 100.0, dtype=np.float64)
    high[13] = 102.0
    high[14] = 200.0
    high[15] = 200.0
    low[14] = 100.0
    low[15] = 100.0
    close[14] = 200.0
    close[15] = 200.0

    trade = simulate_orb_trade(
        "BTCUSDT", breakout, times, high, low, close, reward_r=2.0, spec=spec
    )

    assert trade.outcome is BarrierKind.TIMEOUT
    assert trade.exit_index == 13, "16:00 ET 之后的目标不算"
    assert trade.exit_price == pytest.approx(100.0)
    assert trade.bars_held == 1


def test_simulate_trade_with_no_bars_before_close_exits_at_entry() -> None:
    spec = SessionRangeSpec(label="post_ny", start_minute=810)
    entry_time = _epoch(2025, 1, 15, 15, 55)
    breakout = _manual_breakout(
        entry_time=entry_time,
        entry_price=101.0,
        stop_price=90.0,
        risk=11.0,
    )
    times = entry_time - 12 * 300 + np.arange(14, dtype=np.int64) * 300

    trade = simulate_orb_trade(
        "BTCUSDT",
        breakout,
        times,
        np.full(14, 101.0, dtype=np.float64),
        np.full(14, 99.0, dtype=np.float64),
        np.full(14, 100.0, dtype=np.float64),
        reward_r=2.0,
        spec=spec,
    )

    assert trade.outcome is BarrierKind.TIMEOUT
    assert trade.exit_index == 12
    assert trade.exit_price == pytest.approx(101.0)
    assert trade.r_gross == pytest.approx(0.0)
    assert trade.r_net == pytest.approx(-trade.cost_r)
    assert trade.bars_held == 0


def test_find_breakout_requires_sorted_times() -> None:
    path = _range_block(_epoch(2025, 1, 15, 9, 30))
    times = path[0].copy()
    times[3] = times[5]

    with pytest.raises(ValueError, match="严格递增"):
        detect_session_ranges(times, path[1], path[2])
