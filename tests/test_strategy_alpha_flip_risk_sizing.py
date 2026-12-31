"""AlphaTrend 趋势翻转风险定仓策略（`alpha_flip_risk_sizing`）的单元与集成测试。

口径：AlphaTrend 翻转根收盘入场（空转多开多、多转空开空）；空头翻转要求当前
已确认高点为 LH（低于上一个已确认高点），多头翻转要求当前已确认低点为 HL（高于
上一个已确认低点），不满足或缺少上一个确认同向折点则跳过；止损取当时最近已确认的
前低/前高，不在正确一侧或缺位则跳过；含成本风险距离 d = 价格止损距离 + 入场价 ×
往返成本率；名义 = 可用资金 × risk × 入场价 ÷ d（止损净亏恰为可用资金 risk）；
止盈目标由引擎按「10 × d + 入场价 × 往返成本率」计算，使止盈净赚恰为 10 × 风险金额；
默认 3R 启动 1R 移动止损、最多 500 根超时；不限并发、多空同持。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import PivotKind, zigzag_indicator
from chart_pattern_recognition.strategy.builtins.alpha_flip_risk_sizing import (
    AlphaFlipRiskSizing,
    select_flip_risk_entries,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    ExitMode,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
    TrailingStop,
    validate_exit_mode,
)
from chart_pattern_recognition.strategy.engine import BacktestStepper, run_backtest
from chart_pattern_recognition.strategy.levels import visible_pivot_pair_series
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

_SPOT = Instrument(Market.SPOT, "TESTUSDT")
_COST = CostModel()

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _flags(length: int, at: Iterable[int]) -> NDArray[np.bool_]:
    flags = np.zeros(length, dtype=np.bool_)
    flags[list(at)] = True
    return flags


def _levels(length: int, at: Mapping[int, float]) -> NDArray[np.float64]:
    levels = np.full(length, np.nan, dtype=np.float64)
    for index, price in at.items():
        levels[index] = price
    return levels


def _dual_swing_frame(length: int = 900) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + 4.0 * np.sin(index / 40.0)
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


class _Context:
    def __init__(self, frame: pd.DataFrame) -> None:
        result = zigzag_indicator(frame)
        close = frame["close"].to_numpy(dtype=np.float64)
        self.close = close
        self.trend = result.df["trend"].to_numpy(dtype=np.int64)
        self.breakout = result.df["is_breakout"].to_numpy(dtype=np.bool_)
        self.prior_low, self.previous_low = visible_pivot_pair_series(
            result.pivots, len(frame), PivotKind.LOW
        )
        self.prior_high, self.previous_high = visible_pivot_pair_series(
            result.pivots, len(frame), PivotKind.HIGH
        )

    @property
    def bull_flip(self) -> NDArray[np.bool_]:
        return self.breakout & (self.trend > 0)

    @property
    def bear_flip(self) -> NDArray[np.bool_]:
        return self.breakout & (self.trend < 0)


def _signals(
    frame: pd.DataFrame, raw_params: Mapping[str, float] | None = None
) -> tuple[SignalFrame, _Context]:
    strategy = AlphaFlipRiskSizing()
    params = resolve_params(strategy, raw_params or {})
    return strategy.signals(frame, params), _Context(frame)


# ---------------------------------------------------------------------------
# select_flip_risk_entries：入场与已确认折点止损
# ---------------------------------------------------------------------------


def test_long_entry_uses_confirmed_prior_low_and_higher_low() -> None:
    length = 4
    selection = select_flip_risk_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        prior_low=_levels(length, {1: 90.0}),
        previous_low=_levels(length, {1: 85.0}),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        previous_high=np.full(length, np.nan, dtype=np.float64),
        close=np.array([99.0, 100.0, 101.0, 102.0]),
    )

    assert selection.entry_long.tolist() == [False, True, False, False]
    assert not selection.entry_short.any()
    assert selection.stop[1] == pytest.approx(90.0), "止损取最近已确认前低"
    assert np.isnan(selection.stop[0])
    assert np.isnan(selection.stop[2])


def test_short_entry_uses_confirmed_prior_high_and_lower_high() -> None:
    length = 4
    selection = select_flip_risk_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        previous_low=np.full(length, np.nan, dtype=np.float64),
        prior_high=_levels(length, {1: 105.0}),
        previous_high=_levels(length, {1: 110.0}),
        close=np.array([101.0, 100.0, 99.0, 98.0]),
    )

    assert selection.entry_short.tolist() == [False, True, False, False]
    assert not selection.entry_long.any()
    assert selection.stop[1] == pytest.approx(105.0), "止损取最近已确认前高"
    assert np.isnan(selection.stop[0])


@pytest.mark.parametrize("level", [100.0, 101.0, float("nan")])
def test_long_entry_skipped_when_prior_low_not_below_close(level: float) -> None:
    length = 3
    selection = select_flip_risk_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        prior_low=_levels(length, {1: level}),
        previous_low=_levels(length, {1: 80.0}),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        previous_high=np.full(length, np.nan, dtype=np.float64),
        close=np.array([95.0, 100.0, 101.0]),
    )

    assert not selection.entry_long.any(), f"前低 {level} 不低于收盘 100.0，应跳过"
    assert np.isnan(selection.stop[1])


@pytest.mark.parametrize("level", [100.0, 99.0, float("nan")])
def test_short_entry_skipped_when_prior_high_not_above_close(level: float) -> None:
    length = 3
    selection = select_flip_risk_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        previous_low=np.full(length, np.nan, dtype=np.float64),
        prior_high=_levels(length, {1: level}),
        previous_high=_levels(length, {1: 120.0}),
        close=np.array([105.0, 100.0, 99.0]),
    )

    assert not selection.entry_short.any(), f"前高 {level} 不高于收盘 100.0，应跳过"
    assert np.isnan(selection.stop[1])


@pytest.mark.parametrize("previous", [91.0, 90.0, float("nan")])
def test_long_entry_skipped_unless_prior_low_is_higher_low(previous: float) -> None:
    length = 3
    selection = select_flip_risk_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        prior_low=_levels(length, {1: 90.0}),
        previous_low=_levels(length, {1: previous}),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        previous_high=np.full(length, np.nan, dtype=np.float64),
        close=np.array([98.0, 100.0, 101.0]),
    )

    assert not selection.entry_long.any(), (
        f"当前确认低点 90 对上一个低点 {previous} 不是 HL，应跳过"
    )
    assert np.isnan(selection.stop[1])


@pytest.mark.parametrize("previous", [104.0, 105.0, float("nan")])
def test_short_entry_skipped_unless_prior_high_is_lower_high(previous: float) -> None:
    length = 3
    selection = select_flip_risk_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        previous_low=np.full(length, np.nan, dtype=np.float64),
        prior_high=_levels(length, {1: 105.0}),
        previous_high=_levels(length, {1: previous}),
        close=np.array([102.0, 100.0, 99.0]),
    )

    assert not selection.entry_short.any(), (
        f"当前确认高点 105 对上一个高点 {previous} 不是 LH，应跳过"
    )
    assert np.isnan(selection.stop[1])


def test_selection_handles_long_and_short_on_separate_bars() -> None:
    length = 5
    selection = select_flip_risk_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=_flags(length, [3]),
        prior_low=_levels(length, {1: 95.0, 3: 80.0}),
        previous_low=_levels(length, {1: 90.0, 3: 95.0}),
        prior_high=_levels(length, {1: 130.0, 3: 110.0}),
        previous_high=_levels(length, {1: 120.0, 3: 115.0}),
        close=np.array([98.0, 100.0, 102.0, 105.0, 104.0]),
    )

    assert selection.entry_long.tolist() == [False, True, False, False, False]
    assert selection.entry_short.tolist() == [False, False, False, True, False]
    assert selection.stop[1] == pytest.approx(95.0)
    assert selection.stop[3] == pytest.approx(110.0)


def test_selection_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="长度"):
        select_flip_risk_entries(
            bull_flip=np.zeros(3, dtype=np.bool_),
            bear_flip=np.zeros(3, dtype=np.bool_),
            prior_low=np.full(3, np.nan, dtype=np.float64),
            previous_low=np.full(3, np.nan, dtype=np.float64),
            prior_high=np.full(3, np.nan, dtype=np.float64),
            previous_high=np.full(3, np.nan, dtype=np.float64),
            close=np.zeros(4, dtype=np.float64),
        )


# ---------------------------------------------------------------------------
# 集成：signals() 契约与引擎行为
# ---------------------------------------------------------------------------


def test_signals_entries_match_confirmed_pivots_and_flip_direction() -> None:
    frame = _dual_swing_frame()
    signals, context = _signals(frame)
    barriers = signals.barriers
    assert barriers is not None, "策略必须带止损屏障"

    entry_long = np.flatnonzero(signals.entry_long)
    entry_short = np.flatnonzero(signals.entry_short)
    assert len(entry_long) > 0, "夹具应产出多头入场"
    assert len(entry_short) > 0, "夹具应产出空头入场"
    assert np.all(np.isnan(barriers.target)), "目标价由引擎按含成本风险距离计算"

    for raw in entry_long:
        index = int(raw)
        assert context.bull_flip[index], f"第 {index} 根多头入场必须是多头翻转根"
        stop = float(barriers.stop[index])
        assert stop == pytest.approx(context.prior_low[index]), "止损必须是当时可见的已确认前低"
        assert stop < context.close[index]
        previous = float(context.previous_low[index])
        assert np.isfinite(previous), "入场时必须有上一个已确认低点才能判定 HL"
        assert stop > previous, "多头入场要求确认低点是 HL（高于上一个确认低点）"
        assert int(barriers.deadline[index]) == index + 500, "默认 500 根时间屏障"

    for raw in entry_short:
        index = int(raw)
        assert context.bear_flip[index], f"第 {index} 根空头入场必须是空头翻转根"
        stop = float(barriers.stop[index])
        assert stop == pytest.approx(context.prior_high[index]), "止损必须是当时可见的已确认前高"
        assert stop > context.close[index]
        previous = float(context.previous_high[index])
        assert np.isfinite(previous), "入场时必须有上一个已确认高点才能判定 LH"
        assert stop < previous, "空头入场要求确认高点是 LH（低于上一个确认高点）"
        assert int(barriers.deadline[index]) == index + 500, "默认 500 根时间屏障"


def test_signals_contract_is_static_independent_with_risk_sizing() -> None:
    frame = _dual_swing_frame()
    strategy = AlphaFlipRiskSizing()
    signals, _ = _signals(frame)
    barriers = signals.barriers
    assert barriers is not None

    assert not signals.exit_long.any(), "静态离场策略不得输出 exit_long"
    assert not signals.exit_short.any(), "静态离场策略不得输出 exit_short"
    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.DROP
    assert signals.max_concurrent == 0, "并发数量不限制"
    assert signals.max_per_direction == 0, "同方向并发不限制"
    assert signals.pyramid is None
    assert signals.sizing is not None
    assert signals.sizing.initial_capital == pytest.approx(100_000.0)
    assert signals.sizing.risk == pytest.approx(0.01), "默认每笔风险 1%"
    assert signals.sizing.reward_multiple == pytest.approx(10.0), "默认 10 倍止盈"
    assert barriers.trail is not None
    assert isinstance(barriers.trail, TrailingStop)
    assert barriers.trail.breakeven_r == pytest.approx(3.0), "浮盈 3R 启动移动止损"
    assert barriers.trail.trail_r == pytest.approx(1.0), "回撤 1R 追踪最有利价"
    entries = np.flatnonzero(signals.entry_long | signals.entry_short)
    assert np.array_equal(
        barriers.deadline[entries], entries + 500
    ), "默认最多持仓 500 根，到期按收盘平仓"
    assert np.all(barriers.deadline[barriers.deadline >= 0] >= 500)
    assert strategy.exit_mode is ExitMode.STATIC
    validate_exit_mode(strategy.exit_mode, signals)


def test_signals_do_not_look_ahead() -> None:
    frame = _dual_swing_frame()
    full, _ = _signals(frame)
    full_barriers = full.barriers
    assert full_barriers is not None

    for cut in (300, 600):
        truncated, _ = _signals(frame.iloc[: cut + 1].reset_index(drop=True))
        truncated_barriers = truncated.barriers
        assert truncated_barriers is not None
        for name in ("entry_long", "entry_short"):
            assert np.array_equal(
                getattr(full, name)[: cut + 1], getattr(truncated, name)
            ), f"{name} 在截断到 {cut} 时与整段不一致（前视）"
        assert np.allclose(
            full_barriers.stop[: cut + 1], truncated_barriers.stop, equal_nan=True
        ), "止损序列不得随未来数据变化"
        assert np.all(np.isnan(truncated_barriers.target))


def test_params_are_wired_to_sizing_and_reward_multiple() -> None:
    frame = _dual_swing_frame()
    signals, _ = _signals(
        frame,
        {
            "risk_pct": 2.5,
            "reward_multiple": 3.0,
            "initial_capital": 5_000.0,
        },
    )
    barriers = signals.barriers
    assert barriers is not None
    assert signals.sizing is not None
    assert signals.sizing.initial_capital == pytest.approx(5_000.0)
    assert signals.sizing.risk == pytest.approx(0.025)
    assert signals.sizing.reward_multiple == pytest.approx(3.0)
    assert np.all(np.isnan(barriers.target))


def test_trailing_and_time_barrier_are_configurable_and_can_be_disabled() -> None:
    frame = _dual_swing_frame()
    configured, _ = _signals(
        frame,
        {"trail_start_r": 2.0, "trail_distance_r": 0.5, "max_hold_bars": 120},
    )
    configured_barriers = configured.barriers
    assert configured_barriers is not None
    assert configured_barriers.trail is not None
    assert configured_barriers.trail.breakeven_r == pytest.approx(2.0)
    assert configured_barriers.trail.trail_r == pytest.approx(0.5)
    entries = np.flatnonzero(configured.entry_long | configured.entry_short)
    assert np.array_equal(configured_barriers.deadline[entries], entries + 120)

    disabled, _ = _signals(frame, {"trail_start_r": 0.0, "max_hold_bars": 0})
    disabled_barriers = disabled.barriers
    assert disabled_barriers is not None
    assert disabled_barriers.trail is None, "trail_start_r=0 关闭移动止损"
    assert np.all(disabled_barriers.deadline == -1), "max_hold_bars=0 关闭时间屏障"


def test_backtest_sizes_each_entry_with_cost_and_exits_have_exact_r() -> None:
    frame = _dual_swing_frame()
    strategy = AlphaFlipRiskSizing()
    params = resolve_params(strategy, {"trail_start_r": 0.0, "max_hold_bars": 0.0})
    signals = strategy.signals(frame, params)
    barriers = signals.barriers
    assert barriers is not None
    assert signals.sizing is not None

    round_trip = _COST.round_trip
    stepper = BacktestStepper(frame, signals, _SPOT, cost=_COST)
    opened_count = 0
    while not stepper.finished:
        result = stepper.step()
        for trade in result.closed:
            assert trade.exit_kind in (ExitKind.STOP, ExitKind.TARGET), (
                f"只允许止损或止盈离场，实际 {trade.exit_kind}"
            )
            assert trade.r_net == pytest.approx(
                -1.0 if trade.exit_kind is ExitKind.STOP else 10.0
            ), "含成本 R 口径：止损 -1R、10 倍止盈 +10R"
            stop = float(barriers.stop[trade.entry_index])
            expected_risk = abs(trade.entry_price - stop) + trade.entry_price * round_trip
            assert trade.risk == pytest.approx(expected_risk)
        for opened in result.opened:
            opened_count += 1
            index = opened.entry_index
            stop = float(barriers.stop[index])
            distance = abs(opened.entry_price - stop) + opened.entry_price * round_trip
            available = signals.sizing.initial_capital + result.realized_net
            expected_notional = (
                available * signals.sizing.risk * opened.entry_price / distance
            )
            assert opened.notional == pytest.approx(expected_notional), (
                f"第 {index} 根开仓名义应按当时可用资金 {available} 与含成本距离反推"
            )
            assert opened.stop == pytest.approx(stop)
            target_move = 10.0 * distance + opened.entry_price * round_trip
            expected_target = opened.entry_price + opened.direction * target_move
            assert opened.target == pytest.approx(expected_target)

    assert opened_count == int(np.count_nonzero(signals.entry_long | signals.entry_short))


def test_backtest_with_rules_disabled_exits_only_by_barriers() -> None:
    frame = _dual_swing_frame()
    signals, _ = _signals(frame, {"trail_start_r": 0.0, "max_hold_bars": 0})

    trades = run_backtest(frame, signals, _SPOT).trades

    assert trades, "夹具应产出成交"
    for trade in trades:
        assert trade.exit_kind in (ExitKind.STOP, ExitKind.TARGET)
    target_trades = [trade for trade in trades if trade.exit_kind is ExitKind.TARGET]
    stop_trades = [trade for trade in trades if trade.exit_kind is ExitKind.STOP]
    assert stop_trades, "振荡夹具应产出止损成交"
    assert all(trade.r_net == pytest.approx(-1.0) for trade in stop_trades)
    assert all(trade.r_net == pytest.approx(10.0) for trade in target_trades)


def test_backtest_default_rules_cap_holding_and_allow_timeout_exit() -> None:
    frame = _dual_swing_frame()
    signals, _ = _signals(frame)

    outcome = run_backtest(frame, signals, _SPOT)

    assert outcome.trades, "夹具应产出成交"
    for trade in outcome.trades:
        assert trade.exit_kind in (ExitKind.STOP, ExitKind.TARGET, ExitKind.TIMEOUT)
        assert trade.bars <= 500, "任何已平仓交易都不应超过 500 根时间屏障"
    assert all(position.bars <= 500 for position in outcome.open_positions)


# ---------------------------------------------------------------------------
# 注册表与参数
# ---------------------------------------------------------------------------


def test_strategy_is_registered_with_default_params() -> None:
    strategy = get_strategy("alpha_flip_risk_sizing")

    assert strategy.id == "alpha_flip_risk_sizing"
    assert strategy.name == "AlphaTrend 翻转风险定仓（10R）"
    assert strategy.family == "strategy-alpha-flip-risk-sizing"
    assert strategy.hypothesis_id == "ALPHA_FLIP_RISK_SIZING"
    assert strategy.exit_mode is ExitMode.STATIC
    assert strategy.requires_htf is False
    assert [spec.name for spec in strategy.params] == [
        "atr_period",
        "atr_multiple",
        "risk_pct",
        "reward_multiple",
        "trail_start_r",
        "trail_distance_r",
        "max_hold_bars",
        "initial_capital",
    ]
    defaults = resolve_params(strategy, {})
    assert defaults == {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "risk_pct": 1.0,
        "reward_multiple": 10.0,
        "trail_start_r": 3.0,
        "trail_distance_r": 1.0,
        "max_hold_bars": 500.0,
        "initial_capital": 100_000.0,
    }
    assert defaults == param_defaults(strategy)
    assert {"1m", "1d"} <= set(strategy.intervals)
