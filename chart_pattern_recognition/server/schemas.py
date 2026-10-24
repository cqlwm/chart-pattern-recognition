"""API 层数据传输对象，与 `web/src/types.ts` 一一对应。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class Bar(BaseModel):
    """一根 K 线，time 为 UTC 秒。"""

    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class AlphaPoint(BaseModel):
    """AlphaTrend 棘轮线采样点，已剔除 NaN。"""

    time: int
    value: float


class Pivot(BaseModel):
    """zigzag 折点。"""

    time: int
    value: float
    kind: Literal["high", "low"]
    confirmed: bool


class ChartResponse(BaseModel):
    """一次请求返回绘图所需的全部数据。"""

    symbol: str
    interval: str
    bars: list[Bar]
    alpha_trend: list[AlphaPoint]
    pivots: list[Pivot]
