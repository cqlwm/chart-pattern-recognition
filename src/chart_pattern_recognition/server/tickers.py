"""自选列表批量行情：24hr ticker 快照 + 短 TTL 缓存。

只服务展示层：返回最后成交价与官方 24h 涨跌幅（小数），不参与图表、结构或回测。
现货与 U 本位分别缓存；币本位由 `fetch_ticker_24hr` 明确拒绝。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..core.instruments import Market
from ..derivatives.universe import Ticker24h, UniverseError, parse_tickers
from ..market.binance import BinanceError, fetch_ticker_24hr
from ..market.cache import TtlCache

_TICKER_TTL_SECONDS = 5.0

FetchTickers = Callable[[Market], Sequence[Ticker24h]]
Clock = Callable[[], float]


@dataclass(frozen=True, slots=True)
class TickerQuote:
    """一条展示行情：价格 + 24h 涨跌幅（小数，0.01 = 1%）。"""

    symbol: str
    price: float
    change: float


class TickerService:
    """按市场缓存 ticker 快照，并按请求顺序过滤。"""

    def __init__(
        self,
        fetch: FetchTickers,
        *,
        ttl: float = _TICKER_TTL_SECONDS,
        clock: Clock = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._cache: TtlCache[Market, tuple[TickerQuote, ...]] = TtlCache(
            ttl=ttl, max_entries=2, clock=clock
        )

    def quotes(self, market: Market, symbols: Sequence[str]) -> list[TickerQuote]:
        if not symbols:
            return []
        snapshot = self._cache.get_or_create(
            market, lambda: self._snapshot(market)
        )
        by_symbol = {quote.symbol: quote for quote in snapshot}
        return [
            by_symbol[symbol] for symbol in symbols if symbol in by_symbol
        ]

    def _snapshot(self, market: Market) -> tuple[TickerQuote, ...]:
        return tuple(
            TickerQuote(
                symbol=ticker.symbol,
                price=ticker.last_price,
                change=ticker.change_pct / 100.0,
            )
            for ticker in self._fetch(market)
        )


def fetch_tickers(market: Market) -> Sequence[Ticker24h]:
    """抓取并解析一个市场的 24hr ticker 全量快照。"""
    payload = fetch_ticker_24hr(market)
    try:
        return parse_tickers(payload)
    except UniverseError as exc:
        raise BinanceError(f"ticker 解析失败：{exc}") from exc


_service: TickerService | None = None


def configure(service: TickerService | None) -> None:
    """测试/部署注入服务；传 None 恢复默认。"""
    global _service
    _service = service


def reset() -> None:
    configure(None)


def get_service() -> TickerService:
    global _service
    if _service is None:
        _service = TickerService(fetch_tickers)
    return _service
