"""L4.10 逐根回放·持仓视图：手动/策略两种模式、U 换算、跨根推进、估值口径。

`ReplayTrader` 只是 `BacktestStepper` 外面的一层薄壳：撮合、止损止盈、反向翻转全部
沿用引擎规则；这里只验证「模式约束」「U 换算」「推进/只读」「最后一根未收盘不可交易」。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.replay import ReplayFill, ReplayMode, ReplayTrader
from chart_pattern_recognition.strategy.contracts import (
    CloseAll,
    ExitKind,
    ManualAction,
    OpenLong,
    OpenShort,
    SetStop,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_INSTRUMENT = Instrument(Market.SPOT, "TESTUSDT")
_EPOCH = 1_700_000_000


def _frame(closes: Sequence[float], *, lows: Sequence[float] | None = None) -> pd.DataFrame:
    close = np.asarray(closes, dtype=np.float64)
    low = close - 1.0 if lows is None else np.asarray(lows, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": _EPOCH + np.arange(close.size, dtype=np.int64) * 300,
            "open": close,
            "high": close + 1.0,
            "low": low,
            "close": close,
            "volume": np.full(close.size, 10.0),
        }
    )


def _oscillating_frame(length: int = 400) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    return pd.DataFrame(
        {
            "time": _EPOCH + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _manual(frame: pd.DataFrame, *, unit_notional: float = 1.0) -> ReplayTrader:
    return ReplayTrader(
        frame,
        _INSTRUMENT,
        mode=ReplayMode.MANUAL,
        length=len(frame),
        unit_notional=unit_notional,
    )


def _strategy(frame: pd.DataFrame, strategy_id: str = "alpha_breakout_flip") -> ReplayTrader:
    strategy = get_strategy(strategy_id)
    return ReplayTrader(
        frame,
        _INSTRUMENT,
        mode=ReplayMode.STRATEGY,
        length=len(frame),
        strategy=strategy,
        params=resolve_params(strategy, {}),
    )


# ---- 手动模式 ----


def test_manual_open_is_valued_at_close_in_u() -> None:
    trader = _manual(_frame([100.0, 101.0, 102.0]))

    opened = trader.step([OpenLong(notional=1000.0)])
    held = trader.step()

    position = opened.positions[0]
    assert opened.index == 0
    assert (position.direction, position.entry_index, position.entry_price) == (1, 0, 100.0)
    assert position.notional == pytest.approx(1000.0)
    assert position.pnl == pytest.approx(-1.4), "开仓当根只付往返成本：1000 × -0.0014"
    assert len(opened.opened) == 1 and opened.opened[0].pnl == pytest.approx(-1.4)
    assert opened.closed == ()
    assert opened.equity == pytest.approx(opened.realized + opened.unrealized)

    held_position = held.positions[0]
    assert held.index == 1
    assert held_position.pnl == pytest.approx(1000.0 * (0.01 - 0.0014)), "按当根收盘估值并扣成本"
    assert held.realized == 0.0
    assert held.unrealized == pytest.approx(held_position.pnl)
    assert held.opened == (), "没有新动作就没有新开仓"


def test_manual_close_realizes_pnl_with_manual_exit_kind() -> None:
    trader = _manual(_frame([100.0, 101.0, 103.0]))
    trader.step([OpenLong(notional=1000.0)])
    trader.step()

    closed = trader.step([CloseAll()])

    assert closed.positions == ()
    assert closed.realized == pytest.approx(1000.0 * (0.03 - 0.0014))
    assert closed.unrealized == 0.0
    assert closed.equity == pytest.approx(closed.realized)
    assert len(closed.closed) == 1
    fill = closed.closed[0]
    assert (fill.direction, fill.entry_index, fill.exit_index) == (1, 0, 2)
    assert (fill.entry_price, fill.exit_price) == (100.0, 103.0)
    assert fill.pnl == pytest.approx(closed.realized)
    assert fill.exit_kind is ExitKind.MANUAL


def test_short_position_mirrors_signs() -> None:
    trader = _manual(_frame([100.0, 99.0]))

    opened = trader.step([OpenShort(notional=500.0)])
    held = trader.step()

    assert opened.positions[0].direction == -1
    assert held.positions[0].pnl == pytest.approx(500.0 * (0.01 - 0.0014))


def test_stop_triggers_intraday_while_stepping_over_bars() -> None:
    frame = _frame([100.0, 100.5, 100.2, 99.8, 99.5], lows=[99.0, 99.5, 99.0, 99.4, 98.5])
    trader = _manual(frame)
    trader.step([OpenLong(notional=1000.0, stop=99.1)])

    crossed = trader.step_to(4)

    assert crossed.positions == ()
    assert crossed.index == 4
    assert [fill.exit_index for fill in crossed.closed] == [2], "第 2 根 low=99.0 盘中触发"
    assert crossed.closed[0].exit_kind is ExitKind.STOP
    assert crossed.closed[0].exit_price == pytest.approx(99.1), "止损按挂单价成交"
    assert crossed.realized == pytest.approx(1000.0 * (-0.009 - 0.0014))


def test_set_stop_is_reflected_in_position() -> None:
    trader = _manual(_frame([100.0, 101.0, 102.0]))
    trader.step([OpenLong(notional=1000.0, stop=99.0, target=110.0)])
    assert trader.account().positions[0].stop == pytest.approx(99.0)

    moved = trader.step([SetStop(100.0)])

    assert moved.positions[0].stop == pytest.approx(100.0)
    assert moved.positions[0].target == pytest.approx(110.0)


def test_account_before_first_step_is_zero() -> None:
    account = _manual(_frame([100.0, 101.0])).account()

    assert account.index == -1
    assert (account.realized, account.unrealized, account.equity) == (0.0, 0.0, 0.0)
    assert account.positions == () and account.opened == () and account.closed == ()


def test_account_does_not_advance() -> None:
    trader = _manual(_frame([100.0, 101.0, 102.0]))
    trader.step([OpenLong(notional=1000.0)])

    first = trader.account()
    second = trader.account()

    assert first.index == second.index == 0
    assert first == second


def test_invalid_manual_action_does_not_consume_the_bar() -> None:
    trader = _manual(_frame([100.0, 101.0, 102.0]))

    with pytest.raises(ValueError, match="多头止损必须在当前价下方"):
        trader.step([OpenLong(notional=1000.0, stop=101.0)])

    assert trader.account().index == -1
    assert trader.step([OpenLong(notional=1000.0)]).index == 0


def test_last_unsettled_bar_is_not_tradable() -> None:
    frame = _frame([100.0, 101.0, 102.0])
    trader = ReplayTrader(frame, _INSTRUMENT, mode=ReplayMode.MANUAL, length=2)

    trader.step_to(1)

    assert trader.finished
    with pytest.raises(RuntimeError, match="不能再前进"):
        trader.step()


# ---- 模式约束 ----


def test_manual_mode_rejects_strategy_argument() -> None:
    with pytest.raises(ValueError, match="手动模式"):
        ReplayTrader(
            _frame([100.0, 101.0]),
            _INSTRUMENT,
            mode=ReplayMode.MANUAL,
            length=2,
            strategy=get_strategy("alpha_breakout_flip"),
        )


def test_strategy_mode_requires_strategy() -> None:
    with pytest.raises(ValueError, match="策略模式"):
        ReplayTrader(_frame([100.0, 101.0]), _INSTRUMENT, mode=ReplayMode.STRATEGY, length=2)


def test_strategy_mode_rejects_manual_actions() -> None:
    trader = _strategy(_oscillating_frame(60))
    actions: list[ManualAction] = [OpenLong(notional=1000.0)]

    with pytest.raises(ValueError, match="策略模式"):
        trader.step(actions)
    assert trader.account().index == -1


@pytest.mark.parametrize("length", [0, -1, 11])
def test_length_must_be_within_frame(length: int) -> None:
    with pytest.raises(ValueError, match="length"):
        ReplayTrader(_frame([100.0] * 10), _INSTRUMENT, mode=ReplayMode.MANUAL, length=length)


def test_unit_notional_must_be_positive() -> None:
    with pytest.raises(ValueError, match="unit_notional"):
        _manual(_frame([100.0, 101.0]), unit_notional=0.0)


# ---- 策略模式 ----


def test_strategy_mode_matches_run_backtest_trade_by_trade() -> None:
    frame = _oscillating_frame(400)
    strategy = get_strategy("alpha_breakout_flip")
    params = resolve_params(strategy, {})
    trader = ReplayTrader(
        frame,
        _INSTRUMENT,
        mode=ReplayMode.STRATEGY,
        length=399,
        strategy=strategy,
        params=params,
        unit_notional=10_000.0,
    )

    fills: list[ReplayFill] = []
    while not trader.finished:
        fills.extend(trader.step().closed)
    final = trader.account()

    expected = run_backtest(frame.iloc[:399], strategy.signals(frame.iloc[:399], params), _INSTRUMENT)
    assert len(fills) == len(expected.trades), "成交笔数应与整段回测一致"
    for fill, trade in zip(fills, expected.trades, strict=True):
        assert (fill.direction, fill.entry_index, fill.exit_index) == (
            trade.direction,
            trade.entry_index,
            trade.exit_index,
        )
        assert fill.pnl == pytest.approx(trade.pnl * 10_000.0), "U = 单位名义盈亏 × unit_notional"
        assert fill.exit_kind is trade.exit_kind
    assert final.realized == pytest.approx(sum(trade.pnl for trade in expected.trades) * 10_000.0)
    assert len(final.positions) == len(expected.open_positions)


def test_step_to_reports_every_fill_in_the_range() -> None:
    frame = _oscillating_frame(400)
    stepwise = _strategy(frame)
    jumped = _strategy(frame)

    fills: list[ReplayFill] = []
    while not stepwise.finished:
        fills.extend(stepwise.step().closed)
    crossed = jumped.step_to(398)

    assert len(crossed.closed) == len(fills)
    assert crossed.realized == pytest.approx(stepwise.account().realized)
    assert crossed == jumped.account()


def test_strategy_signals_have_no_lookahead() -> None:
    strategy = get_strategy("alpha_breakout_flip")
    frame = _oscillating_frame(400)
    full = strategy.signals(frame, resolve_params(strategy, {}))

    for cut in (150, 300):
        truncated = strategy.signals(frame.iloc[: cut + 1], resolve_params(strategy, {}))
        for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
            assert np.array_equal(
                getattr(full, name)[: cut + 1], getattr(truncated, name)
            ), f"{name} 在截断到 {cut} 时与整段不一致（前视）"
