"""复盘台 API：数据集、交易队列、单笔指标与人工标注。

行情读取复用 `server.quotes.load_ohlcv_range`；指标计算落在 `review.metrics`。
服务通过模块级 `_SERVICE` 注入，测试直接替换即可，不触网。
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pandas import DataFrame
from pydantic import ValidationError

from ..instruments import Instrument, Market
from ..intervals import SUPPORTED_INTERVALS, interval_seconds
from ..review.annotations import AnnotationStore
from ..review.dataset import (
    ReviewDatasetError,
    discover_datasets,
    load_dataset_meta,
    load_trades,
)
from ..review.enums import MetricsSource
from ..review.metrics import auto_interval, compute_metrics, window_for_trade
from ..review.models import (
    ReviewAnnotation,
    ReviewDatasetMeta,
    ReviewMetrics,
    ReviewTrade,
    empty_annotation,
)
from .binance import BinanceError
from .quotes import load_ohlcv_range
from .schemas import (
    ReviewAnnotationDTO,
    ReviewAnnotationRequest,
    ReviewDatasetDTO,
    ReviewDatasetListResponse,
    ReviewMetricsDTO,
    ReviewTradeDTO,
    ReviewTradesResponse,
)

BarLoader = Callable[[Instrument, str, int, int], DataFrame]

router = APIRouter(prefix="/api/review", tags=["review"])

_PRE_BARS = 40
_POST_BARS = 20
_TRADE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _load_bars(
    instrument: Instrument, interval: str, start: int, end: int
) -> DataFrame:
    return load_ohlcv_range(instrument, interval, start, end).frame


class ReviewService:
    """复盘数据集编排：只读原始仓位，标注追加，指标按需计算并缓存。"""

    def __init__(
        self,
        dataset_root: Path,
        review_root: Path,
        *,
        bar_loader: BarLoader | None = None,
    ) -> None:
        self.dataset_root = dataset_root
        self.review_root = review_root
        self._annotations = AnnotationStore(review_root)
        self._bar_loader = bar_loader or _load_bars
        self._trades_cache: dict[str, list[ReviewTrade]] = {}
        self._metrics_cache: dict[tuple[str, str, str], ReviewMetricsDTO] = {}

    def datasets(self) -> list[ReviewDatasetDTO]:
        result: list[ReviewDatasetDTO] = []
        for meta in discover_datasets(self.dataset_root):
            reviewed = sum(
                1
                for annotation in self._annotations.latest(meta.id).values()
                if annotation.reviewed
            )
            result.append(_dataset_dto(meta, reviewed))
        return result

    def trades(self, dataset_id: str) -> ReviewTradesResponse:
        trades = self._trades(dataset_id)
        meta = load_dataset_meta(self.dataset_root, dataset_id)
        annotations = self._annotations.latest(dataset_id)
        reviewed = sum(1 for annotation in annotations.values() if annotation.reviewed)
        return ReviewTradesResponse(
            dataset=_dataset_dto(meta, reviewed),
            trades=[
                _trade_dto(
                    trade,
                    annotations.get(trade.id, empty_annotation(trade.id)),
                )
                for trade in trades
            ],
        )

    def metrics(
        self, dataset_id: str, trade_id: str, interval: str | None
    ) -> ReviewMetricsDTO:
        if _TRADE_ID_PATTERN.fullmatch(trade_id) is None:
            raise ReviewDatasetError(f"非法交易 id：{trade_id}")
        trade = self._find_trade(dataset_id, trade_id)
        resolved = interval or auto_interval(trade.hold_hours)
        if resolved not in SUPPORTED_INTERVALS:
            raise ValueError(f"未知 interval: {resolved}")
        key = (dataset_id, trade_id, resolved)
        cached = self._metrics_cache.get(key)
        if cached is not None:
            return cached
        disk = self._read_cached_metrics(dataset_id, trade_id, resolved)
        if disk is not None:
            self._metrics_cache[key] = disk
            return disk

        start, end = window_for_trade(
            trade, resolved, pre_bars=_PRE_BARS, post_bars=_POST_BARS
        )
        try:
            frame = self._bar_loader(
                Instrument(Market.USDM, trade.symbol), resolved, start, end
            )
        except BinanceError as exc:
            missing = _missing_metrics(trade, resolved, str(exc))
            self._metrics_cache[key] = missing
            return missing
        metrics = _metrics_dto(compute_metrics(trade, frame, resolved))
        self._metrics_cache[key] = metrics
        if metrics.metrics_source is not MetricsSource.MISSING:
            self._write_cached_metrics(dataset_id, trade_id, resolved, metrics)
        return metrics

    def annotate(
        self, dataset_id: str, request: ReviewAnnotationRequest
    ) -> ReviewAnnotationDTO:
        if request.reviewed is True and request.skipped is True:
            raise ValueError("reviewed 与 skipped 不能同时为 true")
        trade = self._find_trade(dataset_id, request.trade_id)
        current = self._annotations.latest(dataset_id).get(
            trade.id, empty_annotation(trade.id)
        )
        fields = request.model_fields_set
        reviewed = current.reviewed
        skipped = current.skipped
        process = current.process
        note = current.note
        if "reviewed" in fields and request.reviewed is not None:
            reviewed = request.reviewed
            if reviewed:
                skipped = False
        if "skipped" in fields and request.skipped is not None:
            skipped = request.skipped
            if skipped:
                reviewed = False
        if reviewed and skipped:
            raise ValueError("reviewed 与 skipped 不能同时为 true")
        if "process" in fields:
            process = request.process
        if "note" in fields and request.note is not None:
            note = request.note.strip()
        annotation = ReviewAnnotation(
            trade_id=trade.id,
            reviewed=reviewed,
            skipped=skipped,
            process=process,
            note=note,
            updated_ms=int(time.time() * 1000),
        )
        self._annotations.append(dataset_id, annotation)
        return _annotation_dto(annotation)

    def _trades(self, dataset_id: str) -> list[ReviewTrade]:
        cached = self._trades_cache.get(dataset_id)
        if cached is not None:
            return cached
        trades = load_trades(self.dataset_root, dataset_id)
        self._trades_cache[dataset_id] = trades
        return trades

    def _find_trade(self, dataset_id: str, trade_id: str) -> ReviewTrade:
        for trade in self._trades(dataset_id):
            if trade.id == trade_id:
                return trade
        raise ReviewDatasetError(f"交易不存在：{trade_id}")

    def _metrics_path(
        self, dataset_id: str, trade_id: str, interval: str
    ) -> Path:
        return (
            self.review_root / dataset_id / "metrics" / f"{trade_id}_{interval}.json"
        )

    def _read_cached_metrics(
        self, dataset_id: str, trade_id: str, interval: str
    ) -> ReviewMetricsDTO | None:
        path = self._metrics_path(dataset_id, trade_id, interval)
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        try:
            return ReviewMetricsDTO.model_validate(raw)
        except ValidationError:
            return None

    def _write_cached_metrics(
        self,
        dataset_id: str,
        trade_id: str,
        interval: str,
        metrics: ReviewMetricsDTO,
    ) -> None:
        path = self._metrics_path(dataset_id, trade_id, interval)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(metrics.model_dump_json(), "utf-8")
        os.replace(temporary, path)


_SERVICE = ReviewService(Path(".data/copy-trading"), Path(".data/review"))


@router.get("/datasets", response_model=ReviewDatasetListResponse)
def list_review_datasets() -> ReviewDatasetListResponse:
    return ReviewDatasetListResponse(datasets=_SERVICE.datasets())


@router.get(
    "/datasets/{dataset_id}/trades", response_model=ReviewTradesResponse
)
def list_review_trades(dataset_id: str) -> ReviewTradesResponse:
    try:
        return _SERVICE.trades(dataset_id)
    except ReviewDatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/datasets/{dataset_id}/trades/{trade_id}/metrics",
    response_model=ReviewMetricsDTO,
)
def get_review_metrics(
    dataset_id: str,
    trade_id: str,
    interval: str | None = Query(default=None),
) -> ReviewMetricsDTO:
    try:
        return _SERVICE.metrics(dataset_id, trade_id, interval)
    except ReviewDatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/datasets/{dataset_id}/annotations", response_model=ReviewAnnotationDTO
)
def save_review_annotation(
    dataset_id: str, request: ReviewAnnotationRequest
) -> ReviewAnnotationDTO:
    try:
        return _SERVICE.annotate(dataset_id, request)
    except ReviewDatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _dataset_dto(meta: ReviewDatasetMeta, reviewed: int) -> ReviewDatasetDTO:
    return ReviewDatasetDTO(
        id=meta.id,
        name=meta.name,
        source=meta.source,
        total=meta.total,
        reviewed=reviewed,
        updated=meta.updated,
        description=meta.description,
        badge=meta.badge,
        margin_balance=meta.margin_balance,
        aum=meta.aum,
        sharpe=meta.sharpe,
        copy_count=meta.copy_count,
        total_pnl=meta.total_pnl,
        win_rate=meta.win_rate,
    )


def _annotation_dto(annotation: ReviewAnnotation) -> ReviewAnnotationDTO:
    return ReviewAnnotationDTO(
        trade_id=annotation.trade_id,
        reviewed=annotation.reviewed,
        skipped=annotation.skipped,
        process=annotation.process,
        note=annotation.note,
        updated=annotation.updated_ms,
        status=annotation.status,
    )


def _trade_dto(
    trade: ReviewTrade, annotation: ReviewAnnotation
) -> ReviewTradeDTO:
    return ReviewTradeDTO(
        id=trade.id,
        index=trade.index,
        symbol=trade.symbol,
        side=trade.side,
        leverage=trade.leverage,
        opened=trade.opened_ms // 1000,
        closed=trade.closed_ms // 1000,
        entry_px=trade.entry_px,
        exit_px=trade.exit_px,
        qty=trade.qty,
        notional=trade.notional,
        pnl=trade.pnl,
        price_pnl_pct=trade.price_pnl_pct,
        roi_pct=trade.roi_pct,
        hold_hours=trade.hold_hours,
        open_month=trade.open_month,
        concurrent_notional=trade.concurrent_notional,
        size_percentile=trade.size_percentile,
        fill_count=trade.fill_count,
        fill_coverage=trade.fill_coverage,
        annotation=_annotation_dto(annotation),
    )


def _metrics_dto(metrics: ReviewMetrics) -> ReviewMetricsDTO:
    return ReviewMetricsDTO(
        trade_id=metrics.trade_id,
        interval=metrics.interval,
        mae_pct=metrics.mae_pct,
        mfe_pct=metrics.mfe_pct,
        capture=metrics.capture,
        mae_multiple=metrics.mae_multiple,
        entry_efficiency=metrics.entry_efficiency,
        post_exit_drift_pct=metrics.post_exit_drift_pct,
        price_pnl_pct=metrics.price_pnl_pct,
        bars_used=metrics.bars_used,
        expected_bars=metrics.expected_bars,
        window_start=metrics.window_start,
        window_end=metrics.window_end,
        metrics_source=metrics.metrics_source,
        warning=metrics.warning,
    )


def _missing_metrics(
    trade: ReviewTrade, interval: str, warning: str
) -> ReviewMetricsDTO:
    step = interval_seconds(interval)
    opened = trade.opened_ms // 1000
    closed = trade.closed_ms // 1000
    expected = max(1, (closed - opened) // step + 1)
    return ReviewMetricsDTO(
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
        expected_bars=expected,
        window_start=None,
        window_end=None,
        metrics_source=MetricsSource.MISSING,
        warning=warning,
    )
