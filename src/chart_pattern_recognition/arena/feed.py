"""竞技场行情 feed：复用项目 Binance 已收盘 1m K 线与资金费率。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol, cast

from pandas import DataFrame

from ..core.instruments import Instrument
from ..market import quotes
from ..market.binance import shared_client
from .models import MarketBar

__all__ = ["BinanceTickFeed", "TickFeed", "bars_from_frame"]

logger = logging.getLogger(__name__)

_PREMIUM_INDEX_URL = "https://fapi.binance.com/fapi/v1/premiumIndex"


class TickFeed(Protocol):
    """tick 引擎只依赖这一条行情接缝；测试用静态 bar 替身。"""

    def closed_bars(self, symbol: str, limit: int) -> list[MarketBar]: ...

    def funding_rates(self, symbols: Sequence[str]) -> Mapping[str, float]: ...


def bars_from_frame(
    frame: DataFrame,
    symbol: str,
    now: int,
    *,
    tick_seconds: int = 60,
) -> list[MarketBar]:
    """把 OHLCV DataFrame 转为已收盘 MarketBar 列表。"""
    bars: list[MarketBar] = []
    for index in range(len(frame)):
        ts = int(frame["time"].iloc[index])
        if ts + tick_seconds > now:
            continue
        bars.append(
            MarketBar(
                symbol=symbol,
                ts=ts,
                open=float(frame["open"].iloc[index]),
                high=float(frame["high"].iloc[index]),
                low=float(frame["low"].iloc[index]),
                close=float(frame["close"].iloc[index]),
                volume=float(frame["volume"].iloc[index]),
            )
        )
    return bars


class BinanceTickFeed:
    """Binance USDT-M 永续 1m 已收盘 K 线；资金费率失败回退默认值。"""

    def __init__(
        self,
        *,
        clock: Callable[[], int] | None = None,
        tick_seconds: int = 60,
    ) -> None:
        self._clock = clock if clock is not None else (lambda: int(time.time()))
        self._tick_seconds = tick_seconds

    def closed_bars(self, symbol: str, limit: int) -> list[MarketBar]:
        now = self._clock()
        result = quotes.load_ohlcv(Instrument.usdm(symbol), "1m", limit + 2)
        bars = bars_from_frame(
            result.frame,
            symbol,
            now,
            tick_seconds=self._tick_seconds,
        )
        return bars[-limit:] if limit > 0 else []

    def funding_rates(self, symbols: Sequence[str]) -> Mapping[str, float]:
        try:
            response = shared_client().get(_PREMIUM_INDEX_URL)
            response.raise_for_status()
            payload: object = response.json()
        except Exception as exc:  # noqa: BLE001 - 资金费失败回退默认费率
            logger.warning("获取资金费率失败，使用默认费率：%s", exc)
            return {}
        if not isinstance(payload, list):
            return {}
        wanted = set(symbols)
        rates: dict[str, float] = {}
        for item in cast(list[object], payload):
            if not isinstance(item, dict):
                continue
            record = cast(dict[str, object], item)
            symbol = record.get("symbol")
            raw_rate = record.get("lastFundingRate")
            if (
                isinstance(symbol, str)
                and symbol in wanted
                and isinstance(raw_rate, (str, int, float))
            ):
                try:
                    rates[symbol] = float(raw_rate)
                except ValueError:
                    continue
        return rates
