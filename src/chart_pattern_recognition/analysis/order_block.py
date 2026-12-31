"""L4.5b 订单块回踩：位移腿里最后一根反向 K 线，价格回踩时入场。

规则见 `.memory/04-evaluation.md` 第二十六节（`smc-ob-v1`）。纯函数：
ATR 由调用方传入，本模块不读盘、不触网、不看未来。

关键口径：

- 位移腿 = 已确认摆动低点 + 之前最近一个已确认摆动高点，且幅度达到 `min_leg_atr`；
- 结构突破 = 腿起点确认之后，第一根收盘越过前一个摆动点；
- 订单块 = `[腿起点, 突破根)` 内最后一根反向 K 线，区间取该 K 线的 `[low, high]`；
- 回踩 = 突破之后 `max_retest_bars` 内第一次进入区间且收盘未击穿远端；
- 对照 = 同一腿里最后一根**同色** K 线，其余公式完全相同。
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Literal, TypedDict

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.zigzag import PivotKind
from .barriers import BarrierSpec
from .event import EventRole
from .pools import PoolIndex, TargetRule, build_pool_index, resolve_target
from .swings import (
    DEFAULT_SWING_SPEC,
    Swing,
    SwingSpec,
    detect_swings,
    first_pierce_map,
)

__all__ = [
    "DEFAULT_ORDER_BLOCK_SPEC",
    "OrderBlockEvent",
    "OrderBlockExclusions",
    "OrderBlockSetup",
    "OrderBlockSide",
    "OrderBlockSpec",
    "detect_order_block_events",
]


class OrderBlockSide(StrEnum):
    """订单块方向。"""

    BULLISH = "bullish"
    BEARISH = "bearish"


@dataclass(frozen=True, slots=True)
class OrderBlockSpec:
    """预注册参数；`smc-ob-v1` 之后不得原地调参。"""

    version: str = "smc-ob-v1"
    swing: SwingSpec = DEFAULT_SWING_SPEC
    min_leg_atr: float = 1.0
    stop_buffer_atr: float = 0.25
    max_retest_bars: int = 60
    min_risk_atr: float = 0.1
    max_risk_atr: float = 5.0
    min_rr: float = 1.5
    max_hold_bars: int = 200
    target_rule: TargetRule = TargetRule.POOL
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.min_leg_atr <= 0.0:
            raise ValueError("min_leg_atr 必须为正")
        if self.stop_buffer_atr < 0.0:
            raise ValueError("stop_buffer_atr 不能为负")
        if self.max_retest_bars < 1:
            raise ValueError("max_retest_bars 必须 >= 1")
        if self.min_risk_atr <= 0.0 or self.max_risk_atr <= self.min_risk_atr:
            raise ValueError("风险区间必须满足 0 < min_risk_atr < max_risk_atr")
        if self.min_rr <= 0.0:
            raise ValueError("min_rr 必须为正")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")

    @property
    def barrier(self) -> BarrierSpec:
        """屏障与成本参数。"""
        return BarrierSpec(
            max_hold_bars=self.max_hold_bars,
            fee=self.fee,
            slippage=self.slippage,
        )


DEFAULT_ORDER_BLOCK_SPEC = OrderBlockSpec()


@dataclass(frozen=True, slots=True)
class OrderBlockSetup:
    """一次订单块回踩或同色对照触发。"""

    symbol: str
    interval: str
    role: EventRole
    pair_id: str
    side: OrderBlockSide
    direction: int
    swing_index: int
    swing_confirm_index: int
    prior_swing_index: int
    prior_swing_price: float
    break_index: int
    ob_index: int
    zone_low: float
    zone_high: float
    atr: float
    trigger_index: int
    trigger_time: int
    entry_price: float
    stop_price: float
    target_price: float
    risk: float
    risk_atr: float
    rr: float
    target_swing_index: int | None


@dataclass(frozen=True, slots=True)
class OrderBlockEvent:
    """一个订单块与它的同色对照。"""

    block: OrderBlockSetup
    control: OrderBlockSetup | None


@dataclass(frozen=True, slots=True)
class OrderBlockExclusions:
    """事件排除计数；被过滤的事件必须留在分母里。"""

    candidates: int = 0
    no_prior_swing: int = 0
    short_leg: int = 0
    no_break: int = 0
    no_ob: int = 0
    invalidated: int = 0
    expired: int = 0
    duplicate: int = 0
    min_risk: int = 0
    risk_cap: int = 0
    no_target_pool: int = 0
    rr_below_min: int = 0
    no_control: int = 0


class _Counters(TypedDict):
    candidates: int
    no_prior_swing: int
    short_leg: int
    no_break: int
    no_ob: int
    invalidated: int
    expired: int
    duplicate: int
    min_risk: int
    risk_cap: int
    no_target_pool: int
    rr_below_min: int
    no_control: int


type _Filter = Literal["min_risk", "risk_cap", "no_target_pool", "rr_below_min"]


def detect_order_block_events(
    df: DataFrame,
    atr: ArrayLike,
    *,
    symbol: str,
    interval: str,
    spec: OrderBlockSpec = DEFAULT_ORDER_BLOCK_SPEC,
) -> tuple[tuple[OrderBlockEvent, ...], OrderBlockExclusions]:
    """扫描整段行情，返回订单块事件与排除计数。

    Raises
    ------
    ValueError
        `atr` 长度与行情不一致。
    """
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    open_ = df["open"].to_numpy(dtype=np.float64)
    time = df["time"].to_numpy(dtype=np.int64)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(high.shape[0])
    if atr_arr.shape[0] != n:
        raise ValueError("atr 长度必须与行情一致")
    if n == 0:
        return (), OrderBlockExclusions()

    swings = detect_swings(df, atr_arr, spec=spec.swing)
    pools = build_pool_index(swings)
    pierce = first_pierce_map(swings, high, low)
    parties = _parties(swings)
    counters = _Counters(
        candidates=len(swings),
        no_prior_swing=0,
        short_leg=0,
        no_break=0,
        no_ob=0,
        invalidated=0,
        expired=0,
        duplicate=0,
        min_risk=0,
        risk_cap=0,
        no_target_pool=0,
        rr_below_min=0,
        no_control=0,
    )
    events: list[OrderBlockEvent] = []
    used: set[str] = set()

    for swing in swings:
        side = OrderBlockSide.BULLISH if swing.kind is PivotKind.LOW else OrderBlockSide.BEARISH
        direction = -int(swing.kind)
        prior = parties.prior(swing)
        if prior is None:
            counters["no_prior_swing"] += 1
            continue
        if direction * (prior.price - swing.price) <= 0.0:
            counters["no_prior_swing"] += 1
            continue
        atr_leg = float(atr_arr[swing.confirm_index])
        if not isfinite(atr_leg) or atr_leg <= 0.0:
            counters["short_leg"] += 1
            continue
        leg_atr = direction * (prior.price - swing.price) / atr_leg
        if leg_atr < spec.min_leg_atr:
            counters["short_leg"] += 1
            continue

        break_index = _first_break(close, swing.confirm_index + 1, prior.price, direction)
        if break_index is None:
            counters["no_break"] += 1
            continue
        ob_index = _last_opposite_candle(
            open_, close, swing.index, break_index, down_candle=direction > 0
        )
        if ob_index is None:
            counters["no_ob"] += 1
            continue
        zone_low = float(low[ob_index])
        zone_high = float(high[ob_index])
        if zone_high <= zone_low:
            counters["no_ob"] += 1
            continue

        pair_id = f"{symbol}:{interval}:{ob_index}:{side.value}"
        if pair_id in used:
            counters["duplicate"] += 1
            continue

        retest = _find_retest(
            low,
            high,
            close,
            zone_low,
            zone_high,
            direction,
            break_index + 1,
            min(n - 1, break_index + spec.max_retest_bars),
        )
        if retest.index is None:
            counters["invalidated" if retest.invalidated else "expired"] += 1
            continue

        block, reason = _build_setup(
            swing=swing,
            prior=prior,
            side=side,
            direction=direction,
            role=EventRole.PRIMARY,
            pair_id=pair_id,
            break_index=break_index,
            ob_index=ob_index,
            zone_low=zone_low,
            zone_high=zone_high,
            trigger_index=retest.index,
            high=high,
            low=low,
            close=close,
            time=time,
            atr=atr_arr,
            pools=pools,
            pierce=pierce,
            spec=spec,
            symbol=symbol,
            interval=interval,
        )
        if block is None:
            assert reason is not None
            counters[reason] += 1
            continue
        used.add(pair_id)

        control = _build_control(
            block=block,
            swing=swing,
            prior=prior,
            break_index=break_index,
            open_=open_,
            high=high,
            low=low,
            close=close,
            time=time,
            atr=atr_arr,
            pools=pools,
            pierce=pierce,
            spec=spec,
        )
        if control is None:
            counters["no_control"] += 1
        events.append(OrderBlockEvent(block=block, control=control))

    events.sort(key=lambda item: (item.block.trigger_index, item.block.ob_index))
    return tuple(events), OrderBlockExclusions(**counters)


@dataclass(frozen=True, slots=True)
class _Parties:
    """按确认时刻索引的高点/低点，用于找"之前最近的已确认反向摆动点"。"""

    highs: tuple[Swing, ...]
    lows: tuple[Swing, ...]
    high_confirms: tuple[int, ...]
    low_confirms: tuple[int, ...]

    def prior(self, swing: Swing) -> Swing | None:
        candidates = self.lows if swing.kind is PivotKind.HIGH else self.highs
        confirms = self.low_confirms if swing.kind is PivotKind.HIGH else self.high_confirms
        position = bisect_right(confirms, swing.index) - 1
        return candidates[position] if position >= 0 else None


def _parties(swings: Sequence[Swing]) -> _Parties:
    highs = tuple(sorted((item for item in swings if item.kind is PivotKind.HIGH), key=lambda item: item.confirm_index))
    lows = tuple(sorted((item for item in swings if item.kind is PivotKind.LOW), key=lambda item: item.confirm_index))
    return _Parties(
        highs=highs,
        lows=lows,
        high_confirms=tuple(item.confirm_index for item in highs),
        low_confirms=tuple(item.confirm_index for item in lows),
    )


@dataclass(frozen=True, slots=True)
class _Retest:
    index: int | None
    invalidated: bool


def _first_break(
    close: NDArray[np.float64],
    start: int,
    level: float,
    direction: int,
) -> int | None:
    if start >= close.shape[0]:
        return None
    segment = close[start:]
    mask = segment > level if direction > 0 else segment < level
    if not bool(mask.any()):
        return None
    return start + int(np.argmax(mask))


def _last_opposite_candle(
    open_: NDArray[np.float64],
    close: NDArray[np.float64],
    start: int,
    end: int,
    *,
    down_candle: bool,
) -> int | None:
    if start >= end:
        return None
    segment_open = open_[start:end]
    segment_close = close[start:end]
    mask = segment_close < segment_open if down_candle else segment_close > segment_open
    if not bool(mask.any()):
        return None
    return start + int(np.flatnonzero(mask)[-1])


def _find_retest(
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    close: NDArray[np.float64],
    zone_low: float,
    zone_high: float,
    direction: int,
    start: int,
    end: int,
) -> _Retest:
    for index in range(start, end + 1):
        if direction > 0:
            if close[index] < zone_low:
                return _Retest(index=None, invalidated=True)
            if low[index] <= zone_high:
                return _Retest(index=index, invalidated=False)
        else:
            if close[index] > zone_high:
                return _Retest(index=None, invalidated=True)
            if high[index] >= zone_low:
                return _Retest(index=index, invalidated=False)
    return _Retest(index=None, invalidated=False)


def _build_setup(
    *,
    swing: Swing,
    prior: Swing,
    side: OrderBlockSide,
    direction: int,
    role: EventRole,
    pair_id: str,
    break_index: int,
    ob_index: int,
    zone_low: float,
    zone_high: float,
    trigger_index: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    time: NDArray[np.int64],
    atr: NDArray[np.float64],
    pools: PoolIndex,
    pierce: dict[tuple[int, PivotKind], int],
    spec: OrderBlockSpec,
    symbol: str,
    interval: str,
) -> tuple[OrderBlockSetup | None, _Filter | None]:
    atr_at = float(atr[trigger_index])
    if not isfinite(atr_at) or atr_at <= 0.0:
        return None, "min_risk"
    entry = float(close[trigger_index])
    if direction > 0:
        stop = zone_low - spec.stop_buffer_atr * atr_at
        risk = entry - stop
    else:
        stop = zone_high + spec.stop_buffer_atr * atr_at
        risk = stop - entry
    if risk <= 0.0:
        return None, "min_risk"
    risk_atr = risk / atr_at
    if risk_atr < spec.min_risk_atr:
        return None, "min_risk"
    if risk_atr > spec.max_risk_atr:
        return None, "risk_cap"

    resolved = resolve_target(
        spec.target_rule,
        entry=entry,
        risk=risk,
        direction=direction,
        pools=pools,
        break_at=pierce,
        trigger_index=trigger_index,
    )
    if resolved is None:
        return None, "no_target_pool"
    target, target_swing = resolved
    rr = direction * (target - entry) / risk
    if rr < spec.min_rr:
        return None, "rr_below_min"

    return (
        OrderBlockSetup(
            symbol=symbol,
            interval=interval,
            role=role,
            pair_id=pair_id,
            side=side,
            direction=direction,
            swing_index=swing.index,
            swing_confirm_index=swing.confirm_index,
            prior_swing_index=prior.index,
            prior_swing_price=prior.price,
            break_index=break_index,
            ob_index=ob_index,
            zone_low=zone_low,
            zone_high=zone_high,
            atr=atr_at,
            trigger_index=trigger_index,
            trigger_time=int(time[trigger_index]),
            entry_price=entry,
            stop_price=stop,
            target_price=target,
            risk=risk,
            risk_atr=risk_atr,
            rr=rr,
            target_swing_index=None if target_swing is None else target_swing.index,
        ),
        None,
    )


def _build_control(
    *,
    block: OrderBlockSetup,
    swing: Swing,
    prior: Swing,
    break_index: int,
    open_: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    time: NDArray[np.int64],
    atr: NDArray[np.float64],
    pools: PoolIndex,
    pierce: dict[tuple[int, PivotKind], int],
    spec: OrderBlockSpec,
) -> OrderBlockSetup | None:
    ob_index = _last_opposite_candle(
        open_,
        close,
        swing.index,
        break_index,
        down_candle=block.direction < 0,
    )
    if ob_index is None:
        return None
    zone_low = float(low[ob_index])
    zone_high = float(high[ob_index])
    if zone_high <= zone_low:
        return None
    retest = _find_retest(
        low,
        high,
        close,
        zone_low,
        zone_high,
        block.direction,
        break_index + 1,
        min(close.shape[0] - 1, break_index + spec.max_retest_bars),
    )
    if retest.index is None:
        return None
    setup, _ = _build_setup(
        swing=swing,
        prior=prior,
        side=block.side,
        direction=block.direction,
        role=EventRole.CONTROL,
        pair_id=block.pair_id,
        break_index=break_index,
        ob_index=ob_index,
        zone_low=zone_low,
        zone_high=zone_high,
        trigger_index=retest.index,
        high=high,
        low=low,
        close=close,
        time=time,
        atr=atr,
        pools=pools,
        pierce=pierce,
        spec=spec,
        symbol=block.symbol,
        interval=block.interval,
    )
    return setup
