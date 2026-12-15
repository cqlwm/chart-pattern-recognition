"""图表数据 API：拉取 Binance 行情，计算 AlphaTrend 与 zigzag 后返回 JSON。"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.dealing_range import dealing_range
from ..analysis.labels import PivotLabel, pivot_label
from ..analysis.liquidity import build_liquidity_pools, untapped_pools
from ..analysis.overview import (
    DEFAULT_OVERVIEW_SPEC,
    OverviewSpec,
    build_timeframe_overview,
)
from ..analysis.snapshot import DEFAULT_SNAPSHOT_SPEC
from ..analysis.structure_events import (
    detect_structure_events,
    structure_events_visible_at,
)
from ..analysis.swings import detect_swings
from ..analysis.trend_channel import ChannelBreak, ChannelLine
from ..analysis.trend_speed import (
    DEFAULT_TREND_SPEED_SPEC,
    TrendSpeed,
    trend_speed,
)
from ..atr import atr_series
from ..evaluation.ledger import DEFAULT_FAMILY_BUDGET, LedgerBudgetExceeded
from ..instruments import Instrument, InstrumentError, Market, UnsupportedMarketError
from ..intervals import (
    SUPPORTED_INTERVALS,
    bars_between,
    interval_approx_seconds,
    next_open,
)
from ..patterns import (
    DEFAULT_PATTERN_SPEC,
    PATTERN_NAMES,
    PatternMatch,
    detect_patterns,
)
from ..replay import ReplayMode
from ..strategy import (
    BacktestQuery,
    BacktestRun,
    CorpusNotFoundError,
    HoldoutRejectedError,
    InvalidParamsError,
    Strategy,
    StrategyTrade,
    UnknownStrategyError,
    get_strategy,
    list_strategies,
    resolve_params,
    run_query,
)
from ..strategy.money_management import simulate_equity_fraction
from ..trend_bars import TrendBar, trend_bars_indicator
from ..zigzag import PivotKind, zigzag_indicator
from .audit import router as audit_router
from .binance import (
    BinanceError,
    OhlcvResult,
    close_shared_client,
    start_keepalive,
    stop_keepalive,
)
from .convergence import router as convergence_router
from .query_api import health_router as query_health_router
from .query_api import router as query_router
from .quotes import load_ohlcv, load_ohlcv_range
from .replay import (
    ReplaySessionEntry,
    ReplaySessionNotFound,
    ReplaySessionStore,
)
from .replay import (
    create_session as create_replay_session,
)
from .replay import (
    delete_session as delete_replay_session,
)
from .replay import (
    step as step_replay,
)
from .replay_schemas import (
    ReplayFrameResponse,
    ReplaySessionRequest,
    ReplaySessionResponse,
    ReplayStepRequest,
)
from .research import (
    load_snapshot,
    snapshot_to_dict,
    strategy_desk,
    trials_to_dict,
)
from .review import router as review_router
from .schemas import (
    AccountStatsDTO,
    AlphaPoint,
    AlphaTrendStudyDTO,
    BacktestOpenPositionDTO,
    BacktestRequest,
    BacktestResponse,
    BacktestStatsDTO,
    BacktestTradeDTO,
    BacktestWindowDTO,
    Bar,
    ChanlunBiDTO,
    ChanlunDivergenceDTO,
    ChanlunSegmentDTO,
    ChanlunSignalDTO,
    ChanlunStudyDTO,
    ChanlunTrendDTO,
    ChanlunZhongshuDTO,
    ChartResponse,
    EquityPointDTO,
    LedgerStatusDTO,
    MarketOverviewResponse,
    Pattern,
    PatternLine,
    PatternPoint,
    Pivot,
    ResearchOverviewResponse,
    ResearchTrialsResponse,
    SmcDealingRangeDTO,
    SmcDTO,
    SmcLiquidityPoolDTO,
    SmcStructureEventDTO,
    StrategyDeskResponse,
    StrategyDeskRowDTO,
    StrategyListResponse,
    StrategyParamDTO,
    StrategyRowDTO,
    StructureHealthPointDTO,
    StructureHealthStudyDTO,
    StudiesRequest,
    StudiesResponse,
    StudyChannelLineDTO,
    StudyDatasetDTO,
    StudyWindowDTO,
    TimeframeOverviewDTO,
    TrendBarDTO,
    TrendBarsResponse,
    TrendChannelBreakDTO,
    TrendChannelStudyDTO,
    TrendSpeedDTO,
    TrendSpeedLineDTO,
    TrialRowDTO,
    ZigzagStudyDTO,
    error_timeframe_dto,
    timeframe_overview_dto,
)
from .studies import (
    AlphaTrendStudy,
    BuiltStudy,
    ChanlunStudy,
    StructureHealthStudy,
    StudyPivot,
    StudySpec,
    ZigzagStudy,
    build_study_datasets,
)
from .ticker_schemas import TickerQuoteDTO, TickerResponse
from .tickers import get_service as get_ticker_service
from .trading import router as trading_router

_LEDGER_PATH = Path("evidence/trials.jsonl")
#: 逐根回放的内存会话表：30 分钟无访问过期，最多同时保留 16 个会话。
replay_store: ReplaySessionStore[ReplaySessionEntry] = ReplaySessionStore(
    ttl_seconds=1800.0, max_sessions=16
)
_ATR_PERIOD = 8
_SMC_CHART_VERSION = "smc-chart-v1"
_MAX_SMC_LIQUIDITY = 30


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncGenerator[None]:
    start_keepalive()
    yield
    stop_keepalive()
    close_shared_client()


app = FastAPI(
    title="Chart Pattern Recognition API",
    version="0.1.0",
    lifespan=_lifespan,
)
app.include_router(audit_router)
app.include_router(convergence_router)
app.include_router(review_router)
app.include_router(trading_router)
app.include_router(query_health_router)
app.include_router(query_router)


_MAX_CHART_BARS = 50_000
_MIN_CHART_BARS = 50
_MAX_RANGE_BARS = 5_000
_MAX_TICKER_SYMBOLS = 100


def _start_bars(start_ts: int, interval: str, *, now: int | None = None) -> int:
    """把 start 时间戳换算成 `load_ohlcv` 的根数：覆盖 `[start, 最新]` 并留对齐余量。

    上限 `_MAX_CHART_BARS` 与回测面板的最大窗口一致；起点太近时保底
    `_MIN_CHART_BARS` 根，避免极限请求。
    """
    current = int(time.time()) if now is None else int(now)
    bars = max(0, bars_between(interval, int(start_ts), current) - 1) + 2
    return max(_MIN_CHART_BARS, min(_MAX_CHART_BARS, bars))


def _validate_range(
    start: int,
    end: int,
    interval: str,
    *,
    max_bars: int,
) -> None:
    """校验闭区间；`/api/chart` 与 `/api/studies` 共用。"""
    if end <= start:
        raise HTTPException(status_code=422, detail="end 必须大于 start")
    estimated = bars_between(interval, start, end)
    if estimated > max_bars:
        raise HTTPException(
            status_code=422,
            detail=(
                f"区间过大：{interval} 约 {estimated} 根，"
                f"上限 {max_bars}；请缩小选区"
            ),
        )


def _load_chart_window(
    instrument: Instrument,
    interval: str,
    *,
    limit: int,
    start: int | None,
    end: int | None,
) -> OhlcvResult:
    """按 `/api/chart` 的窗口语义读取同一帧，供 chart 与 studies 共用。"""
    if end is not None:
        if start is None:
            raise HTTPException(
                status_code=422, detail="end 需要与 start 一起使用"
            )
        _validate_range(
            start,
            end,
            interval,
            max_bars=_MAX_RANGE_BARS,
        )
        return load_ohlcv_range(instrument, interval, start, end)
    requested = _start_bars(start, interval) if start is not None else limit
    return load_ohlcv(instrument, interval, requested)


@app.get("/api/chart", response_model=ChartResponse)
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
    instrument = _instrument_from_request(symbol, market)
    _validate_interval(interval)

    try:
        result = _load_chart_window(
            instrument,
            interval,
            limit=limit,
            start=start,
            end=end,
        )
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return build_chart_response(
        result.frame,
        instrument,
        interval,
        pattern_min_score=pattern_min_score,
        stale=result.stale,
        last_bar_time=result.last_bar_time,
        data_age_seconds=result.age_seconds,
        warning=result.warning,
    )


@app.get("/api/ticker", response_model=TickerResponse)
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
    if len(requested) > _MAX_TICKER_SYMBOLS:
        raise HTTPException(
            status_code=422,
            detail=f"symbols 最多 {_MAX_TICKER_SYMBOLS} 个",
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


@app.get("/api/trend-bars", response_model=TrendBarsResponse)
def get_trend_bars(
    market: Annotated[Market, Query()],
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
    atr_period: int = Query(default=_ATR_PERIOD, ge=2, le=200),
    atr_multiple: float = Query(default=1.0, ge=0.1, le=10.0),
) -> TrendBarsResponse:
    """返回按 AlphaTrend 翻转切段后的趋势 K 线。

    横轴是段序号，不是时间；`start_time/end_time` 只作为元数据。
    最后一个未完成段跟随最新一根原始 K 线，`is_complete=false`。
    """
    instrument = _instrument_from_request(symbol, market)
    _validate_interval(interval)

    try:
        result = load_ohlcv(instrument, interval, limit)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return build_trend_bars_response(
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


@app.post("/api/studies", response_model=StudiesResponse)
def post_studies(request: StudiesRequest) -> StudiesResponse:
    """批量计算指标实例的数据集。

    窗口参数与 `/api/chart` 完全一致；同一 `(period, atr_multiple)` 只算一次，
    不同 kind 共享。返回的 `window` 必须与 chart 的 bars 对齐，前端据此校验。
    """
    instrument = _instrument_from_request(request.symbol, request.market)
    _validate_interval(request.interval)

    try:
        result = _load_chart_window(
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
        )
        for item in request.studies
    ]
    try:
        built = build_study_datasets(result.frame, specs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return _studies_payload(
        built,
        result.frame,
        instrument=instrument,
        interval=request.interval,
    )


@app.get("/api/overview", response_model=MarketOverviewResponse)
def get_overview(
    market: Annotated[Market, Query()],
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
) -> MarketOverviewResponse:
    """返回 symbol 级固定五周期的行情概览；只描述事实，不提供交易动作。"""
    instrument = _instrument_from_request(symbol, market)
    return build_market_overview_response(instrument)


@app.get("/api/strategies", response_model=StrategyListResponse)
def get_strategies() -> StrategyListResponse:
    """返回注册表中的全部策略及其参数元数据。"""
    return StrategyListResponse(
        strategies=[_strategy_row(strategy) for strategy in list_strategies()]
    )


@app.post("/api/backtest", response_model=BacktestResponse)
def post_backtest(request: BacktestRequest) -> BacktestResponse:
    """跑一次回测；只有 holdout 会写台账。"""
    instrument = _instrument_from_request(request.symbol, request.market)
    _validate_interval(request.interval)
    query = BacktestQuery(
        strategy_id=request.strategy_id,
        instrument=instrument,
        interval=request.interval,
        params=dict(request.params),
        segment=request.segment,
        start=_parse_day(request.start),
        end=_parse_day(request.end),
        marker_start=request.marker_start,
        marker_end=request.marker_end,
        acknowledge_holdout=request.acknowledge_holdout,
        fee=request.fee,
        slippage=request.slippage,
    )
    try:
        strategy = get_strategy(request.strategy_id)
        frame = _load_backtest_frame(instrument, request)
        htf = _load_htf_frame(
            instrument,
            interval=request.interval,
            params=request.params,
            start=_parse_day(request.start),
            end=_parse_day(request.end),
            bars=request.bars,
            strategy=strategy,
        )
        run = run_query(query, frame=frame, htf_frame=htf, ledger_path=_LEDGER_PATH)
    except UnknownStrategyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CorpusNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (HoldoutRejectedError, LedgerBudgetExceeded) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (InvalidParamsError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return _backtest_response(run)


@app.post("/api/replay/session", response_model=ReplaySessionResponse)
def post_replay_session(request: ReplaySessionRequest) -> ReplaySessionResponse:
    """创建逐根回放会话；行情窗口与图表同一份缓存。"""
    instrument = _instrument_from_request(request.symbol, request.market)
    _validate_interval(request.interval)
    if request.mode is ReplayMode.MANUAL and request.strategy_id is not None:
        raise HTTPException(status_code=422, detail="手动模式不能指定 strategy_id")
    if request.mode is ReplayMode.STRATEGY and request.strategy_id is None:
        raise HTTPException(status_code=422, detail="策略模式必须指定 strategy_id")
    try:
        strategy = None if request.strategy_id is None else get_strategy(request.strategy_id)
        frame = _load_replay_frame(instrument, request)
        htf = (
            None
            if strategy is None
            else _load_htf_frame(
                instrument,
                interval=request.interval,
                params=request.params,
                start=None if request.start is None else _from_epoch(request.start),
                end=None if request.end is None else _from_epoch(request.end),
                bars=request.bars,
                strategy=strategy,
            )
        )
        return create_replay_session(
            replay_store, request, instrument=instrument, frame=frame, strategy=strategy, htf=htf
        )
    except UnknownStrategyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CorpusNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidParamsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/replay/step", response_model=ReplayFrameResponse)
def post_replay_step(request: ReplayStepRequest) -> ReplayFrameResponse:
    """推进回放：给 index 则前进到该根，否则前进一根并应用手动动作。"""
    try:
        return step_replay(replay_store, request)
    except ReplaySessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/replay/session/{session_id}", response_model=dict[str, bool])
def delete_replay(session_id: str) -> dict[str, bool]:
    """结束回放会话；会话不存在时 404。"""
    if not delete_replay_session(replay_store, session_id):
        raise HTTPException(status_code=404, detail=f"回放会话 {session_id} 不存在")
    return {"deleted": True}


def _from_epoch(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=UTC)


def _load_replay_frame(instrument: Instrument, request: ReplaySessionRequest) -> DataFrame:
    """回放窗口：`start`/`end`（UTC 秒）闭区间，否则最近 `bars` 根。"""
    if request.start is None and request.end is None:
        return load_ohlcv(instrument, request.interval, request.bars).frame
    if request.start is None or request.end is None:
        raise HTTPException(status_code=422, detail="自定义区间需要同时给出 start 与 end")
    return load_ohlcv_range(
        instrument, request.interval, request.start, request.end
    ).frame


def _load_backtest_frame(
    instrument: Instrument, request: BacktestRequest
) -> DataFrame:
    """回测行情统一走 `.data/klines/{market}/` 缓存（与图表同一份数据）。

    `start`/`end` 都给时按闭区间读取；否则取最近 `bars` 根（默认 5000）。
    """
    if request.start is not None or request.end is not None:
        if request.start is None or request.end is None:
            raise HTTPException(status_code=422, detail="自定义区间需要同时给出 start 与 end")
        start = _parse_day(request.start)
        end = _parse_day(request.end)
        assert start is not None and end is not None
        return load_ohlcv_range(
            instrument,
            request.interval,
            int(start.timestamp()),
            int(end.timestamp()),
        ).frame
    return load_ohlcv(instrument, request.interval, request.bars).frame


_HTF_INTERVALS = {"1m": "5m", "5m": "15m", "15m": "1h", "1h": "4h"}

_HTF_MINUTES_TO_INTERVAL: dict[int, str] = {
    5: "5m",
    15: "15m",
    30: "30m",
    60: "1h",
    120: "2h",
    240: "4h",
    360: "6h",
    480: "8h",
    720: "12h",
    1440: "1d",
}


def _resolve_htf_interval(execution: str, minutes: int) -> str:
    """把策略参数 `htf_minutes` 翻译成上位周期；0 表示自动。

    Raises
    ------
    HTTPException
        分钟数不在允许集合内，或上位周期不大于执行周期。
    """
    if minutes == 0:
        htf_interval = _HTF_INTERVALS.get(execution)
        if htf_interval is None:
            raise HTTPException(
                status_code=422,
                detail=f"{execution} 没有默认上位周期，请显式指定 htf_minutes",
            )
        return htf_interval

    htf_interval = _HTF_MINUTES_TO_INTERVAL.get(minutes)
    if htf_interval is None:
        allowed = "、".join(str(value) for value in sorted(_HTF_MINUTES_TO_INTERVAL))
        raise HTTPException(
            status_code=422,
            detail=f"htf_minutes 必须是 {allowed} 之一（0=自动），实际 {minutes}",
        )
    if interval_approx_seconds(htf_interval) <= interval_approx_seconds(execution):
        raise HTTPException(
            status_code=422,
            detail=f"上位周期 {htf_interval} 必须大于执行周期 {execution}",
        )
    return htf_interval


def _load_htf_frame(
    instrument: Instrument,
    *,
    interval: str,
    params: Mapping[str, float],
    start: datetime | None,
    end: datetime | None,
    bars: int,
    strategy: Strategy,
) -> DataFrame | None:
    """`requires_htf` 的策略需要上位周期；窗口按主周期根数折算。"""
    if not strategy.requires_htf:
        return None
    resolved = resolve_params(strategy, params)
    htf_interval = _resolve_htf_interval(interval, int(resolved.get("htf_minutes", 0)))
    if start is not None and end is not None:
        return load_ohlcv_range(
            instrument, htf_interval, int(start.timestamp()), int(end.timestamp())
        ).frame
    ratio = max(
        1,
        interval_approx_seconds(htf_interval) // interval_approx_seconds(interval),
    )
    limit = max(260, bars // ratio + 200)
    return load_ohlcv(instrument, htf_interval, limit).frame


def _parse_day(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UTC)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"日期格式必须是 YYYY-MM-DD，实际 {value!r}"
        ) from exc


def _strategy_row(strategy: Strategy) -> StrategyRowDTO:
    return StrategyRowDTO(
        id=strategy.id,
        name=strategy.name,
        description=strategy.description,
        version=strategy.version,
        family=strategy.family,
        intervals=list(strategy.intervals),
        requires_htf=strategy.requires_htf,
        params=[
            StrategyParamDTO(
                name=spec.name,
                label=spec.label,
                kind=spec.kind,
                default=spec.default,
                min=spec.min,
                max=spec.max,
                step=spec.step,
            )
            for spec in strategy.params
        ],
    )


@app.get("/api/research/strategies", response_model=StrategyDeskResponse)
def get_research_strategies() -> StrategyDeskResponse:
    """研究台：策略列表 + 由证据/台账推导的状态标签。"""
    snapshot = load_snapshot()
    rows = strategy_desk(snapshot, list_strategies())
    return StrategyDeskResponse(
        as_of=snapshot.as_of,
        strategies=[StrategyDeskRowDTO.model_validate(row) for row in rows],
    )


@app.get("/api/research/overview", response_model=ResearchOverviewResponse)
def get_research_overview() -> ResearchOverviewResponse:
    """返回 Tier 计数、全局 M 与各 family 预算；只读证据目录。"""
    snapshot = load_snapshot()
    return ResearchOverviewResponse.model_validate(snapshot_to_dict(snapshot))


@app.get("/api/research/trials", response_model=ResearchTrialsResponse)
def get_research_trials() -> ResearchTrialsResponse:
    """返回试验台账；`m_global` 是 FDR 应使用的 M。"""
    snapshot = load_snapshot()
    return ResearchTrialsResponse(
        as_of=snapshot.as_of,
        m_global=max(1, snapshot.attempts),
        budget=DEFAULT_FAMILY_BUDGET,
        records=[
            TrialRowDTO.model_validate(item) for item in trials_to_dict(snapshot)
        ],
    )


def _instrument_from_request(symbol: str, market: Market) -> Instrument:
    """API 边界：只接受官方 symbol + 显式 market，不接受展示别名。"""
    try:
        instrument = Instrument(market, symbol.strip().upper())
        instrument.require_supported()
    except UnsupportedMarketError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except InstrumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return instrument


def _validate_interval(interval: str) -> None:
    if interval not in SUPPORTED_INTERVALS:
        raise HTTPException(
            status_code=422,
            detail=f"interval 必须是 {', '.join(SUPPORTED_INTERVALS)} 之一",
        )


def build_trend_bars_response(
    df: DataFrame,
    instrument: Instrument,
    interval: str,
    *,
    atr_period: int = _ATR_PERIOD,
    atr_multiple: float = 1.0,
    stale: bool = False,
    last_bar_time: int | None = None,
    data_age_seconds: int | None = None,
    warning: str | None = None,
) -> TrendBarsResponse:
    """把 OHLCV DataFrame 聚合成趋势 K 线载荷。

    `time` 是 Binance K 线的开盘时间；段的起止时间都换算成收盘时间，
    因此相邻段严格首尾相接。`has_gap` 用真实时间跨度反推应有根数，
    用来标记原始行情缺口，不改变段的切分。
    """
    bars = trend_bars_indicator(
        df,
        period=atr_period,
        atr_multiple=atr_multiple,
    )
    times = df["time"].to_numpy(dtype=np.int64)
    payload = [_trend_bar_payload(bar, times, interval) for bar in bars]
    warmup_bars = bars[0].anchor_index if bars else len(times)

    return TrendBarsResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        atr_period=atr_period,
        atr_multiple=atr_multiple,
        generated_at=int(time.time()),
        warmup_bars=warmup_bars,
        bars=payload,
        stale=stale,
        last_bar_time=last_bar_time,
        data_age_seconds=data_age_seconds,
        warning=warning,
    )


def _trend_bar_payload(
    bar: TrendBar,
    times: NDArray[np.int64],
    interval: str,
) -> TrendBarDTO:
    """趋势段 → DTO；时间统一用 UTC 秒，`has_gap` 只做数据质量提示。"""
    anchor_time = int(times[bar.anchor_index])
    end_time_raw = int(times[bar.end_index])
    start_time = next_open(interval, anchor_time)
    end_time = next_open(interval, end_time_raw)
    duration_sec = max(0, end_time - start_time)
    expected_bars = max(
        1, bars_between(interval, anchor_time, end_time_raw) - 1
    )
    return TrendBarDTO(
        index=bar.index,
        start_time=start_time,
        end_time=end_time,
        bar_count=bar.bar_count,
        duration_sec=duration_sec,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        direction="up" if bar.close >= bar.open else "down",
        is_complete=bar.is_complete,
        has_gap=bar.bar_count < expected_bars,
        start_bar_index=bar.anchor_index + 1,
        end_bar_index=bar.end_index,
    )


def build_chart_response(
    df: DataFrame,
    instrument: Instrument,
    interval: str,
    *,
    pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score,
    stale: bool = False,
    last_bar_time: int | None = None,
    data_age_seconds: int | None = None,
    warning: str | None = None,
) -> ChartResponse:
    """把 OHLCV DataFrame（含 time 列）转换为 API 载荷。

    折点时间由 `ZigzagPivot.index` 映射到对应 K 线的 `time`，不依赖 DataFrame 标签。
    """
    result = zigzag_indicator(df, period=_ATR_PERIOD)
    enriched = result.df

    times = enriched["time"].to_numpy(dtype=np.int64)
    bars = [
        Bar(
            time=int(t),
            open=float(o),
            high=float(h),
            low=float(low),
            close=float(c),
            volume=float(v),
        )
        for t, o, h, low, c, v in zip(
            times,
            enriched["open"].to_numpy(dtype=np.float64),
            enriched["high"].to_numpy(dtype=np.float64),
            enriched["low"].to_numpy(dtype=np.float64),
            enriched["close"].to_numpy(dtype=np.float64),
            enriched["volume"].to_numpy(dtype=np.float64),
        )
    ]

    atr = atr_series(
        enriched["high"],
        enriched["low"],
        enriched["close"],
        period=_ATR_PERIOD,
    )
    last_confirmed_price: dict[str, float] = {}
    pivots: list[Pivot] = []
    for pivot in result.pivots:
        kind = "low" if pivot.kind is PivotKind.LOW else "high"
        label = PivotLabel.NA
        if pivot.confirmed:
            previous = last_confirmed_price.get(kind)
            if previous is not None:
                label = pivot_label(
                    pivot.price,
                    previous,
                    float(atr[pivot.index]),
                    kind,
                    DEFAULT_SNAPSHOT_SPEC.epsilon_atr,
                )
            last_confirmed_price[kind] = pivot.price
        pivots.append(
            Pivot(
                time=int(times[pivot.index]),
                value=pivot.price,
                kind=kind,
                confirmed=pivot.confirmed,
                label=label,
            )
        )

    matches = detect_patterns(
        result.pivots,
        atr,
        enriched["close"],
        settled_index=len(enriched) - 2,
        spec=replace(DEFAULT_PATTERN_SPEC, min_score=pattern_min_score),
    )
    patterns = [_pattern_payload(match, times) for match in matches]
    smc = _smc_payload(
        enriched,
        atr,
        times,
        as_of_index=max(len(enriched) - 2, 0),
    )
    settled_index = max(len(enriched) - 2, 0)
    speed = trend_speed(result.pivots, as_of_index=settled_index)

    return ChartResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        bars=bars,
        pivots=pivots,
        patterns=patterns,
        smc=smc,
        trend_speed=_trend_speed_payload(speed, times),
        stale=stale,
        last_bar_time=last_bar_time,
        data_age_seconds=data_age_seconds,
        warning=warning,
    )


def build_market_overview_response(
    instrument: Instrument,
    *,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
) -> MarketOverviewResponse:
    """把 symbol 的固定五周期行情转换为事实行；单周期失败只影响该行。"""
    rows: list[TimeframeOverviewDTO] = []
    for interval in spec.intervals:
        try:
            result = load_ohlcv(instrument, interval, spec.bar_limit)
            overview = build_timeframe_overview(
                result.frame,
                symbol=instrument.symbol,
                interval=interval,
                spec=spec,
            )
            rows.append(
                timeframe_overview_dto(
                    overview,
                    stale=result.stale,
                    data_age_seconds=result.age_seconds,
                    warning=result.warning,
                )
            )
        except (BinanceError, ValueError) as exc:
            rows.append(error_timeframe_dto(interval, str(exc)))
    return MarketOverviewResponse(
        version=spec.version,
        symbol=instrument.symbol,
        market=instrument.market,
        generated_at=int(time.time()),
        timeframes=rows,
    )


def _smc_payload(
    df: DataFrame,
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    as_of_index: int,
) -> SmcDTO:
    """把 SMC 结构事实映射成图表 DTO；只做展示，不进入决策/证据链。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    open_arr = df["open"].to_numpy(dtype=np.float64)
    close_arr = df["close"].to_numpy(dtype=np.float64)
    swings = detect_swings(df, atr)
    events = structure_events_visible_at(
        detect_structure_events(swings, open_arr, close_arr),
        as_of_index,
    )
    range_fact = dealing_range(
        swings,
        as_of_index=as_of_index,
        close=float(close_arr[as_of_index]),
        atr_at=float(atr[as_of_index]),
    )
    pools = untapped_pools(
        build_liquidity_pools(
            swings,
            high,
            low,
            atr,
            as_of_index=as_of_index,
        )
    )
    close_at = float(close_arr[as_of_index])
    nearest = sorted(
        pools,
        key=lambda pool: abs(pool.price - close_at),
    )[:_MAX_SMC_LIQUIDITY]

    return SmcDTO(
        version=_SMC_CHART_VERSION,
        as_of_time=int(times[as_of_index]),
        structure=[
            SmcStructureEventDTO(
                kind=event.kind,
                direction=event.trend_after,
                time=int(times[event.index]),
                level_time=int(times[event.level_index]),
                level_price=event.level_price,
                level_kind=(
                    "high" if event.level_kind is PivotKind.HIGH else "low"
                ),
                break_price=event.close,
                trend_before=event.trend_before,
                trend_after=event.trend_after,
            )
            for event in events
        ],
        dealing_range=(
            None
            if range_fact is None
            else SmcDealingRangeDTO(
                high=range_fact.high,
                low=range_fact.low,
                equilibrium=range_fact.equilibrium,
                premium_low=range_fact.premium_low,
                discount_high=range_fact.discount_high,
                zone=range_fact.zone,
                start_time=int(times[range_fact.start_index]),
                confirm_time=int(times[range_fact.confirm_index]),
                end_time=int(times[as_of_index]),
                width_atr=range_fact.width_atr,
            )
        ),
        liquidity=[
            SmcLiquidityPoolDTO(
                kind=pool.kind,
                price=pool.price,
                price_low=pool.price_low,
                price_high=pool.price_high,
                time=int(times[pool.index]),
                confirm_time=int(times[pool.confirm_index]),
                swept_time=(
                    None
                    if pool.swept_index is None
                    else int(times[pool.swept_index])
                ),
                member_count=pool.member_count,
            )
            for pool in nearest
        ],
    )


