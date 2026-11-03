"""L4.7 撮合引擎：唯一一份持仓状态机。

逐根收盘处理，顺序固定：

1. 同根多空入场同时为真 → 抛错（策略 bug，不做二选一）。
2. 有仓且出现本方向 `exit_*`，或出现反向 `entry_*` → 当根收盘平仓。
3. 空仓且出现 `entry_*` → 当根收盘开仓。
4. 已持同向仓时收到同向入场信号 → 忽略（不加仓）。
5. 帧末仍持仓 → 丢弃，不按最后收盘强平。

收益口径：`gross = direction * (exit/entry - 1)`，`net = gross - 2*(fee+slippage)`。
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from .contracts import (
    DEFAULT_COST,
    CostModel,
    SignalFrame,
    StrategyTrade,
    frame_close,
    frame_high,
    frame_low,
    frame_times,
)

_LONG = 1
_SHORT = -1


def run_backtest(
    frame: DataFrame,
    signals: SignalFrame,
    symbol: str,
    *,
    cost: CostModel = DEFAULT_COST,
) -> tuple[StrategyTrade, ...]:
    """把信号序列翻译成已平仓成交列表。

    Raises
    ------
    ValueError
        信号长度与行情不一致，或同一根同时触发多空入场。
    """
    if len(frame) != signals.length:
        raise ValueError(f"信号长度 {signals.length} 与行情长度 {len(frame)} 不一致")

    times = frame_times(frame)
    close = frame_close(frame)
    high = frame_high(frame)
    low = frame_low(frame)
    round_trip = cost.round_trip

    trades: list[StrategyTrade] = []
    direction = 0
    entry_index = 0

    for i in range(len(close)):
        long_in = bool(signals.entry_long[i])
        short_in = bool(signals.entry_short[i])
        if long_in and short_in:
            raise ValueError(f"第 {i} 根同时触发多空入场信号，策略输出非法")

        if direction != 0:
            exit_now = bool(
                signals.exit_long[i] if direction == _LONG else signals.exit_short[i]
            )
            reverse = short_in if direction == _LONG else long_in
            if exit_now or reverse:
                trades.append(
                    _close_trade(
                        symbol,
                        direction,
                        entry_index,
                        i,
                        times,
                        close,
                        high,
                        low,
                        round_trip,
                    )
                )
                direction = 0

        if direction == 0:
            if long_in:
                direction = _LONG
                entry_index = i
            elif short_in:
                direction = _SHORT
                entry_index = i

    return tuple(trades)


def _close_trade(
    symbol: str,
    direction: int,
    entry_index: int,
    exit_index: int,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    round_trip: float,
) -> StrategyTrade:
    entry_price = float(close[entry_index])
    exit_price = float(close[exit_index])
    gross = direction * (exit_price / entry_price - 1.0)
    window_high = float(high[entry_index : exit_index + 1].max())
    window_low = float(low[entry_index : exit_index + 1].min())
    if direction > 0:
        mfe = (window_high - entry_price) / entry_price
        mae = (window_low - entry_price) / entry_price
    else:
        mfe = (entry_price - window_low) / entry_price
        mae = (entry_price - window_high) / entry_price
    return StrategyTrade(
        symbol=symbol,
        direction=direction,
        entry_index=entry_index,
        exit_index=exit_index,
        entry_time=int(times[entry_index]),
        exit_time=int(times[exit_index]),
        entry_price=entry_price,
        exit_price=exit_price,
        bars=exit_index - entry_index,
        gross=gross,
        net=gross - round_trip,
        mfe=mfe,
        mae=mae,
    )
