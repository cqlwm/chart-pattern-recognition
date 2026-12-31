"""AlphaTrend 逆信号策略（alpha_fade_flip）的单元与集成测试。

口径：S1 结构趋势（HH+HL=上涨 / LH+LL=下跌）为背景，翻转信号逆趋势时对抗——
下跌趋势的多头翻转根收盘做空（止损取最近已确认前高）、上涨趋势的空头翻转根
收盘做多（止损取最近已确认前低）、反向翻转根平仓；止损无效的入场直接跳过。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.snapshot import (
    StructureState,
    structure_state_series,
)
from chart_pattern_recognition.core.atr import atr_series
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import (
    PivotKind,
    ZigzagPivot,
    zigzag_indicator,
)
from chart_pattern_recognition.strategy.builtins.alpha_fade import (
    AlphaFadeFlip,
    select_fade_entries,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.levels import visible_pivot_series
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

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


def _pivot(kind: PivotKind, index: int, price: float, confirm: int | None) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _dual_swing_frame(length: int = 900) -> pd.DataFrame:
    """快周期翻转叠加慢周期摆动：保证下跌趋势中的多头翻转与上涨趋势中的空头翻转都出现。"""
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


def _context(frame: pd.DataFrame) -> Context:
    result = zigzag_indicator(frame)
    close = frame["close"].to_numpy(dtype=np.float64)
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        close,
        period=8,
    )
    trend = result.df["trend"].to_numpy(dtype=np.int64)
    breakout = result.df["is_breakout"].to_numpy(dtype=np.bool_)
    states = structure_state_series(frame, result.pivots, atr)
    return Context(
        breakout=breakout,
        trend=trend,
        states=states,
        prior_high=visible_pivot_series(result.pivots, len(frame), PivotKind.HIGH),
        prior_low=visible_pivot_series(result.pivots, len(frame), PivotKind.LOW),
        close=close,
    )


class Context:
    """集成测试用的行情上下文。"""

    def __init__(
        self,
        *,
        breakout: NDArray[np.bool_],
        trend: NDArray[np.int64],
        states: tuple[StructureState, ...],
        prior_high: NDArray[np.float64],
        prior_low: NDArray[np.float64],
        close: NDArray[np.float64],
    ) -> None:
        self.breakout = breakout
        self.trend = trend
        self.states = states
        self.prior_high = prior_high
        self.prior_low = prior_low
        self.close = close

    @property
    def bull_flip(self) -> NDArray[np.bool_]:
        return self.breakout & (self.trend > 0)

    @property
    def bear_flip(self) -> NDArray[np.bool_]:
        return self.breakout & (self.trend < 0)

    @property
    def downtrend(self) -> NDArray[np.bool_]:
        return np.array([s is StructureState.DOWNTREND for s in self.states], dtype=np.bool_)

    @property
    def uptrend(self) -> NDArray[np.bool_]:
        return np.array([s is StructureState.UPTREND for s in self.states], dtype=np.bool_)


# ---------------------------------------------------------------------------
# visible_pivot_series：最近已确认折点的逐 bar 可见序列
# ---------------------------------------------------------------------------


def test_visible_pivot_series_fills_from_confirm_index_forward() -> None:
    pivots = [
        _pivot(PivotKind.HIGH, index=10, price=105.0, confirm=20),
        _pivot(PivotKind.HIGH, index=30, price=110.0, confirm=40),
    ]

    series = visible_pivot_series(pivots, 50, PivotKind.HIGH)

    assert np.all(np.isnan(series[:20])), "confirm 之前不可见"
    assert np.all(series[20:40] == 105.0), "第一个已确认高点生效"
    assert np.all(series[40:] == 110.0), "更新的已确认高点覆盖旧值"


def test_visible_pivot_series_ignores_other_kind_and_unconfirmed() -> None:
    pivots = [
        _pivot(PivotKind.LOW, index=5, price=90.0, confirm=15),
        _pivot(PivotKind.HIGH, index=10, price=105.0, confirm=None),
        _pivot(PivotKind.HIGH, index=12, price=108.0, confirm=25),
    ]

    high = visible_pivot_series(pivots, 40, PivotKind.HIGH)
    low = visible_pivot_series(pivots, 40, PivotKind.LOW)

    assert np.all(np.isnan(high[:25])), "未确认高点不可见"
    assert np.all(high[25:] == 108.0)
    assert np.all(low[15:] == 90.0)


def test_visible_pivot_series_empty_pivots_returns_all_nan() -> None:
    series = visible_pivot_series([], 10, PivotKind.HIGH)

    assert series.shape == (10,)
    assert np.all(np.isnan(series))


# ---------------------------------------------------------------------------
# select_fade_entries：入场选择与止损赋予
# ---------------------------------------------------------------------------


def test_short_entry_at_bull_flip_in_downtrend_with_prior_high_above_close() -> None:
    length = 4
    selection = select_fade_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        downtrend=_flags(length, range(length)),
        uptrend=np.zeros(length, dtype=np.bool_),
        prior_high=_levels(length, {1: 110.0}),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        close=np.array([100.0, 105.0, 106.0, 107.0]),
    )

    assert selection.entry_short.tolist() == [False, True, False, False]
    assert selection.entry_long.tolist() == [False, False, False, False]
    assert selection.stop[1] == 110.0, "止损取最近已确认前高"
    assert np.isnan(selection.stop[0])
    assert np.isnan(selection.stop[2])
    assert np.isnan(selection.stop[3])


@pytest.mark.parametrize("level", [104.0, 105.0])
def test_short_entry_skipped_when_prior_high_not_strictly_above_close(level: float) -> None:
    length = 3
    selection = select_fade_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        downtrend=_flags(length, range(length)),
        uptrend=np.zeros(length, dtype=np.bool_),
        prior_high=_levels(length, {1: level}),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        close=np.array([100.0, 105.0, 106.0]),
    )

    assert not selection.entry_short.any(), f"前高 {level} 不高于收盘 105.0，应跳过"
    assert np.isnan(selection.stop[1])


def test_short_entry_skipped_when_prior_high_missing() -> None:
    length = 3
    selection = select_fade_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=np.zeros(length, dtype=np.bool_),
        downtrend=_flags(length, range(length)),
        uptrend=np.zeros(length, dtype=np.bool_),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        close=np.full(length, 105.0),
    )

    assert not selection.entry_short.any(), "没有已确认前高时无法放置止损，应跳过"


def test_long_entry_at_bear_flip_in_uptrend_with_prior_low_below_close() -> None:
    length = 4
    selection = select_fade_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        downtrend=np.zeros(length, dtype=np.bool_),
        uptrend=_flags(length, range(length)),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        prior_low=_levels(length, {1: 95.0}),
        close=np.array([100.0, 100.0, 101.0, 102.0]),
    )

    assert selection.entry_long.tolist() == [False, True, False, False]
    assert selection.entry_short.tolist() == [False, False, False, False]
    assert selection.stop[1] == 95.0, "止损取最近已确认前低"
    assert np.isnan(selection.stop[0])


@pytest.mark.parametrize("level", [100.0, 101.0])
def test_long_entry_skipped_when_prior_low_not_strictly_below_close(level: float) -> None:
    length = 3
    selection = select_fade_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        downtrend=np.zeros(length, dtype=np.bool_),
        uptrend=_flags(length, range(length)),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        prior_low=_levels(length, {1: level}),
        close=np.array([99.0, 100.0, 101.0]),
    )

    assert not selection.entry_long.any(), f"前低 {level} 不低于收盘 100.0，应跳过"
    assert np.isnan(selection.stop[1])


def test_long_entry_skipped_when_prior_low_missing() -> None:
    length = 3
    selection = select_fade_entries(
        bull_flip=np.zeros(length, dtype=np.bool_),
        bear_flip=_flags(length, [1]),
        downtrend=np.zeros(length, dtype=np.bool_),
        uptrend=_flags(length, range(length)),
        prior_high=np.full(length, np.nan, dtype=np.float64),
        prior_low=np.full(length, np.nan, dtype=np.float64),
        close=np.full(length, 100.0),
    )

    assert not selection.entry_long.any(), "没有已确认前低时无法放置止损，应跳过"


def test_flip_in_wrong_trend_direction_is_ignored() -> None:
    """下跌趋势中的空头翻转与上涨趋势中的多头翻转是顺势信号，不在逆信号策略里交易。"""
    length = 4
    selection = select_fade_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=_flags(length, [2]),
        downtrend=_flags(length, [2]),
        uptrend=_flags(length, [1]),
        prior_high=_levels(length, {1: 110.0}),
        prior_low=_levels(length, {2: 90.0}),
        close=np.array([100.0, 100.0, 100.0, 100.0]),
    )

    assert not selection.entry_short.any(), "上涨趋势中的多头翻转不是逆信号"
    assert not selection.entry_long.any(), "下跌趋势中的空头翻转不是逆信号"


def test_flip_without_trend_context_is_ignored() -> None:
    """区间与未知结构（downtrend/uptrend 均为 False）不产生任何入场。"""
    length = 4
    selection = select_fade_entries(
        bull_flip=_flags(length, [1]),
        bear_flip=_flags(length, [2]),
        downtrend=np.zeros(length, dtype=np.bool_),
        uptrend=np.zeros(length, dtype=np.bool_),
        prior_high=_levels(length, {1: 110.0}),
        prior_low=_levels(length, {2: 90.0}),
        close=np.full(length, 100.0),
    )

    assert not selection.entry_short.any()
    assert not selection.entry_long.any()
    assert np.all(np.isnan(selection.stop)), "没有入场就没有止损"


# ---------------------------------------------------------------------------
# 集成：signals() 的接线契约与引擎行为
# ---------------------------------------------------------------------------


def _signals(frame: pd.DataFrame) -> tuple[SignalFrame, Context]:
    strategy = AlphaFadeFlip()
    params = resolve_params(strategy, {})
    return strategy.signals(frame, params), _context(frame)


def test_signals_entries_follow_trend_flip_stop_contract() -> None:
    frame = _dual_swing_frame()
    signals, context = _signals(frame)
    barriers = signals.barriers
    assert barriers is not None, "逆信号策略必须带止损屏障"

    entry_short = np.flatnonzero(signals.entry_short)
    entry_long = np.flatnonzero(signals.entry_long)
    assert len(entry_short) > 0, "夹具应产出空头入场"
    assert len(entry_long) > 0, "夹具应产出多头入场"

    for index in entry_short:
        i = int(index)
        assert context.bull_flip[i], f"第 {i} 根空头入场必须是多头翻转根"
        assert context.states[i] is StructureState.DOWNTREND, (
            f"第 {i} 根空头入场必须处于下跌趋势，实际 {context.states[i]}"
        )
        assert context.prior_high[i] > context.close[i], (
            f"第 {i} 根前高 {context.prior_high[i]} 必须高于收盘 {context.close[i]}"
        )
        assert float(barriers.stop[i]) == pytest.approx(context.prior_high[i])

    for index in entry_long:
        i = int(index)
        assert context.bear_flip[i], f"第 {i} 根多头入场必须是空头翻转根"
        assert context.states[i] is StructureState.UPTREND, (
            f"第 {i} 根多头入场必须处于上涨趋势，实际 {context.states[i]}"
        )
        assert context.prior_low[i] < context.close[i], (
            f"第 {i} 根前低 {context.prior_low[i]} 必须低于收盘 {context.close[i]}"
        )
        assert float(barriers.stop[i]) == pytest.approx(context.prior_low[i])


def test_signals_exits_are_exactly_the_reverse_flips() -> None:
    frame = _dual_swing_frame()
    signals, context = _signals(frame)

    assert np.array_equal(signals.exit_short, context.bear_flip), "空头单在空头翻转根平仓"
    assert np.array_equal(signals.exit_long, context.bull_flip), "多头单在多头翻转根平仓"
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP


def test_backtest_trades_exit_at_reverse_flip_or_structure_stop() -> None:
    frame = _dual_swing_frame()
    signals, context = _signals(frame)
    barriers = signals.barriers
    assert barriers is not None, "逆信号策略必须带止损屏障"

    trades = run_backtest(frame, signals, Instrument(Market.SPOT, "TESTUSDT")).trades

    assert trades, "夹具应产出成交"
    for trade in trades:
        entry = trade.entry_index
        assert trade.exit_kind in (ExitKind.SIGNAL, ExitKind.STOP), (
            f"出场原因只能是反向翻转或结构止损，实际 {trade.exit_kind}"
        )
        assert trade.risk is not None and trade.risk > 0.0, "每笔成交都应带有效止损风险"
        if trade.direction < 0:
            assert context.bull_flip[entry], f"空头入场根 {entry} 必须是多头翻转根"
            assert context.states[entry] is StructureState.DOWNTREND
            stop = float(barriers.stop[entry])
            assert stop == pytest.approx(context.prior_high[entry])
            if trade.exit_kind is ExitKind.STOP:
                assert trade.exit_price == pytest.approx(stop), "止损成交价就是前高"
            else:
                assert context.bear_flip[trade.exit_index], "信号出场必须在空头翻转根"
        else:
            assert context.bear_flip[entry], f"多头入场根 {entry} 必须是空头翻转根"
            assert context.states[entry] is StructureState.UPTREND
            stop = float(barriers.stop[entry])
            assert stop == pytest.approx(context.prior_low[entry])
            if trade.exit_kind is ExitKind.STOP:
                assert trade.exit_price == pytest.approx(stop), "止损成交价就是前低"
            else:
                assert context.bull_flip[trade.exit_index], "信号出场必须在多头翻转根"


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_fade_flip_is_registered_with_default_params() -> None:
    strategy = get_strategy("alpha_fade_flip")

    assert strategy.family == "strategy-alpha-fade-flip"
    assert strategy.hypothesis_id == "ALPHA_FADE_FLIP"
    assert [spec.name for spec in strategy.params] == ["atr_period", "atr_multiple"]
    assert resolve_params(strategy, {}) == param_defaults(strategy)


def test_fade_flip_supports_1m_and_1d_timeframes() -> None:
    strategy = get_strategy("alpha_fade_flip")

    assert {"1m", "1d"} <= set(strategy.intervals), (
        f"{strategy.name} 应支持 1m 与 1d，实际 {strategy.intervals}"
    )
