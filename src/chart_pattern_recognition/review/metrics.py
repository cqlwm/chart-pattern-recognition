"""复盘指标：纯函数，只接收行情窗口与交易事实，不触网、不写盘。

口径：
- MAE/MFE 只使用 `[opened, closed]` 内已收盘 K 线；
- 展示周期不影响指标，调用方通过 `interval` 指定计算周期；
- 缺失一律返回 None，不用 0 伪造。
"""

from __future__ import annotations

import numpy as np
from pandas import DataFrame

from ..core.intervals import (
    bar_open,
    bars_between,
    interval_seconds,
    is_calendar_interval,
    shift_open,
)
from .enums import MetricsSource, ReviewSide
from .models import ReviewMetrics, ReviewTrade

_REQUIRED_COLUMNS = ("time", "high", "low", "close")
_POST_EXIT_BARS = 20


def auto_interval(hold_hours: float) -> str:
    """按持仓时长选择复盘周期，目标是让持仓区间占满视窗的 40%–60%。"""

    if hold_hours < 2.0:
        return "5m"
    if hold_hours < 12.0:
        return "15m"
    if hold_hours < 72.0:
        return "1h"
    return "4h"


def window_for_trade(
    trade: ReviewTrade,
    interval: str,
    *,
    pre_bars: int = 40,
    post_bars: int = 20,
) -> tuple[int, int]:
    """返回图表/指标所需的 UTC 秒闭区间：入场前 pre_bars、出场后 post_bars。"""

    opened = trade.opened_ms // 1000
    closed = trade.closed_ms // 1000
    if is_calendar_interval(interval):
        return (
            shift_open(interval, bar_open(interval, opened), -pre_bars),
            shift_open(interval, bar_open(interval, closed), post_bars),
        )
    step = interval_seconds(interval)
    return opened - pre_bars * step, closed + post_bars * step


def compute_metrics(
    trade: ReviewTrade,
    bars: DataFrame,
    interval: str,
    *,
    post_bars: int = _POST_EXIT_BARS,
) -> ReviewMetrics:
    """计算单笔 MAE/MFE、捕获率、MAE 倍数、入场效率与出场后漂移。"""

    opened = trade.opened_ms // 1000
    closed = trade.closed_ms // 1000
    expected = max(1, bars_between(interval, opened, closed))

    if bars.empty:
        return _missing(trade, interval, expected, "行情窗口为空")
    missing_columns = [
        column for column in _REQUIRED_COLUMNS if column not in bars.columns
    ]
    if missing_columns:
        return _missing(
            trade,
            interval,
            expected,
            f"行情缺少字段：{', '.join(missing_columns)}",
        )

    times = np.asarray(bars["time"], dtype=np.int64)
    highs = np.asarray(bars["high"], dtype=np.float64)
    lows = np.asarray(bars["low"], dtype=np.float64)
    closes = np.asarray(bars["close"], dtype=np.float64)
    if not (len(times) == len(highs) == len(lows) == len(closes)):
        return _missing(trade, interval, expected, "行情字段长度不一致")
    if trade.entry_px <= 0 or trade.exit_px <= 0:
        return _missing(trade, interval, expected, "开仓价或平仓价非法")

    first = bar_open(interval, opened) if is_calendar_interval(interval) else opened
    mask = (times >= first) & (times <= closed)
    actual = int(np.count_nonzero(mask))
    if actual == 0:
        return _missing(trade, interval, expected, "窗口内无已收盘 K 线")

    window_highs = highs[mask]
    window_lows = lows[mask]
    min_low = float(np.min(window_lows))
    max_high = float(np.max(window_highs))
    direction = 1.0 if trade.side is ReviewSide.LONG else -1.0
    if trade.side is ReviewSide.LONG:
        mae_pct = min(0.0, (min_low / trade.entry_px - 1.0) * 100.0)
        mfe_pct = max(0.0, (max_high / trade.entry_px - 1.0) * 100.0)
    else:
        mae_pct = min(0.0, (1.0 - max_high / trade.entry_px) * 100.0)
        mfe_pct = max(0.0, (1.0 - min_low / trade.entry_px) * 100.0)

    price_pnl_pct = (trade.exit_px / trade.entry_px - 1.0) * 100.0 * direction
    capture = price_pnl_pct / mfe_pct if mfe_pct > 0.0 else None
    mae_multiple = price_pnl_pct / abs(mae_pct) if mae_pct < 0.0 else None
    span = mfe_pct - mae_pct
    entry_efficiency = mfe_pct / span if span > 0.0 else None

    post_indices = np.flatnonzero(times > closed)
    post_exit_drift_pct: float | None = None
    if post_indices.size > 0:
        last_close = float(closes[post_indices[:post_bars][-1]])
        post_exit_drift_pct = (
            last_close / trade.exit_px - 1.0
        ) * 100.0 * direction

    source = MetricsSource.COMPUTED
    warning: str | None = None
    if actual < expected * 0.9:
        source = MetricsSource.PARTIAL
        warning = f"窗口内 K 线不足：{actual}/{expected} 根"

    return ReviewMetrics(
        trade_id=trade.id,
        interval=interval,
        mae_pct=mae_pct,
        mfe_pct=mfe_pct,
        capture=capture,
        mae_multiple=mae_multiple,
        entry_efficiency=entry_efficiency,
        post_exit_drift_pct=post_exit_drift_pct,
        price_pnl_pct=price_pnl_pct,
        bars_used=actual,
        expected_bars=expected,
        window_start=int(times.min()),
        window_end=int(times.max()),
        metrics_source=source,
        warning=warning,
    )


def _missing(
    trade: ReviewTrade,
    interval: str,
    expected_bars: int,
    warning: str,
) -> ReviewMetrics:
    return ReviewMetrics(
        trade_id=trade.id,
        interval=interval,
        mae_pct=None,
        mfe_pct=None,
        capture=None,
        mae_multiple=None,
        entry_efficiency=None,
        post_exit_drift_pct=None,
        price_pnl_pct=None,
        bars_used=0,
        expected_bars=expected_bars,
        window_start=None,
        window_end=None,
        metrics_source=MetricsSource.MISSING,
        warning=warning,
    )
