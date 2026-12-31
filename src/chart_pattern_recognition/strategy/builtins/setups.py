"""策略：S1 趋势回调 / S2 区间反转 / S3 区间突破。

复用 `analysis/setups.detect_setups`：按 zigzag 折点的 `confirm_index` 逐点判定，
入场为该根收盘，止损 1 ATR、止盈 2 ATR，到期根为**下一个已确认折点**的 confirm 根；
最后一个折点没有下一折点时无法判定退出，直接不发单（与证据口径一致）。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from pandas import DataFrame

from ...analysis.setups import DEFAULT_SETUP_SPEC, SetupId, detect_setups
from ...core.atr import atr_series, ema_series
from ...core.zigzag import zigzag_indicator
from ...research.setup_samples import facts_until, precompute_facts
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_EMA_PERIOD = 200


class _SetupStrategy:
    """三个 setup 共用同一套信号生成。"""

    setup_id: SetupId
    id: str
    name: str
    description: str
    version: str = "1.0.0"
    family: str
    hypothesis_id: str
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("15m", "1h", "4h")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="atr_period", label="ATR 周期", kind="int", default=8, min=2, max=50),
        ParamSpec(name="sl_atr", label="止损 ATR", kind="float", default=1.0, min=0.2, max=5.0, step=0.1),
        ParamSpec(name="tp_atr", label="止盈 ATR", kind="float", default=2.0, min=0.5, max=10.0, step=0.5),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        period = int(params["atr_period"])
        sl_atr = float(params["sl_atr"])
        tp_atr = float(params["tp_atr"])

        result = zigzag_indicator(frame, period=period)
        pivots = result.pivots
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=period)
        ema = ema_series(close, period=_EMA_PERIOD)

        n = len(close)
        entry_long = np.zeros(n, dtype=np.bool_)
        entry_short = np.zeros(n, dtype=np.bool_)
        bars = Barriers.empty(n)
        stop = bars.stop.copy()
        target = bars.target.copy()
        deadline = bars.deadline.copy()

        facts_all, facts_confirm = precompute_facts(pivots, frame, atr, DEFAULT_SETUP_SPEC)
        for k, pivot in enumerate(pivots):
            index = pivot.confirm_index
            if index is None or index >= n - 1 or k + 1 >= len(pivots):
                continue
            boundary = pivots[k + 1].confirm_index
            if boundary is None or boundary >= n or not np.isfinite(atr[index]):
                continue
            triggers = detect_setups(
                frame,
                pivots,
                atr,
                ema,
                as_of_index=index,
                facts=facts_until(facts_all, facts_confirm, index),
            )
            for trigger in triggers:
                if trigger.setup_id is not self.setup_id:
                    continue
                direction = trigger.direction
                price = float(close[index])
                stop[index] = price - direction * sl_atr * float(trigger.atr)
                target[index] = price + direction * tp_atr * float(trigger.atr)
                deadline[index] = boundary
                if direction > 0:
                    entry_long[index] = True
                else:
                    entry_short[index] = True

        return SignalFrame(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=np.zeros(n, dtype=np.bool_),
            exit_short=np.zeros(n, dtype=np.bool_),
            barriers=Barriers(stop=stop, target=target, deadline=deadline),
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.DROP,
        )



class TrendPullback(_SetupStrategy):
    """S1：趋势中回撤到折点后顺势入场。"""

    setup_id = SetupId.TREND_PULLBACK
    id = "s1_trend_pullback"
    name = "S1 趋势回调"
    description = "uptrend/downtrend 的折点确认后顺势入场，1 ATR 止损 / 2 ATR 止盈，下个折点到期。"
    family = "setup-v1"
    hypothesis_id = "S1_TREND_PULLBACK"


class RangeReversal(_SetupStrategy):
    """S2：区间边界反转。"""

    setup_id = SetupId.RANGE_REVERSAL
    id = "s2_range_reversal"
    name = "S2 区间反转"
    description = "区间内贴近上下沿的折点反转入场，1 ATR 止损 / 2 ATR 止盈，下个折点到期。"
    family = "setup-v1"
    hypothesis_id = "S2_RANGE_REVERSAL"


class RangeBreakout(_SetupStrategy):
    """S3：区间突破。"""

    setup_id = SetupId.RANGE_BREAKOUT
    id = "s3_range_breakout"
    name = "S3 区间突破"
    description = "收盘越过区间边界 0.25 ATR 时顺势入场，1 ATR 止损 / 2 ATR 止盈，下个折点到期。"
    family = "setup-v1"
    hypothesis_id = "S3_RANGE_BREAKOUT"
