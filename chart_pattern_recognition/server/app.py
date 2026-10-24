"""图表数据 API：拉取 Binance 行情，计算 AlphaTrend 与 zigzag 后返回 JSON。"""

from __future__ import annotations

import re

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from pandas import DataFrame

from ..zigzag import PivotKind, zigzag_indicator
from .binance import SUPPORTED_INTERVALS, BinanceError, fetch_ohlcv
from .schemas import AlphaPoint, Bar, ChartResponse, Pivot

_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]{5,20}")

app = FastAPI(title="Chart Pattern Recognition API", version="0.1.0")


@app.get("/api/chart", response_model=ChartResponse)
def get_chart(
    symbol: str = Query(default="BTCUSDT", min_length=5, max_length=20),
    interval: str = Query(default="1h"),
    limit: int = Query(default=500, ge=50, le=1000),
) -> ChartResponse:
    """返回指定交易对的 K 线、AlphaTrend 曲线与 zigzag 折点。"""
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

    try:
        frame = fetch_ohlcv(normalized, interval, limit)
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return build_chart_response(frame, normalized, interval)


def build_chart_response(
    df: DataFrame,
    symbol: str,
    interval: str,
) -> ChartResponse:
    """把 OHLCV DataFrame（含 time 列）转换为 API 载荷。

    折点时间由 `ZigzagPivot.index` 映射到对应 K 线的 `time`，不依赖 DataFrame 标签。
    """
    result = zigzag_indicator(df)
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

    return ChartResponse(
        symbol=symbol,
        interval=interval,
        bars=bars,
        alpha_trend=alpha_trend,
        pivots=pivots,
    )