def _pattern_payload(
    match: PatternMatch,
    times: NDArray[np.int64],
) -> Pattern:
    """把形态命中的下标映射为 UTC 秒，与 pivots 使用同一口径。"""
    confirmed_at_time = (
        None
        if match.confirmed_at_index is None
        else int(times[match.confirmed_at_index])
    )
    return Pattern(
        id=match.id,
        kind=match.kind,
        name=PATTERN_NAMES[match.kind],
        direction=match.direction,
        status=match.status,
        forming_reason=match.forming_reason,
        score=match.score,
        start_time=int(times[match.start_index]),
        end_time=int(times[match.end_index]),
        confirmed_at_time=confirmed_at_time,
        points=[
            PatternPoint(
                time=int(times[point.index]),
                value=point.price,
                role=point.role,
                kind="high" if point.kind is PivotKind.HIGH else "low",
            )
            for point in match.points
        ],
        lines=[
            PatternLine(
                role=guide.role,
                start_time=int(times[guide.start_index]),
                start_value=guide.start_price,
                end_time=int(times[guide.end_index]),
                end_value=guide.end_price,
            )
            for guide in match.guides
        ],
    )


def _trend_speed_payload(
    speed: TrendSpeed | None,
    times: NDArray[np.int64],
) -> TrendSpeedDTO | None:
    """把趋势速度的下标映射为 UTC 秒；无有效样本时返回 None。"""
    if speed is None:
        return None
    start_time = int(times[speed.start_index])
    end_time = int(times[speed.end_index])
    return TrendSpeedDTO(
        version=DEFAULT_TREND_SPEED_SPEC.version,
        shape=speed.shape,
        high_speed_pct=speed.high_speed_pct,
        low_speed_pct=speed.low_speed_pct,
        high_change_pct=speed.high_change_pct,
        low_change_pct=speed.low_change_pct,
        width_speed_pct=speed.width_speed_pct,
        width_change_pct=speed.width_change_pct,
        high_r2=speed.high_r2,
        low_r2=speed.low_r2,
        high_count=speed.high_count,
        low_count=speed.low_count,
        span_bars=speed.span_bars,
        start_time=start_time,
        end_time=end_time,
        lines=[
            TrendSpeedLineDTO(
                role="high",
                start_time=start_time,
                start_value=speed.upper_start,
                end_time=end_time,
                end_value=speed.upper_end,
            ),
            TrendSpeedLineDTO(
                role="low",
                start_time=start_time,
                start_value=speed.lower_start,
                end_time=end_time,
                end_value=speed.lower_end,
            ),
        ],
    )


