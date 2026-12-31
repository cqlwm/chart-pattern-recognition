"""策略：H3 趋势回调的区间入场。

复用 `analysis/zone_entry`：4h 趋势掩码 + 1h 结构 uptrend + 腿回撤深度，
止损 `stop_atr × ATR`、目标 `leg_high + mult × (leg_high - leg_low)`；
没有时间屏障，帧末未平仓按最后收盘计入（与证据口径一致）。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from pandas import DataFrame

from ...analysis.snapshot import StructureState, structure_state_series
from ...analysis.zone_entry import (
    ZoneEntrySpec,
    align_htf,
    detect_zone_setups,
    htf_trend_mask,
)
from ...core.atr import atr_series
from ...core.zigzag import zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)


class ZoneEntry:
    """H3：4h 多头 + 1h 回撤到 38.2%-61.8% 区间买入。"""

    id: str = "h3_zone_entry"
    name: str = "H3 趋势回调区间入场"
    description: str = "4h 多头 + 1h uptrend + 回撤深度落在区间内；1.5 ATR 止损，腿高测量目标。"
    version: str = "1.0.0"
    family: str = "zone-entry-v1"
    hypothesis_id: str = "H3_ZONE_ENTRY"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1h",)
    requires_htf: bool = True
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="stop_atr", label="止损 ATR", kind="float", default=1.5, min=0.5, max=5.0, step=0.1),
        ParamSpec(
            name="target_leg_mult",
            label="目标腿倍数",
            kind="float",
            default=1.0,
            min=0.5,
            max=3.0,
            step=0.5,
        ),
        ParamSpec(name="depth_min", label="回撤下限", kind="float", default=0.382, min=0.1, max=0.6, step=0.01),
        ParamSpec(name="depth_max", label="回撤上限", kind="float", default=0.618, min=0.4, max=0.9, step=0.01),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        if htf is None or htf.empty:
            raise ValueError("H3 需要高周期行情（1h 策略需要 4h），当前请求没有提供")

        spec = ZoneEntrySpec(
            depth_min=float(params["depth_min"]),
            depth_max=float(params["depth_max"]),
            stop_atr=float(params["stop_atr"]),
            target_leg_mult=float(params["target_leg_mult"]),
        )
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=8)

        mask = align_htf(frame, htf, htf_trend_mask(htf))
        pivots = zigzag_indicator(frame).pivots
        states = structure_state_series(frame, pivots, atr)
        uptrend = np.array([state is StructureState.UPTREND for state in states], dtype=np.bool_)

        setups = detect_zone_setups(
            frame,
            atr,
            mask,
            uptrend,
            symbol="",
            interval="",
            spec=spec,
        )

        n = len(close)
        entry_long = np.zeros(n, dtype=np.bool_)
        entry_short = np.zeros(n, dtype=np.bool_)
        bars = Barriers.empty(n)
        stop = bars.stop.copy()
        target = bars.target.copy()

        for setup in setups:
            index = setup.trigger_index
            if index >= n:
                continue
            stop[index] = setup.stop_price
            target[index] = setup.target_price
            if setup.entry_price >= setup.stop_price:
                entry_long[index] = True
            else:
                entry_short[index] = True

        return SignalFrame(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=np.zeros(n, dtype=np.bool_),
            exit_short=np.zeros(n, dtype=np.bool_),
            barriers=Barriers(stop=stop, target=target, deadline=bars.deadline),
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.MARK_OPEN,
        )
