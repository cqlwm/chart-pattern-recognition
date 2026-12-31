"""逐根推进的回测步进器：与整段回测逐笔一致，并支持回放中的手动动作。

两层门禁：
1. 等价：同一组信号下，`BacktestStepper.step_to(n-1).outcome()` 必须与 `run_backtest`
   完全相同（成交逐笔、帧末持仓逐个），且按任意步长分多次推进结果不变。这是回放里
   "看到的持仓盈亏"与"事后报告"一致的根本保证。
2. 手动动作：开平仓与改止损/止盈都按当根收盘成交，估值口径与策略成交完全相同。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    CloseAll,
    CloseLong,
    CloseShort,
    CostModel,
    ExitKind,
    FrameEnd,
    OpenLong,
    OpenShort,
    SetStop,
    SetTarget,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import BacktestStepper, run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_INSTRUMENT = Instrument(Market.SPOT, "TESTUSDT")
_COST = CostModel(fee=0.001, slippage=0.0)  # round_trip = 0.002，便于手算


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


def _ramp_frame(length: int = 300) -> pd.DataFrame:
    """每根收盘上涨 0.5，高低点距收盘 ±0.2：多单只赚不亏，空单只亏不赚。"""
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 0.5 * index
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 60,
            "open": close,
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close,
            "volume": 100.0,
        }
    )


def _crash_frame(length: int = 300, crash_at: int = 60) -> pd.DataFrame:
    """前段横盘，`crash_at` 根砸穿：low = 85，用于验证止损盘中触发。"""
    index = np.arange(length, dtype=np.float64)
    close = np.where(index < crash_at, 100.0, 90.0)
    low = np.where(index == crash_at, 85.0, close - 0.2)
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 60,
            "open": close,
            "high": close + 0.2,
            "low": low,
            "close": close,
            "volume": 100.0,
        }
    )


def _no_signals(length: int) -> SignalFrame:
    return SignalFrame.empty(length)


_STRATEGIES = ("alpha_breakout_flip", "alpha_ema200_pyramid", "alpha_trend_pyramid")


@pytest.mark.parametrize("strategy_id", _STRATEGIES)
@pytest.mark.parametrize("frame_end", (FrameEnd.DROP, FrameEnd.MARK_OPEN))
def test_stepper_reproduces_run_backtest_exactly(
    strategy_id: str, frame_end: FrameEnd
) -> None:
    frame = _oscillating_frame()
    strategy = get_strategy(strategy_id)
    signals = replace(
        strategy.signals(frame, resolve_params(strategy, {})), frame_end=frame_end
    )

    expected = run_backtest(frame, signals, _INSTRUMENT, cost=_COST)
    stepper = BacktestStepper(frame, signals, _INSTRUMENT, cost=_COST)
    assert not stepper.finished, "尚未推进时不应是完成态"

    stepper.step_to(len(frame) - 1)

    assert stepper.finished, "推进到最后一根后应是完成态"
    got = stepper.outcome()
    assert got.trades == expected.trades, f"{strategy_id}: 逐根推进的成交与整段回测不一致"
    assert got.open_positions == expected.open_positions, (
        f"{strategy_id}: 帧末持仓与整段回测不一致"
    )


def test_stepping_in_arbitrary_chunks_matches_single_pass() -> None:
    frame = _oscillating_frame()
    strategy = get_strategy("alpha_breakout_flip")
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    expected = run_backtest(frame, signals, _INSTRUMENT, cost=_COST)

    stepper = BacktestStepper(frame, signals, _INSTRUMENT, cost=_COST)
    stepper.step_to(0)
    stepper.step_to(0)  # 原地不动
    stepper.step_to(17)
    stepper.step_to(250)
    last = stepper.step_to(len(frame) - 1)
    assert last is not None

    assert last.index == len(frame) - 1
    assert stepper.outcome() == expected


def test_step_result_reports_only_that_bar_and_marks_to_market() -> None:
    frame = _oscillating_frame()
    strategy = get_strategy("alpha_breakout_flip")
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    stepper = BacktestStepper(frame, signals, _INSTRUMENT, cost=_COST)

    equity: list[float] = []
    for _ in range(len(frame)):
        result = stepper.step()
        assert result.index == stepper.cursor
        for position in result.opened:
            assert position.entry_index == result.index, "opened 只能含本根新开的仓"
        for trade in result.closed:
            assert trade.exit_index == result.index, "closed 只能含本根平掉的成交"
        for position in result.open_positions:
            assert position.last_index == result.index, "在场持仓必须按本根收盘估值"
        assert result.equity == pytest.approx(
            result.realized_net + result.unrealized_net
        )
        equity.append(result.equity)

    final = stepper.outcome()
    assert equity[-1] == pytest.approx(
        sum(t.notional * t.net for t in final.trades)
        + sum(p.notional * p.net for p in final.open_positions)
    )


def test_stepper_refuses_to_go_backwards_or_past_the_end() -> None:
    frame = _ramp_frame(50)
    stepper = BacktestStepper(frame, _no_signals(50), _INSTRUMENT, cost=_COST)

    stepper.step_to(10)
    with pytest.raises(ValueError, match="只能前进"):
        stepper.step_to(9)
    with pytest.raises(ValueError, match="越界"):
        stepper.step_to(50)

    stepper.step_to(49)
    with pytest.raises(RuntimeError, match="不能再前进"):
        stepper.step()


def test_manual_open_is_marked_at_that_close() -> None:
    frame = _ramp_frame()
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)

    result = stepper.step(manual=[OpenLong(notional=1000.0)])

    assert len(result.opened) == 1 and len(result.open_positions) == 1
    position = result.open_positions[0]
    assert position.direction == 1 and position.entry_index == 51
    assert position.entry_price == 100.0 + 0.5 * 51
    assert position.last_price == position.entry_price, "开仓根估值等于入场价"
    assert position.net == pytest.approx(-_COST.round_trip), "未实现 = 0 收益 − 往返成本"
    assert result.realized_net == 0.0
    assert result.unrealized_net == pytest.approx(1000.0 * -_COST.round_trip)
    assert result.closed == ()

    later = stepper.step()
    assert later.open_positions[0].net == pytest.approx(
        0.5 / position.entry_price - _COST.round_trip
    ), "下一根按新收盘估值"


def test_manual_close_books_a_trade_at_close() -> None:
    frame = _ramp_frame()
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0)])

    result = stepper.step(manual=[CloseLong()])

    assert result.open_positions == () and result.opened == ()
    assert len(result.closed) == 1
    trade = result.closed[0]
    assert trade.direction == 1 and trade.entry_index == 51 and trade.exit_index == 52
    assert trade.exit_kind is ExitKind.MANUAL
    assert trade.notional == 1000.0
    assert trade.exit_price == 100.0 + 0.5 * 52
    assert trade.net == pytest.approx(0.5 / trade.entry_price - _COST.round_trip)
    assert result.realized_net == pytest.approx(1000.0 * trade.net)
    assert result.unrealized_net == 0.0


def test_manual_stop_is_hit_intrabar_at_the_stop_price() -> None:
    frame = _crash_frame(crash_at=60)
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0, stop=95.0)])
    before_crash = stepper.step_to(59)
    assert before_crash is not None and before_crash.open_positions, "砸穿之前必须仍在场"

    result = stepper.step()

    assert result.open_positions == ()
    trade = result.closed[0]
    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_index == 60 and trade.exit_price == 95.0, "止损按止损价成交，不按收盘"
    assert trade.r_gross == pytest.approx(-1.0), "初始止损决定 R 的分母"


def test_manual_target_is_hit_intrabar_at_the_target_price() -> None:
    frame = _ramp_frame()
    target = 100.0 + 0.5 * 51 + 5.0
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0, target=target)])

    result = stepper.step()
    while result.closed == ():
        result = stepper.step()

    trade = result.closed[0]
    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == target


def test_manual_reverse_closes_the_old_side_first() -> None:
    frame = _ramp_frame()
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0)])
    stepper.step_to(60)

    result = stepper.step(manual=[OpenShort(notional=500.0)])

    assert [t.exit_kind for t in result.closed] == [ExitKind.REVERSE]
    assert [p.direction for p in result.opened] == [-1]
    assert [p.direction for p in result.open_positions] == [-1]


def test_set_stop_and_target_after_entry_and_clearing_them() -> None:
    frame = _crash_frame(crash_at=60)
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0)])

    stepper.step_to(55)
    stepper.step(manual=[SetStop(95.0), SetTarget(130.0)])
    assert stepper.positions()[0].net == pytest.approx(-_COST.round_trip)
    stepper.step(manual=[SetStop(None), SetTarget(None)])
    stepper.step_to(70)

    assert len(stepper.positions()) == 1, "撤销止损后砸穿不应出场"


def test_manual_actions_without_a_position_are_noops() -> None:
    frame = _ramp_frame(20)
    stepper = BacktestStepper(frame, _no_signals(20), _INSTRUMENT, cost=_COST)
    stepper.step_to(5)

    result = stepper.step(manual=[CloseLong(), CloseShort(), CloseAll(), SetStop(1.0)])

    assert result.open_positions == () and result.closed == () and result.opened == ()
    assert result.equity == 0.0


def test_wrong_side_stop_or_target_is_rejected() -> None:
    frame = _ramp_frame()
    stepper = BacktestStepper(frame, _no_signals(len(frame)), _INSTRUMENT, cost=_COST)
    stepper.step_to(50)
    stepper.step(manual=[OpenLong(notional=1000.0)])

    with pytest.raises(ValueError, match="多头止损必须在当前价下方"):
        stepper.step(manual=[SetStop(1e9)])
    with pytest.raises(ValueError, match="多头止盈必须在当前价上方"):
        stepper.step(manual=[SetTarget(1.0)])
    with pytest.raises(ValueError, match="空头止损必须在当前价上方"):
        stepper.step(manual=[OpenShort(notional=1.0, stop=1.0)])


def test_manual_open_rejects_non_positive_notional() -> None:
    with pytest.raises(ValueError, match="名义"):
        OpenLong(notional=0.0)
    with pytest.raises(ValueError, match="名义"):
        OpenShort(notional=-5.0)
