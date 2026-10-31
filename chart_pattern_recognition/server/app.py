"""图表数据 API：拉取 Binance 行情，计算 AlphaTrend 与 zigzag 后返回 JSON。"""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.guidance import build_guidance
from ..analysis.signal_scan import scan_signals
from ..analysis.snapshot import (
    StructureState,
    snapshot_from_frame,
    structure_state_series,
)
from ..analysis.zone_entry import align_htf, htf_trend_mask
from ..atr import atr_series, ema_series
from ..evaluation.ledger import DEFAULT_FAMILY_BUDGET
from ..evaluation.samples import view_counts
from ..patterns import PATTERN_NAMES, PatternMatch, detect_patterns
from ..zigzag import PivotKind, zigzag_indicator
from .binance import (
    SUPPORTED_INTERVALS,
    BinanceError,
    Market,
    close_shared_client,
    start_keepalive,
    stop_keepalive,
)
from .quotes import load_ohlcv
from .research import (
    find_sample,
    load_hypothesis_samples,
    load_snapshot,
    records_to_dict,
    sample_chart_payload,
    sample_to_dict,
    snapshot_to_dict,
    trials_to_dict,
)
from .schemas import (
    AlphaPoint,
    AnalysisResponse,
    Bar,
    ChartResponse,
    ChartSignal,
    EvidenceRowDTO,
    HypothesisSamplesResponse,
    Pattern,
    PatternLine,
    PatternPoint,
    Pivot,
    ResearchHypothesesResponse,
    ResearchOverviewResponse,
    ResearchTrialsResponse,
    SampleDetailResponse,
    SampleRowDTO,
    TrialRowDTO,
    guidance_dto,
    snapshot_dto,
)

_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]{5,20}")
_ATR_PERIOD = 8
_EMA_PERIOD = 200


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


@app.get("/api/chart", response_model=ChartResponse)
def get_chart(
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
    market: Annotated[Market | None, Query()] = None,
) -> ChartResponse:
    """返回指定交易对的 K 线、AlphaTrend 曲线与 zigzag 折点。

    `market` 缺省时先取现货，交易对只在合约市场存在时自动回退到合约。
    行情走 `load_ohlcv`，TTL 内重复请求不触网。
    """
    normalized = _normalize_request(symbol, interval)

    try:
        result = load_ohlcv(normalized, interval, limit, market=market)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    htf_frame = None
    if interval == "1h":
        try:
            htf_frame = load_ohlcv(normalized, "4h", 1000, market=result.market).frame
        except BinanceError:
            htf_frame = None

    return build_chart_response(
        result.frame,
        normalized,
        interval,
        market=result.market,
        htf_frame=htf_frame,
    )


@app.get("/api/analysis", response_model=AnalysisResponse)
def get_analysis(
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
    market: Annotated[Market | None, Query()] = None,
) -> AnalysisResponse:
    """返回 as-of 快照与 P1 指导；指导恒为 no_trade。"""
    normalized = _normalize_request(symbol, interval)

    try:
        result = load_ohlcv(normalized, interval, limit, market=market)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return build_analysis_response(
        result.frame,
        normalized,
        interval,
        market=result.market,
    )


@app.get("/api/research/overview", response_model=ResearchOverviewResponse)
def get_research_overview() -> ResearchOverviewResponse:
    """返回 Tier 计数、全局 M 与各 family 预算；只读证据目录。"""
    snapshot = load_snapshot()
    return ResearchOverviewResponse.model_validate(snapshot_to_dict(snapshot))


@app.get("/api/research/hypotheses", response_model=ResearchHypothesesResponse)
def get_research_hypotheses() -> ResearchHypothesesResponse:
    """返回假设看板；`live_eligible` 仅对 Tier A/B 为真。"""
    snapshot = load_snapshot()
    return ResearchHypothesesResponse(
        as_of=snapshot.as_of,
        data_end=snapshot.data_end,
        records=[
            EvidenceRowDTO.model_validate(item)
            for item in records_to_dict(snapshot)
        ],
    )


@app.get(
    "/api/research/hypotheses/{hypothesis_id}/samples",
    response_model=HypothesisSamplesResponse,
)
def get_hypothesis_samples(hypothesis_id: str) -> HypothesisSamplesResponse:
    """返回某假设的全部逐笔样本；没有样本文件时返回空集合。"""
    records = load_hypothesis_samples(hypothesis_id)
    return HypothesisSamplesResponse(
        hypothesis_id=hypothesis_id,
        total=len(records),
        views=view_counts(records),
        samples=[SampleRowDTO.model_validate(sample_to_dict(item)) for item in records],
    )


