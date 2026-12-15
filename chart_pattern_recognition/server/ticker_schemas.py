"""自选列表批量行情 DTO。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TickerQuoteDTO(_Model):
    """一条展示行情；`change` 是小数，0.01 表示 1%。"""

    symbol: str
    price: float
    change: float


class TickerResponse(_Model):
    market: str
    at: int
    tickers: list[TickerQuoteDTO]
