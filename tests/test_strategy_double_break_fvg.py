"""`alpha_double_break_fvg` 的策略层测试。

只测「FVG 过滤是否只屏蔽入场、是否保持 V3 的止损/3R 几何、无目标臂是否
只留止损/反向平仓」。收益统计在报告模块的测试里。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.fvg import FvgSide
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreakV3,
)
from chart_pattern_recognition.strategy.builtins.alpha_double_break_fvg import (
    AlphaDoubleBreakFvg,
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

_4H = 14_400
_15M = 900


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _frame(length: int = 1600, seed: int = 3) -> pd.DataFrame:
    """与 V1/V2/V3 测试同源的随机游走；时间步改为 15m。"""
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    drift = 0.0010 * np.sign(np.sin(index / 70.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.004 * rng.standard_normal(length)))
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * _15M,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _target_frame() -> pd.DataFrame:
    """高波动夹具：V3 在其中至少产生一笔 3R 止盈。"""
    rng = np.random.default_rng(27)
    index = np.arange(1600, dtype=np.float64)
    drift = 0.0015 * np.sign(np.sin(index / 70.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.01 * rng.standard_normal(len(index))))
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * _15M,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _htf_around(center: float, side: FvgSide, signal_close_time: int) -> pd.DataFrame:
    """构造一个包含 center 的 4h FVG，并在 signal_close_time 前已收盘。

    20 根 warmup 保证 ATR(8) 有值；FVG 在第 22 根（0 基）形成，信号映射到
    第 23 根（严格早于信号收盘），因此 FVG 可见且未失效。
    """
    warmup = 20
    times = np.array(
        [signal_close_time - (warmup + 4 - offset) * _4H for offset in range(warmup + 5)],
        dtype=np.int64,
    )
    if side is FvgSide.BULLISH:
        warm_high, warm_low = center + 0.25, center - 2.0
        event_high = [center - 1.0, center - 0.5, center + 2.0, center + 3.0, center + 3.0]
        event_low = [center - 3.0, center - 2.5, center + 1.0, center - 2.0, center - 2.0]
        event_close = [center - 2.0, center - 1.5, center + 1.5, center + 2.0, center + 2.0]
    else:
        warm_high, warm_low = center + 2.0, center - 0.25
        event_high = [center + 2.0, center + 1.5, center - 1.0, center + 1.5, center + 1.5]
        event_low = [center + 1.0, center + 0.5, center - 2.0, center - 2.0, center - 2.0]
        event_close = [center + 1.5, center + 1.0, center - 1.5, center, center]
    high = np.array([warm_high] * warmup + event_high, dtype=np.float64)
    low = np.array([warm_low] * warmup + event_low, dtype=np.float64)
    close = np.array([center] * warmup + event_close, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(len(times), 10.0),
        }
    )


def _params(**overrides: float) -> dict[str, float]:
    strategy = AlphaDoubleBreakFvg()
    return resolve_params(strategy, overrides)


# ---------------------------------------------------------------------------
# 无损开关：FVG 关闭时与 V3 逐位一致
# ---------------------------------------------------------------------------


def test_fvg_disabled_matches_v3() -> None:
    frame = _frame()
    fvg_signals = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=0.0, target_rr=3.0)
    )
    v3 = AlphaDoubleBreakV3()
    v3_signals = v3.signals(frame, resolve_params(v3, {}))

    assert fvg_signals.barriers is not None
    assert v3_signals.barriers is not None
    assert np.array_equal(fvg_signals.entry_long, v3_signals.entry_long)
    assert np.array_equal(fvg_signals.entry_short, v3_signals.entry_short)
    assert np.array_equal(
        fvg_signals.barriers.stop, v3_signals.barriers.stop, equal_nan=True
    )
    assert np.array_equal(
        fvg_signals.barriers.target, v3_signals.barriers.target, equal_nan=True
    )
    assert fvg_signals.position is PositionPolicy.SINGLE
    assert fvg_signals.frame_end is FrameEnd.DROP


def test_fvg_enabled_requires_htf() -> None:
    with pytest.raises(ValueError, match="htf"):
        AlphaDoubleBreakFvg().signals(_frame(), _params(fvg_enabled=1.0))


# ---------------------------------------------------------------------------
# 止盈开关
# ---------------------------------------------------------------------------


def test_target_rr_zero_clears_targets() -> None:
    frame = _frame()
    signals = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=0.0, target_rr=0.0)
    )
    assert signals.barriers is not None
    assert np.all(np.isnan(signals.barriers.target)), "无目标臂不得保留任何 3R 止盈价"
    entries = signals.entry_long | signals.entry_short
    assert entries.any(), "夹具应产出入场，否则前面的断言是空转"


def test_target_rr_two_scales_from_stop() -> None:
    frame = _frame()
    signals = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=0.0, target_rr=2.0)
    )
    assert signals.barriers is not None
    close = frame["close"].to_numpy(dtype=np.float64)
    stop = signals.barriers.stop
    target = signals.barriers.target

    for index in np.flatnonzero(signals.entry_long):
        risk = close[index] - stop[index]
        assert risk > 0.0
        assert target[index] == pytest.approx(close[index] + 2.0 * risk)
    for index in np.flatnonzero(signals.entry_short):
        risk = stop[index] - close[index]
        assert risk > 0.0
        assert target[index] == pytest.approx(close[index] - 2.0 * risk)


# ---------------------------------------------------------------------------
# 同向 FVG 过滤
# ---------------------------------------------------------------------------


def test_long_entry_kept_inside_bullish_fvg() -> None:
    frame = _frame()
    v3 = AlphaDoubleBreakV3()
    base = v3.signals(frame, resolve_params(v3, {}))
    index = int(np.flatnonzero(base.entry_long)[0])
    price = float(frame["close"].to_numpy(dtype=np.float64)[index])
    signal_close = int(frame["time"].to_numpy(dtype=np.int64)[index]) + _15M
    htf = _htf_around(price, FvgSide.BULLISH, signal_close)

    filtered = AlphaDoubleBreakFvg().signals(
        frame,
        _params(fvg_enabled=1.0, target_rr=3.0, min_gap_atr=0.25, max_age_bars=100),
        htf=htf,
    )

    assert filtered.entry_long[index], "多头信号落在看涨 4h FVG 内，应保留"
    assert filtered.barriers is not None
    assert filtered.barriers.stop[index] == pytest.approx(
        base.barriers.stop[index] if base.barriers is not None else float("nan")
    ), "FVG 只过滤入场，不改止损几何"


def test_long_entry_rejected_inside_bearish_fvg() -> None:
    frame = _frame()
    v3 = AlphaDoubleBreakV3()
    base = v3.signals(frame, resolve_params(v3, {}))
    index = int(np.flatnonzero(base.entry_long)[0])
    price = float(frame["close"].to_numpy(dtype=np.float64)[index])
    signal_close = int(frame["time"].to_numpy(dtype=np.int64)[index]) + _15M
    htf = _htf_around(price, FvgSide.BEARISH, signal_close)

    filtered = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=1.0, target_rr=3.0), htf=htf
    )

    assert not filtered.entry_long[index], "多头信号落在看跌 FVG 内，必须屏蔽"


def test_short_entry_kept_inside_bearish_fvg() -> None:
    frame = _frame()
    v3 = AlphaDoubleBreakV3()
    base = v3.signals(frame, resolve_params(v3, {}))
    index = int(np.flatnonzero(base.entry_short)[0])
    price = float(frame["close"].to_numpy(dtype=np.float64)[index])
    signal_close = int(frame["time"].to_numpy(dtype=np.int64)[index]) + _15M
    htf = _htf_around(price, FvgSide.BEARISH, signal_close)

    filtered = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=1.0, target_rr=3.0), htf=htf
    )

    assert filtered.entry_short[index], "空头信号落在看跌 4h FVG 内，应保留"


def test_short_entry_rejected_inside_bullish_fvg() -> None:
    frame = _frame()
    v3 = AlphaDoubleBreakV3()
    base = v3.signals(frame, resolve_params(v3, {}))
    index = int(np.flatnonzero(base.entry_short)[0])
    price = float(frame["close"].to_numpy(dtype=np.float64)[index])
    signal_close = int(frame["time"].to_numpy(dtype=np.int64)[index]) + _15M
    htf = _htf_around(price, FvgSide.BULLISH, signal_close)

    filtered = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=1.0, target_rr=3.0), htf=htf
    )

    assert not filtered.entry_short[index], "空头信号落在看涨 FVG 内，必须屏蔽"


def test_masked_entries_have_no_barriers() -> None:
    frame = _frame()
    v3 = AlphaDoubleBreakV3()
    base = v3.signals(frame, resolve_params(v3, {}))
    index = int(np.flatnonzero(base.entry_long)[0])
    price = float(frame["close"].to_numpy(dtype=np.float64)[index])
    signal_close = int(frame["time"].to_numpy(dtype=np.int64)[index]) + _15M
    htf = _htf_around(price, FvgSide.BEARISH, signal_close)

    filtered = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=1.0, target_rr=3.0), htf=htf
    )
    assert filtered.barriers is not None
    assert not filtered.entry_long[index]
    assert np.isnan(filtered.barriers.stop[index])
    assert np.isnan(filtered.barriers.target[index])


# ---------------------------------------------------------------------------
# 无目标臂的出场语义
# ---------------------------------------------------------------------------


def test_no_target_arm_exits_only_by_stop_or_reverse() -> None:
    frame = _target_frame()
    signals = AlphaDoubleBreakFvg().signals(
        frame, _params(fvg_enabled=0.0, target_rr=0.0)
    )
    trades = run_backtest(
        frame, signals, Instrument(Market.SPOT, "TESTUSDT")
    ).trades

    assert trades, "夹具应产出成交"
    assert {trade.exit_kind for trade in trades} <= {
        ExitKind.STOP,
        ExitKind.REVERSE,
    }


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registered_with_4h_htf_default() -> None:
    strategy = get_strategy("alpha_double_break_fvg")

    assert isinstance(strategy, AlphaDoubleBreakFvg)
    assert strategy.requires_htf is True
    assert strategy.intervals == ("15m",)
    assert strategy.family == "strategy-alpha-double-break-fvg"
    assert strategy.hypothesis_id == "ALPHA_DOUBLE_BREAK_FVG"
    resolved = resolve_params(strategy, {})
    assert resolved == param_defaults(strategy)
    assert resolved["htf_minutes"] == 240.0
    assert resolved["fvg_enabled"] == 1.0
    assert resolved["target_rr"] == 3.0
    assert resolved["min_gap_atr"] == 0.25
    assert resolved["max_age_bars"] == 100.0
