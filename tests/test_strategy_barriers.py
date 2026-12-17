from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import simulate_barrier
from chart_pattern_recognition.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest

_COST = CostModel(fee=0.0005, slippage=0.0002)
_SPOT = Instrument(Market.SPOT, "BTCUSDT")


def _frame(closes: list[float]) -> pd.DataFrame:
    values = np.array(closes, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(len(values), dtype=np.int64) * 300,
            "open": values,
            "high": values + 0.5,
            "low": values - 0.5,
            "close": values,
            "volume": np.full(len(values), 10.0),
        }
    )


def _signals(
    length: int,
    *,
    entry_long: list[int] | None = None,
    entry_short: list[int] | None = None,
    stops: dict[int, float] | None = None,
    targets: dict[int, float] | None = None,
    deadlines: dict[int, int] | None = None,
    position: PositionPolicy = PositionPolicy.INDEPENDENT,
    frame_end: FrameEnd = FrameEnd.DROP,
) -> SignalFrame:
    zeros = np.zeros(length, dtype=np.bool_)
    long_in = zeros.copy()
    short_in = zeros.copy()
    for index in entry_long or []:
        long_in[index] = True
    for index in entry_short or []:
        short_in[index] = True

    barriers = Barriers.empty(length)
    stop = barriers.stop.copy()
    target = barriers.target.copy()
    deadline = barriers.deadline.copy()
    for index, value in (stops or {}).items():
        stop[index] = value
    for index, value in (targets or {}).items():
        target[index] = value
    for index, value in (deadlines or {}).items():
        deadline[index] = value

    return SignalFrame(
        entry_long=long_in,
        entry_short=short_in,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        barriers=Barriers(stop=stop, target=target, deadline=deadline),
        position=position,
        frame_end=frame_end,
    )


def test_stop_is_checked_before_target_on_the_same_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    frame.loc[2, "high"] = 105.0
    frame.loc[2, "low"] = 95.0
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 96.0},
        targets={1: 104.0},
        deadlines={1: 2},
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP, "同根双触按止损"
    assert trade.exit_price == pytest.approx(96.0)
    assert trade.exit_index == 2


def test_target_exit_marks_target_kind_and_r_multiple() -> None:
    frame = _frame([100.0, 100.0, 104.0])
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 99.0},
        targets={1: 103.0},
        deadlines={1: 2},
    )

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.risk == pytest.approx(1.0)
    assert trade.r_gross == pytest.approx(3.0)
    assert trade.r_net == pytest.approx(3.0)


def test_deadline_exits_at_close_when_no_barrier_is_hit() -> None:
    frame = _frame([100.0, 100.0, 100.5, 101.0])
    signals = _signals(
        len(frame),
        entry_long=[0],
        stops={0: 90.0},
        targets={0: 120.0},
        deadlines={0: 2},
    )

    trade = run_backtest(frame, signals, _SPOT).trades[0]

    assert trade.exit_kind is ExitKind.TIMEOUT
    assert trade.exit_index == 2
    assert trade.exit_price == pytest.approx(100.5)


def test_open_at_frame_end_is_dropped_by_default() -> None:
    frame = _frame([100.0, 100.0, 100.5])
    signals = _signals(len(frame), entry_long=[0], stops={0: 90.0}, targets={0: 120.0})

    assert run_backtest(frame, signals, _SPOT).trades == ()


def test_open_at_frame_end_is_marked_when_policy_says_so() -> None:
    frame = _frame([100.0, 100.0, 100.5])
    signals = _signals(
        len(frame),
        entry_long=[0],
        stops={0: 90.0},
        targets={0: 120.0},
        frame_end=FrameEnd.MARK_OPEN,
    )

    trade = run_backtest(frame, signals, _SPOT).trades[0]

    assert trade.exit_kind is ExitKind.OPEN
    assert trade.exit_index == 2
    assert trade.exit_price == pytest.approx(100.5)


def test_independent_policy_allows_overlapping_positions() -> None:
    frame = _frame([100.0, 100.0, 100.0, 100.0])
    signals = _signals(
        len(frame),
        entry_long=[1, 2],
        stops={1: 90.0, 2: 90.0},
        targets={1: 110.0, 2: 110.0},
        deadlines={1: 3, 2: 3},
    )

    trades = run_backtest(frame, signals, _SPOT).trades

    assert len(trades) == 2, "两笔独立持仓，各自到期"
    assert [t.entry_index for t in trades] == [1, 2]


def test_single_policy_reverses_on_opposite_entry() -> None:
    frame = _frame([100.0, 100.0, 110.0])
    signals = _signals(
        len(frame),
        entry_long=[1],
        entry_short=[2],
        position=PositionPolicy.SINGLE,
    )

    trades = run_backtest(frame, signals, _SPOT).trades

    assert len(trades) == 1, "帧末空头被丢弃，只留下翻转平仓的多头"
    assert trades[0].exit_kind is ExitKind.REVERSE
    assert trades[0].exit_index == 2


def test_stop_on_wrong_side_raises() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    signals = _signals(len(frame), entry_long=[1], stops={1: 101.0})

    with pytest.raises(ValueError, match="止损必须在入场价下方"):
        run_backtest(frame, signals, _SPOT)


def test_engine_matches_legacy_barrier_simulation() -> None:
    """同一触发/止损/目标/200 根上限下，引擎与 analysis/barriers 逐笔一致。"""
    rng = np.random.default_rng(7)
    close = np.cumprod(1.0 + rng.normal(0.0002, 0.004, size=400)) * 100.0
    high = close * 1.0015
    low = close * 0.9985
    frame = pd.DataFrame(
        {
            "time": np.arange(len(close), dtype=np.int64) * 300,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": 10.0,
        }
    )

    compared = 0
    for trigger in (10, 40, 90, 150, 220, 300):
        entry = float(close[trigger])
        stop = entry * 0.98
        target = entry * 1.04
        legacy = simulate_barrier(
            frame,
            trigger_index=trigger,
            direction=1,
            entry=entry,
            stop=stop,
            target=target,
        )
        if legacy.r_net is None:
            continue
        signals = _signals(
            len(frame),
            entry_long=[trigger],
            stops={trigger: stop},
            targets={trigger: target},
            deadlines={trigger: trigger + 200},
        )
        trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

        assert trade.exit_index == legacy.exit_index
        assert trade.exit_price == pytest.approx(legacy.exit_price)
        assert trade.r_net == pytest.approx(legacy.r_net, rel=1e-12, abs=1e-12)
        compared += 1

    assert compared >= 3, "至少要覆盖到几种不同的出场结果"


def test_target_exit_caps_position_mfe_at_target() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    frame.loc[2, "high"] = 110.0
    frame.loc[2, "low"] = 99.0
    signals = _signals(3, entry_long=[1], stops={1: 98.0}, targets={1: 102.0})

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.mfe == pytest.approx(0.10), "行情偏移保留最高 110"
    assert trade.mfe_r == pytest.approx(1.0), "止盈 102 已离场，不能记成 5R"
    assert trade.mae_r == pytest.approx(-0.5), "同根最低 99，风险 2"


def test_stop_exit_caps_position_mae_at_stop() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    frame.loc[2, "high"] = 101.0
    frame.loc[2, "low"] = 90.0
    signals = _signals(3, entry_long=[1], stops={1: 97.0}, targets={1: 110.0})

    trade = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.mae == pytest.approx(-0.10), "行情偏移保留最低 90"
    assert trade.mae_r == pytest.approx(-1.0), "止损 97 已离场，不能记成 -3.33R"
    assert trade.mfe_r == pytest.approx(1.0 / 3.0)
