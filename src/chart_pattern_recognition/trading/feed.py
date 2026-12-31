"""交易运行时的行情适配器：复用 `.data/klines` 缓存，只返回已收盘 K 线。"""

from __future__ import annotations

import time
from collections.abc import Callable

from pandas import DataFrame

from ..core.instruments import Instrument
from ..market.klines_store import drop_forming
from ..market.quotes import load_ohlcv


class QuotesFeed:
    """从 `market.quotes` 读取最近 N 根，并裁掉当前未收盘 bar。"""

    def __init__(self, *, clock: Callable[[], int] | None = None) -> None:
        self._clock = clock if clock is not None else (lambda: int(time.time()))

    def closed_bars(
        self, instrument: Instrument, interval: str, limit: int
    ) -> DataFrame:
        result = load_ohlcv(instrument, interval, limit)
        return drop_forming(result.frame, interval, self._clock())
