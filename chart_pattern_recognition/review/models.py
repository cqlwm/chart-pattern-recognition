"""复盘台领域对象：仓位事实、人工标注与行情派生指标。"""

from __future__ import annotations

from dataclasses import dataclass

from .enums import (
    FillCoverage,
    MetricsSource,
    ReviewProcess,
    ReviewSide,
    ReviewStatus,
)


@dataclass(frozen=True, slots=True)
class ReviewDatasetMeta:
    """一个可复盘数据集的元信息。"""

    id: str
    name: str
    source: str
    total: int
    updated: str | None
    description: str | None
    badge: str | None
    margin_balance: float | None
    aum: float | None
    sharpe: float | None
    copy_count: int | None
    total_pnl: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ReviewTrade:
    """一笔已平仓位及其可由仓位记录直接推导的字段。"""

    id: str
    index: int
    symbol: str
    side: ReviewSide
    leverage: float
    opened_ms: int
    closed_ms: int
    entry_px: float
    exit_px: float
    qty: float
    notional: float
    pnl: float
    price_pnl_pct: float
    roi_pct: float
    hold_hours: float
    open_month: str
    concurrent_notional: float
    size_percentile: float
    fill_count: int
    fill_coverage: FillCoverage


@dataclass(frozen=True, slots=True)
class ReviewAnnotation:
    """一次人工标注；store 只追加，最新一行生效。"""

    trade_id: str
    reviewed: bool
    skipped: bool
    process: ReviewProcess | None
    note: str
    updated_ms: int | None

    @property
    def status(self) -> ReviewStatus:
        if self.reviewed:
            return ReviewStatus.REVIEWED
        if self.skipped:
            return ReviewStatus.SKIPPED
        return ReviewStatus.PENDING


def empty_annotation(trade_id: str) -> ReviewAnnotation:
    """还没有任何标注时的默认值。"""

    return ReviewAnnotation(
        trade_id=trade_id,
        reviewed=False,
        skipped=False,
        process=None,
        note="",
        updated_ms=None,
    )


@dataclass(frozen=True, slots=True)
class ReviewMetrics:
    """由行情窗口计算出的单笔解剖指标。缺失一律用 None，不用 0 填充。"""

    trade_id: str
    interval: str
    mae_pct: float | None
    mfe_pct: float | None
    capture: float | None
    mae_multiple: float | None
    entry_efficiency: float | None
    post_exit_drift_pct: float | None
    price_pnl_pct: float | None
    bars_used: int
    expected_bars: int
    window_start: int | None
    window_end: int | None
    metrics_source: MetricsSource
    warning: str | None
