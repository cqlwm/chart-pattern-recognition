"""AlphaTrend 顺势金字塔：契约、引擎与策略信号。

用户口径
--------
- 首层 10U、后续每层 100U，单轮最多 10 层。
- 只在更有利价格加仓（多更高、空更低）。
- 每层独立 1% 价格止损，盘中触及只平该层。
- 本轮已实现 + 在场合计扣成本净盈亏收盘 ≥10U 时全平。
- 反向信号忽略；全部层止损后，下一次信号重新按首层名义开仓。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_trend_pyramid import (
    AlphaTrendPyramid,
)
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
    LayerPriceMode,
    LayerSlotMode,
    LimitFills,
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
    first_notional: float = 10.0,
    add_notional: float = 100.0,
    max_layers: int = 10,
    slot_mode: LayerSlotMode = LayerSlotMode.TOTAL,
    price_mode: LayerPriceMode = LayerPriceMode.BETTER,
    stop_pct: float | None = 0.01,
    take_profit_pct: float | None = None,
    target_net: float | None = 10.0,
    max_loss_net: float | None = None,
) -> PyramidPlan:
    return PyramidPlan(
        first_notional=first_notional,
        add_notional=add_notional,
        max_layers=max_layers,
        slot_mode=slot_mode,
        price_mode=price_mode,
        stop_pct=stop_pct,
        take_profit_pct=take_profit_pct,
        target_net=target_net,
        max_loss_net=max_loss_net,
    )


# ---------------------------------------------------------------------------
# 引擎：首层/加仓名义、更优价、逐层止损、组合止盈、周期重置
# ---------------------------------------------------------------------------


def test_short_pyramid_uses_first_then_add_notional_and_skips_worse_price() -> None:
    frame = _frame([100.0, 100.0, 100.0, 99.0, 100.9, 98.0])
    signals = _signals(
        6,
        short=[2, 3, 4, 5],
        pyramid=_plan(stop_pct=0.5, target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.notional for trade in trades] == [10.0, 100.0, 100.0], (
        f"首层应为 10U、后续每层 100U，实际 {[t.notional for t in trades]}"
    )
    assert [trade.entry_price for trade in trades] == [100.0, 99.0, 98.0], (
        "更高的空头信号应被忽略，不能加仓"
    )


def test_long_pyramid_only_adds_at_higher_prices() -> None:
    frame = _frame([100.0, 100.0, 100.0, 101.0, 100.1, 102.0])
    signals = _signals(
        6,
        long=[2, 3, 4, 5],
        pyramid=_plan(stop_pct=0.5, target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.notional for trade in trades] == [10.0, 100.0, 100.0]
    assert [trade.entry_price for trade in trades] == [100.0, 101.0, 102.0]


def test_layer_stop_closes_only_the_touched_layer() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 99.0, 100.5],
        highs=[100.0, 100.0, 100.0, 99.0, 100.5],
        lows=[100.0, 100.0, 100.0, 99.0, 98.0],
    )
    signals = _signals(5, short=[2, 3], pyramid=_plan(target_net=1_000_000.0))

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1, "只有被 1% 止损触及的那一层应平仓"
    stopped = outcome.trades[0]
    assert stopped.exit_kind is ExitKind.STOP
    assert stopped.entry_price == 99.0
    assert stopped.exit_price == pytest.approx(99.99)
    assert stopped.notional == 100.0

    assert len(outcome.open_positions) == 1, "首层 100 的空单应继续持有"
    assert outcome.open_positions[0].entry_price == 100.0


def test_layer_take_profit_closes_only_that_layer() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 99.0, 89.5],
        highs=[100.0, 100.0, 100.0, 99.0, 99.5],
        lows=[100.0, 100.0, 100.0, 99.0, 89.5],
    )
    signals = _signals(
        5,
        short=[2, 3],
        pyramid=_plan(take_profit_pct=0.10, target_net=1_000_000.0),
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1, "只有触及 +10% 的那一层应止盈"
    closed = outcome.trades[0]
    assert closed.exit_kind is ExitKind.TARGET
    assert closed.entry_price == 100.0
    assert closed.exit_price == pytest.approx(90.0)
    assert closed.notional == 10.0

    assert len(outcome.open_positions) == 1, "更低价加仓的 100U 空单应继续持有"
    assert outcome.open_positions[0].entry_price == 99.0


def test_stop_takes_priority_when_both_touched_on_same_bar() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 100.0],
        highs=[100.0, 100.0, 100.0, 101.0],
        lows=[100.0, 100.0, 100.0, 89.0],
    )
    signals = _signals(
        4,
        short=[2],
        pyramid=_plan(take_profit_pct=0.10, target_net=1_000_000.0),
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    stopped = outcome.trades[0]
    assert stopped.exit_kind is ExitKind.STOP, "同根双触时止损必须优先"
    assert stopped.exit_price == pytest.approx(101.0)


@pytest.mark.parametrize(
    ("slot_mode", "expected_entries"),
    [
        (LayerSlotMode.TOTAL, [99.0, 100.0]),
        (LayerSlotMode.CONCURRENT, [98.0, 99.0, 100.0]),
    ],
)
def test_take_profit_frees_slot_only_in_concurrent_mode(
    slot_mode: LayerSlotMode,
    expected_entries: list[float],
) -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 99.0, 89.5, 98.0],
        highs=[100.0, 100.0, 100.0, 99.0, 99.5, 98.0],
        lows=[100.0, 100.0, 100.0, 99.0, 89.5, 98.0],
    )
    signals = _signals(
        6,
        short=[2, 3, 5],
        pyramid=_plan(
            max_layers=2,
            slot_mode=slot_mode,
            stop_pct=0.05,
            take_profit_pct=0.10,
            target_net=1_000_000.0,
        ),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert sorted(trade.entry_price for trade in trades) == expected_entries, (
        "total 模式下止盈不释放名额；concurrent 模式下离场后应允许再开一层"
    )


def test_basket_target_counts_stopped_losses_and_closes_all_at_close() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 99.0, 98.0, 99.5, 88.5],
        highs=[100.0, 100.0, 100.0, 99.0, 98.0, 99.5, 88.5],
        lows=[100.0, 100.0, 100.0, 99.0, 98.0, 98.0, 88.5],
    )
    signals = _signals(7, short=[2, 3, 4], pyramid=_plan(target_net=10.0))

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    by_entry = {(trade.entry_price, trade.notional): trade for trade in trades}
    stopped = by_entry[(98.0, 100.0)]
    assert stopped.exit_kind is ExitKind.STOP
    assert stopped.exit_price == pytest.approx(98.98)

    targets = [trade for trade in trades if trade.exit_kind is ExitKind.TARGET]
    assert {trade.entry_price for trade in targets} == {100.0, 99.0}, (
        "组合止盈应平掉本轮剩余的全部层"
    )
    assert all(trade.exit_price == 88.5 for trade in targets), (
        "组合止盈按收盘价确认，不按理论目标价成交"
    )


def test_reverse_signal_is_ignored_while_basket_is_open() -> None:
    frame = _frame([100.0, 100.0, 100.0, 100.5, 99.0])
    signals = _signals(
        5,
        short=[2],
        long=[3],
        pyramid=_plan(stop_pct=0.5, target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1, "反向信号既不能开新仓，也不能平掉已有空单"
    assert trades[0].direction == -1
    assert trades[0].entry_price == 100.0


def test_layers_are_capped_per_cycle() -> None:
    closes = [100.0 - index for index in range(12)]
    frame = _frame(closes)
    signals = _signals(
        12,
        short=list(range(12)),
        pyramid=_plan(max_layers=3, stop_pct=0.5, target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 3, "超过 max_layers 的同向信号必须忽略"
    assert [trade.notional for trade in trades] == [10.0, 100.0, 100.0]


def test_new_signal_after_all_layers_stopped_uses_first_notional_again() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 99.0, 102.0, 98.0],
        highs=[100.0, 100.0, 100.0, 99.0, 102.0, 98.0],
        lows=[100.0, 100.0, 100.0, 99.0, 98.0, 98.0],
    )
    signals = _signals(
        6,
        short=[2, 3, 5],
        pyramid=_plan(target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert [trade.notional for trade in trades] == [10.0, 100.0, 10.0], (
        "全部层止损后本轮结束，下一次信号应重新按首层 10U 开仓"
    )
    assert [trade.entry_price for trade in trades] == [100.0, 99.0, 98.0]


def test_basket_target_uses_net_pnl_after_costs() -> None:
    frame = _frame([100.0, 89.9, 89.85])
    signals = _signals(
        3,
        short=[0],
        pyramid=_plan(first_notional=100.0, max_layers=1, stop_pct=0.5),
        frame_end=FrameEnd.MARK_OPEN,
    )

    free = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades
    paid = run_backtest(frame, signals, _SPOT, cost=CostModel()).trades

    assert free[0].exit_kind is ExitKind.TARGET
    assert free[0].exit_index == 1, "零成本下 10.1U 毛利润应立即触发 10U 止盈"
    assert paid[0].exit_kind is ExitKind.TARGET
    assert paid[0].exit_index == 2, "扣 14bp 往返成本后，应推迟到 10.01U 净利才触发"


def test_trade_pnl_scales_with_notional() -> None:
    frame = _frame([100.0, 99.0])
    signals = _signals(
        2,
        short=[0],
        pyramid=_plan(first_notional=100.0, stop_pct=0.5, target_net=1_000_000.0),
        frame_end=FrameEnd.MARK_OPEN,
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.notional == 100.0
    assert trade.pnl == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------


def test_pyramid_plan_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="first_notional"):
        _plan(first_notional=0.0)
    with pytest.raises(ValueError, match="add_notional"):
        _plan(add_notional=0.0)
    with pytest.raises(ValueError, match="max_layers"):
        _plan(max_layers=0)
    with pytest.raises(ValueError, match="stop_pct"):
        _plan(stop_pct=0.0)
    with pytest.raises(ValueError, match="stop_pct"):
        _plan(stop_pct=1.0)
    with pytest.raises(ValueError, match="take_profit_pct"):
        _plan(take_profit_pct=0.0)
    with pytest.raises(ValueError, match="take_profit_pct"):
        _plan(take_profit_pct=1.0)
    with pytest.raises(ValueError, match="target_net"):
        _plan(target_net=0.0)
    with pytest.raises(ValueError, match="max_loss_net"):
        _plan(max_loss_net=0.0)


def test_signal_frame_rejects_pyramid_with_other_execution_controls() -> None:
    n = 3
    zeros = np.zeros(n, dtype=np.bool_)
    limits = LimitFills(
        long=np.zeros(n, dtype=np.bool_),
        short=np.zeros(n, dtype=np.bool_),
        long_price=np.full(n, np.nan, dtype=np.float64),
        short_price=np.full(n, np.nan, dtype=np.float64),
    )
    base = SignalFrame(
        entry_long=zeros.copy(),
        entry_short=zeros.copy(),
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        position=PositionPolicy.INDEPENDENT,
        pyramid=_plan(),
    )

    with pytest.raises(ValueError, match="barriers"):
        replace(base, barriers=Barriers.empty(n))
    with pytest.raises(ValueError, match="limits"):
        replace(base, limits=limits)
    with pytest.raises(ValueError, match="cooldown"):
        replace(base, cooldown_bars=1)
    with pytest.raises(ValueError, match="independent"):
        replace(base, position=PositionPolicy.SINGLE)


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


def test_strategy_is_registered_and_emits_trend_following_breakouts() -> None:
    strategy = get_strategy("alpha_trend_pyramid")
    assert isinstance(strategy, AlphaTrendPyramid)

    frame = _oscillating_frame()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    out = alpha_trend_indicator(frame)
    breakout = out["is_breakout"].to_numpy(dtype=np.bool_)
    trend = out["trend"].to_numpy(dtype=np.int64)

    assert signals.pyramid == _plan(
        take_profit_pct=0.10, slot_mode=LayerSlotMode.CONCURRENT
    )
    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.MARK_OPEN
    np.testing.assert_array_equal(signals.entry_long, breakout & (trend > 0))
    np.testing.assert_array_equal(signals.entry_short, breakout & (trend < 0))
    assert signals.entry_long.any() and signals.entry_short.any(), (
        "合成震荡行情应同时产生多空突破信号"
    )


def test_strategy_signals_do_not_look_ahead() -> None:
    strategy = get_strategy("alpha_trend_pyramid")
    params = resolve_params(strategy, {})
    frame = _oscillating_frame()
    full = strategy.signals(frame, params)
    cut = 250
    truncated = strategy.signals(frame.iloc[:cut].reset_index(drop=True), params)

    np.testing.assert_array_equal(truncated.entry_long, full.entry_long[:cut])
    np.testing.assert_array_equal(truncated.entry_short, full.entry_short[:cut])


def test_strategy_default_params_match_user_rule() -> None:
    strategy = get_strategy("alpha_trend_pyramid")
    params = resolve_params(strategy, {})

    assert params["first_notional"] == 10.0
    assert params["add_notional"] == 100.0
    assert params["max_layers"] == 10.0
    assert params["stop_pct"] == 0.01
    assert params["take_profit_pct"] == 0.10
    assert params["target_net"] == 10.0
    assert params["better_price_only"] == 1.0


def test_strategy_and_engine_produce_first_and_add_notional_layers() -> None:
    strategy = get_strategy("alpha_trend_pyramid")
    frame = _oscillating_frame(600)
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert outcome.trades, "合成震荡行情应产生逐层加仓成交"
    assert {trade.notional for trade in outcome.trades} <= {10.0, 100.0}
    assert all(
        trade.exit_kind in {ExitKind.STOP, ExitKind.TARGET, ExitKind.OPEN}
        for trade in outcome.trades
    ), "反向信号不应产生 SIGNAL/REVERSE 出场"
