"""API 层数据传输对象：逐笔复盘与标注（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..review.enums import (
    FillCoverage,
    MetricsSource,
    ReviewProcess,
    ReviewSide,
    ReviewStatus,
)


class ReviewDatasetDTO(BaseModel):
    """一个复盘数据集；统计口径为已平仓位。"""

    id: str
    name: str
    source: str
    total: int
    reviewed: int
    updated: str | None
    description: str | None
    badge: str | None
    margin_balance: float | None
    aum: float | None
    sharpe: float | None
    copy_count: int | None
    total_pnl: float
    win_rate: float


class ReviewDatasetListResponse(BaseModel):
    datasets: list[ReviewDatasetDTO]


class ReviewAnnotationDTO(BaseModel):
    trade_id: str
    reviewed: bool
    skipped: bool
    process: ReviewProcess | None
    note: str
    updated: int | None
    status: ReviewStatus


class ReviewTradeDTO(BaseModel):
    """仓位级事实 + 人工标注；不含行情派生指标。"""

    id: str
    index: int
    symbol: str
    side: ReviewSide
    leverage: float
    opened: int
    closed: int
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
    annotation: ReviewAnnotationDTO


class ReviewTradesResponse(BaseModel):
    dataset: ReviewDatasetDTO
    trades: list[ReviewTradeDTO]


class ReviewMetricsDTO(BaseModel):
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


class ReviewAnnotationRequest(BaseModel):
    """追加/合并一条标注；未提供的字段保持原值。"""

    trade_id: str = Field(min_length=1, max_length=64)
    reviewed: bool | None = None
    skipped: bool | None = None
    process: ReviewProcess | None = None
    note: str | None = Field(default=None, max_length=2000)
