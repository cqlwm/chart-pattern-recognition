from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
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

_SPOT = Instrument(Market.SPOT, "BTCUSDT")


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

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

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

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert trades[0].direction == -1
    assert trades[0].gross == pytest.approx(0.2)


def test_opposite_entry_closes_and_reverses_on_the_same_bar() -> None:
    frame = _frame([100.0, 100.0, 110.0, 110.0])
    signals = _signals(
        entry_long=[False, True, False, False],
        entry_short=[False, False, True, False],
        exit_short=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert len(trades) == 2, "反手必须在同一根收盘先平后开"
    assert trades[0].direction == 1 and trades[0].exit_index == 2
    assert trades[1].direction == -1 and trades[1].entry_index == 2


def test_same_direction_entry_is_ignored_while_holding() -> None:
    frame = _frame([100.0, 100.0, 105.0, 110.0])
    signals = _signals(
        entry_long=[False, True, True, False],
        exit_long=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, _SPOT).trades

    assert len(trades) == 1
    assert trades[0].entry_index == 1, "持仓期间的同向信号不得加仓"


def test_exit_without_position_is_ignored() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(exit_long=[True, True, True])

    assert run_backtest(frame, signals, _SPOT).trades == ()


def test_both_entries_on_one_bar_raise() -> None:
    frame = _frame([100.0, 101.0])
    signals = _signals(entry_long=[False, True], entry_short=[False, True])

    with pytest.raises(ValueError, match="同时触发多空"):
        run_backtest(frame, signals, _SPOT)


def test_open_position_at_frame_end_is_not_closed_but_still_reported() -> None:
    frame = _frame([100.0, 101.0, 102.0, 103.0])
    signals = _signals(entry_long=[False, True, False, False])

    outcome = run_backtest(
        frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)
    )

    assert outcome.trades == (), "DROP 不得把未平仓单计入已实现成交"
    assert len(outcome.open_positions) == 1
    position = outcome.open_positions[0]
    assert (position.direction, position.entry_index, position.entry_time) == (
        1,
        1,
        300,
    )
    assert position.entry_price == pytest.approx(101.0)
    assert (position.last_index, position.last_time, position.last_price) == (
        3,
        900,
        103.0,
    )
    assert position.bars == 2
    assert position.mfe == pytest.approx(3.0 / 101.0), "最高 104 相对入场 101"
    assert position.mae == pytest.approx(-1.0 / 101.0), "最低 100 相对入场 101"
    assert position.net == pytest.approx(2.0 / 101.0), "零成本下浮动净回报等于毛回报"


def test_mark_open_reports_forced_trade_and_open_position_together() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(entry_long=[False, True, False])
    marked = SignalFrame(
        entry_long=signals.entry_long,
        entry_short=signals.entry_short,
        exit_long=signals.exit_long,
        exit_short=signals.exit_short,
        frame_end=FrameEnd.MARK_OPEN,
    )

    outcome = run_backtest(frame, marked, _SPOT)

    assert len(outcome.trades) == 1, "MARK_OPEN 仍按最后收盘结算并计入统计"
    assert outcome.trades[0].exit_kind is ExitKind.OPEN
    assert outcome.trades[0].exit_time == 600
    assert len(outcome.open_positions) == 1, "同一持仓同时暴露为未平仓展示"
    assert outcome.open_positions[0].last_time == 600
    assert outcome.open_positions[0].net == pytest.approx(outcome.trades[0].net)


def test_short_open_position_excursions_are_mirrored() -> None:
    frame = _frame([100.0, 100.0, 94.0])
    signals = _signals(entry_short=[False, True, False])

    position = run_backtest(frame, signals, _SPOT).open_positions[0]

    assert position.direction == -1
    assert position.entry_price == pytest.approx(100.0)
    assert position.mfe == pytest.approx(0.07), "空头有利波动是最低 93"
    assert position.mae == pytest.approx(-0.01), "空头不利波动是最高 101"


