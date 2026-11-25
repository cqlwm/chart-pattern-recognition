"""复盘指标纯函数测试：多空、边界、缺失与覆盖度。"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from chart_pattern_recognition.review.enums import (
    FillCoverage,
    MetricsSource,
    ReviewSide,
)
from chart_pattern_recognition.review.metrics import (
    auto_interval,
    compute_metrics,
    window_for_trade,
)
from chart_pattern_recognition.review.models import ReviewTrade

_HOUR = 3_600
_START = 1_700_000_000


def _trade(
    *,
    side: ReviewSide = ReviewSide.LONG,
    opened: int = _START,
    closed: int = _START + 4 * _HOUR,
    entry: float = 100.0,
    exit_price: float = 108.0,
) -> ReviewTrade:
    direction = 1.0 if side is ReviewSide.LONG else -1.0
    return ReviewTrade(
        id="1",
        index=1,
        symbol="BTCUSDT",
        side=side,
        leverage=2.0,
        opened_ms=opened * 1000,
        closed_ms=closed * 1000,
        entry_px=entry,
        exit_px=exit_price,
        qty=10.0,
        notional=1_000.0,
        pnl=10.0,
        price_pnl_pct=(exit_price / entry - 1.0) * 100.0 * direction,
        roi_pct=20.0,
        hold_hours=(closed - opened) / 3_600.0,
        open_month="2023-11",
        concurrent_notional=1_000.0,
        size_percentile=0.0,
        fill_count=0,
        fill_coverage=FillCoverage.NONE,
    )


def _bars(highs: list[float], lows: list[float], closes: list[float]) -> pd.DataFrame:
    count = len(highs)
    times = [_START + index * _HOUR for index in range(count)]
    return pd.DataFrame(
        {
            "time": times,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1.0] * count,
        }
    )


def test_auto_interval_thresholds() -> None:
    assert auto_interval(0.5) == "5m"
    assert auto_interval(1.99) == "5m"
    assert auto_interval(2.0) == "15m"
    assert auto_interval(11.99) == "15m"
    assert auto_interval(12.0) == "1h"
    assert auto_interval(71.99) == "1h"
    assert auto_interval(72.0) == "4h"


def test_window_for_trade_pads_both_sides() -> None:
    trade = _trade(opened=_START + 10 * _HOUR, closed=_START + 14 * _HOUR)

    start, end = window_for_trade(trade, "1h", pre_bars=40, post_bars=20)

    assert start == _START + 10 * _HOUR - 40 * _HOUR
    assert end == _START + 14 * _HOUR + 20 * _HOUR


def _month(year: int, month: int) -> int:
    return int(datetime(year, month, 1, tzinfo=UTC).timestamp())


def test_window_for_trade_month_pads_calendar_months() -> None:
    """月线不能按固定 31 天平移：不同月长都必须落在月初。"""
    trade = _trade(
        opened=_month(2026, 3) + 14 * 86_400,
        closed=_month(2026, 5) + 19 * 86_400,
    )

    start, end = window_for_trade(trade, "1M", pre_bars=2, post_bars=3)

    assert start == _month(2026, 1)
    assert end == _month(2026, 8)


def test_month_metrics_count_calendar_bars() -> None:
    trade = _trade(
        opened=_month(2026, 3),
        closed=_month(2026, 5) + 19 * 86_400,
        entry=100.0,
        exit_price=108.0,
    )
    times = [_month(2026, month) for month in (3, 4, 5)]
    bars = pd.DataFrame(
        {
            "time": times,
            "open": [100.0, 108.0, 109.0],
            "high": [101.0, 110.0, 109.0],
            "low": [99.0, 102.0, 104.0],
            "close": [100.0, 108.0, 109.0],
            "volume": [1.0, 1.0, 1.0],
        }
    )

    metrics = compute_metrics(trade, bars, "1M")

    assert metrics.expected_bars == 3
    assert metrics.bars_used == 3
    assert metrics.mfe_pct == pytest.approx(10.0)
    assert metrics.mae_pct == pytest.approx(-1.0)


def test_month_metrics_include_containing_month() -> None:
    """持仓不足一个月时，仍必须用其所在月线计算 MAE/MFE。

    月线 open 恒为月初；若沿用“bar open 落在持仓区间内”的过滤，任何短线交易
    在月线上都会得到 0 根而返回 MISSING。
    """
    trade = _trade(
        opened=_month(2026, 3) + 10 * 86_400,
        closed=_month(2026, 3) + 20 * 86_400,
        entry=100.0,
        exit_price=108.0,
    )
    bars = pd.DataFrame(
        {
            "time": [_month(2026, 3)],
            "open": [100.0],
            "high": [110.0],
            "low": [99.0],
            "close": [105.0],
            "volume": [1.0],
        }
    )

    metrics = compute_metrics(trade, bars, "1M")

    assert metrics.metrics_source is MetricsSource.COMPUTED
    assert metrics.bars_used == 1
    assert metrics.expected_bars == 1
    assert metrics.mfe_pct == pytest.approx(10.0)
    assert metrics.mae_pct == pytest.approx(-1.0)


def test_long_metrics_match_formulas() -> None:
    bars = _bars(
        highs=[101.0, 110.0, 105.0, 96.0, 108.0, 109.0, 112.0],
        lows=[99.0, 102.0, 98.0, 95.0, 104.0, 106.0, 108.0],
        closes=[100.0, 108.0, 101.0, 97.0, 108.0, 109.0, 112.0],
    )

    metrics = compute_metrics(_trade(), bars, "1h")

    assert metrics.metrics_source is MetricsSource.COMPUTED
    assert metrics.mae_pct == pytest.approx(-5.0)
    assert metrics.mfe_pct == pytest.approx(10.0)
    assert metrics.price_pnl_pct == pytest.approx(8.0)
    assert metrics.capture == pytest.approx(0.8)
    assert metrics.mae_multiple == pytest.approx(1.6)
    assert metrics.entry_efficiency == pytest.approx(10.0 / 15.0)
    assert metrics.post_exit_drift_pct == pytest.approx((112.0 / 108.0 - 1.0) * 100.0)
    assert metrics.bars_used == 5
    assert metrics.expected_bars == 5


def test_short_metrics_invert_direction() -> None:
    bars = _bars(
        highs=[101.0, 105.0, 100.0, 99.0, 94.0],
        lows=[99.0, 97.0, 93.0, 92.0, 93.0],
        closes=[100.0, 98.0, 95.0, 93.0, 94.0],
    )
    trade = _trade(side=ReviewSide.SHORT, exit_price=94.0)

    metrics = compute_metrics(trade, bars, "1h")

    assert metrics.mae_pct == pytest.approx(-5.0), "空头最大浮亏来自最高价"
    assert metrics.mfe_pct == pytest.approx(8.0), "空头最大浮盈来自最低价"
    assert metrics.price_pnl_pct == pytest.approx(6.0)
    assert metrics.capture == pytest.approx(0.75)
    assert metrics.mae_multiple == pytest.approx(1.2)
    assert metrics.entry_efficiency == pytest.approx(8.0 / 13.0)


def test_capture_is_none_when_no_favourable_excursion() -> None:
    bars = _bars(
        highs=[100.0, 99.0, 98.0, 97.0, 96.0],
        lows=[99.0, 98.0, 97.0, 96.0, 95.0],
        closes=[100.0, 99.0, 98.0, 97.0, 96.0],
    )
    trade = _trade(exit_price=96.0)

    metrics = compute_metrics(trade, bars, "1h")

    assert metrics.mfe_pct == pytest.approx(0.0)
    assert metrics.capture is None
    assert metrics.entry_efficiency == pytest.approx(0.0)


def test_mae_multiple_is_none_when_no_adverse_excursion() -> None:
    bars = _bars(
        highs=[101.0, 104.0, 106.0, 108.0, 108.0],
        lows=[100.0, 102.0, 104.0, 106.0, 107.0],
        closes=[101.0, 104.0, 106.0, 108.0, 108.0],
    )

    metrics = compute_metrics(_trade(), bars, "1h")

    assert metrics.mae_pct == pytest.approx(0.0)
    assert metrics.mae_multiple is None


def test_post_exit_drift_is_none_when_no_bars_after_exit() -> None:
    bars = _bars(
        highs=[101.0, 110.0, 105.0, 96.0, 108.0],
        lows=[99.0, 102.0, 98.0, 95.0, 104.0],
        closes=[100.0, 108.0, 101.0, 97.0, 108.0],
    )

    metrics = compute_metrics(_trade(), bars, "1h")

    assert metrics.post_exit_drift_pct is None


def test_partial_when_window_is_sparse() -> None:
    bars = _bars(
        highs=[101.0, 110.0, 96.0, 108.0],
        lows=[99.0, 102.0, 95.0, 104.0],
        closes=[100.0, 108.0, 97.0, 108.0],
    )
    bars = bars.drop(index=2).reset_index(drop=True)

    metrics = compute_metrics(_trade(), bars, "1h")

    assert metrics.metrics_source is MetricsSource.PARTIAL
    assert metrics.warning is not None
    assert "K 线" in metrics.warning


def test_missing_when_no_bars_in_window() -> None:
    bars = _bars(
        highs=[101.0, 110.0],
        lows=[99.0, 102.0],
        closes=[100.0, 108.0],
    )
    trade = _trade(opened=_START + 10 * _HOUR, closed=_START + 12 * _HOUR)

    metrics = compute_metrics(trade, bars, "1h")

    assert metrics.metrics_source is MetricsSource.MISSING
    assert metrics.mae_pct is None
    assert metrics.mfe_pct is None
    assert metrics.capture is None
    assert metrics.post_exit_drift_pct is None


def test_empty_bars_is_missing() -> None:
    metrics = compute_metrics(_trade(), pd.DataFrame(), "1h")

    assert metrics.metrics_source is MetricsSource.MISSING
    assert metrics.bars_used == 0
