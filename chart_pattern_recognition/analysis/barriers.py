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
from numpy.typing import ArrayLike
from pandas import DataFrame

__all__ = [
    "DEFAULT_BARRIER_SPEC",
    "BarrierKind",
    "BarrierOutcome",
    "BarrierSpec",
    "simulate_barrier",
    "simulate_barrier_arrays",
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
    return simulate_barrier_arrays(
        df["high"],
        df["low"],
        df["close"],
        trigger_index=trigger_index,
        direction=direction,
        entry=entry,
        stop=stop,
        target=target,
        spec=spec,
    )


def simulate_barrier_arrays(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    *,
    trigger_index: int,
    direction: int,
    entry: float,
    stop: float,
    target: float,
    spec: BarrierSpec = DEFAULT_BARRIER_SPEC,
) -> BarrierOutcome:
    """数组版屏障模拟；供批量评估复用，避免反复提取 DataFrame 列。"""
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    if not (
        high_arr.ndim == low_arr.ndim == close_arr.ndim == 1
        and high_arr.shape == low_arr.shape == close_arr.shape
    ):
        raise ValueError("high/low/close 必须是一维且长度一致")
    n = int(close_arr.shape[0])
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
    exit_price = float(close_arr[last])

    for index in range(trigger_index + 1, last + 1):
        if direction > 0:
            if low_arr[index] <= stop:
                kind, exit_index, exit_price = BarrierKind.STOP, index, stop
                break
            if high_arr[index] >= target:
                kind, exit_index, exit_price = BarrierKind.TARGET, index, target
                break
        else:
            if high_arr[index] >= stop:
                kind, exit_index, exit_price = BarrierKind.STOP, index, stop
                break
            if low_arr[index] <= target:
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
