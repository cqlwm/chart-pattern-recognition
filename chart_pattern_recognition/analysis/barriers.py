"""屏障模拟：目标 / 止损 / 超时 / 未决。

叶子模块，只吃 OHLC 与四个价格。口径与全项目一致：

- 从触发根**后一根**开始逐根判定；
- 同根同时触及两侧 → 按止损成交（无分笔数据，取保守假设）；
- 按屏障价成交（乐观假设，用 MFE/MAE 观察偏差）；
- `max_hold_bars` 到期按收盘出场；数据结束仍未判定 → `OPEN`，不进入统计；
- `R` 以入场到止损的真实距离归一，成本按价格比例折算成 R。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from pandas import DataFrame

__all__ = [
    "DEFAULT_BARRIER_SPEC",
    "BarrierKind",
    "BarrierOutcome",
    "BarrierSpec",
    "simulate_barrier",
]


class BarrierKind(StrEnum):
    """屏障结果。"""

    TARGET = "target"
    STOP = "stop"
    TIMEOUT = "timeout"
    OPEN = "open"


@dataclass(frozen=True, slots=True)
class BarrierSpec:
    """时间屏障与成本参数。"""

    max_hold_bars: int = 200
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")


DEFAULT_BARRIER_SPEC = BarrierSpec()


@dataclass(frozen=True, slots=True)
class BarrierOutcome:
    """一次屏障模拟结果。"""

    kind: BarrierKind
    exit_index: int
    exit_price: float
    r_gross: float | None
    r_net: float | None
    cost_r: float
    bars_held: int


def simulate_barrier(
    df: DataFrame,
    *,
    trigger_index: int,
    direction: int,
    entry: float,
    stop: float,
    target: float,
    spec: BarrierSpec = DEFAULT_BARRIER_SPEC,
) -> BarrierOutcome:
    """从 `trigger_index + 1` 开始逐根判定屏障。

    Raises
    ------
    ValueError
        行情为空、方向非 ±1、风险非正或 `trigger_index` 越界。
    """
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    n = int(close.shape[0])
    if n == 0:
        raise ValueError("行情不能为空")
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 1 或 -1")
    if trigger_index < 0 or trigger_index >= n:
        raise ValueError("trigger_index 越界")
    if not all(isfinite(value) for value in (entry, stop, target)):
        raise ValueError("entry / stop / target 必须为有限值")

    risk = direction * (entry - stop)
    if risk <= 0.0:
        raise ValueError("risk 必须为正")

    last = min(n - 1, trigger_index + spec.max_hold_bars)
    kind: BarrierKind | None = None
    exit_index = last
    exit_price = float(close[last])

    for index in range(trigger_index + 1, last + 1):
        if direction > 0:
            if low[index] <= stop:
                kind, exit_index, exit_price = BarrierKind.STOP, index, stop
                break
            if high[index] >= target:
                kind, exit_index, exit_price = BarrierKind.TARGET, index, target
                break
        else:
            if high[index] >= stop:
                kind, exit_index, exit_price = BarrierKind.STOP, index, stop
                break
            if low[index] <= target:
                kind, exit_index, exit_price = BarrierKind.TARGET, index, target
                break

    if kind is None:
        kind = (
            BarrierKind.TIMEOUT
            if trigger_index + spec.max_hold_bars <= n - 1
            else BarrierKind.OPEN
        )

    cost_r = entry * (2.0 * spec.fee + 2.0 * spec.slippage) / risk
    bars_held = exit_index - trigger_index
    if kind is BarrierKind.OPEN:
        return BarrierOutcome(
            kind=kind,
            exit_index=exit_index,
            exit_price=exit_price,
            r_gross=None,
            r_net=None,
            cost_r=cost_r,
            bars_held=bars_held,
        )
    r_gross = direction * (exit_price - entry) / risk
    return BarrierOutcome(
        kind=kind,
        exit_index=exit_index,
        exit_price=exit_price,
        r_gross=r_gross,
        r_net=r_gross - cost_r,
        cost_r=cost_r,
        bars_held=bars_held,
    )
