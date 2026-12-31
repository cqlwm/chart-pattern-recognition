"""HTF AlphaTrend 方向 + LTF 回调金字塔的单元与集成测试。

冻结规则（PR-1 / PR-2）
-----------------------
- 上位周期 AlphaTrend `trend` 的符号定方向；只用最后一根**已收盘**的 HTF bar。
- 本周期 `is_breakout` 且方向与 HTF 一致才入场；首层必须处于回调
  （多头：收盘在 EMA 下方；空头：收盘在 EMA 上方），可叠加距本轮极值的 ATR 回撤。
- 加仓只在比上次成交价更有利时发生，单边每轮最多 `max_layers` 层。
- HTF 符号翻转时全部平仓；翻转当根不开新仓；层数与参考价在新一轮重置。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_htf_pyramid import (
    AlphaHtfPyramid,
    align_htf_sign,
    plan_htf_pyramid,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    FrameEnd,
    Lifecycle,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_NO_COST = CostModel(fee=0.0, slippage=0.0)
_SPOT = Instrument(Market.SPOT, "TESTUSDT")


def _plan(
    *,
    htf_sign: list[int],
    close: list[float],
    ema: list[float],
    breakout: list[bool],
    trend: list[int],
    atr: list[float] | None = None,
    max_layers: int = 10,
    pullback_atr: float = 0.0,
) -> SignalFrame:
    n = len(close)
    values = np.asarray(close, dtype=np.float64)
    return plan_htf_pyramid(
        htf_sign=np.asarray(htf_sign, dtype=np.int64),
        breakout=np.asarray(breakout, dtype=np.bool_),
        ltf_trend=np.asarray(trend, dtype=np.int64),
        close=values,
        high=values + 0.5,
        low=values - 0.5,
        ema=np.asarray(ema, dtype=np.float64),
        atr=np.asarray(atr if atr is not None else [1.0] * n, dtype=np.float64),
        max_layers=max_layers,
        pullback_atr=pullback_atr,
    )


def _frame(close: list[float]) -> pd.DataFrame:
    values = np.asarray(close, dtype=np.float64)
    n = len(values)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 300,
            "open": values,
            "high": values + 0.5,
            "low": values - 0.5,
            "close": values,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


# ---------------------------------------------------------------------------
# HTF 因果对齐
# ---------------------------------------------------------------------------


def test_htf_sign_uses_only_the_last_closed_bar() -> None:
    ltf_times = np.asarray([300, 3600, 3900, 7200, 7500], dtype=np.int64)
    htf_times = np.asarray([0, 3600, 7200], dtype=np.int64)
    htf_trend = np.asarray([1, -1, 1], dtype=np.int64)

    sign = align_htf_sign(ltf_times, htf_times, htf_trend, 3600)

    # 300 时尚无已收盘 1h bar；3600 用 0 点那根；7200 用 3600 点那根。
    assert sign.tolist() == [0, 1, 1, -1, -1]


# ---------------------------------------------------------------------------
# 首层：方向、回调、对齐
# ---------------------------------------------------------------------------


def test_first_long_requires_aligned_breakout_and_close_below_ema() -> None:
    plan = _plan(
        htf_sign=[1, 1, 1, 1, 1],
        close=[100.0, 99.0, 98.0, 99.0, 100.0],
        ema=[100.0] * 5,
        breakout=[False, False, True, True, True],
        trend=[0, 0, 1, 1, 1],
    )

    assert list(np.flatnonzero(plan.entry_long)) == [2, 3, 4]
    assert int(plan.entry_short.sum()) == 0


def test_first_long_is_skipped_when_price_is_not_in_pullback() -> None:
    plan = _plan(
        htf_sign=[1, 1, 1, 1],
        close=[100.0, 101.0, 102.0, 99.0],
        ema=[100.0] * 4,
        breakout=[False, True, True, True],
        trend=[0, 1, 1, 1],
    )

    # 101/102 都在 EMA 上方，不是回调；只有 99 才建首层。
    assert list(np.flatnonzero(plan.entry_long)) == [3]


def test_first_long_is_skipped_when_ltf_flip_is_counter_trend() -> None:
    plan = _plan(
        htf_sign=[1, 1, 1, 1],
        close=[100.0, 99.0, 98.0, 97.0],
        ema=[100.0] * 4,
        breakout=[False, True, True, True],
        trend=[0, -1, -1, 1],
    )

    assert list(np.flatnonzero(plan.entry_long)) == [3]


def test_atr_retracement_filter_requires_depth() -> None:
    plan = _plan(
        htf_sign=[1, 1, 1, 1],
        close=[100.0, 99.5, 99.0, 97.0],
        ema=[100.0] * 4,
        breakout=[False, True, True, True],
        trend=[0, 1, 1, 1],
        atr=[1.0] * 4,
        pullback_atr=2.0,
    )

    # 极值 100.5（high），回调深度：bar1 1.0、bar2 1.5、bar3 3.5；阈值 2ATR。
    assert list(np.flatnonzero(plan.entry_long)) == [3]


# ---------------------------------------------------------------------------
# 加仓与层数
# ---------------------------------------------------------------------------


def test_adds_only_at_more_favorable_prices_and_caps_layers() -> None:
    plan = _plan(
        htf_sign=[1] * 7,
        close=[100.0, 99.0, 98.0, 100.0, 101.0, 102.0, 103.0],
        ema=[100.0] * 7,
        breakout=[False, True, True, True, True, True, True],
        trend=[0, 1, 1, 1, 1, 1, 1],
        max_layers=3,
    )

    # bar1 首层 99；bar2 98 更低 → 跳过；bar3 100、bar4 101 加满 3 层后停止。
    assert list(np.flatnonzero(plan.entry_long)) == [1, 3, 4]


def test_short_mirror() -> None:
    plan = _plan(
        htf_sign=[-1, -1, -1, -1],
        close=[100.0, 101.0, 100.5, 100.0],
        ema=[100.0] * 4,
        breakout=[False, True, True, True],
        trend=[0, -1, -1, -1],
    )

    # 空头回调 = 收盘在 EMA 上方；首层 101，之后只在更低价加仓。
    assert list(np.flatnonzero(plan.entry_short)) == [1, 2, 3]
    assert int(plan.entry_long.sum()) == 0


# ---------------------------------------------------------------------------
# HTF 翻转：全平、重置、当根不入场
# ---------------------------------------------------------------------------


def test_htf_flip_closes_everything_and_resets_cycle() -> None:
    plan = _plan(
        htf_sign=[1, 1, 1, -1, -1, -1],
        close=[100.0, 99.0, 98.0, 97.0, 96.0, 95.0],
        ema=[100.0, 100.0, 100.0, 100.0, 95.0, 95.0],
        breakout=[False, False, True, True, True, False],
        trend=[0, 0, 1, -1, -1, -1],
    )

    assert list(np.flatnonzero(plan.exit_long)) == [3]
    # 翻转当根 3 不开空；bar4 收盘 96 > EMA95，才是空头回调首层。
    assert list(np.flatnonzero(plan.entry_short)) == [4]
    assert int(plan.entry_long.sum()) == 1


def test_new_htf_cycle_restarts_layer_count_and_reference_price() -> None:
    plan = _plan(
        htf_sign=[1, 1, -1, -1, 1, 1],
        close=[100.0, 99.0, 105.0, 104.0, 103.0, 106.0],
        ema=[100.0, 100.0, 100.0, 100.0, 100.0, 110.0],
        breakout=[False, True, False, False, False, True],
        trend=[0, 1, 0, -1, -1, 1],
        max_layers=1,
    )

    # max_layers=1：若层数不重置，bar5 会被挡住；翻转后新周期重新允许首层。
    assert list(np.flatnonzero(plan.entry_long)) == [1, 5]


# ---------------------------------------------------------------------------
# 参数校验与契约
# ---------------------------------------------------------------------------


def test_plan_marks_independent_policy_and_mark_open() -> None:
    plan = _plan(
        htf_sign=[1],
        close=[100.0],
        ema=[100.0],
        breakout=[False],
        trend=[0],
    )

    assert plan.position is PositionPolicy.INDEPENDENT
    assert plan.frame_end is FrameEnd.MARK_OPEN


def test_plan_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="等长"):
        plan_htf_pyramid(
            htf_sign=np.asarray([1, 1], dtype=np.int64),
            breakout=np.asarray([True], dtype=np.bool_),
            ltf_trend=np.asarray([1], dtype=np.int64),
            close=np.asarray([1.0], dtype=np.float64),
            high=np.asarray([1.0], dtype=np.float64),
            low=np.asarray([1.0], dtype=np.float64),
            ema=np.asarray([1.0], dtype=np.float64),
            atr=np.asarray([1.0], dtype=np.float64),
            max_layers=10,
            pullback_atr=0.0,
        )


# ---------------------------------------------------------------------------
# 引擎集成
# ---------------------------------------------------------------------------


def test_engine_holds_layers_and_exits_on_htf_flip() -> None:
    closes = [100.0, 99.0, 100.0, 101.0, 110.0]
    frame = _frame(closes)
    plan = _plan(
        htf_sign=[1, 1, 1, 1, -1],
        close=closes,
        ema=[100.0] * 5,
        breakout=[False, True, True, True, True],
        trend=[0, 1, 1, 1, -1],
    )

    trades = run_backtest(frame, plan, _SPOT, cost=_NO_COST).trades

    assert [trade.entry_index for trade in trades] == [1, 2, 3]
    assert all(trade.exit_index == 4 for trade in trades)
    assert all(trade.direction == 1 for trade in trades)


# ---------------------------------------------------------------------------
# 策略装配与无前视
# ---------------------------------------------------------------------------


def _synthetic_5m(length: int = 600) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 10.0 * np.sin(index / 30.0) + index * 0.02
    return pd.DataFrame(
        {
            "time": np.arange(length, dtype=np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": np.full(length, 10.0),
        }
    )


def _resample_1h(frame: pd.DataFrame) -> pd.DataFrame:
    times = frame["time"].to_numpy(dtype=np.int64)
    buckets = times // 3600
    unique = np.unique(buckets)
    starts = np.searchsorted(buckets, unique, side="left")
    ends = np.searchsorted(buckets, unique, side="right")
    opens = frame["open"].to_numpy(dtype=np.float64)
    highs = frame["high"].to_numpy(dtype=np.float64)
    lows = frame["low"].to_numpy(dtype=np.float64)
    closes = frame["close"].to_numpy(dtype=np.float64)
    volumes = frame["volume"].to_numpy(dtype=np.float64)
    rows = unique.shape[0]
    open_out = np.empty(rows, dtype=np.float64)
    high_out = np.empty(rows, dtype=np.float64)
    low_out = np.empty(rows, dtype=np.float64)
    close_out = np.empty(rows, dtype=np.float64)
    volume_out = np.empty(rows, dtype=np.float64)
    for row, (start, end) in enumerate(zip(starts.tolist(), ends.tolist())):
        open_out[row] = opens[start]
        high_out[row] = highs[start:end].max()
        low_out[row] = lows[start:end].min()
        close_out[row] = closes[end - 1]
        volume_out[row] = volumes[start:end].sum()
    return pd.DataFrame(
        {
            "time": unique * 3600,
            "open": open_out,
            "high": high_out,
            "low": low_out,
            "close": close_out,
            "volume": volume_out,
        }
    )


def test_strategy_signals_are_prefix_stable_without_lookahead() -> None:
    strategy = AlphaHtfPyramid()
    frame = _synthetic_5m()
    htf = _resample_1h(frame)
    params = resolve_params(strategy, {})

    full = strategy.signals(frame, params, htf=htf)
    for cut in (400, 500, 599):
        partial = strategy.signals(
            frame.iloc[:cut].reset_index(drop=True), params, htf=htf
        )
        for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
            assert np.array_equal(
                getattr(partial, name), getattr(full, name)[:cut]
            ), f"{name} 在截断 {cut} 处不一致"


def test_strategy_requires_htf_context() -> None:
    strategy = AlphaHtfPyramid()

    with pytest.raises(ValueError, match="上位周期"):
        strategy.signals(_synthetic_5m(), resolve_params(strategy, {}))


def test_strategy_is_registered_with_frozen_defaults() -> None:
    strategy = get_strategy("alpha_htf_pyramid")
    params = resolve_params(strategy, {})

    assert isinstance(strategy, AlphaHtfPyramid)
    assert params["htf_minutes"] == 60
    assert params["ema_period"] == 200
    assert params["max_layers"] == 10
    assert params["pullback_atr"] == 0.0
    assert params["atr_period"] == 8
    assert params["atr_multiple"] == 1.0
    assert strategy.lifecycle is Lifecycle.RETIRED
