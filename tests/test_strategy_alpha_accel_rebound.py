"""AlphaTrend 加速后反弹：纯信号装配规则。

冻结口径：
- AlphaTrend 翻转根收盘入场，方向取翻转后的 `trend` 符号；
- 只做前一段 `|trend| >= min_prior_trend` 的加速后翻转；
- 止损 = 翻转根确认的前段折点（多头前低、空头前高）；
- 止盈 = 入场价 ± `reward_multiple` × 1R（默认 1:1）；
- 反向翻转平旧仓；单仓。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.strategy.builtins.alpha_accel_rebound import (
    build_signal_frame,
    select_accel_rebound_entries,
)
from chart_pattern_recognition.strategy.contracts import FrameEnd, PositionPolicy
from chart_pattern_recognition.strategy.errors import InvalidParamsError
from chart_pattern_recognition.strategy.registry import get_strategy, param_defaults


def _arrays(n: int = 12) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.full(n, 100.0, dtype=np.float64),
        np.zeros(n, dtype=np.int64),
        np.zeros(n, dtype=np.bool_),
        np.full(n, np.nan, dtype=np.float64),
        np.full(n, np.nan, dtype=np.float64),
    )


def _flip(
    index: int,
    *,
    prior_trend: int,
    trend: int,
    close: float = 100.0,
    prior_low: float | None = None,
    prior_high: float | None = None,
    n: int = 12,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    close_arr, trend_arr, breakout, low_arr, high_arr = _arrays(n)
    close_arr[index] = close
    trend_arr[index - 1] = prior_trend
    trend_arr[index] = trend
    breakout[index] = True
    if prior_low is not None:
        low_arr[index] = prior_low
    if prior_high is not None:
        high_arr[index] = prior_high
    return close_arr, trend_arr, breakout, low_arr, high_arr


def test_bullish_flip_uses_confirmed_low_as_stop_and_1r_target() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1, prior_low=95.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )

    assert selection.entry_long[5]
    assert not selection.entry_short.any()
    assert selection.stop[5] == pytest.approx(95.0)
    assert selection.target[5] == pytest.approx(105.0), "1R = 100 - 95，止盈 100 + 1R"
    assert selection.prior_strength[5] == 10


def test_bearish_flip_mirror() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=10, trend=-1, prior_high=105.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )

    assert selection.entry_short[5]
    assert not selection.entry_long.any()
    assert selection.stop[5] == pytest.approx(105.0)
    assert selection.target[5] == pytest.approx(95.0)


def test_slow_prior_segment_is_skipped() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-7, trend=1, prior_low=95.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )

    assert not selection.entry_long.any()
    assert not selection.entry_short.any()


def test_zero_threshold_accepts_slow_flip() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-1, trend=1, prior_low=99.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=0,
        reward_multiple=1.0,
    )

    assert selection.entry_long[5]


def test_stop_on_wrong_side_is_skipped() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1, prior_low=101.0
    )
    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )
    assert not selection.entry_long.any(), "多头止损必须低于入场价"

    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=10, trend=-1, prior_high=99.0
    )
    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )
    assert not selection.entry_short.any(), "空头止损必须高于入场价"


def test_missing_confirmed_pivot_is_skipped() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )

    assert not selection.entry_long.any()


def test_breakout_without_sign_change_is_not_a_flip() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=-1, prior_low=95.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )

    assert not selection.entry_long.any()
    assert not selection.entry_short.any()


def test_reward_multiple_two_uses_two_r() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1, prior_low=95.0
    )

    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=2.0,
    )

    assert selection.target[5] == pytest.approx(110.0)


def test_negative_threshold_or_reward_is_rejected() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1, prior_low=95.0
    )
    with pytest.raises(InvalidParamsError, match="min_prior_trend"):
        select_accel_rebound_entries(
            close=close,
            trend=trend,
            breakout=breakout,
            prior_low=prior_low,
            prior_high=prior_high,
            min_prior_trend=-1,
            reward_multiple=1.0,
        )
    with pytest.raises(InvalidParamsError, match="reward_multiple"):
        select_accel_rebound_entries(
            close=close,
            trend=trend,
            breakout=breakout,
            prior_low=prior_low,
            prior_high=prior_high,
            min_prior_trend=8,
            reward_multiple=0.0,
        )


def test_signal_frame_exits_on_opposite_flips() -> None:
    close, trend, breakout, prior_low, prior_high = _flip(
        5, prior_trend=-10, trend=1, prior_low=95.0
    )
    selection = select_accel_rebound_entries(
        close=close,
        trend=trend,
        breakout=breakout,
        prior_low=prior_low,
        prior_high=prior_high,
        min_prior_trend=8,
        reward_multiple=1.0,
    )
    bull_flip = breakout & (trend > 0)
    bear_flip = breakout & (trend < 0)

    signals = build_signal_frame(
        selection=selection,
        bull_flip=bull_flip,
        bear_flip=bear_flip,
    )

    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP
    assert np.array_equal(signals.exit_long, bear_flip)
    assert np.array_equal(signals.exit_short, bull_flip)
    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(95.0)
    assert signals.barriers.target[5] == pytest.approx(105.0)
    assert signals.barriers.deadline[5] == -1


def test_signals_runs_on_synthetic_frame() -> None:
    strategy = get_strategy("alpha_accel_rebound")
    index = np.arange(600, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 900,
            "open": close,
            "high": close + 0.4,
            "low": close - 0.4,
            "close": close,
            "volume": 10.0 + (index % 5),
        }
    )

    signals = strategy.signals(frame, param_defaults(strategy))

    assert signals.length == len(frame)
    assert signals.position is PositionPolicy.SINGLE
    assert signals.barriers is not None
