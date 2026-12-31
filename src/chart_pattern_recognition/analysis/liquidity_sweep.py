"""L4.5b 流动性扫单：插针突破摆动点后收盘收回。

规则见 `.memory/04-evaluation.md` 第二十五节（`smc-sweep-v1`）。纯函数：
ATR 由调用方传入，本模块不读盘、不触网、不看未来。

关键口径：

- 一个摆动点最多一个事件：首次刺破即消费，`close` 收回才算扫单，否则计 `close_through`。
- 同根同时首次刺破多空两个池 → 两个都丢弃，计 `ambiguous`。
- 目标池必须 `confirm_index < trigger` 且截至 trigger 未被突破（`break_index > trigger`）。
- 对照组在同一摆动点上、首次刺破之前的"回踩未破"根，公式与 sweep 完全一致。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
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
    "DEFAULT_LIQUIDITY_SWEEP_SPEC",
    "EventRole",
    "ExclusionCounts",
    "LiquiditySweepSpec",
    "SweepEvent",
    "SweepSetup",
    "detect_sweep_events",
]


@dataclass(frozen=True, slots=True)
class LiquiditySweepSpec:
    """预注册参数；`smc-sweep-v1` 之后不得原地调参。"""

    version: str = "smc-sweep-v1"
    swing: SwingSpec = DEFAULT_SWING_SPEC
    stop_buffer_atr: float = 0.25
    control_touch_atr: float = 0.5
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
        if self.stop_buffer_atr < 0.0:
            raise ValueError("stop_buffer_atr 不能为负")
        if self.control_touch_atr <= 0.0:
            raise ValueError("control_touch_atr 必须为正")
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


DEFAULT_LIQUIDITY_SWEEP_SPEC = LiquiditySweepSpec()


@dataclass(frozen=True, slots=True)
class SweepSetup:
    """一次扫单或对照触发。"""

    symbol: str
    interval: str
    role: EventRole
    pair_id: str
    direction: int
    trigger_index: int
    trigger_time: int
    swing_index: int
    swing_confirm_index: int
    swing_price: float
    sweep_extreme: float
    atr: float
    entry_price: float
    stop_price: float
    target_price: float
    risk: float
    risk_atr: float
    rr: float
    target_swing_index: int | None


@dataclass(frozen=True, slots=True)
class SweepEvent:
    """一笔扫单与它的同几何对照。"""

    sweep: SweepSetup
    control: SweepSetup | None


@dataclass(frozen=True, slots=True)
class ExclusionCounts:
    """事件排除计数；被过滤的事件必须留在分母里。"""

    candidates: int = 0
    close_through: int = 0
    ambiguous: int = 0
    min_risk: int = 0
    risk_cap: int = 0
    no_target_pool: int = 0
    rr_below_min: int = 0
    no_control: int = 0


class _Counters(TypedDict):
    candidates: int
    close_through: int
    ambiguous: int
    min_risk: int
    risk_cap: int
    no_target_pool: int
    rr_below_min: int
    no_control: int


type _Filter = Literal["min_risk", "risk_cap", "no_target_pool", "rr_below_min"]


def detect_sweep_events(
    df: DataFrame,
    atr: ArrayLike,
    *,
    symbol: str,
    interval: str,
    spec: LiquiditySweepSpec = DEFAULT_LIQUIDITY_SWEEP_SPEC,
    swings: Sequence[Swing] | None = None,
) -> tuple[tuple[SweepEvent, ...], ExclusionCounts]:
    """扫描整段行情，返回扫单事件与排除计数。

    `swings` 非 None 时使用调用方提供的摆动点（LTH 尺度检验用），不再调用
    `detect_swings`；默认 None 保持 `smc-sweep-v1` 的 5 根分形口径。

    Raises
    ------
    ValueError
        `atr` 长度与行情不一致。
    """
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    time = df["time"].to_numpy(dtype=np.int64)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    n = int(high.shape[0])
    if atr_arr.shape[0] != n:
        raise ValueError("atr 长度必须与行情一致")
    if n == 0:
        return (), ExclusionCounts()

    swings = (
        tuple(swings)
        if swings is not None
        else detect_swings(df, atr_arr, spec=spec.swing)
    )
    pools = build_pool_index(swings)
    pierce = first_pierce_map(swings, high, low)
    by_bar: dict[int, list[Swing]] = {}
    for swing in swings:
        bar = pierce.get((swing.index, swing.kind))
        if bar is not None:
            by_bar.setdefault(bar, []).append(swing)

    events: list[SweepEvent] = []
    counters = _Counters(
        candidates=len(swings),
        close_through=0,
        ambiguous=0,
        min_risk=0,
        risk_cap=0,
        no_target_pool=0,
        rr_below_min=0,
        no_control=0,
    )

    def handle(swing: Swing, trigger: int) -> None:
        direction = -int(swing.kind)
        if direction * (float(close[trigger]) - swing.price) <= 0.0:
            counters["close_through"] += 1
            return
        setup, reason = _build_setup(
            swing=swing,
            trigger_index=trigger,
            role=EventRole.PRIMARY,
            direction=direction,
            high=high,
            low=low,
            close=close,
            time=time,
            atr=atr_arr,
            pools=pools,
            break_at=pierce,
            spec=spec,
            symbol=symbol,
            interval=interval,
        )
        if setup is None:
            assert reason is not None
            _count_filter(counters, reason)
            return
        control = _build_control(
            setup,
            pierce_index=trigger,
            high=high,
            low=low,
            close=close,
            time=time,
            atr=atr_arr,
            pools=pools,
            break_at=pierce,
            spec=spec,
            symbol=symbol,
            interval=interval,
        )
        if control is None:
            counters["no_control"] += 1
        events.append(SweepEvent(sweep=setup, control=control))

    for index in sorted(by_bar):
        group = by_bar[index]
        pierced_lows = [item for item in group if item.kind is PivotKind.LOW]
        pierced_highs = [item for item in group if item.kind is PivotKind.HIGH]
        if pierced_lows and pierced_highs:
            counters["ambiguous"] += len(group)
            continue
        for swing in group:
            handle(swing, index)

    events.sort(key=lambda item: (item.sweep.trigger_index, item.sweep.swing_index))
    return tuple(events), ExclusionCounts(**counters)


def _build_setup(
    *,
    swing: Swing,
    trigger_index: int,
    role: EventRole,
    direction: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    time: NDArray[np.int64],
    atr: NDArray[np.float64],
    pools: PoolIndex,
    break_at: dict[tuple[int, PivotKind], int],
    spec: LiquiditySweepSpec,
    symbol: str,
    interval: str,
) -> tuple[SweepSetup | None, _Filter | None]:
    atr_at = float(atr[trigger_index])
    if not isfinite(atr_at) or atr_at <= 0.0:
        return None, "min_risk"

    entry = float(close[trigger_index])
    extreme = float(low[trigger_index]) if direction > 0 else float(high[trigger_index])
    stop = extreme - direction * spec.stop_buffer_atr * atr_at
    risk = direction * (entry - stop)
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
        break_at=break_at,
        trigger_index=trigger_index,
    )
    if resolved is None:
        return None, "no_target_pool"
    target, target_swing = resolved

    rr = direction * (target - entry) / risk
    if rr < spec.min_rr:
        return None, "rr_below_min"

    return (
        SweepSetup(
            symbol=symbol,
            interval=interval,
            role=role,
            pair_id=f"{symbol}:{interval}:{swing.index}",
            direction=direction,
            trigger_index=trigger_index,
            trigger_time=int(time[trigger_index]),
            swing_index=swing.index,
            swing_confirm_index=swing.confirm_index,
            swing_price=swing.price,
            sweep_extreme=extreme,
            atr=atr_at,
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
    sweep: SweepSetup,
    *,
    pierce_index: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    time: NDArray[np.int64],
    atr: NDArray[np.float64],
    pools: PoolIndex,
    break_at: dict[tuple[int, PivotKind], int],
    spec: LiquiditySweepSpec,
    symbol: str,
    interval: str,
) -> SweepSetup | None:
    swing = pools.swings_by_index[sweep.swing_index]
    control_index = _find_control(low, high, close, atr, swing, pierce_index, spec)
    if control_index is None:
        return None
    setup, _ = _build_setup(
        swing=swing,
        trigger_index=control_index,
        role=EventRole.CONTROL,
        direction=sweep.direction,
        high=high,
        low=low,
        close=close,
        time=time,
        atr=atr,
        pools=pools,
        break_at=break_at,
        spec=spec,
        symbol=symbol,
        interval=interval,
    )
    return setup


def _find_control(
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    swing: Swing,
    pierce_index: int,
    spec: LiquiditySweepSpec,
) -> int | None:
    start = swing.confirm_index + 1
    if start >= pierce_index:
        return None
    band = spec.control_touch_atr * atr[start:pierce_index]
    if swing.kind is PivotKind.LOW:
        segment = low[start:pierce_index]
        mask = (
            np.isfinite(band)
            & (segment >= swing.price)
            & (segment - swing.price <= band)
            & (close[start:pierce_index] > swing.price)
        )
    else:
        segment = high[start:pierce_index]
        mask = (
            np.isfinite(band)
            & (segment <= swing.price)
            & (swing.price - segment <= band)
            & (close[start:pierce_index] < swing.price)
        )
    if not bool(mask.any()):
        return None
    return start + int(np.argmax(mask))


def _count_filter(counters: _Counters, reason: _Filter) -> None:
    if reason == "min_risk":
        counters["min_risk"] += 1
    elif reason == "risk_cap":
        counters["risk_cap"] += 1
    elif reason == "no_target_pool":
        counters["no_target_pool"] += 1
    elif reason == "rr_below_min":
        counters["rr_below_min"] += 1
    else:  # pragma: no cover - 内部原因码只有上述四种
        raise ValueError(f"未知的原因码：{reason}")
