"""离场三类型：声明校验与同根离场优先级。

- `ExitMode.DYNAMIC`：只允许 `exit_*` 动态离场；
- `ExitMode.STATIC`：只允许预设价格止损/止盈；
- `ExitMode.HYBRID`：两者并存。

同根优先级固定为：止损 > 组合止损 > 逻辑离场 > 到期 > 止盈 > 组合止盈。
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
    ExitMode,
    LimitFills,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
    validate_exit_mode,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import list_strategies, param_defaults

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_COST = CostModel(fee=0.0005, slippage=0.0002)

_EXPECTED_MODES: dict[str, ExitMode] = {
    "alpha_breakout_flip": ExitMode.DYNAMIC,
    "alpha_accel_rebound": ExitMode.HYBRID,
    "alpha_breakout_no_overlap": ExitMode.STATIC,
    "alpha_trend_pyramid": ExitMode.STATIC,
    "alpha_fade_pyramid": ExitMode.STATIC,
    "alpha_ema200_pyramid": ExitMode.DYNAMIC,
    "alpha_htf_pyramid": ExitMode.DYNAMIC,
    "alpha_segment_filter": ExitMode.STATIC,
    "alpha_regime_fade": ExitMode.HYBRID,
    "alpha_fade_flip": ExitMode.HYBRID,
    "alpha_flip_risk_sizing": ExitMode.STATIC,
    "alpha_zigzag_fvg_pullback": ExitMode.HYBRID,
    "htf_pullback": ExitMode.HYBRID,
    "htf_pullback_v2": ExitMode.HYBRID,
    "htf_pullback_v3": ExitMode.HYBRID,
    "alpha_double_break": ExitMode.HYBRID,
    "alpha_double_break_v2": ExitMode.HYBRID,
    "alpha_double_break_v3": ExitMode.STATIC,
    "alpha_double_break_v4": ExitMode.STATIC,
    "alpha_double_break_v5": ExitMode.HYBRID,
    "alpha_double_break_v6": ExitMode.HYBRID,
    "alpha_double_break_fvg": ExitMode.STATIC,
    "s1_trend_pullback": ExitMode.STATIC,
    "s2_range_reversal": ExitMode.STATIC,
    "s3_range_breakout": ExitMode.STATIC,
    "h3_zone_entry": ExitMode.STATIC,
    "smc1_liquidity_sweep": ExitMode.STATIC,
    "smc2_order_block": ExitMode.STATIC,
    "smc_structure_fvg": ExitMode.STATIC,
    "trendline_break_keylevel": ExitMode.STATIC,
    "breakout_trend_long": ExitMode.STATIC,
    "symmetric_triangle_breakout": ExitMode.STATIC,
    "daily_bias_trend_pullback": ExitMode.HYBRID,
    "daily_bias_countertrend_retest": ExitMode.HYBRID,
    "alpha_fvg_break": ExitMode.HYBRID,
    "smc_zigzag_sweep_choch": ExitMode.STATIC,
}


def _frame(closes: list[float], *, highs: dict[int, float] | None = None,
           lows: dict[int, float] | None = None) -> pd.DataFrame:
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
    entry_long: list[int] | None = None,
    entry_short: list[int] | None = None,
    exit_long: list[int] | None = None,
    exit_short: list[int] | None = None,
    stops: dict[int, float] | None = None,
    targets: dict[int, float] | None = None,
    deadlines: dict[int, int] | None = None,
    pyramid: PyramidPlan | None = None,
    limits: LimitFills | None = None,
) -> SignalFrame:
    zeros = np.zeros(length, dtype=np.bool_)
    long_in = zeros.copy()
    short_in = zeros.copy()
    long_out = zeros.copy()
    short_out = zeros.copy()
    for index in entry_long or []:
        long_in[index] = True
    for index in entry_short or []:
        short_in[index] = True
    for index in exit_long or []:
        long_out[index] = True
    for index in exit_short or []:
        short_out[index] = True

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
        exit_long=long_out,
        exit_short=short_out,
        barriers=None
        if (stops is None and targets is None and deadlines is None and pyramid is not None)
        else Barriers(stop=stop, target=target, deadline=deadline),
        position=PositionPolicy.INDEPENDENT if pyramid is not None else PositionPolicy.SINGLE,
        limits=limits,
        pyramid=pyramid,
    )


def _limits(length: int, index: int, price: float) -> LimitFills:
    long = np.zeros(length, dtype=np.bool_)
    short = np.zeros(length, dtype=np.bool_)
    long_price = np.full(length, np.nan, dtype=np.float64)
    short_price = np.full(length, np.nan, dtype=np.float64)
    long[index] = True
    long_price[index] = price
    return LimitFills(
        long=long, short=short, long_price=long_price, short_price=short_price
    )


# ---- 声明与注册表 ----


def test_registered_strategies_declare_expected_exit_mode() -> None:
    registered = {strategy.id: strategy.exit_mode for strategy in list_strategies()}

    assert registered == _EXPECTED_MODES, "每个注册策略都必须显式声明离场类型"


def test_exit_mode_has_exactly_three_values() -> None:
    assert {mode.value for mode in ExitMode} == {"dynamic", "static", "hybrid"}


@pytest.mark.parametrize("mode", list(ExitMode))
def test_exit_mode_round_trips_through_value(mode: ExitMode) -> None:
    assert ExitMode(mode.value) is mode


# ---- STATIC 校验 ----


def test_static_rejects_signal_exit() -> None:
    signals = _signals(
        3, entry_long=[1], exit_long=[2], stops={1: 90.0}, targets={1: 110.0}
    )

    with pytest.raises(ValueError, match="STATIC 策略不能输出 exit_"):
        validate_exit_mode(ExitMode.STATIC, signals)


def test_static_requires_price_barrier_at_every_entry() -> None:
    signals = _signals(3, entry_long=[1, 2], stops={1: 90.0})

    with pytest.raises(ValueError, match="第 2 根入场缺少价格止损/止盈"):
        validate_exit_mode(ExitMode.STATIC, signals)


def test_static_accepts_stop_or_target_at_every_entry() -> None:
    signals = _signals(4, entry_long=[1], entry_short=[2], stops={1: 90.0}, targets={2: 120.0})

    validate_exit_mode(ExitMode.STATIC, signals)


def test_static_skips_barrier_check_when_no_entries() -> None:
    validate_exit_mode(ExitMode.STATIC, SignalFrame.empty(3))


def test_static_counts_limit_fill_roots_as_entries() -> None:
    signals = _signals(3, limits=_limits(3, 1, 100.0), stops={1: 90.0})

    validate_exit_mode(ExitMode.STATIC, signals)


def test_static_rejects_limit_fill_without_price_barrier() -> None:
    signals = _signals(3, limits=_limits(3, 1, 100.0))

    with pytest.raises(ValueError, match="第 1 根入场缺少价格止损/止盈"):
        validate_exit_mode(ExitMode.STATIC, signals)


def test_static_accepts_pyramid_with_layer_stop() -> None:
    plan = PyramidPlan(first_notional=1.0, add_notional=1.0, max_layers=2, stop_pct=0.01)
    signals = _signals(3, entry_long=[1], pyramid=plan)

    validate_exit_mode(ExitMode.STATIC, signals)


def test_static_rejects_pyramid_without_layer_barrier() -> None:
    plan = PyramidPlan(first_notional=1.0, add_notional=1.0, max_layers=2, target_net=10.0)
    signals = _signals(3, entry_long=[1], pyramid=plan)

    with pytest.raises(ValueError, match="STATIC 金字塔策略必须声明 stop_pct 或 take_profit_pct"):
        validate_exit_mode(ExitMode.STATIC, signals)


# ---- DYNAMIC 校验 ----


def test_dynamic_accepts_exit_only_frame() -> None:
    validate_exit_mode(ExitMode.DYNAMIC, _signals(3, entry_long=[1], exit_long=[2]))


def test_dynamic_requires_signal_exit() -> None:
    with pytest.raises(ValueError, match="DYNAMIC 策略必须输出 exit_"):
        validate_exit_mode(ExitMode.DYNAMIC, _signals(3, entry_long=[1]))


def test_dynamic_rejects_price_stop() -> None:
    signals = _signals(3, entry_long=[1], exit_long=[2], stops={1: 90.0})

    with pytest.raises(ValueError, match="DYNAMIC 策略不能声明价格止损/止盈"):
        validate_exit_mode(ExitMode.DYNAMIC, signals)


def test_dynamic_rejects_pyramid_plan() -> None:
    plan = PyramidPlan(first_notional=1.0, add_notional=1.0, max_layers=2)
    signals = _signals(3, entry_long=[1], pyramid=plan)

    with pytest.raises(ValueError, match="DYNAMIC 策略不能声明 PyramidPlan"):
        validate_exit_mode(ExitMode.DYNAMIC, signals)


# ---- HYBRID 校验 ----


def test_hybrid_accepts_stop_and_signal_exit() -> None:
    signals = _signals(3, entry_long=[1], exit_long=[2], stops={1: 90.0})

    validate_exit_mode(ExitMode.HYBRID, signals)


# ---- 引擎同根优先级 ----


def test_stop_takes_priority_over_logic_exit_on_same_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0], lows={1: 90.0})
    signals = _signals(
        3, entry_long=[0], exit_long=[1], stops={0: 95.0}, deadlines={0: 2}
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP, "止损必须先于逻辑离场"
    assert trade.exit_price == pytest.approx(95.0)


def test_logic_exit_takes_priority_over_target_on_same_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0], highs={1: 110.0})
    signals = _signals(
        3, entry_long=[0], exit_long=[1], stops={0: 90.0}, targets={0: 105.0}
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.SIGNAL, "逻辑离场必须先于止盈"
    assert trade.exit_price == pytest.approx(100.0)


def test_logic_exit_takes_priority_over_timeout_on_deadline_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0])
    signals = _signals(
        3,
        entry_long=[0],
        exit_long=[1],
        stops={0: 90.0},
        targets={0: 120.0},
        deadlines={0: 1},
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.SIGNAL, "逻辑离场必须先于到期"
    assert trade.exit_price == pytest.approx(100.0)


def test_timeout_takes_priority_over_target_on_deadline_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0], highs={1: 110.0})
    signals = _signals(
        3, entry_long=[0], stops={0: 90.0}, targets={0: 105.0}, deadlines={0: 1}
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.TIMEOUT, "到期必须先于止盈"
    assert trade.exit_price == pytest.approx(100.0)


def test_target_still_exits_before_a_later_deadline() -> None:
    frame = _frame([100.0, 100.0, 100.0], highs={1: 110.0})
    signals = _signals(
        3, entry_long=[0], stops={0: 90.0}, targets={0: 105.0}, deadlines={0: 2}
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(105.0)


def _pyramid_plan(
    *,
    stop_pct: float | None = None,
    target_net: float | None = None,
    max_loss_net: float | None = None,
) -> PyramidPlan:
    return PyramidPlan(
        first_notional=1.0,
        add_notional=1.0,
        max_layers=1,
        stop_pct=stop_pct,
        target_net=target_net,
        max_loss_net=max_loss_net,
    )


def test_basket_stop_takes_priority_over_logic_exit() -> None:
    frame = _frame([100.0, 80.0])
    signals = _signals(
        2,
        entry_long=[0],
        exit_long=[1],
        pyramid=_pyramid_plan(max_loss_net=0.1),
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP, "组合止损必须先于逻辑离场"
    assert trade.exit_price == pytest.approx(80.0)


def test_layer_stop_takes_priority_over_basket_stop() -> None:
    frame = _frame([100.0, 80.0], lows={1: 70.0})
    signals = _signals(
        2,
        entry_long=[0],
        pyramid=_pyramid_plan(stop_pct=0.05, max_loss_net=0.1),
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(95.0), "单层止损价优先于组合止损的收盘价"


def test_logic_exit_takes_priority_over_basket_target() -> None:
    frame = _frame([100.0, 120.0])
    signals = _signals(
        2,
        entry_long=[0],
        exit_long=[1],
        pyramid=_pyramid_plan(target_net=0.1),
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_COST).trades[0]

    assert trade.exit_kind is ExitKind.SIGNAL, "逻辑离场必须先于组合止盈"
    assert trade.exit_price == pytest.approx(120.0)


def test_registered_strategy_signals_satisfy_declared_exit_mode() -> None:
    rng = np.random.default_rng(11)
    close = np.cumprod(1.0 + rng.normal(0.0002, 0.004, size=1200)) * 100.0
    frame = pd.DataFrame(
        {
            "time": np.arange(len(close), dtype=np.int64) * 300,
            "open": close,
            "high": close * 1.002,
            "low": close * 0.998,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )
    day = 288
    daily_index = np.arange(0, len(close), day)
    htf = pd.DataFrame(
        {
            "time": (daily_index * 300).astype(np.int64),
            "open": close[daily_index],
            "high": close[daily_index] * 1.01,
            "low": close[daily_index] * 0.99,
            "close": close[daily_index],
            "volume": np.full(len(daily_index), 10.0),
        }
    )

    for strategy in list_strategies():
        signals = strategy.signals(
            frame,
            param_defaults(strategy),
            htf=htf if strategy.requires_htf else None,
        )
        validate_exit_mode(strategy.exit_mode, signals)
