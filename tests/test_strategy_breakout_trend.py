"""突破顺势 A（多头）策略：信号、结构止损、追踪、期限与参数校验。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.atr import atr_series
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.strategy.builtins.breakout_trend import (
    BreakoutTrendLong,
    stop_levels,
    swing_low_path,
)
from chart_pattern_recognition.strategy.contracts import (
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.errors import InvalidParamsError
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)


def _frame(close: np.ndarray, high: np.ndarray, low: np.ndarray) -> pd.DataFrame:
    n = len(close)
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 10.0),
        }
    )


def _breakout_frame() -> pd.DataFrame:
    """200 根上涨 → 横盘 → 挖坑 125 → 恢复 → 260 根收盘 135 突破。"""
    n = 320
    close = np.full(n, 130.0)
    high = np.full(n, 131.0)
    low = np.full(n, 129.0)
    base = np.linspace(100.0, 130.0, 200)
    close[:200] = base
    high[:200] = base + 0.4
    low[:200] = base - 0.4
    high[229] = 131.5
    high[230] = 132.0
    high[231] = 131.5
    close[235] = 126.0
    high[235] = 130.5
    low[235] = 125.0
    close[236:242] = 129.0
    high[236:242] = 130.0
    low[236:242] = 128.0
    close[260] = 135.0
    high[260] = 136.0
    low[260] = 129.5
    close[261:] = 135.0
    high[261:] = 136.0
    low[261:] = 134.0
    return _frame(close, high, low)


def _flat_frame() -> pd.DataFrame:
    """长期 150 → 100 的下跌让 EMA200 下行，随后一根 110 的突破不算顺势。"""
    n = 320
    close = np.full(n, 150.0)
    close[200:] = 100.0
    close[260] = 110.0
    close[261:] = 110.0
    return _frame(close, close + 0.5, close - 0.5)


def _downtrend_frame() -> pd.DataFrame:
    n = 320
    close = np.linspace(140.0, 100.0, n)
    return _frame(close, close + 0.4, close - 0.4)


def _signals() -> SignalFrame:
    strategy = BreakoutTrendLong()
    frame = _breakout_frame()
    return strategy.signals(frame, resolve_params(strategy, {}))


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registry_exposes_breakout_trend_long() -> None:
    strategy = get_strategy("breakout_trend_long")

    assert strategy.family == "strategy-breakout-trend-long"
    assert strategy.intervals == ("1h",)
    assert strategy.requires_htf is False
    names = {spec.name for spec in strategy.params}
    assert {
        "breakout_lookback",
        "ema_period",
        "ema_slope_bars",
        "atr_period",
        "stop_buffer_atr",
        "trail_buffer_atr",
        "max_hold_h",
        "cooldown_bars",
    } <= names


# ---------------------------------------------------------------------------
# 入场
# ---------------------------------------------------------------------------


def test_signals_enter_long_on_breakout_with_rising_ema() -> None:
    signals = _signals()

    assert bool(signals.entry_long[260]) is True
    assert not bool(signals.entry_long[259]), "突破前一根不能入场"
    assert not bool(signals.entry_short.any()), "A 分支只做多"
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.MARK_OPEN
    assert signals.cooldown_bars == 24


def test_breakout_without_rising_ema_is_ignored() -> None:
    strategy = BreakoutTrendLong()
    frame = _flat_frame()

    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert not bool(signals.entry_long.any()), "EMA 没有上行，突破不算顺势"


def test_downtrend_never_enters() -> None:
    strategy = BreakoutTrendLong()
    frame = _downtrend_frame()

    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert not bool(signals.entry_long.any())
    assert not bool(signals.entry_short.any())


# ---------------------------------------------------------------------------
# 结构止损与追踪
# ---------------------------------------------------------------------------


def test_stop_uses_last_confirmed_swing_low() -> None:
    strategy = BreakoutTrendLong()
    frame = _breakout_frame()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        14,
    )
    assert signals.barriers is not None

    expected = 125.0 - 0.5 * atr[260]
    trail_stop = signals.barriers.trail_stop
    assert trail_stop is not None
    assert float(signals.barriers.stop[260]) == pytest.approx(expected)
    assert float(trail_stop[260]) == pytest.approx(expected)


def test_trail_path_rises_with_new_confirmed_swing() -> None:
    swings = (
        Swing(index=235, confirm_index=237, kind=PivotKind.LOW, price=125.0, amplitude_atr=2.9),
        Swing(index=250, confirm_index=252, kind=PivotKind.LOW, price=128.0, amplitude_atr=1.2),
    )

    path = swing_low_path(swings, length=256)

    assert np.isnan(path[236])
    assert float(path[237]) == pytest.approx(125.0)
    assert float(path[251]) == pytest.approx(125.0)
    assert float(path[252]) == pytest.approx(128.0), "新低点确认后才替换"


def test_swing_low_path_ignores_highs() -> None:
    swings = (
        Swing(index=10, confirm_index=12, kind=PivotKind.HIGH, price=120.0, amplitude_atr=1.0),
    )

    path = swing_low_path(swings, length=20)

    assert np.isnan(path).all()


def test_stop_levels_fall_back_to_prior_low_without_swing() -> None:
    close = np.array([135.0, 135.0], dtype=np.float64)
    prior_low = np.array([119.0, np.nan], dtype=np.float64)
    swing_low = np.array([np.nan, np.nan], dtype=np.float64)
    atr = np.array([2.0, 2.0], dtype=np.float64)

    stop = stop_levels(close=close, prior_low=prior_low, swing_low=swing_low, atr=atr, buffer_atr=0.5)

    assert float(stop[0]) == pytest.approx(118.0), "无 swing 时用前 20 根低点 − 0.5 ATR"
    assert np.isnan(stop[1]), "前 20 根低点也没有时不能入场"


def test_stop_levels_clamp_to_close_when_swing_is_above_entry() -> None:
    close = np.array([100.0], dtype=np.float64)
    prior_low = np.array([90.0], dtype=np.float64)
    swing_low = np.array([101.0], dtype=np.float64)
    atr = np.array([2.0], dtype=np.float64)

    stop = stop_levels(close=close, prior_low=prior_low, swing_low=swing_low, atr=atr, buffer_atr=0.5)

    assert float(stop[0]) == pytest.approx(99.0), "结构在入场价上方时以收盘价为基准"


# ---------------------------------------------------------------------------
# 期限与因果性
# ---------------------------------------------------------------------------


def test_deadline_is_max_hold_bars() -> None:
    signals = _signals()

    assert signals.barriers is not None
    assert int(signals.barriers.deadline[260]) == 260 + 48


def test_signals_are_causal_under_truncation() -> None:
    strategy = BreakoutTrendLong()
    params = resolve_params(strategy, {})
    full = strategy.signals(_breakout_frame(), params)
    cut = strategy.signals(_breakout_frame().iloc[:261], params)

    assert bool(cut.entry_long[260]) is True
    assert cut.barriers is not None
    assert full.barriers is not None
    cut_trail = cut.barriers.trail_stop
    full_trail = full.barriers.trail_stop
    assert cut_trail is not None
    assert full_trail is not None
    assert float(cut.barriers.stop[260]) == pytest.approx(float(full.barriers.stop[260]))
    assert float(cut_trail[260]) == pytest.approx(float(full_trail[260]))
    assert np.array_equal(cut.entry_long, full.entry_long[:261])


def test_short_frame_has_no_signals() -> None:
    strategy = BreakoutTrendLong()
    frame = _breakout_frame().iloc[:30]

    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert not bool(signals.entry_long.any())
    assert not bool(signals.entry_short.any())


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------


def test_invalid_params_raise() -> None:
    strategy = BreakoutTrendLong()
    frame = _breakout_frame()
    defaults = param_defaults(strategy)

    with pytest.raises(InvalidParamsError, match="breakout_lookback"):
        strategy.signals(frame, {**defaults, "breakout_lookback": 1.0})
    with pytest.raises(InvalidParamsError, match="stop_buffer_atr"):
        strategy.signals(frame, {**defaults, "stop_buffer_atr": -0.1})
    with pytest.raises(InvalidParamsError, match="cooldown_bars"):
        strategy.signals(frame, {**defaults, "cooldown_bars": -1.0})


def test_registry_rejects_out_of_range_lookback() -> None:
    strategy = get_strategy("breakout_trend_long")

    with pytest.raises(InvalidParamsError, match="突破回看根数"):
        resolve_params(strategy, {"breakout_lookback": 1.0})
