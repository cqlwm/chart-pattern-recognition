"""日线偏向 × 5m 结构策略测试：日偏向映射、两条入场分支与信号装配。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray
from pandas import DataFrame

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.strategy.builtins.daily_bias_structure import (
    DailyBiasCountertrendRetest,
    DailyBiasTrendPullback,
    EntrySelection,
    build_countertrend_signal_frame,
    build_trend_pullback_signal_frame,
    daily_bias_series,
    select_countertrend_entries,
    select_trend_pullback_entries,
)
from chart_pattern_recognition.strategy.contracts import (
    FrameEnd,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.registry import get_strategy, param_defaults

_DAY = 86_400
_T0 = 1_704_067_200  # 2024-01-01 00:00 UTC


def _day_frame(times: Sequence[int]) -> DataFrame:
    """只用于日偏向映射：OHLC 不参与，时间必须显式给出。"""
    n = len(times)
    close = np.full(n, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.asarray(times, dtype=np.int64),
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


def _htf(rows: Sequence[tuple[float, float]], *, start: int = _T0) -> DataFrame:
    times = np.array([start + i * _DAY for i in range(len(rows))], dtype=np.int64)
    opens = np.array([row[0] for row in rows], dtype=np.float64)
    closes = np.array([row[1] for row in rows], dtype=np.float64)
    return pd.DataFrame(
        {
            "time": times,
            "open": opens,
            "high": np.maximum(opens, closes) + 1.0,
            "low": np.minimum(opens, closes) - 1.0,
            "close": closes,
            "volume": np.ones(len(rows), dtype=np.float64),
        }
    )


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirm_index: int,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm_index,
    )


@dataclass
class BaseCase:
    bias: NDArray[np.int8]
    uptrend: NDArray[np.bool_]
    downtrend: NDArray[np.bool_]
    bull_flip: NDArray[np.bool_]
    bear_flip: NDArray[np.bool_]
    alpha_value: NDArray[np.float64]
    ema: NDArray[np.float64]
    atr: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]


def _base_case(
    n: int,
    *,
    bias: int,
    uptrend: bool,
    downtrend: bool,
    alpha_value: float = 99.0,
    ema: float = 100.0,
    high: float = 98.5,
    low: float = 97.5,
    close: float = 98.0,
) -> BaseCase:
    zeros = np.zeros(n, dtype=np.bool_)
    return BaseCase(
        bias=np.full(n, bias, dtype=np.int8),
        uptrend=np.full(n, uptrend, dtype=np.bool_),
        downtrend=np.full(n, downtrend, dtype=np.bool_),
        bull_flip=zeros.copy(),
        bear_flip=zeros.copy(),
        alpha_value=np.full(n, alpha_value, dtype=np.float64),
        ema=np.full(n, ema, dtype=np.float64),
        atr=np.ones(n, dtype=np.float64),
        high=np.full(n, high, dtype=np.float64),
        low=np.full(n, low, dtype=np.float64),
        close=np.full(n, close, dtype=np.float64),
    )


def _run_pullback(
    case: BaseCase,
    pivots: Sequence[ZigzagPivot],
    *,
    retest_bars: int = 6,
    ema_tolerance_atr: float = 0.25,
    stop_buffer_atr: float = 0.5,
    min_risk_atr: float = 0.5,
    max_risk_atr: float = 6.0,
    min_rr: float = 1.5,
    key_level_lookback: int = 12,
) -> EntrySelection:
    return select_trend_pullback_entries(
        bias=case.bias,
        uptrend=case.uptrend,
        downtrend=case.downtrend,
        bull_flip=case.bull_flip,
        bear_flip=case.bear_flip,
        alpha_value=case.alpha_value,
        ema=case.ema,
        atr=case.atr,
        high=case.high,
        low=case.low,
        close=case.close,
        pivots=pivots,
        retest_bars=retest_bars,
        ema_tolerance_atr=ema_tolerance_atr,
        stop_buffer_atr=stop_buffer_atr,
        min_risk_atr=min_risk_atr,
        max_risk_atr=max_risk_atr,
        min_rr=min_rr,
        key_level_lookback=key_level_lookback,
    )


def _run_countertrend(
    case: BaseCase,
    pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    *,
    retest_bars: int = 6,
    retest_tolerance_atr: float = 0.25,
    invalidation_buffer_atr: float = 1.0,
    stop_buffer_atr: float = 0.5,
    min_risk_atr: float = 0.5,
    max_risk_atr: float = 6.0,
    min_rr: float = 1.5,
    key_level_lookback: int = 12,
) -> EntrySelection:
    return select_countertrend_entries(
        bias=case.bias,
        bull_flip=case.bull_flip,
        bear_flip=case.bear_flip,
        alpha_value=case.alpha_value,
        atr=case.atr,
        high=case.high,
        low=case.low,
        close=case.close,
        pivots=pivots,
        labels=labels,
        retest_bars=retest_bars,
        retest_tolerance_atr=retest_tolerance_atr,
        invalidation_buffer_atr=invalidation_buffer_atr,
        stop_buffer_atr=stop_buffer_atr,
        min_risk_atr=min_risk_atr,
        max_risk_atr=max_risk_atr,
        min_rr=min_rr,
        key_level_lookback=key_level_lookback,
    )


# ---------------------------------------------------------------------------
# 日偏向
# ---------------------------------------------------------------------------


def test_daily_bias_maps_previous_completed_day_body() -> None:
    htf = _htf([(100.0, 110.0), (110.0, 105.0), (105.0, 108.0)])
    frame = _day_frame(
        [
            _T0 + _DAY,  # day 2 00:00
            _T0 + _DAY + 12 * 3600,  # day 2 12:00
            _T0 + 2 * _DAY,  # day 3 00:00
            _T0 + 2 * _DAY + 12 * 3600,  # day 3 12:00
        ]
    )

    bias = daily_bias_series(frame, htf)

    assert list(bias) == [1, 1, -1, -1], "day2 用 day1 的阳线，day3 用 day2 的阴线"


def test_daily_bias_does_not_use_current_day_bar() -> None:
    htf = _htf([(100.0, 110.0), (110.0, 105.0), (105.0, 108.0)])
    frame = _day_frame([_T0 + _DAY - 300, _T0 + _DAY])

    bias = daily_bias_series(frame, htf)

    assert bias[0] == 0, "day1 没有更早的完整日 K，应为 0"
    assert bias[1] == 1, "day2 只能看 day1 阳线，不能看尚未收盘的 day2 阴线"


def test_daily_bias_flat_day_is_zero() -> None:
    htf = _htf([(100.0, 100.0)])
    frame = _day_frame([_T0 + _DAY])

    assert daily_bias_series(frame, htf)[0] == 0


def test_daily_bias_uses_last_completed_day_when_gap() -> None:
    htf = _htf([(100.0, 110.0), (110.0, 105.0)])
    fourth = _htf([(105.0, 108.0)], start=_T0 + 3 * _DAY)
    htf = pd.concat([htf, fourth], ignore_index=True)
    frame = _day_frame([_T0 + 3 * _DAY + 12 * 3600])

    bias = daily_bias_series(frame, htf)

    assert bias[0] == -1, "day3 缺失时回退到最近完整日 day2（阴线）"


def test_daily_bias_supports_daily_execution_frame() -> None:
    htf = _htf([(100.0, 110.0), (110.0, 105.0)])
    frame = _day_frame([_T0 + _DAY, _T0 + 2 * _DAY])

    bias = daily_bias_series(frame, htf)

    assert list(bias) == [1, -1], "1d 执行时就是前一根日 K 的实体方向"


def test_daily_bias_requires_htf() -> None:
    frame = _day_frame([_T0 + _DAY])

    with pytest.raises(ValueError, match="1d"):
        daily_bias_series(frame, None)


def test_daily_bias_rejects_non_daily_htf() -> None:
    hourly = _htf([(100.0, 110.0), (110.0, 105.0)])
    hourly["time"] = np.array([_T0, _T0 + 3600], dtype=np.int64)
    frame = _day_frame([_T0 + _DAY])

    with pytest.raises(ValueError, match="1d"):
        daily_bias_series(frame, hourly)


# ---------------------------------------------------------------------------
# 顺势回踩
# ---------------------------------------------------------------------------


def _pullback_short_case() -> tuple[BaseCase, list[ZigzagPivot]]:
    case = _base_case(16, bias=-1, uptrend=False, downtrend=True)
    case.high[5] = 100.2
    case.bear_flip[10] = True
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, confirm_index=2),
        _pivot(4, 100.0, PivotKind.HIGH, confirm_index=6),
    ]
    return case, pivots


def test_trend_pullback_short_enters_after_ema_touch_and_alpha_rebreak() -> None:
    case, pivots = _pullback_short_case()

    selection = _run_pullback(case, pivots)

    assert selection.entry_short[10], "EMA200 回抽 + 空头翻转应触发做空"
    assert not selection.entry_long.any()
    assert selection.stop[10] == pytest.approx(100.7)
    assert selection.target[10] == pytest.approx(90.0)


def test_trend_pullback_requires_ema_touch_in_window() -> None:
    case, pivots = _pullback_short_case()
    case.high[5] = 98.5

    selection = _run_pullback(case, pivots)

    assert not selection.entry_short.any(), "没有触及 EMA200 不应入场"


def test_trend_pullback_ignores_touch_outside_window() -> None:
    case, pivots = _pullback_short_case()

    selection = _run_pullback(case, pivots, retest_bars=3)

    assert not selection.entry_short.any(), "回抽窗口 3 根不包含 index 5 的触碰"


def test_trend_pullback_counts_current_bar_as_rejection() -> None:
    case, pivots = _pullback_short_case()
    case.high[5] = 98.5
    case.high[10] = 100.2

    selection = _run_pullback(case, pivots)

    assert selection.entry_short[10], "当根上影触及 EMA200 并收回，应算回抽确认"
    assert selection.stop[10] == pytest.approx(100.5)


def test_trend_pullback_requires_matching_bias_and_structure() -> None:
    case, pivots = _pullback_short_case()
    case.bias[:] = 1

    mismatch_bias = _run_pullback(case, pivots)
    assert not mismatch_bias.entry_short.any()
    assert not mismatch_bias.entry_long.any()

    case, pivots = _pullback_short_case()
    case.downtrend[:] = False
    case.uptrend[:] = True

    mismatch_structure = _run_pullback(case, pivots)
    assert not mismatch_structure.entry_short.any()


def test_trend_pullback_requires_close_below_alpha_and_ema() -> None:
    case, pivots = _pullback_short_case()
    case.alpha_value[10] = 97.5

    above_alpha = _run_pullback(case, pivots)
    assert not above_alpha.entry_short.any(), "收盘未跌破 AlphaValue 不应入场"

    case, pivots = _pullback_short_case()
    case.ema[10] = 97.5

    above_ema = _run_pullback(case, pivots)
    assert not above_ema.entry_short.any(), "收盘未回到 EMA200 下方不应入场"


def test_trend_pullback_skips_when_risk_exceeds_max() -> None:
    case, _ = _pullback_short_case()
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, confirm_index=2),
        _pivot(4, 105.0, PivotKind.HIGH, confirm_index=6),
    ]

    selection = _run_pullback(case, pivots)

    assert not selection.entry_short.any(), "止损 7.5 ATR 超过 max_risk_atr=6"


def test_trend_pullback_enforces_min_risk() -> None:
    case = _base_case(
        16,
        bias=-1,
        uptrend=False,
        downtrend=True,
        alpha_value=98.1,
        ema=98.2,
        high=98.3,
        low=97.5,
        close=98.0,
    )
    case.bear_flip[10] = True
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, confirm_index=2),
        _pivot(4, 98.2, PivotKind.HIGH, confirm_index=6),
    ]

    selection = _run_pullback(case, pivots, min_risk_atr=1.5)

    assert selection.entry_short[10]
    assert selection.stop[10] == pytest.approx(99.5), "结构止损太近时用 1.5 ATR 下限"


def test_trend_pullback_skips_without_valid_structural_target() -> None:
    case, _ = _pullback_short_case()

    selection = _run_pullback(
        case,
        [_pivot(4, 100.0, PivotKind.HIGH, confirm_index=6)],
    )

    assert not selection.entry_short.any(), "没有满足 min_rr 的对侧折点应跳过"


def test_trend_pullback_long_mirror() -> None:
    case = _base_case(
        16,
        bias=1,
        uptrend=True,
        downtrend=False,
        alpha_value=101.0,
        ema=100.0,
        high=101.5,
        low=100.0,
        close=102.0,
    )
    case.low[5] = 99.8
    case.bull_flip[10] = True
    pivots = [
        _pivot(1, 110.0, PivotKind.HIGH, confirm_index=2),
        _pivot(4, 100.0, PivotKind.LOW, confirm_index=6),
    ]

    selection = _run_pullback(case, pivots)

    assert selection.entry_long[10]
    assert not selection.entry_short.any()
    assert selection.stop[10] == pytest.approx(99.3)
    assert selection.target[10] == pytest.approx(110.0)


def test_trend_pullback_assembles_signal_frame_and_bias_exit() -> None:
    case, pivots = _pullback_short_case()
    case.bias[11:] = 1

    frame = build_trend_pullback_signal_frame(
        bias=case.bias,
        uptrend=case.uptrend,
        downtrend=case.downtrend,
        bull_flip=case.bull_flip,
        bear_flip=case.bear_flip,
        alpha_value=case.alpha_value,
        ema=case.ema,
        atr=case.atr,
        high=case.high,
        low=case.low,
        close=case.close,
        pivots=pivots,
        retest_bars=6,
        ema_tolerance_atr=0.25,
        stop_buffer_atr=0.5,
        min_risk_atr=0.5,
        max_risk_atr=3.0,
        min_rr=1.5,
        key_level_lookback=12,
    )

    assert frame.entry_short[10]
    assert frame.barriers is not None
    assert frame.barriers.stop[10] == pytest.approx(100.7)
    assert frame.barriers.target[10] == pytest.approx(90.0)
    assert frame.barriers.deadline[10] == -1
    assert frame.exit_long[10], "bias=-1 时不应持多"
    assert not frame.exit_short[10], "bias=-1 时应允许持空"
    assert not frame.exit_long[11], "bias=+1 时不应平多"
    assert frame.exit_short[11], "bias 翻多应平空"
    assert frame.position is PositionPolicy.SINGLE
    assert frame.frame_end is FrameEnd.MARK_OPEN


# ---------------------------------------------------------------------------
# 逆势转折
# ---------------------------------------------------------------------------


def _countertrend_short_case() -> tuple[BaseCase, list[ZigzagPivot], list[PivotLabel]]:
    case = _base_case(
        20,
        bias=-1,
        uptrend=False,
        downtrend=False,
        alpha_value=107.0,
        ema=100.0,
        high=105.0,
        low=104.0,
        close=106.0,
    )
    case.high[11] = 108.1
    case.bear_flip[12] = True
    pivots = [
        _pivot(2, 110.0, PivotKind.HIGH, confirm_index=3),
        _pivot(5, 100.0, PivotKind.LOW, confirm_index=6),
        _pivot(8, 108.0, PivotKind.HIGH, confirm_index=9),
    ]
    labels = [PivotLabel.HH, PivotLabel.HL, PivotLabel.LH]
    return case, pivots, labels


def test_countertrend_short_enters_after_lh_retest_and_alpha_rebreak() -> None:
    case, pivots, labels = _countertrend_short_case()

    selection = _run_countertrend(case, pivots, labels)

    assert selection.entry_short[12], "LH 回抽 + 空头翻转应触发做空"
    assert not selection.entry_long.any()
    assert selection.stop[12] == pytest.approx(108.5)
    assert selection.target[12] == pytest.approx(100.0)


def test_countertrend_does_not_enter_on_lh_confirmation_bar() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.high[9] = 108.1
    case.bear_flip[9] = True

    selection = _run_countertrend(case, pivots, labels)

    assert not selection.entry_short[9], "确认根本身不能当回抽入场"
    assert selection.entry_short[12], "确认后的回抽仍应正常触发"


def test_countertrend_requires_retest() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.high[11] = 107.0

    selection = _run_countertrend(case, pivots, labels)

    assert not selection.entry_short.any()


def test_countertrend_invalidates_when_close_breaks_above_lh() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.close[10] = 109.1

    selection = _run_countertrend(case, pivots, labels)

    assert not selection.entry_short.any(), "收盘站上 LH + 1 ATR 应作废"


def test_countertrend_expires_after_retest_window() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.high[11] = 108.1
    case.bear_flip[12] = False
    case.bear_flip[16] = True

    selection = _run_countertrend(case, pivots, labels, retest_bars=6)

    assert not selection.entry_short.any(), "12 - 9 = 3 在窗口内，16 - 9 = 7 已过期"


def test_countertrend_allows_entry_at_retest_window_boundary() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.high[10] = 108.1
    case.bear_flip[12] = False
    case.bear_flip[11] = True
    # 11 - 9 = 2，刚好在窗口内
    selection = _run_countertrend(case, pivots, labels, retest_bars=2)

    assert selection.entry_short[11]


def test_countertrend_requires_prior_uptrend_labels() -> None:
    case, pivots, _ = _countertrend_short_case()
    labels = [PivotLabel.HH, PivotLabel.LL, PivotLabel.LH]

    selection = _run_countertrend(case, pivots, labels)

    assert not selection.entry_short.any(), "前一个低点不是 HL，不能视为上涨结构"


def test_countertrend_skips_without_valid_target() -> None:
    case, _, labels = _countertrend_short_case()
    pivots = [
        _pivot(2, 110.0, PivotKind.HIGH, confirm_index=3),
        _pivot(5, 105.5, PivotKind.LOW, confirm_index=6),
        _pivot(8, 108.0, PivotKind.HIGH, confirm_index=9),
    ]

    selection = _run_countertrend(case, pivots, labels)

    assert not selection.entry_short.any(), "最近低点只有 0.5，不满足 1.5R 应跳过"


def test_countertrend_skips_when_stop_exceeds_max_risk() -> None:
    case, _, _ = _countertrend_short_case()
    case.high[11] = 110.1
    pivots = [
        _pivot(1, 95.0, PivotKind.LOW, confirm_index=2),
        _pivot(2, 112.0, PivotKind.HIGH, confirm_index=3),
        _pivot(5, 100.0, PivotKind.LOW, confirm_index=6),
        _pivot(8, 110.0, PivotKind.HIGH, confirm_index=9),
    ]
    labels = [PivotLabel.LL, PivotLabel.HH, PivotLabel.HL, PivotLabel.LH]

    selection = _run_countertrend(case, pivots, labels, max_risk_atr=3.0)

    assert not selection.entry_short.any(), "止损 4.5 ATR 超过 max_risk_atr=3 时应跳过"


def test_countertrend_long_mirror() -> None:
    case = _base_case(
        20,
        bias=1,
        uptrend=False,
        downtrend=False,
        alpha_value=93.0,
        ema=100.0,
        high=95.0,
        low=93.0,
        close=94.0,
    )
    case.low[11] = 91.9
    case.bull_flip[12] = True
    pivots = [
        _pivot(2, 90.0, PivotKind.LOW, confirm_index=3),
        _pivot(5, 100.0, PivotKind.HIGH, confirm_index=6),
        _pivot(8, 92.0, PivotKind.LOW, confirm_index=9),
    ]
    labels = [PivotLabel.LL, PivotLabel.LH, PivotLabel.HL]

    selection = _run_countertrend(case, pivots, labels)

    assert selection.entry_long[12]
    assert not selection.entry_short.any()
    assert selection.stop[12] == pytest.approx(91.5)
    assert selection.target[12] == pytest.approx(100.0)


def test_countertrend_no_lookahead_with_future_bars() -> None:
    case, pivots, labels = _countertrend_short_case()
    short = _run_countertrend(case, pivots, labels)

    extra = _base_case(
        25,
        bias=-1,
        uptrend=False,
        downtrend=False,
        alpha_value=107.0,
        ema=100.0,
        high=105.0,
        low=104.0,
        close=106.0,
    )
    extra.bias[:20] = case.bias
    extra.alpha_value[:20] = case.alpha_value
    extra.ema[:20] = case.ema
    extra.atr[:20] = case.atr
    extra.high[:20] = case.high
    extra.low[:20] = case.low
    extra.close[:20] = case.close
    extra.bull_flip[:20] = case.bull_flip
    extra.bear_flip[:20] = case.bear_flip
    extra.high[22] = 108.1
    extra.bear_flip[23] = True

    future = _run_countertrend(extra, pivots, labels)

    assert np.array_equal(future.entry_short[:20], short.entry_short)
    assert np.allclose(future.stop[:20], short.stop, equal_nan=True)
    assert np.allclose(future.target[:20], short.target, equal_nan=True)


def test_countertrend_assembles_signal_frame() -> None:
    case, pivots, labels = _countertrend_short_case()
    case.bias[13:] = 1

    frame = build_countertrend_signal_frame(
        bias=case.bias,
        bull_flip=case.bull_flip,
        bear_flip=case.bear_flip,
        alpha_value=case.alpha_value,
        atr=case.atr,
        high=case.high,
        low=case.low,
        close=case.close,
        pivots=pivots,
        labels=labels,
        retest_bars=6,
        retest_tolerance_atr=0.25,
        invalidation_buffer_atr=1.0,
        stop_buffer_atr=0.5,
        min_risk_atr=0.5,
        max_risk_atr=3.0,
        min_rr=1.5,
        key_level_lookback=12,
    )

    assert frame.entry_short[12]
    assert frame.barriers is not None
    assert frame.barriers.stop[12] == pytest.approx(108.5)
    assert frame.barriers.target[12] == pytest.approx(100.0)
    assert frame.exit_short[13], "bias 翻多应平空"
    assert frame.position is PositionPolicy.SINGLE
    assert frame.frame_end is FrameEnd.MARK_OPEN


# ---------------------------------------------------------------------------
# 策略装配与注册表
# ---------------------------------------------------------------------------


def _smoke_frame() -> DataFrame:
    n = 300
    index = np.arange(n, dtype=np.float64)
    close = 100.0 + 3.0 * np.sin(index / 18.0) + index * 0.01
    return pd.DataFrame(
        {
            "time": _T0 + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close,
            "volume": 10.0 + (index % 5),
        }
    )


def test_strategy_signals_require_daily_htf() -> None:
    frame = _smoke_frame()
    trend = DailyBiasTrendPullback()
    counter = DailyBiasCountertrendRetest()

    with pytest.raises(ValueError, match="1d"):
        trend.signals(frame, param_defaults(trend), htf=None)

    with pytest.raises(ValueError, match="1d"):
        counter.signals(frame, param_defaults(counter), htf=None)


def test_strategy_signals_run_with_daily_htf() -> None:
    frame = _smoke_frame()
    htf = _htf([(100.0, 102.0), (102.0, 101.0), (101.0, 103.0)])
    trend = DailyBiasTrendPullback()
    counter = DailyBiasCountertrendRetest()

    trend_signals = trend.signals(frame, param_defaults(trend), htf=htf)
    counter_signals = counter.signals(frame, param_defaults(counter), htf=htf)

    assert len(trend_signals.entry_long) == len(frame)
    assert len(counter_signals.entry_short) == len(frame)
    assert not np.any(trend_signals.entry_long & trend_signals.entry_short)
    assert not np.any(counter_signals.entry_long & counter_signals.entry_short)


def test_strategies_are_registered_with_expected_metadata() -> None:
    trend = get_strategy("daily_bias_trend_pullback")
    counter = get_strategy("daily_bias_countertrend_retest")

    assert trend.intervals == ("5m",)
    assert counter.intervals == ("5m",)
    assert trend.requires_htf is True
    assert counter.requires_htf is True
    assert trend.family == "strategy-daily-bias-trend-pullback"
    assert counter.family == "strategy-daily-bias-countertrend-retest"
    assert {spec.name for spec in trend.params} >= {
        "htf_minutes",
        "ema_period",
        "retest_bars",
        "ema_tolerance_atr",
        "min_rr",
    }
    assert {spec.name for spec in counter.params} >= {
        "htf_minutes",
        "retest_bars",
        "retest_tolerance_atr",
        "min_rr",
    }
