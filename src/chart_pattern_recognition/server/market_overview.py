"""symbol 级五周期行情概览：并发读取各周期行情并组装 DTO。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..analysis.overview import (
    DEFAULT_OVERVIEW_SPEC,
    OverviewSpec,
    TimeframeOverview,
    aggregate_overview_key_levels,
    build_timeframe_overview,
)
from ..core.instruments import Instrument
from ..market import quotes
from ..market.binance import BinanceError
from .overview_schemas import (
    MarketOverviewResponse,
    TimeframeOverviewDTO,
    error_timeframe_dto,
    key_level_row_dto,
    timeframe_overview_dto,
)


@dataclass(frozen=True, slots=True)
class _IntervalResult:
    """单周期加载结果；overview 为 None 表示该行取数/计算失败。"""

    overview: TimeframeOverview | None
    dto: TimeframeOverviewDTO


def build_market_overview_response(
    instrument: Instrument,
    *,
    spec: OverviewSpec = DEFAULT_OVERVIEW_SPEC,
) -> MarketOverviewResponse:
    """把 symbol 的固定五周期行情转换为事实行；单周期失败只影响该行。

    五周期的行情补拉是独立网络 I/O，用线程池并发执行，整体耗时取最慢周期
    而不是五次串行之和；结果仍按 ``spec.intervals`` 固定顺序收集。
    """
    with ThreadPoolExecutor(
        max_workers=len(spec.intervals),
        thread_name_prefix="overview",
    ) as executor:
        futures = [
            executor.submit(_build_interval, instrument, interval, spec)
            for interval in spec.intervals
        ]
        results = [future.result() for future in futures]

    overviews = [
        result.overview for result in results if result.overview is not None
    ]
    rows = [result.dto for result in results]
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


def _build_interval(
    instrument: Instrument,
    interval: str,
    spec: OverviewSpec,
) -> _IntervalResult:
    try:
        result = quotes.load_ohlcv(
            instrument,
            interval,
            spec.bar_limit,
            include_forming=False,
        )
        overview = build_timeframe_overview(
            result.frame,
            symbol=instrument.symbol,
            interval=interval,
            as_of_index=len(result.frame) - 1,
            spec=spec,
        )
        dto = timeframe_overview_dto(
            overview,
            stale=result.stale,
            data_age_seconds=result.age_seconds,
            warning=result.warning,
        )
        return _IntervalResult(overview=overview, dto=dto)
    except (BinanceError, ValueError) as exc:
        return _IntervalResult(
            overview=None,
            dto=error_timeframe_dto(interval, str(exc)),
        )
