"""AlphaTrend 二次跌破 V5（`alpha_double_break_v5`）的单元与集成测试。

V5 = V2 的入场、`require_favorable` 与段极值止损 + 只反向信号离场：
多头等下一个看跌 `is_breakout`、空头等下一个看涨 `is_breakout`；
无固定止盈、无移动止损，`SINGLE` + `DROP`。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreakV2,
    AlphaDoubleBreakV5,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    FrameEnd,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

_SPOT = Instrument(Market.SPOT, "TESTUSDT")


def _frame(seed: int = 27, length: int = 1600) -> pd.DataFrame:
    """与 V4 测试同源的高波动夹具，便于横向对照。"""
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    close = 100.0 * np.exp(
        np.cumsum(
            0.0015 * np.sign(np.sin(index / 70.0)) + 0.01 * rng.standard_normal(length)
        )
    )
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


# ---------------------------------------------------------------------------
# 入场与止损：与 V2 逐根一致
# ---------------------------------------------------------------------------


def test_v5_entries_and_stops_match_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v5 = AlphaDoubleBreakV5().signals(frame, resolve_params(AlphaDoubleBreakV5(), {}))

    assert np.array_equal(v5.entry_long, v2.entry_long), "V5 不应改变多头入场"
    assert np.array_equal(v5.entry_short, v2.entry_short), "V5 不应改变空头入场"
    assert v5.barriers is not None and v2.barriers is not None
    assert np.array_equal(v5.barriers.stop, v2.barriers.stop, equal_nan=True), (
        "V5 的段极值止损应与 V2 一致"
    )


# ---------------------------------------------------------------------------
# 出场：与 V2 完全镜像
# ---------------------------------------------------------------------------


def test_v5_exits_are_the_mirror_of_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v5 = AlphaDoubleBreakV5().signals(frame, resolve_params(AlphaDoubleBreakV5(), {}))

    assert np.array_equal(v5.exit_long, v2.exit_short), (
        "V5 多头离场应等于 V2 的空头同向信号"
    )
    assert np.array_equal(v5.exit_short, v2.exit_long), (
        "V5 空头离场应等于 V2 的多头同向信号"
    )
    assert v5.exit_long.sum() > 0, "夹具应产出 V5 多头离场"
    assert v5.exit_short.sum() > 0, "夹具应产出 V5 空头离场"


def test_v5_has_no_target_and_no_trailing() -> None:
    frame = _frame()
    v5 = AlphaDoubleBreakV5().signals(frame, resolve_params(AlphaDoubleBreakV5(), {}))

    assert v5.barriers is not None
    assert np.all(np.isnan(v5.barriers.target)), "V5 关闭固定止盈"
    assert v5.barriers.trail is None, "V5 不启用移动止损"
    assert v5.position is PositionPolicy.SINGLE
    assert v5.frame_end is FrameEnd.DROP


# ---------------------------------------------------------------------------
# 引擎集成：信号出场的趋势符号必须与持仓相反
# ---------------------------------------------------------------------------


def test_signal_exits_always_fire_on_the_opposite_flip() -> None:
    frame = _frame()
    trend = alpha_trend_indicator(frame)["trend"].to_numpy(dtype=np.int64)
    v5 = AlphaDoubleBreakV5().signals(frame, resolve_params(AlphaDoubleBreakV5(), {}))

    trades = run_backtest(frame, v5, _SPOT).trades

    signal_exits = [trade for trade in trades if trade.exit_kind is ExitKind.SIGNAL]
    assert signal_exits, "夹具应产出至少一笔信号出场"
    for trade in signal_exits:
        assert int(np.sign(trend[trade.exit_index])) == -trade.direction, (
            f"第 {trade.exit_index} 根信号出场的趋势符号必须与持仓相反："
            f"dir={trade.direction}, trend={trend[trade.exit_index]}"
        )


def test_v5_holds_longer_than_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v5 = AlphaDoubleBreakV5().signals(frame, resolve_params(AlphaDoubleBreakV5(), {}))

    v2_bars = [trade.bars for trade in run_backtest(frame, v2, _SPOT).trades]
    v5_bars = [trade.bars for trade in run_backtest(frame, v5, _SPOT).trades]

    assert v2_bars and v5_bars
    assert float(np.median(v5_bars)) > float(np.median(v2_bars)), (
        f"V5 应比 V2 持有更久：V5 中位 {np.median(v5_bars)}，V2 中位 {np.median(v2_bars)}"
    )


# ---------------------------------------------------------------------------
# 无前视与注册表
# ---------------------------------------------------------------------------


def test_v5_signals_are_prefix_stable_without_lookahead() -> None:
    frame = _frame()
    strategy = AlphaDoubleBreakV5()
    params = resolve_params(strategy, {})

    full = strategy.signals(frame, params)
    for cut in (900, 1200, 1599):
        partial = strategy.signals(frame.iloc[:cut].reset_index(drop=True), params)
        for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
            assert np.array_equal(
                getattr(partial, name), getattr(full, name)[:cut]
            ), f"{name} 在截断 {cut} 处不一致"


def test_v5_is_registered_with_v2_entry_and_opposite_exit() -> None:
    strategy = get_strategy("alpha_double_break_v5")

    assert isinstance(strategy, AlphaDoubleBreakV5)
    assert strategy.require_favorable is True
    assert strategy.risk_reward is None
    assert strategy.trail is None
    assert param_defaults(strategy) == param_defaults(get_strategy("alpha_double_break_v2"))
    assert set(strategy.intervals) == {"1m", "5m", "15m", "1h", "4h", "1d"}
