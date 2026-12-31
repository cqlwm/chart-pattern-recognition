"""L4.6 P4 paper monitor：对纸面交易逐根计算 target/stop/timeout。

只消费 paper 卡与后续 K 线；不读证据、不产生 live 授权。同一根同时触及两侧时按
stop 成交，与全项目保守口径一致。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from pandas import DataFrame

from .trade_card import TradeCard, TradeMode


class PaperOutcome(StrEnum):
    """纸面交易结果。"""

    TARGET = "target"
    STOP = "stop"
    TIMEOUT = "timeout"
    OPEN = "open"


@dataclass(frozen=True, slots=True)
class PaperTradeResult:
    """一次纸面交易的监控结果。"""

    card_id: str
    outcome: PaperOutcome
    exit_time: int | None
    exit_price: float | None
    r_gross: float | None
    r_net: float | None
    mfe_r: float
    mae_r: float
    bars_held: int


def monitor_trade(
    card: TradeCard,
    bars: DataFrame,
    *,
    timeout_bars: int | None = None,
    fee: float = 0.0005,
    slippage: float = 0.0002,
) -> PaperTradeResult:
    """按 K 线监控纸面交易。

    Raises
    ------
    ValueError
        卡不是 paper、缺少列、或 timeout_bars 非正。
    """
    if card.mode is not TradeMode.PAPER:
        raise ValueError("monitor_trade 只接受 paper 卡")
    if timeout_bars is not None and timeout_bars <= 0:
        raise ValueError("timeout_bars 必须为正")
    for column in ("time", "high", "low", "close"):
        if column not in bars.columns:
            raise ValueError(f"bars 缺少 {column} 列")

    times = bars["time"].to_numpy(dtype=np.int64)
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    if not (len(times) == len(high) == len(low) == len(close)):
        raise ValueError("bars 列长度不一致")

    candidates = np.nonzero(times >= card.entry_time)[0]
    if candidates.size == 0:
        return _open_result(card, bars_held=0, mfe=0.0, mae=0.0)
    entry_index = int(candidates[0])
    n = len(times)
    if entry_index + 1 >= n:
        return _open_result(card, bars_held=0, mfe=0.0, mae=0.0)

    risk = card.risk
    direction = card.direction
    max_favorable = 0.0
    max_adverse = 0.0
    last_offset = 0

    for offset, index in enumerate(
        range(entry_index + 1, n),
        start=1,
    ):
        last_offset = offset
        if direction > 0:
            max_favorable = max(max_favorable, float(high[index]) - card.entry_price)
            max_adverse = max(max_adverse, card.entry_price - float(low[index]))
            hit_stop = float(low[index]) <= card.stop_price
            hit_target = float(high[index]) >= card.target_price
        else:
            max_favorable = max(max_favorable, card.entry_price - float(low[index]))
            max_adverse = max(max_adverse, float(high[index]) - card.entry_price)
            hit_stop = float(high[index]) >= card.stop_price
            hit_target = float(low[index]) <= card.target_price

        if hit_stop:
            return _closed_result(
                card,
                PaperOutcome.STOP,
                exit_time=int(times[index]),
                exit_price=card.stop_price,
                max_favorable=max_favorable,
                max_adverse=max_adverse,
                bars_held=offset,
                fee=fee,
                slippage=slippage,
            )
        if hit_target:
            return _closed_result(
                card,
                PaperOutcome.TARGET,
                exit_time=int(times[index]),
                exit_price=card.target_price,
                max_favorable=max_favorable,
                max_adverse=max_adverse,
                bars_held=offset,
                fee=fee,
                slippage=slippage,
            )
        if timeout_bars is not None and offset >= timeout_bars:
            return _closed_result(
                card,
                PaperOutcome.TIMEOUT,
                exit_time=int(times[index]),
                exit_price=float(close[index]),
                max_favorable=max_favorable,
                max_adverse=max_adverse,
                bars_held=offset,
                fee=fee,
                slippage=slippage,
            )

    return _open_result(
        card,
        bars_held=last_offset,
        mfe=max_favorable / risk,
        mae=max_adverse / risk,
    )


def result_to_dict(result: PaperTradeResult) -> dict[str, object]:
    """监控结果 JSON 序列化。"""
    return {
        "card_id": result.card_id,
        "outcome": result.outcome.value,
        "exit_time": result.exit_time,
        "exit_price": result.exit_price,
        "r_gross": result.r_gross,
        "r_net": result.r_net,
        "mfe_r": result.mfe_r,
        "mae_r": result.mae_r,
        "bars_held": result.bars_held,
    }


def _closed_result(
    card: TradeCard,
    outcome: PaperOutcome,
    *,
    exit_time: int,
    exit_price: float,
    max_favorable: float,
    max_adverse: float,
    bars_held: int,
    fee: float,
    slippage: float,
) -> PaperTradeResult:
    if not isfinite(exit_price):
        raise ValueError("exit_price 非有限")
    r_gross = card.direction * (exit_price - card.entry_price) / card.risk
    cost = card.entry_price * (2.0 * fee + 2.0 * slippage)
    r_net = r_gross - cost / card.risk
    return PaperTradeResult(
        card_id=card.card_id,
        outcome=outcome,
        exit_time=exit_time,
        exit_price=exit_price,
        r_gross=r_gross,
        r_net=r_net,
        mfe_r=max_favorable / card.risk,
        mae_r=max_adverse / card.risk,
        bars_held=bars_held,
    )


def _open_result(
    card: TradeCard,
    *,
    bars_held: int,
    mfe: float,
    mae: float,
) -> PaperTradeResult:
    return PaperTradeResult(
        card_id=card.card_id,
        outcome=PaperOutcome.OPEN,
        exit_time=None,
        exit_price=None,
        r_gross=None,
        r_net=None,
        mfe_r=mfe,
        mae_r=mae,
        bars_held=bars_held,
    )
