"""交易运行时的行情适配器：复用 `.data/klines` 缓存，只返回已收盘 K 线。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import cast

import numpy as np
from pandas import DataFrame

from ..instruments import Instrument
from ..intervals import interval_seconds
from ..server.quotes import load_ohlcv


class QuotesFeed:
    """从 `server.quotes` 读取最近 N 根，并裁掉当前未收盘 bar。"""

    def __init__(self, *, clock: Callable[[], int] | None = None) -> None:
        self._clock = clock if clock is not None else (lambda: int(time.time()))

    def closed_bars(
        self, instrument: Instrument, interval: str, limit: int
    ) -> DataFrame:
        result = load_ohlcv(instrument, interval, limit)
        frame = result.frame
        if frame.empty:
            return frame.reset_index(drop=True)
        times = frame["time"].to_numpy(dtype=np.int64)
        step = interval_seconds(interval)
        now = self._clock()
        keep = times + step <= now
        filtered = cast(DataFrame, frame.loc[keep])
        return filtered.reset_index(drop=True)