def _chanlun_study_payload(
    item: BuiltStudy,
    dataset: ChanlunStudy,
    times: NDArray[np.int64],
) -> ChanlunStudyDTO:
    return ChanlunStudyDTO(
        key=item.key,
        kind="chanlun",
        period=item.spec.period,
        atr_multiple=item.spec.atr_multiple,
        version=dataset.version,
        bis=[
            ChanlunBiDTO(
                start_time=int(times[bi.start_index]),
                end_time=int(times[bi.end_index]),
                start_price=bi.start_price,
                end_price=bi.end_price,
                direction=str(bi.direction),
                confirmed=bi.confirmed,
                known_time=_time_at(bi.known_index, times),
            )
            for bi in dataset.bis
        ],
        segments=[
            ChanlunSegmentDTO(
                start_time=int(times[segment.start_index]),
                end_time=int(times[segment.end_index]),
                start_price=segment.start_price,
                end_price=segment.end_price,
                direction=str(segment.direction),
                bi_count=segment.bi_count,
                confirmed=segment.confirmed,
                known_time=_time_at(segment.known_index, times),
            )
            for segment in dataset.segments
        ],
        zhongshus=[
            ChanlunZhongshuDTO(
                start_time=int(times[zhongshu.start_index]),
                end_time=int(times[zhongshu.end_index]),
                zg=zhongshu.zg,
                zd=zhongshu.zd,
                gg=zhongshu.gg,
                dd=zhongshu.dd,
                segment_count=zhongshu.segment_count,
                relation=str(zhongshu.relation),
                confirmed=zhongshu.confirmed,
                known_time=_time_at(zhongshu.known_index, times),
            )
            for zhongshu in dataset.zhongshus
        ],
        trends=[
            ChanlunTrendDTO(
                kind=str(trend.kind),
                start_time=int(times[trend.start_index]),
                end_time=int(times[trend.end_index]),
                zhongshu_count=trend.zhongshu_count,
                confirmed=trend.confirmed,
                known_time=_time_at(trend.known_index, times),
            )
            for trend in dataset.trends
        ],
        divergences=[
            ChanlunDivergenceDTO(
                time=int(times[divergence.index]),
                price=divergence.price,
                kind=str(divergence.kind),
                direction=str(divergence.direction),
                area_a=divergence.area_a,
                area_c=divergence.area_c,
                ratio=divergence.ratio,
                known_time=_time_at(divergence.known_index, times),
            )
            for divergence in dataset.divergences
        ],
        signals=[
            ChanlunSignalDTO(
                time=int(times[signal.index]),
                price=signal.price,
                kind=str(signal.kind),
                source=signal.source,
                confirmed=signal.confirmed,
                known_time=_time_at(signal.known_index, times),
            )
            for signal in dataset.signals
        ],
    )


