"""趋势 K 线：把 AlphaTrend 的方向段压缩成一根 OHLCV K 线。

一根趋势 K 线对应一次完整的方向段：
- open  = 上一翻转根的收盘价
- close = 本次翻转根的收盘价
- high/low = 段内原始 K 线的最高/最低价，并把 open/close 夹取进影线
- volume = 段内原始 K 线成交量之和

口径：
- 翻转根归前一段，段区间为 `(anchor, end]`；第一段从首个翻转根之后开始。
- 只有 `settled_index` 及之前的 `is_breakout` 才算确认；最后一根未收盘 K 线不产生翻转。
- 最后一个未完成段延伸到最新一根 K 线，`is_complete=False`。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from .alpha_trend_indicator import alpha_trend_indicator

_HIGH = "high"
_LOW = "low"
_CLOSE = "close"
_VOLUME = "volume"
_IS_BREAKOUT = "is_breakout"


@dataclass(frozen=True, slots=True)
class TrendBar:
    """一段 AlphaTrend 趋势压缩成的一根 K 线。"""

    index: int
    anchor_index: int
    end_index: int
    bar_count: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    is_complete: bool


def build_trend_bars(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    is_breakout: ArrayLike,
    *,
    settled_index: int,
) -> tuple[TrendBar, ...]:
    """纯核心：按翻转下标切段并聚合。

    `settled_index` 是最后一根已收盘 K 线的下标；只有它及之前的翻转才算确认。
    返回已完成段 + 至多一个未完成段。
    """
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    volume_arr = np.asarray(volume, dtype=np.float64)
    breakout_arr = np.asarray(is_breakout, dtype=bool)

    n = high_arr.size
    if not all(
        array.size == n for array in (low_arr, close_arr, volume_arr, breakout_arr)
    ):
        raise ValueError("high/low/close/volume/is_breakout 长度必须一致")
    if settled_index < -1 or settled_index >= n:
        raise ValueError(
            f"settled_index 必须在 [-1, {n - 1}] 内，实际 {settled_index}"
        )
    if n == 0 or settled_index < 0:
        return ()

    flips = np.flatnonzero(breakout_arr[: settled_index + 1])
    if flips.size == 0:
        return ()

    bars: list[TrendBar] = []
    for position in range(1, flips.size):
        bars.append(
            _aggregate_segment(
                high_arr,
                low_arr,
                close_arr,
                volume_arr,
                anchor=int(flips[position - 1]),
                end=int(flips[position]),
                index=position - 1,
                is_complete=True,
            )
        )

    last_flip = int(flips[-1])
    if last_flip < n - 1:
        bars.append(
            _aggregate_segment(
                high_arr,
                low_arr,
                close_arr,
                volume_arr,
                anchor=last_flip,
                end=n - 1,
                index=len(flips) - 1,
                is_complete=False,
            )
        )
    return tuple(bars)


def trend_bars_indicator(
    df: DataFrame,
    *,
    period: int = 8,
    atr_multiple: float = 1.0,
    settled_index: int | None = None,
) -> tuple[TrendBar, ...]:
    """包装器：调用唯一的事实来源 `alpha_trend_indicator`，再切段聚合。

    `settled_index` 默认取倒数第二根（最后一根通常未收盘）。
    """
    if period < 2:
        raise ValueError("period 必须 >= 2")
    if atr_multiple <= 0:
        raise ValueError("atr_multiple 必须 > 0")

    enriched = alpha_trend_indicator(df, atr_multiple=atr_multiple, period=period)
    settled = max(-1, len(enriched) - 2) if settled_index is None else settled_index
    return build_trend_bars(
        enriched[_HIGH].to_numpy(dtype=np.float64),
        enriched[_LOW].to_numpy(dtype=np.float64),
        enriched[_CLOSE].to_numpy(dtype=np.float64),
        enriched[_VOLUME].to_numpy(dtype=np.float64),
        enriched[_IS_BREAKOUT].to_numpy(dtype=bool),
        settled_index=settled,
    )


def _aggregate_segment(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    volume: NDArray[np.float64],
    *,
    anchor: int,
    end: int,
    index: int,
    is_complete: bool,
) -> TrendBar:
    first = anchor + 1
    open_price = float(close[anchor])
    close_price = float(close[end])
    segment = slice(first, end + 1)
    return TrendBar(
        index=index,
        anchor_index=anchor,
        end_index=end,
        bar_count=end - anchor,
        open=open_price,
        high=max(float(np.max(high[segment])), open_price, close_price),
        low=min(float(np.min(low[segment])), open_price, close_price),
        close=close_price,
        volume=float(np.sum(volume[segment])),
        is_complete=is_complete,
    )
