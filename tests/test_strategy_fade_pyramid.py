"""AlphaTrend 逆势金字塔：契约、引擎与策略信号。

用户口径
--------
- AlphaTrend 多信号做空、空信号做多（逆势 fade）。
- 每层 100U；只在价格更不利时加仓（空更高、多更低）。
- 每层 +1% 盘中止盈，只平该层；没有单层止损。
- 本轮已实现 + 在场合计扣成本净盈亏收盘 <= -10U 时全部平仓。
- 最多 10 层；反向信号忽略；全部层离场后下一次信号重新开首层。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_fade_pyramid import (
    AlphaFadePyramid,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    FrameEnd,
    LayerPriceMode,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_SPOT = Instrument(Market.SPOT, "TESTUSDT")
_NO_COST = CostModel(fee=0.0, slippage=0.0)


def _frame(
    closes: list[float],
    *,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> pd.DataFrame:
    close = np.array(closes, dtype=np.float64)
    high = np.array(highs if highs is not None else closes, dtype=np.float64)
    low = np.array(lows if lows is not None else closes, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(len(close), dtype=np.int64) * 300,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


def _signals(
    n: int,
    *,
    pyramid: PyramidPlan,
    long: list[int] | None = None,
    short: list[int] | None = None,
    frame_end: FrameEnd = FrameEnd.DROP,
) -> SignalFrame:
    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    if long is not None:
        entry_long[np.array(long, dtype=np.int64)] = True
    if short is not None:
        entry_short[np.array(short, dtype=np.int64)] = True
    zeros = np.zeros(n, dtype=np.bool_)
    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        pyramid=pyramid,
        position=PositionPolicy.INDEPENDENT,
        frame_end=frame_end,
    )


def _plan(
    *,
    notional: float = 100.0,
    max_layers: int = 10,
    take_profit_pct: float | None = 0.01,
    max_loss_net: float | None = 10.0,
) -> PyramidPlan:
    return PyramidPlan(
        first_notional=notional,
        add_notional=notional,
        max_layers=max_layers,
        price_mode=LayerPriceMode.WORSE,
        stop_pct=None,
        take_profit_pct=take_profit_pct,
        target_net=None,
        max_loss_net=max_loss_net,
    )


# ---------------------------------------------------------------------------
# 引擎：100U 层、更不利价加仓、层止盈、无单层止损、组合止损、周期重置
# ---------------------------------------------------------------------------


def test_short_layers_are_100u_and_only_add_at_higher_prices() -> None:
    frame = _frame([100.0, 100.0, 100.0, 101.0, 100.5, 102.0])
    signals = _signals(
        6,
        short=[2, 3, 4, 5],
        pyramid=_plan(take_profit_pct=0.5, max_loss_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.notional for trade in trades] == [100.0, 100.0, 100.0]
    assert [trade.entry_price for trade in trades] == [100.0, 101.0, 102.0], (
        "空头只应在更高价加仓；100.5 比上一层 101 更有利，应忽略"
    )


def test_long_layers_only_add_at_lower_prices() -> None:
    frame = _frame([100.0, 100.0, 100.0, 99.0, 99.5, 98.0])
    signals = _signals(
        6,
        long=[2, 3, 4, 5],
        pyramid=_plan(take_profit_pct=0.5, max_loss_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.notional for trade in trades] == [100.0, 100.0, 100.0]
    assert [trade.entry_price for trade in trades] == [100.0, 99.0, 98.0], (
        "多头只应在更低价加仓；99.5 比上一层 99 更有利，应忽略"
    )


def test_layer_take_profit_closes_only_that_layer() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 101.0, 99.5],
        highs=[100.0, 100.0, 100.0, 101.0, 101.0],
        lows=[100.0, 100.0, 100.0, 101.0, 99.5],
    )
    signals = _signals(5, short=[2, 3], pyramid=_plan())

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1, "只有触及 +1% 的那一层应止盈"
    closed = outcome.trades[0]
    assert closed.exit_kind is ExitKind.TARGET
    assert closed.entry_price == 101.0
    assert closed.exit_price == pytest.approx(99.99)
    assert closed.notional == 100.0

    assert len(outcome.open_positions) == 1, "首层空单应继续持有"
    assert outcome.open_positions[0].entry_price == 100.0


def test_no_single_layer_stop_until_basket_loss() -> None:
    frame = _frame([100.0, 100.0, 100.0, 105.0, 110.5])
    signals = _signals(5, short=[2], pyramid=_plan(take_profit_pct=0.5))

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    stopped = outcome.trades[0]
    assert stopped.exit_kind is ExitKind.STOP, "单层无止损，应等到组合 -10U 才全平"
    assert stopped.exit_price == 110.5, "组合止损按触发当根收盘价成交"
    assert outcome.open_positions == ()


def test_basket_loss_counts_realized_profit_and_costs() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 101.0, 99.5, 110.9],
        highs=[100.0, 100.0, 100.0, 101.0, 101.0, 110.9],
        lows=[100.0, 100.0, 100.0, 101.0, 99.5, 110.9],
    )
    signals = _signals(
        6,
        short=[2, 3],
        pyramid=_plan(max_loss_net=10.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    free = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades
    paid = run_backtest(frame, signals, _SPOT, cost=CostModel()).trades

    free_last = free[-1]
    paid_last = paid[-1]
    assert free_last.exit_kind is ExitKind.OPEN, (
        "零成本下 +1U 已实现利润抵掉 -10.9U 浮亏后为 -9.9U，不应触发 -10U 止损"
    )
    assert paid_last.exit_kind is ExitKind.STOP, (
        "扣 14bp 往返成本后合计约 -10.18U，应触发组合止损"
    )
    assert paid_last.exit_price == 110.9


def test_layers_are_capped_at_ten() -> None:
    closes = [100.0 + index for index in range(12)]
    frame = _frame(closes)
    signals = _signals(
        12,
        short=list(range(12)),
        pyramid=_plan(take_profit_pct=0.5, max_loss_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 10, "超过 max_layers 的同向信号必须忽略"
    assert [trade.entry_price for trade in trades] == [
        100.0,
        101.0,
        102.0,
        103.0,
        104.0,
        105.0,
        106.0,
        107.0,
        108.0,
        109.0,
    ]


def test_cycle_resets_after_all_layers_take_profit() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 101.0, 98.5, 100.5],
        highs=[100.0, 100.0, 100.0, 101.0, 99.0, 100.5],
        lows=[100.0, 100.0, 100.0, 101.0, 98.5, 100.5],
    )
    signals = _signals(
        6,
        short=[2, 3, 5],
        pyramid=_plan(),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.entry_price for trade in trades] == [100.0, 101.0, 100.5], (
        "两层全部止盈后本轮结束，下一信号即使价格更有利也应重新开首层"
    )
    assert [trade.exit_kind for trade in trades[:2]] == [
        ExitKind.TARGET,
        ExitKind.TARGET,
    ]
    assert trades[-1].exit_kind is ExitKind.OPEN


def test_reverse_signal_is_ignored_while_basket_is_open() -> None:
    frame = _frame([100.0, 100.0, 100.0, 101.0])
    signals = _signals(
        4,
        short=[2],
        long=[3],
        pyramid=_plan(take_profit_pct=0.5, max_loss_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1, "反向信号既不能开新仓，也不能平掉已有空单"
    assert trades[0].direction == -1
    assert trades[0].entry_price == 100.0


# ---------------------------------------------------------------------------
# 策略信号与注册表
# ---------------------------------------------------------------------------


def _oscillating_frame(length: int = 400) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def test_strategy_is_registered_and_inverts_breakout_direction() -> None:
    strategy = get_strategy("alpha_fade_pyramid")
    assert isinstance(strategy, AlphaFadePyramid)

    frame = _oscillating_frame()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    out = alpha_trend_indicator(frame)
    breakout = out["is_breakout"].to_numpy(dtype=np.bool_)
    trend = out["trend"].to_numpy(dtype=np.int64)

    assert signals.pyramid == _plan()
    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.MARK_OPEN
    np.testing.assert_array_equal(signals.entry_long, breakout & (trend < 0))
    np.testing.assert_array_equal(signals.entry_short, breakout & (trend > 0))
    assert signals.entry_long.any() and signals.entry_short.any(), (
        "合成震荡行情应同时产生多空逆势信号"
    )


def test_strategy_signals_do_not_look_ahead() -> None:
    strategy = get_strategy("alpha_fade_pyramid")
    params = resolve_params(strategy, {})
    frame = _oscillating_frame()
    full = strategy.signals(frame, params)
    cut = 250
    truncated = strategy.signals(frame.iloc[:cut].reset_index(drop=True), params)

    np.testing.assert_array_equal(truncated.entry_long, full.entry_long[:cut])
    np.testing.assert_array_equal(truncated.entry_short, full.entry_short[:cut])


def test_strategy_default_params_match_user_rule() -> None:
    strategy = get_strategy("alpha_fade_pyramid")
    params = resolve_params(strategy, {})

    assert params["layer_notional"] == 100.0
    assert params["max_layers"] == 10.0
    assert params["take_profit_pct"] == 0.01
    assert params["stop_loss_net"] == 10.0
    assert params["atr_period"] == 8.0
    assert params["atr_multiple"] == 1.0


def test_strategy_and_engine_produce_100u_layers_without_reverse_exits() -> None:
    strategy = get_strategy("alpha_fade_pyramid")
    frame = _oscillating_frame(600)
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert outcome.trades, "合成震荡行情应产生逆势加仓成交"
    assert {trade.notional for trade in outcome.trades} == {100.0}
    assert all(
        trade.exit_kind in {ExitKind.TARGET, ExitKind.STOP, ExitKind.OPEN}
        for trade in outcome.trades
    ), "反向信号不应产生 SIGNAL/REVERSE 出场"