@app.get("/api/research/sample-chart", response_model=SampleDetailResponse)
def get_sample_chart(
    sample_id: str = Query(min_length=5, max_length=200),
    before: int = Query(default=150, ge=20, le=500),
    after: int = Query(default=60, ge=10, le=300),
) -> SampleDetailResponse:
    """按样本切一段行情，返回 K 线、折点、AlphaTrend 与价位。"""
    record = find_sample(sample_id)
    if record is None:
        raise HTTPException(status_code=404, detail="样本不存在")
    try:
        payload = sample_chart_payload(record, before=before, after=after)
    except (FileNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SampleDetailResponse.model_validate(payload)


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


def _normalize_request(symbol: str, interval: str) -> str:
    """校验并规范化 symbol；interval 不在白名单时抛 422。"""
    normalized = symbol.strip().upper()
    if _SYMBOL_PATTERN.fullmatch(normalized) is None:
        raise HTTPException(
            status_code=422,
            detail="symbol 只能包含字母和数字，长度 5-20（例如 BTCUSDT）",
        )
    if interval not in SUPPORTED_INTERVALS:
        raise HTTPException(
            status_code=422,
            detail=f"interval 必须是 {', '.join(SUPPORTED_INTERVALS)} 之一",
        )
    return normalized


def build_chart_response(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    market: Market = Market.SPOT,
    htf_frame: DataFrame | None = None,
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

    alpha_values = enriched["alpha_value"].to_numpy(dtype=np.float64)
    alpha_trend = [
        AlphaPoint(time=int(t), value=float(v))
        for t, v in zip(times, alpha_values)
        if not np.isnan(v)
    ]

    pivots = [
        Pivot(
            time=int(times[pivot.index]),
            value=pivot.price,
            kind="low" if pivot.kind is PivotKind.LOW else "high",
            confirmed=pivot.confirmed,
        )
        for pivot in result.pivots
    ]

    atr = atr_series(
        enriched["high"],
        enriched["low"],
        enriched["close"],
        period=_ATR_PERIOD,
    )
    matches = detect_patterns(
        result.pivots,
        atr,
        enriched["close"],
        settled_index=len(enriched) - 2,
    )
    patterns = [_pattern_payload(match, times) for match in matches]

    htf_mask: NDArray[np.bool_] | None = None
    trend_mask: NDArray[np.bool_] | None = None
    if htf_frame is not None:
        htf_mask = align_htf(df, htf_frame, htf_trend_mask(htf_frame))
        states = structure_state_series(df, result.pivots, atr)
        trend_mask = np.array(
            [state is StructureState.UPTREND for state in states],
            dtype=np.bool_,
        )
    signals = scan_signals(
        df,
        result.pivots,
        atr,
        ema_series(enriched["close"], period=_EMA_PERIOD),
        htf_uptrend=htf_mask,
        trend_uptrend=trend_mask,
    )

    return ChartResponse(
        symbol=symbol,
        interval=interval,
        market=market,
        bars=bars,
        alpha_trend=alpha_trend,
        pivots=pivots,
        patterns=patterns,
        signals=[
            ChartSignal(
                id=signal.signal_id,
                source=signal.source.value,
                direction=signal.direction,
                time=signal.time,
                price=signal.price,
                label=signal.label,
                basis=signal.basis.value,
                entry=signal.entry,
                stop=signal.stop,
                target=signal.target,
            )
            for signal in signals
        ],
    )


def build_analysis_response(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    market: Market = Market.SPOT,
) -> AnalysisResponse:
    """把 OHLCV 转换为 as-of 快照 + P1 指导。

    `as_of_index` 取倒数第二根（最后一根通常未收盘），与 `/api/chart` 的
    `settled_index` 口径一致。
    """
    as_of_index = max(len(df) - 2, 0)
    snapshot = snapshot_from_frame(
        df,
        symbol,
        interval,
        as_of_index=as_of_index,
        period=_ATR_PERIOD,
    )
    return AnalysisResponse(
        symbol=symbol,
        interval=interval,
        market=market,
        snapshot=snapshot_dto(snapshot),
        guidance=guidance_dto(build_guidance(snapshot)),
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
