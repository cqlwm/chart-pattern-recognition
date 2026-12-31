"""AlphaTrend 二次跌破 V4（`alpha_double_break_v4`）的单元与集成测试。

V4 = V2 的入场与止损 + 无止盈 + 保本移动止损（浮盈达 1R 后止损移到入场价，之后不动），
并关闭反向突破出场：只有「止损 / 保本 / 反向入场」三种离场。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreakV2,
    AlphaDoubleBreakV4,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    FrameEnd,
    PositionPolicy,
    TrailingStop,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

_SPOT = Instrument(Market.SPOT, "TESTUSDT")


def _frame(seed: int = 27, sigma: float = 0.01, length: int = 1600) -> pd.DataFrame:
    """高波动夹具：确定性地产出保本止损成交（seed=27）。"""
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    close = 100.0 * np.exp(
        np.cumsum(0.0015 * np.sign(np.sin(index / 70.0)) + sigma * rng.standard_normal(length))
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


def test_v4_entries_match_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v4 = AlphaDoubleBreakV4().signals(frame, resolve_params(AlphaDoubleBreakV4(), {}))

    assert np.array_equal(v4.entry_long, v2.entry_long), "V4 不应改变入场"
    assert np.array_equal(v4.entry_short, v2.entry_short), "V4 不应改变入场"
    assert v4.barriers is not None and v2.barriers is not None
    assert np.array_equal(v4.barriers.stop, v2.barriers.stop, equal_nan=True), (
        "V4 的初始止损与 V2 一致（移动发生在引擎里）"
    )


def test_v4_has_no_target_and_no_flip_exit() -> None:
    frame = _frame()
    v4 = AlphaDoubleBreakV4().signals(frame, resolve_params(AlphaDoubleBreakV4(), {}))
    assert v4.barriers is not None

    assert np.all(np.isnan(v4.barriers.target)), "V4 没有固定止盈"
    assert not v4.exit_long.any(), "V4 关闭多头反向突破出场"
    assert not v4.exit_short.any(), "V4 关闭空头反向突破出场"


def test_v4_declares_breakeven_trailing() -> None:
    frame = _frame()
    v4 = AlphaDoubleBreakV4().signals(frame, resolve_params(AlphaDoubleBreakV4(), {}))
    assert v4.barriers is not None

    assert v4.barriers.trail == TrailingStop(breakeven_r=1.0, trail_r=None), (
        f"V4 应只做 1R 保本移动，实际 {v4.barriers.trail}"
    )


def test_v4_breakeven_exits_at_entry_price() -> None:
    frame = _frame()
    strategy = AlphaDoubleBreakV4()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    trades = run_backtest(frame, signals, _SPOT).trades

    breakeven = [
        trade
        for trade in trades
        if trade.exit_kind is ExitKind.STOP
        and trade.r_gross is not None
        and abs(trade.r_gross) < 1e-9
    ]
    assert breakeven, "夹具内应至少有一笔被打到保本价"
    for trade in breakeven:
        assert trade.exit_price == pytest.approx(trade.entry_price), (
            "保本止损的成交价就是入场价"
        )


def test_v4_only_stops_or_reverses_never_targets_or_signals() -> None:
    frame = _frame()
    strategy = AlphaDoubleBreakV4()
    trades = run_backtest(frame, strategy.signals(frame, resolve_params(strategy, {})), _SPOT).trades

    assert trades
    kinds = {trade.exit_kind for trade in trades}
    assert kinds <= {ExitKind.STOP, ExitKind.REVERSE}, f"出场原因只能是止损/反向入场，实际 {kinds}"


def test_v4_is_registered_with_v2_params_and_all_timeframes() -> None:
    strategy = get_strategy("alpha_double_break_v4")
    v2 = get_strategy("alpha_double_break_v2")

    assert strategy.family == "strategy-alpha-double-break-v4"
    assert strategy.hypothesis_id == "ALPHA_DOUBLE_BREAK_V4"
    assert [spec.name for spec in strategy.params] == ["atr_period", "atr_multiple"]
    assert resolve_params(strategy, {}) == param_defaults(strategy)
    assert strategy.intervals == ("1m", "5m", "15m", "1h", "4h", "1d")
    assert strategy.family != v2.family, "V4 必须是独立 family，台账互不污染"
    signals = strategy.signals(_frame(), resolve_params(strategy, {}))
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP
