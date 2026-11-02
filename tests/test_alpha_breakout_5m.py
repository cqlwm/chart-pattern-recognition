from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from chart_pattern_recognition.evaluation.alpha_breakout_5m import (
    Trade,
    duration_table,
    flip_trades,
    hedge_trades,
    hour_permutation_p,
    hour_table,
    weekday_table,
    year_table,
)

_COST = 0.002


def _trade(
    *,
    symbol: str = "ETHUSDT",
    direction: int = 1,
    entry_time: int = 0,
    exit_time: int = 300,
    bars: int = 1,
    net: float = 0.01,
) -> Trade:
    return Trade(
        symbol=symbol,
        direction=direction,
        entry_time=entry_time,
        exit_time=exit_time,
        entry_price=100.0,
        exit_price=100.0 * (1.0 + net),
        entry_index=0,
        exit_index=bars,
        bars=bars,
        gross=net + _COST,
        net=net,
    )


def test_flip_trades_closes_at_next_breakout_and_reverses() -> None:
    times = np.arange(6, dtype=np.int64) * 300
    close = np.array([100.0, 101.0, 102.0, 101.0, 100.0, 99.0])
    breakout = np.array([False, True, False, False, True, True])
    trend = np.array([0, 1, 2, 1, -1, 1], dtype=np.int64)

    trades = flip_trades("ETHUSDT", times, close, breakout, trend, cost=0.0)

    assert len(trades) == 2, "三个突破根应产生两笔已平仓交易"
    first, second = trades
    assert first.direction == 1
    assert (first.entry_time, first.exit_time) == (300, 1200)
    assert first.entry_price == pytest.approx(101.0)
    assert first.exit_price == pytest.approx(100.0)
    assert first.gross == pytest.approx(100.0 / 101.0 - 1.0)
    assert second.direction == -1
    assert (second.entry_time, second.exit_time) == (1200, 1500)
    assert second.gross == pytest.approx(1.0 - 99.0 / 100.0), "空头在下跌中应盈利"


def test_flip_trades_drops_unclosed_last_position() -> None:
    times = np.arange(4, dtype=np.int64)
    close = np.array([100.0, 101.0, 102.0, 103.0])
    breakout = np.array([False, True, False, False])
    trend = np.array([0, 1, 2, 3], dtype=np.int64)

    assert flip_trades("ETHUSDT", times, close, breakout, trend) == []


def test_flip_trades_deducts_round_trip_cost() -> None:
    times = np.arange(3, dtype=np.int64)
    close = np.array([100.0, 100.0, 100.0])
    breakout = np.array([True, False, True])
    trend = np.array([1, 1, -1], dtype=np.int64)

    trades = flip_trades("ETHUSDT", times, close, breakout, trend, cost=_COST)

    assert trades[0].gross == pytest.approx(0.0)
    assert trades[0].net == pytest.approx(-_COST)


def test_flip_trades_on_empty_series_returns_nothing() -> None:
    empty_i = np.array([], dtype=np.int64)
    empty_f = np.array([], dtype=np.float64)
    empty_b = np.array([], dtype=np.bool_)

    assert flip_trades("ETHUSDT", empty_i, empty_f, empty_b, empty_i) == []


def test_flip_trades_invert_flips_direction_but_keeps_timing() -> None:
    times = np.arange(6, dtype=np.int64) * 300
    close = np.array([100.0, 101.0, 102.0, 101.0, 100.0, 99.0])
    breakout = np.array([False, True, False, False, True, True])
    trend = np.array([0, 1, 2, 1, -1, 1], dtype=np.int64)

    forward = flip_trades("ETHUSDT", times, close, breakout, trend, cost=_COST)
    inverted = flip_trades("ETHUSDT", times, close, breakout, trend, cost=_COST, invert=True)

    assert [row.direction for row in inverted] == [-1, 1]
    assert [(row.entry_time, row.exit_time) for row in inverted] == [
        (row.entry_time, row.exit_time) for row in forward
    ], "反向交易不应改变入场/平仓时点"
    for fwd, inv in zip(forward, inverted, strict=True):
        assert inv.gross == pytest.approx(-fwd.gross)
        assert inv.net == pytest.approx(-fwd.gross - _COST)


def test_hedge_trades_with_zero_min_bars_equals_flip() -> None:
    times = np.arange(10, dtype=np.int64) * 300
    close = np.array([100.0, 101, 102, 101, 100, 99, 98, 99, 100, 101])
    breakout = np.array([False, True, False, True, False, True, False, True, False, True])
    trend = np.array([0, 1, 2, -1, -2, 1, 2, -1, -2, 1], dtype=np.int64)

    flipped = flip_trades("ETHUSDT", times, close, breakout, trend, cost=0.0)
    hedged = hedge_trades("ETHUSDT", times, close, breakout, trend, cost=0.0, min_bars=0)

    assert [(t.direction, t.entry_time, t.exit_time) for t in hedged] == [
        (t.direction, t.entry_time, t.exit_time) for t in flipped
    ]


