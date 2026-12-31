"""API 请求边界校验：标的与周期。"""

from __future__ import annotations

from fastapi import HTTPException

from ..core.instruments import (
    Instrument,
    InstrumentError,
    Market,
    UnsupportedMarketError,
)
from ..core.intervals import SUPPORTED_INTERVALS


def instrument_from_request(symbol: str, market: Market) -> Instrument:
    """API 边界：只接受官方 symbol + 显式 market，不接受展示别名。"""
    try:
        instrument = Instrument(market, symbol.strip().upper())
        instrument.require_supported()
    except UnsupportedMarketError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except InstrumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return instrument


def validate_interval(interval: str) -> None:
    if interval not in SUPPORTED_INTERVALS:
        raise HTTPException(
            status_code=422,
            detail=f"interval 必须是 {', '.join(SUPPORTED_INTERVALS)} 之一",
        )