def _time_at(
    index: int | None, times: NDArray[np.int64]
) -> int | None:
    return None if index is None else int(times[index])


def _studies_payload(
    built: Sequence[BuiltStudy],
    df: DataFrame,
    *,
    instrument: Instrument,
    interval: str,
) -> StudiesResponse:
    """把 study dataclass 的下标映射为 UTC 秒，并打包成 API 响应。"""
    times = df["time"].to_numpy(dtype=np.int64)
    if len(times) == 0:
        raise HTTPException(status_code=422, detail="区间内没有可用的 K 线")
    settled_index = max(len(times) - 2, 0)

    datasets: list[StudyDatasetDTO] = []
    for item in built:
        dataset = item.dataset
        if isinstance(dataset, AlphaTrendStudy):
            datasets.append(
                AlphaTrendStudyDTO(
                    key=item.key,
                    kind="alpha_trend",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    points=[
                        AlphaPoint(
                            time=int(times[sample.index]),
                            value=sample.value,
                        )
                        for sample in dataset.samples
                    ],
                )
            )
        elif isinstance(dataset, ZigzagStudy):
            datasets.append(
                ZigzagStudyDTO(
                    key=item.key,
                    kind="zigzag",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    pivots=_study_pivot_payload(dataset.pivots, times),
                )
            )
        elif isinstance(dataset, ChanlunStudy):
            datasets.append(_chanlun_study_payload(item, dataset, times))
        elif isinstance(dataset, StructureHealthStudy):
            datasets.append(
                StructureHealthStudyDTO(
                    key=item.key,
                    kind="structure_health",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    points=[
                        StructureHealthPointDTO(
                            time=int(times[point.index]),
                            grade=str(point.grade),
                            side=point.side,
                            ratio=point.ratio,
                            amplitude_atr=point.amplitude_atr,
                        )
                        for point in dataset.points
                    ],
                )
            )
        else:
            datasets.append(
                TrendChannelStudyDTO(
                    key=item.key,
                    kind="trend_channel",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    alpha_trend=[
                        AlphaPoint(
                            time=int(times[sample.index]),
                            value=sample.value,
                        )
                        for sample in dataset.alpha
                    ],
                    pivots=_study_pivot_payload(dataset.pivots, times),
                    lines=[
                        _study_line_payload(line, times)
                        for line in dataset.lines
                    ],
                    breaks=[
                        _channel_break_payload(event, times)
                        for event in dataset.breaks
                    ],
                )
            )

    return StudiesResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        window=StudyWindowDTO(
            first_time=int(times[0]),
            last_time=int(times[-1]),
            bars=len(times),
            settled_time=int(times[settled_index]),
        ),
        datasets=datasets,
    )


