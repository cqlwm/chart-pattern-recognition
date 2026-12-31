"""按可用资金风险比例反推名义（`RiskSizingPlan`）的契约与引擎行为。

风险口径包含往返成本：
- 含成本风险距离 d = |入场价 − 止损价| + 入场价 × round_trip；
- 名义价值 = 可用资金 × risk × 入场价 ÷ d，使触发止损时净亏损恰为可用资金 × risk；
- 设置 `reward_multiple` 时，目标价距离 = reward_multiple × d + 入场价 × round_trip，
  使触发止盈时净利润恰为 reward_multiple × 风险金额；
- 交易 R 口径以 d 为单位，止损为 -1R、止盈为 +reward_multiple R。

可用资金 = 初始资金 + 已实现平仓盈亏，不扣在仓保证金与浮盈亏；可用资金 ≤ 0 时
跳过新入场；同根出场先结算，因此同根新入场能看到当根已实现盈亏。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
    PositionPolicy,
    PyramidPlan,
    RiskSizingPlan,
    SignalFrame,
    TrailingStop,
)
from chart_pattern_recognition.strategy.engine import run_backtest

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_NO_COST = CostModel(fee=0.0, slippage=0.0)
_ROUND_TRIP = 2.0 * (0.0005 + 0.0002)


def _frame(
    closes: list[float],
    *,
    highs: dict[int, float] | None = None,
    lows: dict[int, float] | None = None,
) -> pd.DataFrame:
    values = np.array(closes, dtype=np.float64)
    high = values + 0.5
    low = values - 0.5
    for index, value in (highs or {}).items():
        high[index] = value
    for index, value in (lows or {}).items():
        low[index] = value
    return pd.DataFrame(
        {
            "time": np.arange(len(values), dtype=np.int64) * 300,
            "open": values,
            "high": high,
            "low": low,
            "close": values,
            "volume": np.full(len(values), 10.0),
        }
    )


def _signals(
    length: int,
    *,
    sizing: RiskSizingPlan,
    entry_long: list[int] | None = None,
    entry_short: list[int] | None = None,
    stops: dict[int, float] | None = None,
    targets: dict[int, float] | None = None,
    deadlines: dict[int, int] | None = None,
    trail: TrailingStop | None = None,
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
        barriers=Barriers(stop=stop, target=target, deadline=deadline, trail=trail),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
        sizing=sizing,
    )


# ---------------------------------------------------------------------------
# 契约：RiskSizingPlan 校验、含成本风险距离、名义与目标价
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("initial_capital", "risk"),
    [
        (0.0, 0.01),
        (-1.0, 0.01),
        (float("nan"), 0.01),
        (1_000.0, 0.0),
        (1_000.0, -0.01),
        (1_000.0, 1.0),
        (1_000.0, 1.2),
        (1_000.0, float("nan")),
    ],
)
def test_risk_sizing_plan_rejects_invalid_inputs(initial_capital: float, risk: float) -> None:
    with pytest.raises(ValueError):
        RiskSizingPlan(initial_capital=initial_capital, risk=risk)


@pytest.mark.parametrize("reward_multiple", [0.0, -1.0, float("nan")])
def test_risk_sizing_plan_rejects_invalid_reward_multiple(reward_multiple: float) -> None:
    with pytest.raises(ValueError, match="reward_multiple"):
        RiskSizingPlan(
            initial_capital=10_000.0,
            risk=0.01,
            reward_multiple=reward_multiple,
        )


def test_risk_distance_includes_round_trip_cost() -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01, reward_multiple=10.0)

    distance = plan.risk_distance(100.0, 90.0, _ROUND_TRIP)

    assert distance == pytest.approx(10.0 + 100.0 * _ROUND_TRIP), "价差 10 + 成本 0.14"


def test_notional_sizes_so_stop_loss_including_cost_equals_risk_amount() -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01, reward_multiple=10.0)
    distance = 10.0 + 100.0 * _ROUND_TRIP

    notional = plan.notional(100_000.0, 100.0, 90.0, _ROUND_TRIP)

    assert notional == pytest.approx(1_000.0 * 100.0 / distance), (
        "风险金额 1000U ÷ 含成本距离 d × 入场价 100"
    )
    net_return = (90.0 / 100.0 - 1.0) - _ROUND_TRIP
    assert notional * net_return == pytest.approx(-1_000.0), "止损净亏损应恰为风险金额 1000U"


def test_target_price_delivers_exact_reward_multiple_after_costs() -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01, reward_multiple=10.0)
    distance = 10.0 + 100.0 * _ROUND_TRIP
    notional = plan.notional(100_000.0, 100.0, 90.0, _ROUND_TRIP)

    target = plan.target_price(1, 100.0, 90.0, _ROUND_TRIP)

    assert target == pytest.approx(100.0 + 10.0 * distance + 100.0 * _ROUND_TRIP)
    net_return = (target / 100.0 - 1.0) - _ROUND_TRIP
    assert notional * net_return == pytest.approx(10_000.0), "止盈净利润应为风险金额的 10 倍"


def test_short_target_price_mirrors_long() -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01, reward_multiple=10.0)
    distance = 5.0 + 100.0 * _ROUND_TRIP
    notional = plan.notional(100_000.0, 100.0, 105.0, _ROUND_TRIP)

    target = plan.target_price(-1, 100.0, 105.0, _ROUND_TRIP)

    assert target == pytest.approx(100.0 - (10.0 * distance + 100.0 * _ROUND_TRIP))
    net_return = (1.0 - target / 100.0) - _ROUND_TRIP
    assert notional * net_return == pytest.approx(10_000.0)


def test_target_price_requires_reward_multiple() -> None:
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01)

    with pytest.raises(ValueError, match="reward_multiple"):
        plan.target_price(1, 100.0, 90.0, _ROUND_TRIP)


@pytest.mark.parametrize("available", [0.0, -1.0])
def test_notional_returns_zero_when_available_funds_exhausted(available: float) -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01)

    assert plan.notional(available, 100.0, 90.0, _ROUND_TRIP) == 0.0, (
        "可用资金不足时不应开出负名义"
    )


@pytest.mark.parametrize("stop", [100.0, float("nan"), float("inf")])
def test_notional_rejects_invalid_stop_distance(stop: float) -> None:
    plan = RiskSizingPlan(initial_capital=100_000.0, risk=0.01)

    with pytest.raises(ValueError, match="止损"):
        plan.notional(100_000.0, 100.0, stop, _ROUND_TRIP)


def test_signal_frame_rejects_sizing_with_pyramid() -> None:
    zeros = np.zeros(3, dtype=np.bool_)

    with pytest.raises(ValueError, match="sizing"):
        SignalFrame(
            entry_long=zeros,
            entry_short=zeros.copy(),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
            position=PositionPolicy.INDEPENDENT,
            pyramid=PyramidPlan(first_notional=10.0, add_notional=10.0, max_layers=1),
            sizing=RiskSizingPlan(initial_capital=10_000.0, risk=0.01),
        )


# ---------------------------------------------------------------------------
# 引擎：含成本止损恰为 -risk、目标恰为 +reward_multiple × risk
# ---------------------------------------------------------------------------


def test_stop_loss_including_cost_loses_exact_risk_fraction() -> None:
    frame = _frame([100.0, 100.0, 91.0, 91.0], highs={2: 92.0}, lows={2: 89.0})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(4, sizing=plan, entry_long=[1], stops={1: 90.0})

    outcome = run_backtest(frame, signals, _SPOT)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(90.0)
    assert trade.risk == pytest.approx(10.0 + 100.0 * _ROUND_TRIP), "R 口径含往返成本"
    assert trade.notional == pytest.approx(100.0 * 100.0 / (10.0 + 100.0 * _ROUND_TRIP))
    assert trade.pnl == pytest.approx(-100.0), "止损净亏损应恰好为初始资金的 1%"
    assert trade.r_net == pytest.approx(-1.0)


def test_target_earns_exact_reward_multiple_after_costs() -> None:
    frame = _frame([100.0, 100.0, 202.0, 202.0], highs={2: 205.0}, lows={2: 99.5})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(4, sizing=plan, entry_long=[1], stops={1: 90.0})
    distance = 10.0 + 100.0 * _ROUND_TRIP
    expected_target = 100.0 + 10.0 * distance + 100.0 * _ROUND_TRIP

    outcome = run_backtest(frame, signals, _SPOT)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(expected_target)
    assert trade.pnl == pytest.approx(1_000.0), "止盈净利润应恰为风险金额 100U 的 10 倍"
    assert trade.r_net == pytest.approx(10.0)


def test_zero_cost_degenerates_to_price_distance_formula() -> None:
    frame = _frame([100.0, 100.0, 201.0, 201.0], highs={2: 205.0}, lows={2: 99.5})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(4, sizing=plan, entry_long=[1], stops={1: 90.0})

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(200.0), "零成本时 10R 目标 = 100 + 10 × 10"
    assert trade.notional == pytest.approx(1_000.0)
    assert trade.pnl == pytest.approx(1_000.0)
    assert trade.r_net == pytest.approx(10.0)


def test_stop_takes_priority_when_same_bar_hits_stop_and_target() -> None:
    frame = _frame([100.0, 100.0, 150.0], highs={2: 205.0}, lows={2: 89.0})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(3, sizing=plan, entry_long=[1], stops={1: 90.0})

    outcome = run_backtest(frame, signals, _SPOT)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(90.0)


def test_available_funds_compound_with_realized_pnl() -> None:
    frame = _frame(
        [100.0, 100.0, 95.0, 100.0, 160.0, 100.0],
        highs={4: 160.0},
        lows={2: 89.0},
    )
    plan = RiskSizingPlan(initial_capital=1_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(
        6,
        sizing=plan,
        entry_long=[1, 3, 5],
        stops={1: 90.0, 3: 95.0, 5: 90.0},
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 2
    first, second = outcome.trades
    assert first.pnl == pytest.approx(-10.0), "首笔止损亏 1% × 1000U = 10U"
    assert first.notional == pytest.approx(100.0)
    assert second.notional == pytest.approx(198.0), "第二笔用 990U 可用资金开 198U 名义"
    assert second.pnl == pytest.approx(99.0), "第二笔目标 150 净赚 99U"
    assert len(outcome.open_positions) == 1
    third = outcome.open_positions[0]
    assert third.notional == pytest.approx(108.9), (
        "第三笔可用资金 = 1000 − 10 + 99 = 1089U，名义 = 1089 × 1% × 100 ÷ 10"
    )


def test_realized_stop_loss_reduces_available_funds_exactly_by_risk_amount() -> None:
    frame = _frame([100.0, 100.0, 91.0, 100.0], lows={2: 89.0})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(4, sizing=plan, entry_long=[1, 3], stops={1: 90.0, 3: 95.0})

    outcome = run_backtest(frame, signals, _SPOT)
    first = outcome.trades[0]

    assert first.pnl == pytest.approx(-100.0), "默认成本下止损仍恰亏 1% 可用资金"
    assert len(outcome.open_positions) == 1
    assert outcome.open_positions[0].notional == pytest.approx(
        9_900.0 * 0.01 * 100.0 / (5.0 + 100.0 * _ROUND_TRIP)
    ), "可用资金 = 10000 − 100 = 9900U，名义按含成本距离 5 + 0.14 反推"


def test_concurrent_long_and_short_entries_use_same_available_funds() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(
        3,
        sizing=plan,
        entry_long=[1],
        entry_short=[2],
        stops={1: 90.0, 2: 105.0},
    )

    outcome = run_backtest(frame, signals, _SPOT)

    assert outcome.trades == ()
    assert len(outcome.open_positions) == 2, "多空应可同时在场"
    long_open, short_open = outcome.open_positions
    assert (long_open.direction, short_open.direction) == (1, -1)
    assert long_open.notional == pytest.approx(100.0 * 100.0 / (10.0 + 100.0 * _ROUND_TRIP))
    assert short_open.notional == pytest.approx(100.0 * 100.0 / (5.0 + 100.0 * _ROUND_TRIP))
    assert long_open.target == pytest.approx(
        100.0 + 10.0 * (10.0 + 100.0 * _ROUND_TRIP) + 100.0 * _ROUND_TRIP
    )
    assert short_open.target == pytest.approx(
        100.0 - (10.0 * (5.0 + 100.0 * _ROUND_TRIP) + 100.0 * _ROUND_TRIP)
    )


def test_available_funds_exhausted_by_concurrent_stops_skips_new_entry() -> None:
    frame = _frame([100.0, 100.0, 100.0, 91.0, 100.0], lows={3: 89.0})
    plan = RiskSizingPlan(initial_capital=1_000.0, risk=0.6, reward_multiple=10.0)
    signals = _signals(
        5,
        sizing=plan,
        entry_long=[1, 2, 4],
        stops={1: 90.0, 2: 90.0, 4: 90.0},
    )

    outcome = run_backtest(frame, signals, _SPOT)

    assert len(outcome.trades) == 2, "两笔同时止损亏 1200U 后可用资金为负，第三笔应跳过"
    assert all(trade.pnl == pytest.approx(-600.0) for trade in outcome.trades)
    assert outcome.open_positions == ()


def test_sizing_without_reward_multiple_uses_barrier_target() -> None:
    frame = _frame([100.0, 100.0, 111.0, 111.0], highs={2: 112.0}, lows={2: 99.5})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01)
    signals = _signals(
        4,
        sizing=plan,
        entry_long=[1],
        stops={1: 90.0},
        targets={1: 110.0},
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(110.0)
    assert trade.r_net == pytest.approx(1.0)


def test_trailing_stop_uses_cost_inclusive_risk_basis() -> None:
    frame = _frame([100.0, 100.0, 112.0, 106.0], highs={2: 112.0}, lows={3: 105.0})
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(
        4,
        sizing=plan,
        entry_long=[1],
        stops={1: 90.0},
        trail=TrailingStop(breakeven_r=1.0, trail_r=0.5),
    )

    outcome = run_backtest(frame, signals, _SPOT)
    trade = outcome.trades[0]

    expected_stop = 112.0 - 0.5 * (10.0 + 100.0 * _ROUND_TRIP)
    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(expected_stop), (
        "移动止损的 R 必须用含成本风险距离 d = 10.14，而不是价差 10"
    )
    assert expected_stop != pytest.approx(112.0 - 0.5 * 10.0)


def test_deadline_exits_at_close_when_holding_limit_reached() -> None:
    frame = _frame([100.0, 100.0, 100.0, 101.0, 102.0])
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(
        5,
        sizing=plan,
        entry_long=[1],
        stops={1: 90.0},
        deadlines={1: 3},
    )

    outcome = run_backtest(frame, signals, _SPOT)
    trade = outcome.trades[0]

    assert trade.exit_kind is ExitKind.TIMEOUT
    assert trade.exit_index == 3
    assert trade.exit_price == pytest.approx(101.0)


def test_sizing_entry_without_stop_is_rejected() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    plan = RiskSizingPlan(initial_capital=10_000.0, risk=0.01, reward_multiple=10.0)
    signals = _signals(3, sizing=plan, entry_long=[1], stops={})

    with pytest.raises(ValueError, match="止损"):
        run_backtest(frame, signals, _SPOT, cost=_NO_COST)
