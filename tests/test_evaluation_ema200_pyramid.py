"""顺势金字塔诊断回测的记账口径测试：逐根市值与回撤。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.alpha_ema200_pyramid import (
    build_cycles,
    drawdown,
    symbol_pnl_curve,
)
from chart_pattern_recognition.strategy.contracts import ExitKind, StrategyTrade


def _trade(
    *,
    direction: int,
    entry_index: int,
    exit_index: int,
    entry_price: float,
    exit_price: float,
    gross: float,
) -> StrategyTrade:
    return StrategyTrade(
        symbol="TESTUSDT",
        market=Market.SPOT,
        direction=direction,
        entry_index=entry_index,
        exit_index=exit_index,
        entry_time=entry_index * 300,
        exit_time=exit_index * 300,
        entry_price=entry_price,
        exit_price=exit_price,
        bars=exit_index - entry_index,
        gross=gross,
        net=gross,
        notional=1.0,
        mfe=gross,
        mae=0.0,
        risk=None,
        r_gross=None,
        r_net=None,
        exit_kind=ExitKind.SIGNAL,
    )


def test_short_curve_marks_to_market_and_freezes_at_exit() -> None:
    close = np.asarray([100.0, 95.0, 90.0, 80.0], dtype=np.float64)
    trade = _trade(
        direction=-1,
        entry_index=0,
        exit_index=2,
        entry_price=100.0,
        exit_price=90.0,
        gross=0.10,
    )

    curve = symbol_pnl_curve(close, [trade])

    assert curve.tolist() == [0.0, 5.0, 10.0, 10.0]


def test_long_curve_is_mirrored() -> None:
    close = np.asarray([100.0, 102.0, 104.0, 101.0], dtype=np.float64)
    trade = _trade(
        direction=1,
        entry_index=0,
        exit_index=2,
        entry_price=100.0,
        exit_price=104.0,
        gross=0.04,
    )

    curve = symbol_pnl_curve(close, [trade])

    assert curve.tolist() == [0.0, 2.0, 4.0, 4.0]


def test_trade_entered_on_the_last_bar_contributes_zero() -> None:
    close = np.asarray([100.0, 99.0], dtype=np.float64)
    trade = _trade(
        direction=-1,
        entry_index=1,
        exit_index=1,
        entry_price=99.0,
        exit_price=99.0,
        gross=0.0,
    )

    assert symbol_pnl_curve(close, [trade]).tolist() == [0.0, 0.0]


def test_drawdown_is_measured_against_running_peak_of_equity() -> None:
    curve = np.asarray([0.0, 10.0, -30.0, 20.0], dtype=np.float64)

    assert drawdown(curve) == -40.0


def test_cycles_group_by_direction_and_exit_bar_in_entry_order() -> None:
    first = _trade(
        direction=-1,
        entry_index=1,
        exit_index=5,
        entry_price=101.0,
        exit_price=95.0,
        gross=0.05,
    )
    second = _trade(
        direction=-1,
        entry_index=3,
        exit_index=5,
        entry_price=99.0,
        exit_price=95.0,
        gross=0.04,
    )
    other = _trade(
        direction=1,
        entry_index=6,
        exit_index=9,
        entry_price=95.0,
        exit_price=97.0,
        gross=0.02,
    )

    cycles = build_cycles("TESTUSDT", [second, other, first])

    assert len(cycles) == 2
    assert [trade.entry_index for trade in cycles[0].layers] == [1, 3]
    assert cycles[0].layer_count == 2
    assert cycles[1].direction == 1