def _study_pivot_payload(
    pivots: Sequence[StudyPivot],
    times: NDArray[np.int64],
) -> list[Pivot]:
    return [
        Pivot(
            time=int(times[pivot.index]),
            value=pivot.price,
            kind="high" if pivot.kind is PivotKind.HIGH else "low",
            confirmed=pivot.confirmed,
            label=pivot.label,
        )
        for pivot in pivots
    ]


def _study_line_payload(
    line: ChannelLine,
    times: NDArray[np.int64],
) -> StudyChannelLineDTO:
    if line.valid_until is None:
        draw_end_index = len(times) - 1
        valid_until_time: int | None = None
    else:
        draw_end_index = line.valid_until
        valid_until_time = int(times[line.valid_until])
    return StudyChannelLineDTO(
        role=line.role,
        first_time=int(times[line.first_index]),
        first_value=line.first_price,
        second_time=int(times[line.second_index]),
        second_value=line.second_price,
        valid_from_time=int(times[line.valid_from]),
        valid_until_time=valid_until_time,
        draw_end_time=int(times[draw_end_index]),
        draw_end_value=line.value_at(draw_end_index),
    )


def _channel_break_payload(
    event: ChannelBreak,
    times: NDArray[np.int64],
) -> TrendChannelBreakDTO:
    return TrendChannelBreakDTO(
        time=int(times[event.index]),
        break_time=int(times[event.break_index]),
        side=event.side,
        role=event.role,
        trigger=event.trigger,
        price=event.price,
        line_price=event.line_price,
        first_time=int(times[event.first_index]),
        second_time=int(times[event.second_index]),
    )