def test_entry_on_last_bar_is_reported_with_zero_bars() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(entry_long=[False, False, True])

    position = run_backtest(frame, signals, _SPOT).open_positions[0]

    assert (position.entry_index, position.last_index, position.bars) == (2, 2, 0)
    assert position.entry_time == position.last_time == 600
    assert position.mfe == pytest.approx(1.0 / 102.0)
    assert position.mae == pytest.approx(-1.0 / 102.0)
    assert position.net == pytest.approx(-0.0014), "入场当根按收盘估值，只扣往返成本"


def test_signal_length_must_match_frame() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    signals = _signals(entry_long=[False, True])

    with pytest.raises(ValueError, match="不一致"):
        run_backtest(frame, signals, _SPOT)


def test_round_trip_cost_is_deducted_from_net() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    cost = CostModel(fee=0.0005, slippage=0.0002)
    signals = _signals(entry_long=[False, True, False], exit_long=[False, False, True])

    trade = run_backtest(frame, signals, _SPOT, cost=cost).trades[0]

    assert trade.gross == pytest.approx(0.0)
    assert trade.net == pytest.approx(-0.0014)


def test_trade_records_favorable_and_adverse_excursion() -> None:
    frame = _frame([100.0, 100.0, 105.0, 96.0, 103.0])
    signals = _signals(entry_long=[False, True, False, False, False],
                       exit_long=[False, False, False, False, True])

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.mfe == pytest.approx(0.06), "持仓期内最高 106（收盘 105 + 1）相对入场 100"
    assert trade.mae == pytest.approx(-0.05), "最低 95（收盘 96 - 1）相对入场 100"


def test_position_excursion_excludes_entry_bar() -> None:
    """入场在信号根收盘，入场根自身的极值属于入场前行情。"""
    frame = _frame([100.0, 100.0, 105.0, 103.0])
    frame.loc[1, "high"] = 110.0
    frame.loc[1, "low"] = 90.0
    frame.loc[2, "low"] = 95.0

    zeros = np.zeros(4, dtype=np.bool_)
    entry_long = zeros.copy()
    entry_long[1] = True
    exit_long = zeros.copy()
    exit_long[3] = True
    barriers = Barriers.empty(4)
    barriers.stop[1] = 90.0
    signals = SignalFrame(
        entry_long=entry_long,
        entry_short=zeros.copy(),
        exit_long=exit_long,
        exit_short=zeros.copy(),
        barriers=barriers,
    )

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.mfe == pytest.approx(0.10), "行情偏移包含入场根的 110"
    assert trade.mae == pytest.approx(-0.10), "行情偏移包含入场根的 90"
    assert trade.risk == pytest.approx(10.0)
    assert trade.mfe_r == pytest.approx(0.6), "持仓最高 106，不含入场根 110"
    assert trade.mae_r == pytest.approx(-0.5), "持仓最低 95，不含入场根 90"
    assert trade.bars_to_mfe == 1
    assert trade.bars_to_mae == 1


def test_short_trade_excursions_are_mirrored() -> None:
    frame = _frame([100.0, 100.0, 105.0, 94.0, 99.0])
    signals = _signals(entry_short=[False, True, False, False, False],
                       exit_short=[False, False, False, False, True])

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.mfe == pytest.approx(0.07), "空头的有利波动是最低 93 相对入场 100"
    assert trade.mae == pytest.approx(-0.06), "不利波动是最高 106 相对入场 100"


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
    assert stats.gross_profit == pytest.approx(0.03)
    assert stats.gross_loss == pytest.approx(0.04)
    assert stats.avg_win == pytest.approx(0.015)
    assert stats.avg_loss == pytest.approx(0.02)
    assert stats.largest_win == pytest.approx(0.02)
    assert stats.largest_loss == pytest.approx(-0.03)
    assert stats.net_long == pytest.approx(0.03)
    assert stats.net_short == pytest.approx(-0.04)
    assert stats.win_rate_long == pytest.approx(1.0)
    assert stats.win_rate_short == pytest.approx(0.0)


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
        market=Market.SPOT,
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
        notional=1.0,
        mfe=0.0,
        mae=0.0,
        risk=None,
        r_gross=None,
        r_net=None,
        exit_kind=ExitKind.SIGNAL,
    )
