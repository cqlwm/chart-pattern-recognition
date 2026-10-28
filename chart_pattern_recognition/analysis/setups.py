"""L4.5b Setup 触发规则：S1 趋势回撤 / S2 区间反转 / S3 区间突破。

只做触发判定，不计算收益。所有 context 都来自 ``<= as_of_index`` 的 confirmed
折点、ATR 与收盘价；一个折点最多触发一个同方向 setup。

口径见 `.memory/02-domain-model.md` 与 `.memory/04-evaluation.md`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike
from pandas import DataFrame

from ..zigzag import PivotKind, ZigzagPivot
from .snapshot import (
    PivotFact,
    StructureState,
    TrendSide,
    pivot_facts_at,
    structure_state_from_facts,
)


class SetupId(StrEnum):
    """P2 注册的三个 setup。"""

    TREND_PULLBACK = "S1_TREND_PULLBACK"
    RANGE_REVERSAL = "S2_RANGE_REVERSAL"
    RANGE_BREAKOUT = "S3_RANGE_BREAKOUT"


@dataclass(frozen=True, slots=True)
class SetupSpec:
    """setup 规则参数；预注册后不得原地调参。"""

    version: str = "setup-v1"
    range_lookback: int = 8
    boundary_tolerance_atr: float = 0.5
    breakout_buffer_atr: float = 0.25
    min_range_width_atr: float = 1.0
    epsilon_atr: float = 0.1

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.range_lookback < 2:
            raise ValueError("range_lookback 必须至少为 2")
        if self.boundary_tolerance_atr < 0.0:
            raise ValueError("boundary_tolerance_atr 不能为负")
        if self.breakout_buffer_atr < 0.0:
            raise ValueError("breakout_buffer_atr 不能为负")
        if self.min_range_width_atr < 0.0:
            raise ValueError("min_range_width_atr 不能为负")
        if self.epsilon_atr < 0.0:
            raise ValueError("epsilon_atr 不能为负")


DEFAULT_SETUP_SPEC = SetupSpec()


@dataclass(frozen=True, slots=True)
class SetupTrigger:
    """一次 setup 触发。"""

    setup_id: SetupId
    direction: int
    trigger_index: int
    trigger_price: float
    state: StructureState
    ema_side: TrendSide
    range_high: float | None
    range_low: float | None
    atr: float
    distance_to_boundary_atr: float | None


def detect_setups(
    bars: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    *,
    as_of_index: int,
    spec: SetupSpec = DEFAULT_SETUP_SPEC,
) -> list[SetupTrigger]:
    """在 ``as_of_index`` 判定 setup；返回 0~1 个触发。

    Raises
    ------
    ValueError
        ``as_of_index`` 越界或数组长度不一致。
    """
    n = len(bars)
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")

    close = bars["close"].to_numpy(dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    ema_arr = np.asarray(ema, dtype=np.float64)
    if atr_arr.shape[0] != n:
        raise ValueError(f"atr 长度 {atr_arr.shape[0]} 与行情长度 {n} 不一致")
    if ema_arr.shape[0] != n:
        raise ValueError(f"ema 长度 {ema_arr.shape[0]} 与行情长度 {n} 不一致")

    price = float(close[as_of_index])
    atr_at = float(atr_arr[as_of_index])
    if not isfinite(price) or not isfinite(atr_at) or atr_at <= 0.0:
        return []

    facts = pivot_facts_at(
        pivots,
        bars,
        atr_arr,
        as_of_index=as_of_index,
        epsilon_atr=spec.epsilon_atr,
    )
    if not facts:
        return []

    current = facts[-1]
    state = structure_state_from_facts(facts)
    ema_side = _ema_side(price, float(ema_arr[as_of_index]))
    range_values = _range(facts, atr_at, spec)

    triggers: list[SetupTrigger] = []
    if (
        state is StructureState.UPTREND
        and current.kind is PivotKind.LOW
        and ema_side is TrendSide.ABOVE
    ):
        triggers.append(
            _trigger(
                SetupId.TREND_PULLBACK,
                direction=1,
                as_of_index=as_of_index,
                price=price,
                state=state,
                ema_side=ema_side,
                atr=atr_at,
                range_values=range_values,
                distance=None,
            )
        )
    elif (
        state is StructureState.DOWNTREND
        and current.kind is PivotKind.HIGH
        and ema_side is TrendSide.BELOW
    ):
        triggers.append(
            _trigger(
                SetupId.TREND_PULLBACK,
                direction=-1,
                as_of_index=as_of_index,
                price=price,
                state=state,
                ema_side=ema_side,
                atr=atr_at,
                range_values=range_values,
                distance=None,
            )
        )

    if state is StructureState.RANGE and range_values is not None:
        high, low = range_values
        if price > high + spec.breakout_buffer_atr * atr_at:
            triggers.append(
                _trigger(
                    SetupId.RANGE_BREAKOUT,
                    direction=1,
                    as_of_index=as_of_index,
                    price=price,
                    state=state,
                    ema_side=ema_side,
                    atr=atr_at,
                    range_values=range_values,
                    distance=(price - high) / atr_at,
                )
            )
        elif price < low - spec.breakout_buffer_atr * atr_at:
            triggers.append(
                _trigger(
                    SetupId.RANGE_BREAKOUT,
                    direction=-1,
                    as_of_index=as_of_index,
                    price=price,
                    state=state,
                    ema_side=ema_side,
                    atr=atr_at,
                    range_values=range_values,
                    distance=(low - price) / atr_at,
                )
            )
        elif current.kind is PivotKind.LOW and low <= price <= high:
            distance = (current.price - low) / atr_at
            if distance <= spec.boundary_tolerance_atr:
                triggers.append(
                    _trigger(
                        SetupId.RANGE_REVERSAL,
                        direction=1,
                        as_of_index=as_of_index,
                        price=price,
                        state=state,
                        ema_side=ema_side,
                        atr=atr_at,
                        range_values=range_values,
                        distance=abs(distance),
                    )
                )
        elif current.kind is PivotKind.HIGH and low <= price <= high:
            distance = (high - current.price) / atr_at
            if distance <= spec.boundary_tolerance_atr:
                triggers.append(
                    _trigger(
                        SetupId.RANGE_REVERSAL,
                        direction=-1,
                        as_of_index=as_of_index,
                        price=price,
                        state=state,
                        ema_side=ema_side,
                        atr=atr_at,
                        range_values=range_values,
                        distance=abs(distance),
                    )
                )

    return triggers


def _trigger(
    setup_id: SetupId,
    *,
    direction: int,
    as_of_index: int,
    price: float,
    state: StructureState,
    ema_side: TrendSide,
    atr: float,
    range_values: tuple[float, float] | None,
    distance: float | None,
) -> SetupTrigger:
    return SetupTrigger(
        setup_id=setup_id,
        direction=direction,
        trigger_index=as_of_index,
        trigger_price=price,
        state=state,
        ema_side=ema_side,
        range_high=None if range_values is None else range_values[0],
        range_low=None if range_values is None else range_values[1],
        atr=atr,
        distance_to_boundary_atr=distance,
    )


def _range(
    facts: Sequence[PivotFact],
    atr: float,
    spec: SetupSpec,
) -> tuple[float, float] | None:
    recent = facts[-spec.range_lookback :]
    highs = [fact.price for fact in recent if fact.kind is PivotKind.HIGH]
    lows = [fact.price for fact in recent if fact.kind is PivotKind.LOW]
    if not highs or not lows:
        return None
    high = max(highs)
    low = min(lows)
    if high - low < spec.min_range_width_atr * atr:
        return None
    return high, low


def _ema_side(price: float, ema: float) -> TrendSide:
    if not isfinite(ema):
        return TrendSide.NA
    return TrendSide.ABOVE if price > ema else TrendSide.BELOW
