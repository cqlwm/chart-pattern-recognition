"""symbol 级五周期行情概览：逐周期读取行情并组装 DTO。"""

from __future__ import annotations

import time

from ..analysis.overview import (
    DEFAULT_OVERVIEW_SPEC,
    OverviewSpec,
    TimeframeOverview,
    aggregate_overview_key_levels,
    build_timeframe_overview,
)
from ..instruments import Instrument
from ..market import quotes
from ..market.binance import BinanceError
from .overview_schemas import (
    MarketOverviewResponse,
    TimeframeOverviewDTO,
    error_timeframe_dto,
    key_level_row_dto,
    timeframe_overview_dto,
)


def build_market_overview_response(
    instrument: Instrument,
    *,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
) -> MarketOverviewResponse:
    """把 symbol 的固定五周期行情转换为事实行；单周期失败只影响该行。"""
    rows: list[TimeframeOverviewDTO] = []
    overviews: list[TimeframeOverview] = []
    for interval in spec.intervals:
        try:
            result = quotes.load_ohlcv(instrument, interval, spec.bar_limit)
            overview = build_timeframe_overview(
                result.frame,
                symbol=instrument.symbol,
                interval=interval,
                spec=spec,
            )
            overviews.append(overview)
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
    table = aggregate_overview_key_levels(overviews)
    return MarketOverviewResponse(
        version=spec.version,
        symbol=instrument.symbol,
        market=instrument.market,
        generated_at=int(time.time()),
        reference_price=table.reference_price,
        key_levels=[key_level_row_dto(row) for row in table.rows],
        timeframes=rows,
    )
