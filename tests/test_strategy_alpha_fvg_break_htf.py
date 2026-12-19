"""`alpha_fvg_break` v2.0.0 的 HTF 趋势过滤测试。

冻结口径（`.memory/60-preregistration-alpha-fvg-break-htf-v2.md`）：
- 信号根 `s` 只使用收盘时刻严格早于 `s` 收盘的最后一根已收盘 HTF bar 的 `trend` 符号
  （同刻收盘不可用；bar 收盘时刻 = 下一根开盘时刻）；
- HTF `trend > 0` 只允许做多，`trend < 0` 只允许做空，`trend == 0` 多空都不允许；
- 只过滤入场：被屏蔽的入场清空 stop；不改止损、离场与并发；持仓期间 HTF 翻转不平仓。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.fvg import Fvg, FvgSide
from chart_pattern_recognition.strategy.builtins.alpha_fvg_break import (
    AlphaFvgBreak,
    align_htf_trend,
    plan_signals,
)
from chart_pattern_recognition.strategy.contracts import SignalFrame
from chart_pattern_recognition.strategy.registry import get_strategy, param_defaults


def _i(values: Sequence[int]) -> NDArray[np.int64]:
    return np.array(values, dtype=np.int64)


def _f(values: Sequence[float]) -> NDArray[np.float64]:
    return np.array(values, dtype=np.float64)


def _b(values: Sequence[bool]) -> NDArray[np.bool_]:
    return np.array(values, dtype=np.bool_)


# ---------------------------------------------------------------------------
# align_htf_trend：因果对齐
# ---------------------------------------------------------------------------


def test_align_uses_only_htf_closed_strictly_before_ltf_close() -> None:
    ltf_times = _i([index * 900 for index in range(10)])
    htf_times = _i([0, 3600, 7200])
    htf_trend = _i([1, -1, 5])

    sign = align_htf_trend(ltf_times, htf_times, htf_trend)

    assert sign.tolist() == [0, 0, 0, 0, 1, 1, 1, 1, -1, -1], (
        "LTF 04:00 与 HTF 1h 同刻收盘不可用；下一根 LTF 才看到 HTF 趋势"
    )


def test_align_reveals_new_htf_trend_only_after_close() -> None:
    ltf_times = _i([index * 3600 for index in range(10)])
    htf_times = _i([0, 14_400, 28_800])
    htf_trend = _i([-1, 2, 3])

    sign = align_htf_trend(ltf_times, htf_times, htf_trend)

    assert sign.tolist() == [0, 0, 0, 0, -1, -1, -1, -1, 1, 1], (
        "HTF 4h bar 收盘时刻等于 LTF 收盘时刻时不可用，须等下一根 LTF"
    )


def test_align_zero_trend_and_no_closed_bar_return_zero() -> None:
    ltf_times = _i([0, 3600, 7200, 10800])
    htf_times = _i([0, 3600])

    zeros = align_htf_trend(ltf_times, htf_times, _i([0, 0]))
    no_htf = align_htf_trend(ltf_times, _i(()), _i(()))
    single_htf = align_htf_trend(ltf_times, _i([0]), _i([1]))
    single_ltf = align_htf_trend(_i([0]), htf_times, _i([1, -1]))
    empty_ltf = align_htf_trend(_i(()), htf_times, _i([1, -1]))

    assert zeros.tolist() == [0, 0, 0, 0], "HTF trend==0 映射为 0（多空都不允许）"
    assert no_htf.tolist() == [0, 0, 0, 0]
    assert single_htf.tolist() == [0, 0, 0, 0], "单根 HTF 无法确定收盘时刻，保守返回 0"
    assert single_ltf.tolist() == [0], "单根 LTF 无法确定收盘时刻，保守返回 0"
    assert empty_ltf.tolist() == []


def test_align_handles_calendar_style_irregular_bars() -> None:
    day = 86_400
    ltf_times = _i([0, 31 * day, 59 * day])
    htf_times = _i([index * day for index in range(60)])
    htf_trend = _i([1] * 55 + [-1] * 5)

    sign = align_htf_trend(ltf_times, htf_times, htf_trend)

    assert sign.tolist() == [1, -1, -1], (
        "LTF 第 2 根收盘为 59 天（非固定 28/31 天步长），应取 HTF 第 57 根（58 天收盘）"
    )


def test_align_rejects_length_mismatch_and_non_increasing_times() -> None:
    with pytest.raises(ValueError, match="等长"):
        align_htf_trend(_i([0, 3600]), _i([0, 3600]), _i([1]))
    with pytest.raises(ValueError, match="递增"):
        align_htf_trend(_i([0, 3600, 3600]), _i([0, 3600]), _i([1, 1]))
    with pytest.raises(ValueError, match="递增"):
        align_htf_trend(_i([0, 3600]), _i([0, 0]), _i([1, 1]))


# ---------------------------------------------------------------------------
# plan_signals：HTF 方向许可
# ---------------------------------------------------------------------------


def _short_setup_signals(htf_sign: Sequence[int]) -> SignalFrame:
    return plan_signals(
        alpha=_f([100.0] * 7),
        high=_f([106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0]),
        low=_f([104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0]),
        close=_f([105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0]),
        trend=_i([1, 2, 3, 4, 5, 6, 7]),
        breakout=_b([True, False, False, False, False, False, False]),
        htf_sign=_i(htf_sign),
        fvgs=(
            Fvg(
                side=FvgSide.BEARISH,
                formed_index=5,
                expires_index=7,
                gap_low=99.0,
                gap_high=107.0,
                height_atr=1.0,
            ),
        ),
    )


def test_filter_uses_signal_bar_htf_sign_not_break_bar_sign() -> None:
    blocked = _short_setup_signals([-1, -1, -1, -1, -1, 1, -1])
    allowed = _short_setup_signals([1, 1, 1, 1, 1, -1, 1])

    assert not blocked.entry_short.any(), (
        "破线根 b=4 时 HTF 看空，但信号根 s=5 收盘时 HTF 已翻多，应屏蔽"
    )
    assert blocked.barriers is not None
    assert np.isnan(blocked.barriers.stop).all()
    assert allowed.entry_short[5], "破线根 b=4 时 HTF 看多，但信号根 s=5 收盘时 HTF 看空，应允许"
    assert allowed.barriers is not None
    assert allowed.barriers.stop[5] == pytest.approx(109.0)


def test_filter_blocks_when_htf_trend_is_zero() -> None:
    signals = _short_setup_signals([0] * 7)

    assert not signals.entry_short.any()
    assert not signals.entry_long.any()
    assert signals.barriers is not None
    assert np.isnan(signals.barriers.stop).all()


def test_filter_only_blocks_entries_not_exits() -> None:
    bull = plan_signals(
        alpha=_f([100.0] * 5),
        high=_f([101.0] * 5),
        low=_f([99.0] * 5),
        close=_f([100.0] * 5),
        trend=_i([1, 2, -1, -2, 1]),
        breakout=_b([True, False, True, False, True]),
        htf_sign=_i([1] * 5),
        fvgs=(),
    )
    bear = plan_signals(
        alpha=_f([100.0] * 5),
        high=_f([101.0] * 5),
        low=_f([99.0] * 5),
        close=_f([100.0] * 5),
        trend=_i([1, 2, -1, -2, 1]),
        breakout=_b([True, False, True, False, True]),
        htf_sign=_i([-1] * 5),
        fvgs=(),
    )

    assert np.array_equal(bull.exit_long, bear.exit_long)
    assert np.array_equal(bull.exit_short, bear.exit_short)
    assert bull.exit_short.tolist() == [True, False, False, False, True]
    assert bull.exit_long.tolist() == [False, False, True, False, False]


def test_plan_rejects_htf_sign_length_mismatch() -> None:
    with pytest.raises(ValueError, match="htf_sign"):
        plan_signals(
            alpha=_f([100.0] * 4),
            high=_f([101.0] * 4),
            low=_f([99.0] * 4),
            close=_f([100.0] * 4),
            trend=_i([1, 2, 3, 4]),
            breakout=_b([True, False, False, False]),
            htf_sign=_i([1, 1]),
            fvgs=(),
        )


# ---------------------------------------------------------------------------
# 策略端到端：HTF 过滤
# ---------------------------------------------------------------------------


def _down_rows() -> list[tuple[float, float, float, float]]:
    rows: list[tuple[float, float, float, float]] = []
    for index in range(10):
        close = 100.0 + index * 0.8
        rows.append((close - 0.4, close + 0.5, close - 0.5, close))
    low_8 = 100.0 + 8 * 0.8 - 0.5
    rows.append((108.5, low_8 - 0.5, 99.0, 101.0))
    for close in (100.0, 99.0, 98.0, 97.0, 96.0):
        rows.append((close + 0.8, close + 0.6, close - 0.6, close))
    return rows


def _frame_from_rows(
    rows: Sequence[tuple[float, float, float, float]],
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": np.arange(len(rows), dtype=np.int64) * 3600,
            "open": [row[0] for row in rows],
            "high": [row[1] for row in rows],
            "low": [row[2] for row in rows],
            "close": [row[3] for row in rows],
            "volume": np.full(len(rows), 10.0),
        }
    )


def _down_break_frame() -> pd.DataFrame:
    return _frame_from_rows(_down_rows())


def _up_break_frame() -> pd.DataFrame:
    mirrored = [
        (200.0 - open_, 200.0 - low, 200.0 - high, 200.0 - close)
        for open_, high, low, close in _down_rows()
    ]
    return _frame_from_rows(mirrored)


def _htf_frame(
    closes: Sequence[float],
    *,
    start_time: int,
    step: int = 14_400,
) -> pd.DataFrame:
    close = _f(closes)
    return pd.DataFrame(
        {
            "time": start_time + np.arange(len(close), dtype=np.int64) * step,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


def _bearish_htf() -> pd.DataFrame:
    return _htf_frame([120.0 - index for index in range(16)], start_time=-144_000)


def _bullish_htf() -> pd.DataFrame:
    return _htf_frame([100.0 + index for index in range(16)], start_time=-144_000)


def test_strategy_requires_htf_context() -> None:
    strategy = AlphaFvgBreak()
    with pytest.raises(ValueError, match="htf"):
        strategy.signals(_down_break_frame(), param_defaults(strategy))


def test_signals_htf_bearish_allows_short_and_bullish_blocks_it() -> None:
    strategy = get_strategy("alpha_fvg_break")
    params = param_defaults(strategy)
    frame = _down_break_frame()

    allowed = strategy.signals(frame, params, htf=_bearish_htf())
    blocked = strategy.signals(frame, params, htf=_bullish_htf())

    assert allowed.entry_short[11], "HTF 看空时允许原策略的空单信号"
    assert allowed.barriers is not None
    assert allowed.barriers.stop[11] == pytest.approx(105.4)
    assert not blocked.entry_short.any(), "HTF 看多时屏蔽空单信号"
    assert not blocked.entry_long.any()
    assert blocked.barriers is not None
    assert np.isnan(blocked.barriers.stop).all()


def test_signals_htf_bullish_allows_long_and_bearish_blocks_it() -> None:
    strategy = get_strategy("alpha_fvg_break")
    params = param_defaults(strategy)
    frame = _up_break_frame()

    allowed = strategy.signals(frame, params, htf=_bullish_htf())
    blocked = strategy.signals(frame, params, htf=_bearish_htf())

    assert allowed.entry_long[11], "HTF 看多时允许原策略的多单信号"
    assert allowed.barriers is not None
    assert allowed.barriers.stop[11] == pytest.approx(94.6)
    assert not blocked.entry_long.any(), "HTF 看空时屏蔽多单信号"
    assert not blocked.entry_short.any()
    assert blocked.barriers is not None
    assert np.isnan(blocked.barriers.stop).all()


def test_signals_htf_warmup_blocks_entries() -> None:
    strategy = get_strategy("alpha_fvg_break")
    params = param_defaults(strategy)
    frame = _down_break_frame()
    warmup_htf = _htf_frame([120.0 - index for index in range(16)], start_time=0)

    signals = strategy.signals(frame, params, htf=warmup_htf)

    assert not signals.entry_short.any(), "信号根可见的 HTF bar 均在预热（trend==0），应全部屏蔽"
    assert not signals.entry_long.any()
    assert signals.barriers is not None
    assert np.isnan(signals.barriers.stop).all()