def test_hedge_trades_holds_both_sides_until_min_bars() -> None:
    times = np.arange(10, dtype=np.int64) * 300
    close = np.array([100.0, 101, 102, 101, 100, 99, 98, 99, 100, 101])
    breakout = np.array([False, True, False, True, False, True, False, True, False, True])
    trend = np.array([0, 1, 2, -1, -2, 1, 2, -1, -2, 1], dtype=np.int64)

    trades = hedge_trades("ETHUSDT", times, close, breakout, trend, cost=0.0, min_bars=3)

    assert [(t.direction, t.entry_time, t.exit_time) for t in trades] == [
        (1, 300, 2100),
        (-1, 900, 2700),
    ], "反向突破在 3 根内被忽略，多空同时在场，各自等到满足 min_bars 才平"
    assert all(t.bars >= 3 for t in trades)


def test_hedge_trades_never_opens_same_direction_twice() -> None:
    times = np.arange(10, dtype=np.int64) * 300
    close = np.full(10, 100.0)
    breakout = np.array([False, True, False, True, False, True, False, True, False, False])
    trend = np.array([0, 1, 2, -1, -2, 1, 2, -1, -2, -3], dtype=np.int64)

    trades = hedge_trades("ETHUSDT", times, close, breakout, trend, cost=0.0, min_bars=3)

    entries = [(t.direction, t.entry_time) for t in trades]
    assert len(entries) == len(set(entries))
    assert [t.direction for t in trades] == [1], "空头在 3→7 之间一直持仓，7 根的反向突破不得再开第二个空头"
    assert len(trades) == 1, "末尾仍未平仓的空头应被丢弃"


def test_hour_table_splits_by_utc_entry_hour() -> None:
    noon = int(datetime(2026, 1, 5, 12, 0, tzinfo=UTC).timestamp())
    midnight = int(datetime(2026, 1, 6, 0, 0, tzinfo=UTC).timestamp())
    trades = [
        _trade(entry_time=noon, net=0.01),
        _trade(entry_time=noon + 300, net=-0.02),
        _trade(entry_time=midnight, net=0.03),
    ]

    rows = {row.label: row for row in hour_table(trades)}

    assert rows["12"].trades == 2
    assert rows["12"].wins == 1
    assert rows["12"].win_rate == pytest.approx(0.5)
    assert rows["00"].wins == 1
    assert rows["00"].share_wins == pytest.approx(0.5)
    assert rows["00"].share_trades == pytest.approx(1 / 3)


def test_weekday_table_uses_entry_weekday() -> None:
    monday = int(datetime(2026, 1, 5, 12, 0, tzinfo=UTC).timestamp())  # 周一
    sunday = int(datetime(2026, 1, 4, 12, 0, tzinfo=UTC).timestamp())  # 周日

    rows = {row.label: row for row in weekday_table([_trade(entry_time=monday), _trade(entry_time=sunday, net=-0.01)])}

    assert rows["周一"].trades == 1
    assert rows["周日"].trades == 1
    assert rows["周一"].wins == 1
    assert rows["周日"].wins == 0


def test_duration_table_bucket_edges_are_half_open() -> None:
    trades = [_trade(bars=5), _trade(bars=9), _trade(bars=10), _trade(bars=80)]

    rows = {row.label: row for row in duration_table(trades)}

    assert rows["5-9 根"].trades == 2, "5 与 9 根都落在 [5, 10)"
    assert rows["10-19 根"].trades == 1
    assert rows[">= 80 根"].trades == 1


def test_year_table_splits_by_entry_year() -> None:
    older = int(datetime(2024, 12, 31, 23, 55, tzinfo=UTC).timestamp())
    newer = int(datetime(2025, 1, 1, 0, 5, tzinfo=UTC).timestamp())

    rows = {row.label: row for row in year_table([_trade(entry_time=older), _trade(entry_time=newer, net=-0.01)])}

    assert rows["2024"].trades == 1
    assert rows["2025"].trades == 1
    assert rows["2024"].wins == 1
    assert rows["2025"].wins == 0


def test_hour_permutation_p_is_one_without_wins() -> None:
    assert hour_permutation_p([_trade(net=-0.01)]) == 1.0


def test_hour_permutation_p_is_deterministic() -> None:
    trades = [
        _trade(entry_time=int(datetime(2026, 1, 5, hour, 0, tzinfo=UTC).timestamp()), net=net)
        for hour, net in ((3, 0.01), (3, 0.02), (15, -0.01), (15, -0.02), (3, 0.03))
    ]

    first = hour_permutation_p(trades, n_perm=200, seed=1)
    second = hour_permutation_p(trades, n_perm=200, seed=1)

    assert first == second
    assert 0.0 < first <= 1.0
