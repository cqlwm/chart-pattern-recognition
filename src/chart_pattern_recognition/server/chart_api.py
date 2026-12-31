"""图表、自选行情、趋势 K 线、指标 study 与行情概览路由。"""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ..core.instruments import Market
from ..core.intervals import interval_approx_seconds
from ..core.patterns import DEFAULT_PATTERN_SPEC
from ..market import quotes
from ..market.binance import BinanceError
from . import chart_payloads, market_overview, request_params, windows
from .chart_schemas import (
    ChartResponse,
    StudiesRequest,
    StudiesResponse,
    TrendBarsResponse,
)
from .overview_schemas import MarketOverviewResponse
from .studies import SqueezeSpec, StudyKind, StudySpec, build_study_datasets
from .ticker_schemas import TickerQuoteDTO, TickerResponse
from .tickers import get_service as get_ticker_service

router = APIRouter()

MAX_TICKER_SYMBOLS = 100
_SECONDS_PER_DAY = 86_400


@router.get("/api/chart", response_model=ChartResponse)
def get_chart(
    market: Annotated[Market, Query()],
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
    start: int | None = Query(default=None),
    end: int | None = Query(default=None),
    pattern_min_score: float = Query(
        default=DEFAULT_PATTERN_SPEC.min_score, ge=0.0, le=1.0
    ),
) -> ChartResponse:
    """返回指定交易对的 K 线、zigzag 折点、形态、SMC 与趋势速度。

    `market` 必填；`symbol` 必须是 Binance 官方 symbol，不接受 `.P` 别名。
    `start` 单独给出时忽略 `limit`，自动换算覆盖 `[start, 最新]` 的根数
    （上限 50000 根），供前端点击超出当前窗口的历史交易时补齐 K 线。
    `start` + `end` 一起给出时按闭区间读取，供跨周期浮窗取选区行情；
    `end` 必须大于 `start`，且目标区间不超过 `_MAX_RANGE_BARS` 根。
    `pattern_min_score` 是形态最低评分（0..1），越大越严格。
    指标实例数据（AlphaTrend / Zigzag / 趋势通道）由 `POST /api/studies` 提供。
    """
    instrument = request_params.instrument_from_request(symbol, market)
    request_params.validate_interval(interval)

    try:
        result = windows.load_chart_window(
            instrument,
            interval,
            limit=limit,
            start=start,
            end=end,
        )
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return chart_payloads.build_chart_response(
        result.frame,
        instrument,
        interval,
        pattern_min_score=pattern_min_score,
        stale=result.stale,
        last_bar_time=result.last_bar_time,
        data_age_seconds=result.age_seconds,
        warning=result.warning,
    )


@router.get("/api/ticker", response_model=TickerResponse)
def get_ticker(
    market: Annotated[Market, Query()],
    symbols: str = Query(..., min_length=1, max_length=2000),
) -> TickerResponse:
    """按市场批量返回自选品种的最新价与 24h 涨跌幅。

    `symbols` 为逗号分隔的官方 symbol；返回顺序与请求一致，找不到的 symbol 直接省略。
    `change` 是小数（0.01 = 1%），来自 Binance 24hr ticker，不参与图表或结构计算。
    """
    if market is Market.COINM:
        raise HTTPException(status_code=422, detail="币本位合约暂不支持")
    requested: list[str] = []
    seen: set[str] = set()
    for raw in symbols.split(","):
        symbol = raw.strip()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        requested.append(symbol)
    if not requested:
        raise HTTPException(status_code=422, detail="symbols 不能为空")
    if len(requested) > MAX_TICKER_SYMBOLS:
        raise HTTPException(
            status_code=422,
            detail=f"symbols 最多 {MAX_TICKER_SYMBOLS} 个",
        )
    try:
        quotes = get_ticker_service().quotes(market, requested)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return TickerResponse(
        market=market.value,
        at=int(time.time()),
        tickers=[
            TickerQuoteDTO(
                symbol=quote.symbol,
                price=quote.price,
                change=quote.change,
            )
            for quote in quotes
        ],
    )


@router.get("/api/trend-bars", response_model=TrendBarsResponse)
def get_trend_bars(
    market: Annotated[Market, Query()],
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
    atr_period: int = Query(default=chart_payloads.DEFAULT_ATR_PERIOD, ge=2, le=200),
    atr_multiple: float = Query(default=1.0, ge=0.1, le=10.0),
) -> TrendBarsResponse:
    """返回按 AlphaTrend 翻转切段后的趋势 K 线。

    横轴是段序号，不是时间；`start_time/end_time` 只作为元数据。
    最后一个未完成段跟随最新一根原始 K 线，`is_complete=false`。
    """
    instrument = request_params.instrument_from_request(symbol, market)
    request_params.validate_interval(interval)

    try:
        result = quotes.load_ohlcv(instrument, interval, limit)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return chart_payloads.build_trend_bars_response(
        result.frame,
        instrument,
        interval,
        atr_period=atr_period,
        atr_multiple=atr_multiple,
        stale=result.stale,
        last_bar_time=result.last_bar_time,
        data_age_seconds=result.age_seconds,
        warning=result.warning,
    )


@router.post("/api/studies", response_model=StudiesResponse)
def post_studies(request: StudiesRequest) -> StudiesResponse:
    """批量计算指标实例的数据集。

    窗口参数与 `/api/chart` 完全一致；同一 `(period, atr_multiple)` 只算一次，
    不同 kind 共享。返回的 `window` 必须与 chart 的 bars 对齐，前端据此校验。
    """
    instrument = request_params.instrument_from_request(request.symbol, request.market)
    request_params.validate_interval(request.interval)

    try:
        result = windows.load_chart_window(
            instrument,
            request.interval,
            limit=request.limit,
            start=request.start,
            end=request.end,
        )
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    specs = [
        StudySpec(
            kind=item.kind,
            period=item.period,
            atr_multiple=item.atr_multiple,
            squeeze=SqueezeSpec(
                bb_length=item.bb_length,
                bb_multiple=item.bb_multiple,
                kc_length=item.kc_length,
                kc_multiple=item.kc_multiple,
                use_true_range=item.use_true_range,
            ),
        )
        for item in request.studies
    ]
    needs_daily = any(item.kind is StudyKind.DAILY_OHLC for item in specs)
    daily_frame = None
    if needs_daily and interval_approx_seconds(request.interval) < _SECONDS_PER_DAY:
        try:
            daily_frame = windows.load_daily_ohlc_frame(
                instrument,
                result.frame,
                closed_window=request.end is not None,
            )
        except BinanceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    try:
        built = build_study_datasets(
            result.frame,
            specs,
            daily_frame=daily_frame,
        )
        return chart_payloads.build_studies_response(
            built,
            result.frame,
            instrument=instrument,
            interval=request.interval,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/overview", response_model=MarketOverviewResponse)
def get_overview(
    market: Annotated[Market, Query()],
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
) -> MarketOverviewResponse:
    """返回 symbol 级固定五周期的行情概览；只描述事实，不提供交易动作。"""
    instrument = request_params.instrument_from_request(symbol, market)
    return market_overview.build_market_overview_response(instrument)
