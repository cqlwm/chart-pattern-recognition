"""API 层数据传输对象，与 `web/src/types.ts` 一一对应。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..patterns import (
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternStatus,
    VertexRole,
)
from .binance import Market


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


class PatternPoint(BaseModel):
    """形态关键点。"""

    time: int
    value: float
    role: VertexRole
    kind: Literal["high", "low"]


class PatternLine(BaseModel):
    """形态骨架线，端点可能延伸到确认根或当前 K 线。"""

    role: GuideRole
    start_time: int
    start_value: float
    end_time: int
    end_value: float


class Pattern(BaseModel):
    """一次形态命中。"""

    id: str
    kind: PatternKind
    name: str
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None
    score: float
    start_time: int
    end_time: int
    confirmed_at_time: int | None
    points: list[PatternPoint]
    lines: list[PatternLine]


class ChartResponse(BaseModel):
    """一次请求返回绘图所需的全部数据。"""

    symbol: str
    interval: str
    market: Market
    bars: list[Bar]
    alpha_trend: list[AlphaPoint]
    pivots: list[Pivot]
    patterns: list[Pattern]
