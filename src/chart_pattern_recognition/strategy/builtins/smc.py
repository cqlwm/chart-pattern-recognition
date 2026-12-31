"""策略：SMC1 流动性扫单 / SMC2 订单块回踩。

复用 `analysis/liquidity_sweep` 与 `analysis/order_block` 的事件检测；
止损用结构位（扫针/区间外侧 ±0.25 ATR），目标按 pool 或固定 R；
200 根时间屏障，帧末未平仓丢弃（与证据口径一致）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    detect_sweep_events,
)
from ...analysis.order_block import DEFAULT_ORDER_BLOCK_SPEC, detect_order_block_events
from ...analysis.pools import TargetRule
from ...core.atr import atr_series
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_RULES = (TargetRule.POOL, TargetRule.FIXED_2R, TargetRule.FIXED_3R)


class _SmcStrategy:
    """两类 SMC 事件共用同一套信号装配。"""

    id: str
    name: str
    description: str
    version: str = "1.0.0"
    family: str = "smc"
    hypothesis_id: str
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("15m", "1h", "4h")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="target_rule", label="目标规则(0 pool/1 2R/2 3R)", kind="int", default=0, min=0, max=2),
        ParamSpec(name="max_hold", label="最长持仓根数", kind="int", default=200, min=10, max=1000, step=10),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        atr = atr_series(
            frame["high"].to_numpy(dtype=np.float64),
            frame["low"].to_numpy(dtype=np.float64),
            frame["close"].to_numpy(dtype=np.float64),
            period=8,
        )
        rule = _RULES[int(params["target_rule"])]
        max_hold = int(params["max_hold"])
        events = self._detect(frame, atr, rule, max_hold)

        n = len(frame)
        entry_long = np.zeros(n, dtype=np.bool_)
        entry_short = np.zeros(n, dtype=np.bool_)
        bars = Barriers.empty(n)
        stop = bars.stop.copy()
        target = bars.target.copy()
        deadline = bars.deadline.copy()

        for direction, trigger_index, stop_price, target_price in events:
            if trigger_index >= n:
                continue
            stop[trigger_index] = stop_price
            target[trigger_index] = target_price
            deadline[trigger_index] = trigger_index + max_hold
            if direction > 0:
                entry_long[trigger_index] = True
            else:
                entry_short[trigger_index] = True

        return SignalFrame(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=np.zeros(n, dtype=np.bool_),
            exit_short=np.zeros(n, dtype=np.bool_),
            barriers=Barriers(stop=stop, target=target, deadline=deadline),
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.DROP,
        )

    def _detect(
        self, frame: DataFrame, atr: NDArray[np.float64], rule: TargetRule, max_hold: int
    ) -> list[tuple[int, int, float, float]]:
        raise NotImplementedError


class LiquiditySweep(_SmcStrategy):
    """SMC1：摆动点被插针突破后收盘收回。"""

    id = "smc1_liquidity_sweep"
    name = "SMC1 流动性扫单"
    description = "摆动点被刺破后收盘收回；止损在扫针外侧 0.25 ATR，目标为对侧池或固定 R。"
    hypothesis_id = "SMC1_LIQUIDITY_SWEEP"

    def _detect(
        self, frame: DataFrame, atr: NDArray[np.float64], rule: TargetRule, max_hold: int
    ) -> list[tuple[int, int, float, float]]:
        spec = replace(
            DEFAULT_LIQUIDITY_SWEEP_SPEC,
            target_rule=rule,
            max_hold_bars=max_hold,
        )
        events, _ = detect_sweep_events(frame, atr, symbol="", interval="", spec=spec)
        return [
            (
                event.sweep.direction,
                event.sweep.trigger_index,
                event.sweep.stop_price,
                event.sweep.target_price,
            )
            for event in events
        ]


class OrderBlockRetest(_SmcStrategy):
    """SMC2：位移腿最后一个反向 K 线被回踩。"""

    id = "smc2_order_block"
    name = "SMC2 订单块回踩"
    description = "位移腿里最后一个反向 K 线形成区间，首次回踩收盘入场；结构止损，目标为池或 2R。"
    hypothesis_id = "SMC2_ORDER_BLOCK_RETEST"

    def _detect(
        self, frame: DataFrame, atr: NDArray[np.float64], rule: TargetRule, max_hold: int
    ) -> list[tuple[int, int, float, float]]:
        spec = replace(
            DEFAULT_ORDER_BLOCK_SPEC,
            target_rule=rule,
            max_hold_bars=max_hold,
        )
        events, _ = detect_order_block_events(frame, atr, symbol="", interval="", spec=spec)
        return [
            (
                event.block.direction,
                event.block.trigger_index,
                event.block.stop_price,
                event.block.target_price,
            )
            for event in events
        ]
