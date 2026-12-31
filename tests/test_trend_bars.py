"""趋势 K 线聚合：按 AlphaTrend 翻转切段，再把每段压缩成一根 OHLCV。

纯核心测试手工构造数组，不跑 TA-Lib；包装器用真实 AlphaTrend 输出验证不变式。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.trend_bars import (
    TrendBar,
    build_trend_bars,
    trend_bars_indicator,
)

_CLOSE = np.array([100, 110, 105, 108, 120, 115, 100, 95, 98, 102], dtype=float)
_HIGH = np.array([101, 111, 106, 109, 121, 116, 101, 96, 99, 103], dtype=float)
_LOW = np.array([99, 109, 104, 107, 119, 114, 99, 94, 97, 101], dtype=float)
_VOLUME = np.arange(1, 11, dtype=float)
_BREAKOUT = np.array(
    [False, True, False, False, True, False, False, True, False, False],
    dtype=bool,
)


def _build(
    *,
    close: np.ndarray = _CLOSE,
    high: np.ndarray = _HIGH,
    low: np.ndarray = _LOW,
    volume: np.ndarray = _VOLUME,
    is_breakout: np.ndarray = _BREAKOUT,
    settled_index: int = 9,
) -> tuple[TrendBar, ...]:
    return build_trend_bars(
        high,
        low,
        close,
        volume,
        is_breakout,
        settled_index=settled_index,
    )


def test_build_trend_bars_maps_each_segment_to_one_bar() -> None:
    bars = _build()

    assert len(bars) == 3, "两个完成的翻转区间 + 最后一个未完成段"
    first, second, last = bars

    assert (first.anchor_index, first.end_index, first.bar_count) == (1, 4, 3)
    assert first.open == pytest.approx(110.0)
    assert first.close == pytest.approx(120.0)
    assert first.high == pytest.approx(121.0)
    assert first.low == pytest.approx(104.0)
    assert first.volume == pytest.approx(12.0)
    assert first.is_complete is True

    assert (second.anchor_index, second.end_index, second.bar_count) == (4, 7, 3)
    assert second.open == pytest.approx(120.0)
    assert second.close == pytest.approx(95.0)
    assert second.volume == pytest.approx(21.0)
    assert second.is_complete is True

    assert (last.anchor_index, last.end_index, last.bar_count) == (7, 9, 2)
    assert last.open == pytest.approx(95.0)
    assert last.close == pytest.approx(102.0)
    assert last.volume == pytest.approx(19.0)
    assert last.is_complete is False


def test_flip_bar_belongs_to_previous_segment() -> None:
    bars = _build()

    assert bars[0].high == pytest.approx(121.0), "翻转根 f1 的 high 必须计入前一段"
    assert bars[0].end_index == 4


def test_open_anchor_is_clamped_into_wicks() -> None:
    bars = _build()

    assert bars[1].high == pytest.approx(120.0), "锚点收盘价必须进入上影线"
    assert bars[1].high > bars[1].close
    assert bars[2].low == pytest.approx(95.0), "锚点收盘价必须进入下影线"
    assert bars[2].low <= bars[2].open


def test_unconfirmed_breakout_after_settled_index_is_ignored() -> None:
    breakout = _BREAKOUT.copy()
    breakout[9] = True

    bars = _build(is_breakout=breakout, settled_index=8)

    assert len(bars) == 3
    assert bars[1].is_complete is True
    assert bars[1].end_index == 7
    assert bars[-1].is_complete is False
    assert bars[-1].end_index == 9, "未确认翻转不能冻结段，但未完成段仍跟到最新一根"
    assert len(bars) == 3, "未确认翻转不得新增完成段"


def test_first_anchor_bar_is_excluded_from_first_segment() -> None:
    bars = _build()

    assert bars[0].anchor_index == 1
    assert sum(bar.volume for bar in bars) == pytest.approx(
        float(_VOLUME[2:].sum())
    ), "锚点根与 warmup 不计入任何段的成交量"


def test_consecutive_flips_create_one_bar_segment() -> None:
    close = np.array([10.0, 11.0, 12.0, 11.0, 13.0])
    high = np.array([10.5, 11.5, 12.5, 11.5, 13.5])
    low = np.array([9.5, 10.5, 11.5, 10.5, 12.5])
    volume = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    breakout = np.array([False, True, True, False, False])

    bars = build_trend_bars(
        high, low, close, volume, breakout, settled_index=4
    )

    assert len(bars) == 2
    assert bars[0].anchor_index == 1
    assert bars[0].end_index == 2
    assert bars[0].bar_count == 1
    assert bars[0].volume == pytest.approx(3.0)
    assert bars[1].anchor_index == 2
    assert bars[1].is_complete is False


def test_no_flips_returns_empty() -> None:
    bars = build_trend_bars(
        _HIGH,
        _LOW,
        _CLOSE,
        _VOLUME,
        np.zeros_like(_BREAKOUT),
        settled_index=9,
    )

    assert bars == ()


def test_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="长度"):
        build_trend_bars(
            _HIGH,
            _LOW,
            _CLOSE[:-1],
            _VOLUME,
            _BREAKOUT,
            settled_index=8,
        )


def test_rejects_settled_index_out_of_range() -> None:
    with pytest.raises(ValueError, match="settled_index"):
        _build(settled_index=10)
    with pytest.raises(ValueError, match="settled_index"):
        _build(settled_index=-2)


def test_is_idempotent() -> None:
    assert _build() == _build()


def _triangle_frame(n: int = 120) -> pd.DataFrame:
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 12.0)
    close = 100.0 + np.where(phase <= 6.0, phase * 2.0, (12.0 - phase) * 2.0)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def test_indicator_wrapper_produces_valid_ohlc_and_incomplete_tail() -> None:
    frame = _triangle_frame()

    bars = trend_bars_indicator(frame)

    assert bars, "三角波行情应产生多个翻转段"
    assert bars[-1].is_complete is False
    for bar in bars:
        assert bar.bar_count > 0
        assert bar.low <= min(bar.open, bar.close)
        assert bar.high >= max(bar.open, bar.close)
        assert bar.volume > 0
    complete = [bar for bar in bars if bar.is_complete]
    assert complete, "至少应有一个完成的趋势段"
    assert complete[-1].end_index < len(frame) - 1


def test_indicator_wrapper_handles_short_frame() -> None:
    frame = _triangle_frame(n=1)

    assert trend_bars_indicator(frame) == ()

