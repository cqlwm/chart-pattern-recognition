from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evidence_tier import EvidenceTier
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    SignalFrame,
    StrategyTrade,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.stats import (
    classify_strategy,
    equity_curve,
    max_drawdown,
    summarize_trades,
)


def _frame(closes: list[float]) -> pd.DataFrame:
    values = np.array(closes, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(len(values), dtype=np.int64) * 300,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(len(values), 10.0),
        }
    )


def _signals(**flags: list[bool]) -> SignalFrame:
    n = len(next(iter(flags.values())))
    empty = [False] * n

    def pick(name: str) -> np.ndarray:
        return np.array(flags.get(name, empty), dtype=np.bool_)

    return SignalFrame(
        entry_long=pick("entry_long"),
        entry_short=pick("entry_short"),
        exit_long=pick("exit_long"),
        exit_short=pick("exit_short"),
    )


def test_long_round_trip_uses_signal_bar_close() -> None:
    frame = _frame([100.0, 100.0, 110.0, 120.0, 130.0])
    signals = _signals(
        entry_long=[False, True, False, False, False],
        exit_long=[False, False, False, True, False],
    )

    trades = run_backtest(frame, signals, "BTCUSDT", cost=CostModel(fee=0.0, slippage=0.0))

    assert len(trades) == 1
    trade = trades[0]
    assert (trade.direction, trade.entry_index, trade.exit_index) == (1, 1, 3)
    assert trade.entry_price == pytest.approx(100.0)
    assert trade.exit_price == pytest.approx(120.0)
    assert trade.gross == pytest.approx(0.2)
    assert trade.bars == 2


def test_short_round_trip_profits_when_price_falls() -> None:
    frame = _frame([100.0, 100.0, 90.0, 80.0])
    signals = _signals(
        entry_short=[False, True, False, False],
        exit_short=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, "BTCUSDT", cost=CostModel(fee=0.0, slippage=0.0))

    assert trades[0].direction == -1
    assert trades[0].gross == pytest.approx(0.2)


def test_opposite_entry_closes_and_reverses_on_the_same_bar() -> None:
    frame = _frame([100.0, 100.0, 110.0, 110.0])
    signals = _signals(
        entry_long=[False, True, False, False],
        entry_short=[False, False, True, False],
        exit_short=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, "BTCUSDT", cost=CostModel(fee=0.0, slippage=0.0))

    assert len(trades) == 2, "反手必须在同一根收盘先平后开"
    assert trades[0].direction == 1 and trades[0].exit_index == 2
    assert trades[1].direction == -1 and trades[1].entry_index == 2


def test_same_direction_entry_is_ignored_while_holding() -> None:
    frame = _frame([100.0, 100.0, 105.0, 110.0])
    signals = _signals(
        entry_long=[False, True, True, False],
        exit_long=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, "BTCUSDT")

    assert len(trades) == 1
    assert trades[0].entry_index == 1, "持仓期间的同向信号不得加仓"


def test_exit_without_position_is_ignored() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(exit_long=[True, True, True])

    assert run_backtest(frame, signals, "BTCUSDT") == ()


def test_both_entries_on_one_bar_raise() -> None:
    frame = _frame([100.0, 101.0])
    signals = _signals(entry_long=[False, True], entry_short=[False, True])

    with pytest.raises(ValueError, match="同时触发多空"):
        run_backtest(frame, signals, "BTCUSDT")


def test_open_position_at_frame_end_is_dropped() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(entry_long=[False, True, False])

    assert run_backtest(frame, signals, "BTCUSDT") == ()


def test_signal_length_must_match_frame() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(entry_long=[False, True])

    with pytest.raises(ValueError, match="不一致"):
        run_backtest(frame, signals, "BTCUSDT")


def test_round_trip_cost_is_deducted_from_net() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    cost = CostModel(fee=0.0005, slippage=0.0002)
    signals = _signals(entry_long=[False, True, False], exit_long=[False, False, True])

    trade = run_backtest(frame, signals, "BTCUSDT", cost=cost)[0]

    assert trade.gross == pytest.approx(0.0)
    assert trade.net == pytest.approx(-0.0014)


def test_summarize_reports_win_rate_profit_factor_and_breadth() -> None:
    trades = (
        _trade(1, 0.02),
        _trade(-1, -0.01),
        _trade(1, 0.01),
        _trade(-1, -0.03),
    )

    stats = summarize_trades(trades)

    assert stats.n == 4
    assert stats.wins == 2 and stats.losses == 2
    assert stats.win_rate == pytest.approx(0.5)
    assert stats.total_net == pytest.approx(-0.01)
    assert stats.profit_factor == pytest.approx(0.03 / 0.04)
    assert (stats.n_long, stats.n_short) == (2, 2)


def test_summarize_returns_none_profit_factor_without_losses() -> None:
    stats = summarize_trades((_trade(1, 0.02),))

    assert stats.profit_factor is None


def test_empty_stats_do_not_raise() -> None:
    stats = summarize_trades(())

    assert stats.n == 0
    assert stats.total_net == 0.0
    assert stats.profit_factor is None


def test_max_drawdown_is_peak_to_trough_of_cumulative_sum() -> None:
    trades = (_trade(1, 0.10), _trade(1, -0.04), _trade(1, -0.03))

    assert max_drawdown(trades) == pytest.approx(-0.07)


def test_equity_curve_accumulates_and_keeps_last_point() -> None:
    trades = tuple(_trade(1, 0.01, exit_time=index) for index in range(5))

    curve = equity_curve(trades, max_points=3)

    assert len(curve) == 3
    assert curve[-1].value == pytest.approx(0.05)
    assert curve[-1].time == 4


def test_classify_strategy_rejects_small_or_negative_samples() -> None:
    small = summarize_trades(tuple(_trade(1, 0.01) for _ in range(10)))
    negative = summarize_trades(tuple(_trade(1, -0.01) for _ in range(40)))

    assert classify_strategy(small)[0] is EvidenceTier.INSUFFICIENT
    assert classify_strategy(negative)[0] is EvidenceTier.REJECTED


def test_classify_strategy_caps_at_c_without_control() -> None:
    positive = summarize_trades(tuple(_trade(1, 0.01) for _ in range(40)))

    tier, reason = classify_strategy(positive)

    assert tier is EvidenceTier.C
    assert "对照" in reason


def _trade(direction: int, net: float, *, exit_time: int = 0) -> StrategyTrade:
    return StrategyTrade(
        symbol="BTCUSDT",
        direction=direction,
        entry_index=0,
        exit_index=1,
        entry_time=0,
        exit_time=exit_time,
        entry_price=100.0,
        exit_price=100.0,
        bars=1,
        gross=net,
        net=net,
    )