def _account_stats(
    trades: tuple[StrategyTrade, ...], risk_pct: float
) -> AccountStatsDTO:
    rows = [
        (trade.exit_time, float(trade.r_net))
        for trade in trades
        if trade.r_net is not None
    ]
    simulation = simulate_equity_fraction(rows, initial=10_000.0, risk=risk_pct / 100.0)
    return AccountStatsDTO(
        initial_capital=simulation.initial,
        risk_pct=risk_pct,
        n=simulation.n,
        final=simulation.final,
        low=simulation.low,
        high=simulation.high,
        max_drawdown=simulation.max_drawdown,
        total_return=simulation.total_return,
        worst_trade=simulation.worst_trade,
    )


def _backtest_response(run: BacktestRun) -> BacktestResponse:
    stats = run.stats
    return BacktestResponse(
        strategy_id=run.strategy.id,
        strategy_name=run.strategy.name,
        symbol=run.query.instrument.symbol,
        interval=run.query.interval,
        market=run.query.instrument.market,
        segment=run.query.segment,
        params={name: float(value) for name, value in run.params.items()},
        window=BacktestWindowDTO(
            stats_start=run.window.stats_start,
            stats_end=run.window.stats_end,
            bars=run.window.bars,
            split=run.window.split,
            split_time=run.window.split_time,
            chart_start=run.window.chart_start,
            chart_end=run.window.chart_end,
        ),
        metrics=BacktestStatsDTO(
            n=stats.n,
            wins=stats.wins,
            losses=stats.losses,
            win_rate=stats.win_rate,
            total_net=stats.total_net,
            mean_net=stats.mean_net,
            median_net=stats.median_net,
            ci_low=stats.ci_low,
            ci_high=stats.ci_high,
            profit_factor=stats.profit_factor,
            max_drawdown=stats.max_drawdown,
            avg_bars=stats.avg_bars,
            n_long=stats.n_long,
            n_short=stats.n_short,
            gross_profit=stats.gross_profit,
            gross_loss=stats.gross_loss,
            avg_win=stats.avg_win,
            avg_loss=stats.avg_loss,
            largest_win=stats.largest_win,
            largest_loss=stats.largest_loss,
            fee_cost=stats.fee_cost,
            slippage_cost=stats.slippage_cost,
            net_long=stats.net_long,
            net_short=stats.net_short,
            win_rate_long=stats.win_rate_long,
            win_rate_short=stats.win_rate_short,
            mean_r=stats.mean_r,
            median_r=stats.median_r,
            ci_r_low=stats.ci_r_low,
            ci_r_high=stats.ci_r_high,
            total_r=stats.total_r,
            n_stop=stats.n_stop,
            n_target=stats.n_target,
            n_timeout=stats.n_timeout,
            n_open=stats.n_open,
        ),
        equity=[EquityPointDTO(time=point.time, value=point.value) for point in run.equity],
        trades=[
            BacktestTradeDTO(
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                direction=trade.direction,
                entry=trade.entry_price,
                exit=trade.exit_price,
                bars=trade.bars,
                net=trade.net,
                mfe=trade.mfe,
                mae=trade.mae,
                exit_kind=trade.exit_kind,
            )
            for trade in run.trades
        ],
        open_positions=[
            BacktestOpenPositionDTO(
                entry_time=position.entry_time,
                last_time=position.last_time,
                direction=position.direction,
                entry=position.entry_price,
                last=position.last_price,
                bars=position.bars,
                mfe=position.mfe,
                mae=position.mae,
                net=position.net,
            )
            for position in run.open_positions
        ],
        trades_truncated=run.trades_truncated,
        ledger=LedgerStatusDTO(
            spec_hash=run.ledger.spec_hash,
            family=run.ledger.family,
            attempts=run.ledger.attempts,
            budget=run.ledger.budget,
            holdout_consumed=run.ledger.holdout_consumed,
            recorded=run.ledger.recorded,
            trial_id=run.ledger.trial_id,
        ),
        tier=run.tier.value,
        tier_reason=run.tier_reason,
        warnings=list(run.warnings),
        account=(
            _account_stats(run.trades, float(run.params["risk_pct"]))
            if "risk_pct" in run.params and run.params["risk_pct"] > 0.0
            else None
        ),
    )
