"""账户模拟派生层：固定/策略名义、权益回撤、杠杆保证金与边界。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.strategy.account import (
    DEFAULT_ACCOUNT,
    AccountConfig,
    AccountSizing,
    build_account_curve,
    build_pnl_breakdown,
    open_position_pnl_u,
    trade_notional_u,
    trade_pnl_u,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    OpenPosition,
    StrategyTrade,
)

_START_TIME = 1_700_000_000
_STEP = 300


def _frame(n: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": _START_TIME + np.arange(n, dtype=np.int64) * _STEP,
            "open": 100.0,
            "high": 100.0,
            "low": 100.0,
            "close": 100.0,
            "volume": 1.0,
        }
    )


def _trade(
    *,
    net: float,
    direction: int = 1,
    entry_index: int = 0,
    exit_index: int = 1,
    notional: float = 1.0,
    exit_kind: ExitKind = ExitKind.SIGNAL,
) -> StrategyTrade:
    return StrategyTrade(
        symbol="BTCUSDT",
        market=Market.SPOT,
        direction=direction,
        entry_index=entry_index,
        exit_index=exit_index,
        entry_time=_START_TIME + entry_index * _STEP,
        exit_time=_START_TIME + exit_index * _STEP,
        entry_price=100.0,
        exit_price=100.0 * (1.0 + net * direction),
        bars=max(exit_index - entry_index, 0),
        gross=net,
        net=net,
        notional=notional,
        mfe=0.0,
        mae=0.0,
        risk=None,
        r_gross=None,
        r_net=None,
        exit_kind=exit_kind,
    )


def _open_position(*, net: float, notional: float = 1.0) -> OpenPosition:
    return OpenPosition(
        symbol="BTCUSDT",
        market=Market.SPOT,
        direction=1,
        entry_index=0,
        entry_time=_START_TIME,
        entry_price=100.0,
        last_index=1,
        last_time=_START_TIME + _STEP,
        last_price=100.0 * (1.0 + net),
        bars=1,
        mfe=0.0,
        mae=0.0,
        net=net,
        notional=notional,
    )


def _config(
    *,
    initial_capital: float = 1_000.0,
    sizing: AccountSizing = AccountSizing.FIXED_NOTIONAL,
    order_notional: float = 1_000.0,
    leverage_long: float = 1.0,
    leverage_short: float = 1.0,
) -> AccountConfig:
    return AccountConfig(
        initial_capital=initial_capital,
        sizing=sizing,
        order_notional=order_notional,
        leverage_long=leverage_long,
        leverage_short=leverage_short,
    )


def test_fixed_notional_scales_net_to_order_notional() -> None:
    trades = (
        _trade(net=0.10, entry_index=0, exit_index=1),
        _trade(net=-0.05, entry_index=1, exit_index=3),
    )
    curve = build_account_curve(trades, _frame(4), _config())

    assert curve.total_pnl == pytest.approx(50.0), "1000 × 10% − 1000 × 5%"
    assert curve.final_equity == pytest.approx(1_050.0)
    assert curve.total_return == pytest.approx(0.05)
    assert [point.value for point in curve.equity_curve] == pytest.approx(
        [1_000.0, 1_100.0, 1_100.0, 1_050.0]
    ), "按平仓根更新已实现权益"


def test_strategy_notional_uses_trade_layer_notional() -> None:
    trades = (
        _trade(net=0.10, notional=10.0, entry_index=0, exit_index=1),
        _trade(net=-0.02, notional=100.0, entry_index=1, exit_index=2),
    )
    curve = build_account_curve(
        trades, _frame(3), _config(sizing=AccountSizing.STRATEGY_NOTIONAL)
    )

    assert curve.total_pnl == pytest.approx(1.0 - 2.0)
    assert curve.final_equity == pytest.approx(999.0)


def test_trade_pnl_and_notional_helpers() -> None:
    trade = _trade(net=0.02, notional=100.0)

    assert trade_pnl_u(trade, _config(order_notional=500.0)) == pytest.approx(10.0)
    assert trade_notional_u(trade, _config(order_notional=500.0)) == pytest.approx(500.0)
    strategy = _config(sizing=AccountSizing.STRATEGY_NOTIONAL)
    assert trade_pnl_u(trade, strategy) == pytest.approx(2.0)
    assert trade_notional_u(trade, strategy) == pytest.approx(100.0)


def test_drawdown_uses_initial_capital_as_peak_floor() -> None:
    trades = (
        _trade(net=-0.10, entry_index=0, exit_index=1),
        _trade(net=0.20, entry_index=1, exit_index=2),
        _trade(net=-0.30, entry_index=2, exit_index=3),
    )
    curve = build_account_curve(trades, _frame(4), _config())

    assert [point.value for point in curve.drawdown_curve] == pytest.approx(
        [0.0, -100.0, 0.0, -300.0]
    ), "第二笔新高后回撤归零，第三笔从 1100 峰值回撤到 800"
    assert curve.max_drawdown == pytest.approx(-300.0)
    assert curve.max_drawdown_pct == pytest.approx(-0.30)


def test_drawdown_tracks_peak_after_gain() -> None:
    trades = (
        _trade(net=0.10, entry_index=0, exit_index=1),
        _trade(net=-0.20, entry_index=1, exit_index=2),
        _trade(net=0.05, entry_index=2, exit_index=3),
    )
    curve = build_account_curve(trades, _frame(4), _config())

    assert [point.value for point in curve.drawdown_curve] == pytest.approx(
        [0.0, 0.0, -200.0, -150.0]
    )
    assert curve.max_drawdown == pytest.approx(-200.0)
    assert curve.max_drawdown_pct == pytest.approx(-0.20)


def test_margin_uses_direction_leverage_and_concurrent_positions() -> None:
    trades = (
        _trade(net=0.0, direction=1, entry_index=0, exit_index=2),
        _trade(net=0.0, direction=-1, entry_index=1, exit_index=3),
    )
    config = _config(leverage_long=2.0, leverage_short=4.0)
    curve = build_account_curve(trades, _frame(4), config)

    assert [point.value for point in curve.margin_curve] == pytest.approx(
        [500.0, 750.0, 250.0, 0.0]
    ), "多 1000/2 占 [0,2)，空 1000/4 占 [1,3)"
    assert curve.avg_margin_used == pytest.approx(375.0)
    assert curve.margin_efficiency == pytest.approx(0.0)
    assert curve.total_liquidations == 0


def test_margin_efficiency_is_total_pnl_over_avg_margin() -> None:
    trades = (_trade(net=0.10, entry_index=0, exit_index=2),)
    curve = build_account_curve(trades, _frame(3), _config())

    assert curve.avg_margin_used == pytest.approx((1_000.0 * 2 + 0.0) / 3)
    assert curve.margin_efficiency == pytest.approx(
        curve.total_pnl / curve.avg_margin_used
    )


def test_margin_call_counts_consecutive_runs_and_bars() -> None:
    trades = (
        _trade(net=-0.50, entry_index=0, exit_index=1),
        _trade(net=0.60, entry_index=1, exit_index=3),
        _trade(net=-0.20, entry_index=3, exit_index=4),
        _trade(net=0.0, entry_index=4, exit_index=5),
    )
    curve = build_account_curve(trades, _frame(6), _config())

    assert [point.value for point in curve.equity_curve] == pytest.approx(
        [1_000.0, 500.0, 500.0, 1_100.0, 900.0, 900.0]
    )
    assert curve.margin_call_bars == 3, "bars 1-2 连续两段 + bar 4 一段"
    assert curve.margin_calls == 2, "两段连续的追加保证金"
    assert curve.margin_call_bars >= curve.margin_calls


def test_flat_negative_equity_is_not_a_margin_call() -> None:
    trades = (_trade(net=-1.5, entry_index=0, exit_index=1),)
    curve = build_account_curve(trades, _frame(3), _config())

    assert curve.final_equity == pytest.approx(-500.0)
    assert curve.margin_calls == 0, "空仓时没有占用保证金，不算追加保证金"
    assert curve.margin_call_bars == 0


def test_margin_utilization_is_none_when_equity_non_positive() -> None:
    config = _config(order_notional=2_000.0)
    trades = (_trade(net=-0.60, entry_index=0, exit_index=2),)
    curve = build_account_curve(trades, _frame(3), config)

    utilization = [point.value for point in curve.margin_utilization_curve]
    assert utilization[0] == pytest.approx(2.0)
    assert utilization[1] == pytest.approx(2.0)
    assert utilization[2] is None, "权益为负时保证金利用率无定义"
    assert curve.margin_efficiency is not None


def test_empty_trades_keep_initial_equity_flat() -> None:
    curve = build_account_curve((), _frame(4), _config())

    assert curve.final_equity == pytest.approx(1_000.0)
    assert curve.total_pnl == 0.0
    assert curve.total_return == 0.0
    assert curve.max_drawdown == 0.0
    assert curve.max_drawdown_pct == 0.0
    assert curve.avg_margin_used == 0.0
    assert curve.margin_efficiency is None
    assert curve.margin_calls == 0
    assert [point.value for point in curve.equity_curve] == pytest.approx(
        [1_000.0] * 4
    )
    assert [point.value for point in curve.drawdown_curve] == pytest.approx(
        [0.0] * 4
    )
    assert [point.value for point in curve.margin_curve] == pytest.approx([0.0] * 4)
    assert [point.value for point in curve.margin_utilization_curve] == pytest.approx(
        [0.0] * 4
    )


def test_empty_frame_returns_zero_summary_and_empty_curves() -> None:
    curve = build_account_curve((_trade(net=0.1),), _frame(0), _config())

    assert curve.final_equity == pytest.approx(1_000.0)
    assert curve.total_pnl == 0.0
    assert curve.max_drawdown == 0.0
    assert curve.avg_margin_used == 0.0
    assert curve.margin_efficiency is None
    assert curve.equity_curve == ()
    assert curve.drawdown_curve == ()
    assert curve.margin_curve == ()
    assert curve.margin_utilization_curve == ()


def test_curve_sampling_keeps_first_and_last_and_caps_points() -> None:
    frame = _frame(1_000)
    trades = (_trade(net=0.10, entry_index=0, exit_index=999),)
    curve = build_account_curve(trades, frame, _config())

    assert len(curve.equity_curve) == 300
    assert curve.equity_curve[0].time == int(frame["time"].iloc[0])
    assert curve.equity_curve[-1].time == int(frame["time"].iloc[-1])
    assert curve.equity_curve[-1].value == pytest.approx(1_100.0)


def test_mark_open_trade_is_closed_at_last_bar() -> None:
    trades = (
        _trade(
            net=0.10,
            entry_index=0,
            exit_index=2,
            exit_kind=ExitKind.OPEN,
        ),
    )
    curve = build_account_curve(trades, _frame(3), _config())

    assert [point.value for point in curve.equity_curve] == pytest.approx(
        [1_000.0, 1_000.0, 1_100.0]
    )
    assert [point.value for point in curve.margin_curve] == pytest.approx(
        [1_000.0, 1_000.0, 0.0]
    ), "帧末估值成交在最后一根释放保证金"


def test_account_curve_is_idempotent() -> None:
    trades = (
        _trade(net=0.05, entry_index=0, exit_index=1),
        _trade(net=-0.03, entry_index=1, exit_index=2),
    )
    frame = _frame(3)
    config = _config(leverage_long=3.0)

    assert build_account_curve(trades, frame, config) == build_account_curve(
        trades, frame, config
    )


def test_open_position_pnl_uses_account_sizing() -> None:
    position = _open_position(net=0.02, notional=1000.0)

    fixed = _config(order_notional=50_000.0)
    assert open_position_pnl_u(position, fixed) == pytest.approx(1_000.0), (
        "固定名义：50000 × 2%"
    )
    strategy = _config(sizing=AccountSizing.STRATEGY_NOTIONAL)
    assert open_position_pnl_u(position, strategy) == pytest.approx(20.0), (
        "按成交名义：1000 × 2%"
    )


def test_pnl_breakdown_splits_realized_and_unrealized() -> None:
    config = _config(sizing=AccountSizing.STRATEGY_NOTIONAL)
    trades = (_trade(net=0.10, notional=100.0, exit_kind=ExitKind.STOP),)
    opens = (_open_position(net=0.02, notional=500.0),)

    breakdown = build_pnl_breakdown(trades, opens, config)

    assert breakdown.realized_pnl == pytest.approx(10.0)
    assert breakdown.unrealized_pnl == pytest.approx(10.0)
    assert breakdown.total_pnl == pytest.approx(20.0)
    assert breakdown.realized_count == 1
    assert breakdown.open_count == 1


def test_pnl_breakdown_does_not_double_count_mark_open_trade() -> None:
    config = _config(sizing=AccountSizing.STRATEGY_NOTIONAL)
    closed = _trade(net=0.10, notional=100.0, exit_kind=ExitKind.STOP)
    marked = _trade(net=0.02, notional=500.0, exit_kind=ExitKind.OPEN)
    opens = (_open_position(net=0.02, notional=500.0),)

    breakdown = build_pnl_breakdown((closed, marked), opens, config)

    assert breakdown.realized_pnl == pytest.approx(10.0), "exit_kind=open 的估值成交不算已实现"
    assert breakdown.unrealized_pnl == pytest.approx(10.0), "浮动只按 open_positions 计一次"
    assert breakdown.total_pnl == pytest.approx(20.0)
    assert breakdown.total_pnl == pytest.approx(
        trade_pnl_u(closed, config) + trade_pnl_u(marked, config)
    ), "MARK_OPEN 的合计应与全部成交的账户盈亏一致"
    assert breakdown.realized_count == 1
    assert breakdown.open_count == 1


def test_default_account_is_fixed_notional_full_initial_capital() -> None:
    assert DEFAULT_ACCOUNT.initial_capital == pytest.approx(100_000.0)
    assert DEFAULT_ACCOUNT.order_notional == pytest.approx(100_000.0)
    assert DEFAULT_ACCOUNT.sizing is AccountSizing.FIXED_NOTIONAL
    assert DEFAULT_ACCOUNT.leverage_long == 1.0
    assert DEFAULT_ACCOUNT.leverage_short == 1.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("initial_capital", 0.0),
        ("initial_capital", -1.0),
        ("initial_capital", float("nan")),
        ("order_notional", 0.0),
        ("order_notional", float("inf")),
        ("leverage_long", 0.5),
        ("leverage_long", 101.0),
        ("leverage_long", float("nan")),
        ("leverage_short", 0.0),
        ("leverage_short", 100.1),
    ],
)
def test_account_config_rejects_invalid_values(field: str, value: float) -> None:
    values: dict[str, float] = {
        "initial_capital": 100_000.0,
        "order_notional": 100_000.0,
        "leverage_long": 1.0,
        "leverage_short": 1.0,
    }
    values[field] = value
    with pytest.raises(ValueError):
        AccountConfig(
            initial_capital=values["initial_capital"],
            order_notional=values["order_notional"],
            leverage_long=values["leverage_long"],
            leverage_short=values["leverage_short"],
        )
