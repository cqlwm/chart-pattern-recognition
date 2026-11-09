"""策略：AlphaTrend 逆信号（趋势中对抗翻转信号）。

AlphaTrend 翻转信号胜率低（突破翻转策略长期亏损），说明翻转被震荡吞掉、
原趋势延续的概率更高。本策略在 S1 结构趋势（HH+HL=上涨 / LH+LL=下跌）的
背景下逆着翻转信号做：

- 下跌趋势中的多头翻转根收盘做空，止损取最近已确认前高；
- 上涨趋势中的空头翻转根收盘做多，止损取最近已确认前低；
- 反向翻转根平仓（空头单在空头翻转根、多头单在多头翻转根收盘平仓）。

止损无效（前高不高于 / 前低不低于入场收盘，或尚无已确认折点）的入场直接跳过。
单仓、无时间屏障、帧末未平仓丢弃，与 `alpha_flip` 同口径。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.snapshot import StructureState, structure_state_series
from ...atr import atr_series
from ...zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..contracts import (
    Barriers,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"


def visible_pivot_series(
    pivots: Sequence[ZigzagPivot], length: int, kind: PivotKind
) -> NDArray[np.float64]:
    """逐 bar 的「最近已确认同向折点」价格；`confirm_index <= i` 才可见，否则 NaN。"""
    events: list[tuple[int, float]] = [
        (int(pivot.confirm_index), float(pivot.price))
        for pivot in pivots
        if pivot.kind is kind and pivot.confirm_index is not None
    ]
    values = np.full(length, np.nan, dtype=np.float64)
    current = np.nan
    cursor = 0
    for i in range(length):
        while cursor < len(events) and events[cursor][0] <= i:
            current = events[cursor][1]
            cursor += 1
        values[i] = current
    return values


@dataclass(frozen=True, slots=True)
class FadeSelection:
    """逆信号入场的选择结果：两个入场掩码与逐 bar 止损价（仅入场根非 NaN）。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]


def select_fade_entries(
    *,
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    downtrend: NDArray[np.bool_],
    uptrend: NDArray[np.bool_],
    prior_high: NDArray[np.float64],
    prior_low: NDArray[np.float64],
    close: NDArray[np.float64],
) -> FadeSelection:
    """翻转信号逆结构趋势时对抗；止损不在入场价正确一侧或缺位则跳过该笔入场。"""
    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)

    for i in np.flatnonzero(bull_flip & downtrend):
        index = int(i)
        level = float(prior_high[index])
        if np.isfinite(level) and level > close[index]:
            entry_short[index] = True
            stop[index] = level

    for i in np.flatnonzero(bear_flip & uptrend):
        index = int(i)
        level = float(prior_low[index])
        if np.isfinite(level) and level < close[index]:
            entry_long[index] = True
            stop[index] = level

    return FadeSelection(entry_long=entry_long, entry_short=entry_short, stop=stop)


class AlphaFadeFlip:
    """AlphaTrend 逆信号策略。"""

    id: str = "alpha_fade_flip"
    name: str = "AlphaTrend 逆信号"
    description: str = (
        "下跌趋势逆多头翻转做空、上涨趋势逆空头翻转做多；"
        "止损取最近已确认前高/前低，反向翻转根平仓；单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-fade-flip"
    hypothesis_id: str = "ALPHA_FADE_FLIP"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="atr_period",
            label="ATR/MFI 周期",
            kind="int",
            default=8,
            min=2,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="atr_multiple",
            label="ATR 倍数",
            kind="float",
            default=1.0,
            min=0.2,
            max=5.0,
            step=0.1,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        pivots = result.pivots
        trend = result.df[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = result.df[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        bull_flip = breakout & (trend > 0)
        bear_flip = breakout & (trend < 0)

        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=period)
        states = structure_state_series(frame, pivots, atr)
        downtrend = np.array(
            [state is StructureState.DOWNTREND for state in states], dtype=np.bool_
        )
        uptrend = np.array(
            [state is StructureState.UPTREND for state in states], dtype=np.bool_
        )

        length = len(close)
        selection = select_fade_entries(
            bull_flip=bull_flip,
            bear_flip=bear_flip,
            downtrend=downtrend,
            uptrend=uptrend,
            prior_high=visible_pivot_series(pivots, length, PivotKind.HIGH),
            prior_low=visible_pivot_series(pivots, length, PivotKind.LOW),
            close=close,
        )

        bars = Barriers.empty(length)
        return SignalFrame(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            exit_long=bull_flip,
            exit_short=bear_flip,
            barriers=Barriers(
                stop=selection.stop, target=bars.target, deadline=bars.deadline
            ),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.DROP,
        )
