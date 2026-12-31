"""L4.5b Setup 触发规则：S1 趋势回撤 / S2 区间反转 / S3 区间突破。

只做触发判定，不计算收益。所有 context 都来自 ``<= as_of_index`` 的 confirmed
折点、ATR 与收盘价；一个折点最多触发一个同方向 setup。

S2 额外要求区间边界未被最新线段突破：做多的最新 LOW 不能是 ``LL``（跌破前低），
做空的最新 HIGH 不能是 ``HH``（涨破前高）；否则 ``range_low/high`` 会被新极值刷新，
“贴近边界”退化为恒真，把趋势破位误判成区间反转。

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

from ..core.zigzag import PivotKind, ZigzagPivot
from .labels import PivotLabel
from .range import (
    DEFAULT_RANGE_SPEC,
    RangeContext,
    RangeLocation,
    RangeSpec,
    range_context,
)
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
    epsilon_atr: float = 0.1
    range_spec: RangeSpec = DEFAULT_RANGE_SPEC

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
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
    range: RangeContext | None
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
    facts: Sequence[PivotFact] | None = None,
) -> list[SetupTrigger]:
    """在 ``as_of_index`` 判定 setup；返回 0~1 个触发。

    ``facts`` 可由调用方传入 ``<= as_of_index`` 的可见折点事实，供批量扫描复用，
    避免每个折点重复扫描全部折点；语义必须与 ``pivot_facts_at`` 完全一致。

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

    facts_at = (
        pivot_facts_at(
            pivots,
            bars,
            atr_arr,
            as_of_index=as_of_index,
            epsilon_atr=spec.epsilon_atr,
        )
        if facts is None
        else tuple(facts)
    )
    if not facts_at:
        return []

    current = facts_at[-1]
    state = structure_state_from_facts(facts_at)
    ema_side = _ema_side(price, float(ema_arr[as_of_index]))
    range_ctx = None
    if state is StructureState.RANGE:
        context = range_context(facts_at, atr_at, price, spec.range_spec)
        if (
            context.width_atr is not None
            and context.width_atr >= spec.range_spec.min_width_atr
        ):
            range_ctx = context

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
                range=range_ctx,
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
                range=range_ctx,
                distance=None,
            )
        )

    if range_ctx is not None:
        high = range_ctx.high
        low = range_ctx.low
        if high is None or low is None:
            return triggers
        if range_ctx.location is RangeLocation.BREAKOUT_UP:
            triggers.append(
                _trigger(
                    SetupId.RANGE_BREAKOUT,
                    direction=1,
                    as_of_index=as_of_index,
                    price=price,
                    state=state,
                    ema_side=ema_side,
                    atr=atr_at,
                    range=range_ctx,
                    distance=(price - high) / atr_at,
                )
            )
        elif range_ctx.location is RangeLocation.BREAKOUT_DOWN:
            triggers.append(
                _trigger(
                    SetupId.RANGE_BREAKOUT,
                    direction=-1,
                    as_of_index=as_of_index,
                    price=price,
                    state=state,
                    ema_side=ema_side,
                    atr=atr_at,
                    range=range_ctx,
                    distance=(low - price) / atr_at,
                )
            )
        elif current.kind is PivotKind.LOW and current.label is not PivotLabel.LL:
            # 最新低点若已是 LL，说明前低失守；此时 range_low 会被新低刷新、
            # 距离恒为 0，若不拦住就会在下跌途中把破位当成区间下沿抄底。
            distance = (current.price - low) / atr_at
            if distance <= spec.range_spec.boundary_tolerance_atr:
                triggers.append(
                    _trigger(
                        SetupId.RANGE_REVERSAL,
                        direction=1,
                        as_of_index=as_of_index,
                        price=price,
                        state=state,
                        ema_side=ema_side,
                        atr=atr_at,
                        range=range_ctx,
                        distance=abs(distance),
                    )
                )
        elif current.kind is PivotKind.HIGH and current.label is not PivotLabel.HH:
            # 镜像：最新高点已是 HH 时不能把突破上沿当成区间反转做空。
            distance = (high - current.price) / atr_at
            if distance <= spec.range_spec.boundary_tolerance_atr:
                triggers.append(
                    _trigger(
                        SetupId.RANGE_REVERSAL,
                        direction=-1,
                        as_of_index=as_of_index,
                        price=price,
                        state=state,
                        ema_side=ema_side,
                        atr=atr_at,
                        range=range_ctx,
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
    range: RangeContext | None,
    distance: float | None,
) -> SetupTrigger:
    return SetupTrigger(
        setup_id=setup_id,
        direction=direction,
        trigger_index=as_of_index,
        trigger_price=price,
        state=state,
        ema_side=ema_side,
        range=range,
        atr=atr,
        distance_to_boundary_atr=distance,
    )


def _ema_side(price: float, ema: float) -> TrendSide:
    if not isfinite(ema):
        return TrendSide.NA
    return TrendSide.ABOVE if price > ema else TrendSide.BELOW
