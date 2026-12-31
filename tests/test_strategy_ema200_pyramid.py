"""AlphaTrend + EMA200 顺势金字塔策略的单元与集成测试。

规则（用户口径）
----------------
- 5m 收盘价在 EMA200 下方：`is_breakout` 每反转一次做空 100U，不看 trend 正负。
- 加仓条件：本次反转收盘价必须**低于**上一次做空的成交价；高则跳过。
- 单边一段行情最多 10 层；价格收盘 > EMA200 时全部止盈。
- 均线所在的第一根 K 线只平旧仓，不开新仓（等下一根）；多头镜像。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_ema200_pyramid import (
    AlphaEma200Pyramid,
    build_signal_frame,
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
    close: list[float],
    ema: list[float],
    breakout: list[bool],
    max_layers: int = 10,
) -> SignalFrame:
    return build_signal_frame(
        breakout=np.asarray(breakout, dtype=np.bool_),
        close=np.asarray(close, dtype=np.float64),
        ema=np.asarray(ema, dtype=np.float64),
        max_layers=max_layers,
    )


def _frame(close: list[float]) -> pd.DataFrame:
    values = np.asarray(close, dtype=np.float64)
    n = len(values)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 300,
            "open": values,
            "high": values,
            "low": values,
            "close": values,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


# ---------------------------------------------------------------------------
# 空头：入场、加仓价差、均线止盈
# ---------------------------------------------------------------------------


def test_short_entries_only_on_breakouts_below_ema_and_only_at_lower_prices() -> None:
    plan = _plan(
        close=[110.0, 110.0, 100.0, 100.0, 102.0, 99.0, 98.0, 97.0, 120.0],
        ema=[100.0, 100.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0],
        breakout=[False, False, False, True, True, True, True, True, True],
    )

    assert list(np.flatnonzero(plan.entry_short)) == [3, 5, 6, 7]
    assert list(np.flatnonzero(plan.exit_short)) == [8]
    assert list(np.flatnonzero(plan.exit_long)) == [2]


def test_short_add_is_skipped_when_breakout_price_is_not_lower() -> None:
    plan = _plan(
        close=[110.0, 100.0, 100.0, 100.0, 100.0],
        ema=[105.0] * 5,
        breakout=[False, False, True, True, True],
    )

    # 第一根在均线下方的 K 线只平旧仓，不建仓；之后同价不算更低，不加仓。
    assert list(np.flatnonzero(plan.entry_short)) == [2]


def test_short_layer_count_is_capped_at_max_layers() -> None:
    close = [100.0 - index for index in range(14)]
    plan = _plan(
        close=close,
        ema=[200.0] * 14,
        breakout=[True] * 14,
        max_layers=10,
    )

    assert int(plan.entry_short.sum()) == 10
    assert int(np.flatnonzero(plan.entry_short)[0]) == 1
    assert int(np.flatnonzero(plan.entry_short)[-1]) == 10


def test_new_session_resets_layer_count_and_reference_price() -> None:
    plan = _plan(
        close=[110.0, 100.0, 99.0, 120.0, 121.0, 130.0, 104.0, 103.0, 102.0],
        ema=[105.0] * 9,
        breakout=[False, False, True, False, False, False, False, True, True],
    )

    # 第一段只成交 99 一笔；跨过 EMA200 后新一段从 103 重新起算，
    # 即使 103 高于上一段的 99 也允许建仓，并在 102 加第二层。
    assert list(np.flatnonzero(plan.entry_short)) == [2, 7, 8]
    assert list(np.flatnonzero(plan.exit_short)) == [3]


# ---------------------------------------------------------------------------
# 多头镜像
# ---------------------------------------------------------------------------


def test_long_entries_are_mirrored_and_add_only_at_higher_prices() -> None:
    plan = _plan(
        close=[90.0, 100.0, 101.0, 99.0, 102.0, 103.0, 80.0],
        ema=[95.0] * 7,
        breakout=[False, False, True, True, True, True, True],
    )

    assert list(np.flatnonzero(plan.entry_long)) == [2, 4, 5]
    assert list(np.flatnonzero(plan.exit_long)) == [6]
    assert int(plan.entry_short.sum()) == 0


def test_long_and_short_entries_never_coexist_on_the_same_bar() -> None:
    plan = _plan(
        close=[100.0, 90.0, 95.0, 105.0, 100.0, 98.0],
        ema=[95.0] * 6,
        breakout=[True] * 6,
    )

    overlap = plan.entry_long & plan.entry_short
    assert not overlap.any(), f"同根同时触发多空：{np.flatnonzero(overlap)}"


def test_planner_marks_independent_policy_and_mark_open() -> None:
    plan = _plan(close=[100.0], ema=[90.0], breakout=[False])

    assert plan.position is PositionPolicy.INDEPENDENT
    assert plan.frame_end is FrameEnd.MARK_OPEN
    assert plan.barriers is None


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def test_planner_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="等长"):
        build_signal_frame(
            breakout=np.asarray([True, False], dtype=np.bool_),
            close=np.asarray([1.0, 2.0, 3.0], dtype=np.float64),
            ema=np.asarray([1.0, 2.0, 3.0], dtype=np.float64),
            max_layers=10,
        )


@pytest.mark.parametrize("max_layers", [0, -1])
def test_planner_rejects_non_positive_max_layers(max_layers: int) -> None:
    with pytest.raises(ValueError, match="max_layers"):
        _plan(close=[100.0], ema=[90.0], breakout=[False], max_layers=max_layers)


# ---------------------------------------------------------------------------
# 引擎集成
# ---------------------------------------------------------------------------


def test_engine_holds_every_layer_independently_until_ema_cross() -> None:
    closes = [110.0, 110.0, 100.0, 100.0, 102.0, 99.0, 98.0, 97.0, 120.0]
    frame = _frame(closes)
    plan = _plan(
        close=closes,
        ema=[100.0, 100.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0],
        breakout=[False, False, False, True, True, True, True, True, True],
    )

    trades = run_backtest(frame, plan, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 4
    assert [trade.entry_index for trade in trades] == [3, 5, 6, 7]
    assert all(trade.exit_index == 8 for trade in trades)
    assert all(trade.direction == -1 for trade in trades)
    assert [trade.exit_price for trade in trades] == [120.0] * 4


def test_engine_accepts_ten_concurrent_short_layers() -> None:
    closes = [100.0 - index for index in range(12)]
    frame = _frame(closes)
    plan = _plan(
        close=closes,
        ema=[200.0] * 12,
        breakout=[True] * 12,
        max_layers=10,
    )

    trades = run_backtest(frame, plan, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 10
    assert all(trade.exit_kind.value == "open" for trade in trades)


# ---------------------------------------------------------------------------
# 策略装配
# ---------------------------------------------------------------------------


def _oscillating_frame(length: int = 400) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 8.0 * np.sin(index / 6.0) + index * 0.05
    high = close + 0.3
    low = close - 0.3
    return pd.DataFrame(
        {
            "time": np.arange(length, dtype=np.int64) * 300,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(length, 10.0),
        }
    )


def test_strategy_wires_indicator_ema_and_planner() -> None:
    strategy = AlphaEma200Pyramid()
    frame = _oscillating_frame()

    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert signals.length == len(frame)
    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.MARK_OPEN
    assert signals.entry_short.sum() > 0
    assert signals.entry_long.sum() > 0
    assert not (signals.entry_long & signals.entry_short).any()


def test_strategy_signals_are_prefix_stable_without_lookahead() -> None:
    strategy = AlphaEma200Pyramid()
    frame = _oscillating_frame()
    params = resolve_params(strategy, {})

    full = strategy.signals(frame, params)
    for cut in (250, 320, 399):
        partial = strategy.signals(frame.iloc[:cut].reset_index(drop=True), params)
        for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
            expected = getattr(partial, name)
            actual = getattr(full, name)[:cut]
            assert np.array_equal(actual, expected), f"{name} 在截断 {cut} 处不一致"


def test_strategy_is_registered_with_defaults() -> None:
    strategy = get_strategy("alpha_ema200_pyramid")

    assert isinstance(strategy, AlphaEma200Pyramid)
    params = resolve_params(strategy, {})
    assert params["ema_period"] == 200
    assert params["max_layers"] == 10
    assert params["atr_period"] == 8
    assert params["atr_multiple"] == 1.0
    assert strategy.lifecycle is Lifecycle.RETIRED
