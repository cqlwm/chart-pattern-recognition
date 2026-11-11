"""策略：趋势线突破 + 最近关键位止损/止盈。

信号来自 `analysis/trendline.py` 的已确认 Zigzag 两点趋势线：

- 支撑线被收盘跌破 → 做空；压力线被收盘突破 → 做多；
- 止损放在破线外侧 `stop_buffer_atr` 个 ATR，并保证至少 `min_risk_atr`；
- 止盈取最近 `key_level_lookback` 个已确认同类折点中，满足 `min_rr` 的最近对侧关键位；
- 不用固定 2R/3R，也不用固定百分比；风险超过 `max_risk_atr` 直接跳过；
- 单仓模型，反向信号平旧开新；时间屏障 `max_hold_bars`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import isfinite

import numpy as np
from pandas import DataFrame

from ...analysis.trendline import (
    DEFAULT_TRENDLINE_SPEC,
    TrendEvent,
    TrendEventKind,
    detect_trend_events,
)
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

_ATR_PERIOD = 8


def select_key_level_target(
    pivots: Sequence[ZigzagPivot],
    *,
    direction: int,
    entry: float,
    risk: float,
    min_rr: float,
    lookback: int,
    as_of_index: int,
) -> float | None:
    """选择满足最小盈亏比的最近对侧关键位。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        完整折点序列；函数只使用 `confirm_index <= as_of_index` 的已确认折点。
    direction : int
        1 = 做多（找上方高点），-1 = 做空（找下方低点）。
    entry, risk : float
        入场价与止损距离。
    min_rr : float
        目标距离至少为 risk 的多少倍。
    lookback : int
        只考虑最近多少个已确认折点。
    as_of_index : int
        触发根下标；不得使用该根之后才确认的折点。
    """
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 1 或 -1")
    visible = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= as_of_index
        and pivot.index < as_of_index
    ][-lookback:]
    minimum = min_rr * risk
    if direction < 0:
        prices = sorted(
            {
                pivot.price
                for pivot in visible
                if pivot.kind is PivotKind.LOW and pivot.price < entry
            },
            reverse=True,
        )
        for price in prices:
            if entry - price >= minimum:
                return price
        return None
    prices = sorted(
        {
            pivot.price
            for pivot in visible
            if pivot.kind is PivotKind.HIGH and pivot.price > entry
        }
    )
    for price in prices:
        if price - entry >= minimum:
            return price
    return None


class TrendlineBreakKeylevel:
    """确认趋势线被收盘突破后，按最近关键位设置止损/止盈。"""

    id: str = "trendline_break_keylevel"
    name: str = "趋势线突破（关键位止损）"
    description: str = (
        "已确认 Zigzag 趋势线被收盘突破；止损在破线外侧 0.5 ATR，"
        "止盈取最近对侧关键位，要求至少 1.5R；不固定 R。"
    )
    version: str = "1.0.0"
    family: str = "trendline-break-keylevel"
    hypothesis_id: str = "TRENDLINE_BREAK_KEYLEVEL"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1h", "4h")
    requires_htf: bool = False
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="stop_buffer_atr",
            label="破线止损缓冲 ATR",
            kind="float",
            default=0.5,
            min=0.0,
            max=2.0,
            step=0.1,
        ),
        ParamSpec(
            name="min_risk_atr",
            label="最小风险 ATR",
            kind="float",
            default=0.5,
            min=0.1,
            max=2.0,
            step=0.1,
        ),
        ParamSpec(
            name="max_risk_atr",
            label="最大风险 ATR",
            kind="float",
            default=3.0,
            min=0.5,
            max=10.0,
            step=0.5,
        ),
        ParamSpec(
            name="min_rr",
            label="最小盈亏比",
            kind="float",
            default=1.5,
            min=0.5,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(
            name="max_hold_bars",
            label="最长持仓根数",
            kind="int",
            default=200,
            min=20,
            max=1000,
            step=10,
        ),
        ParamSpec(
            name="key_level_lookback",
            label="关键位回溯折点数",
            kind="int",
            default=12,
            min=4,
            max=50,
            step=1,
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
        stop_buffer_atr = float(params["stop_buffer_atr"])
        min_risk_atr = float(params["min_risk_atr"])
        max_risk_atr = float(params["max_risk_atr"])
        min_rr = float(params["min_rr"])
        max_hold = int(params["max_hold_bars"])
        lookback = int(params["key_level_lookback"])
        if min_risk_atr > max_risk_atr:
            raise ValueError("min_risk_atr 不能大于 max_risk_atr")

        result = zigzag_indicator(frame, period=_ATR_PERIOD)
        pivots = result.pivots
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=_ATR_PERIOD)
        events = detect_trend_events(
            pivots,
            high,
            low,
            close,
            atr,
            spec=DEFAULT_TRENDLINE_SPEC,
        )

        n = len(close)
        pending: dict[int, tuple[int, float, float]] = {}
        blocked: set[int] = set()
        for event in events:
            if event.kind is not TrendEventKind.BREAK:
                continue
            index = event.index
            if index >= n - 1 or index in blocked:
                continue
            atr_value = float(atr[index])
            if not isfinite(atr_value) or atr_value <= 0.0:
                continue
            entry = float(close[index])
            stop = _stop_price(
                event,
                entry,
                atr_value,
                stop_buffer_atr=stop_buffer_atr,
                min_risk_atr=min_risk_atr,
            )
            risk = event.direction * (entry - stop)
            if risk <= 0.0 or risk > max_risk_atr * atr_value:
                continue
            target = select_key_level_target(
                pivots,
                direction=event.direction,
                entry=entry,
                risk=risk,
                min_rr=min_rr,
                lookback=lookback,
                as_of_index=index,
            )
            if target is None:
                continue
            existing = pending.get(index)
            if existing is not None:
                if existing[0] != event.direction:
                    blocked.add(index)
                    pending.pop(index, None)
                continue
            pending[index] = (event.direction, stop, target)

        entry_long = np.zeros(n, dtype=np.bool_)
        entry_short = np.zeros(n, dtype=np.bool_)
        barriers = Barriers.empty(n)
        stop = barriers.stop.copy()
        target = barriers.target.copy()
        deadline = barriers.deadline.copy()
        for index, (direction, stop_price, target_price) in pending.items():
            stop[index] = stop_price
            target[index] = target_price
            deadline[index] = index + max_hold
            if direction > 0:
                entry_long[index] = True
            else:
                entry_short[index] = True

        return SignalFrame(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=np.zeros(n, dtype=np.bool_),
            exit_short=np.zeros(n, dtype=np.bool_),
            barriers=Barriers(stop=stop, target=target, deadline=deadline),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.MARK_OPEN,
        )


def _stop_price(
    event: TrendEvent,
    entry: float,
    atr_value: float,
    *,
    stop_buffer_atr: float,
    min_risk_atr: float,
) -> float:
    """破线外侧加缓冲，并保证最小风险距离。"""
    if event.direction < 0:
        return max(
            event.line_price + stop_buffer_atr * atr_value,
            entry + min_risk_atr * atr_value,
        )
    return min(
        event.line_price - stop_buffer_atr * atr_value,
        entry - min_risk_atr * atr_value,
    )
