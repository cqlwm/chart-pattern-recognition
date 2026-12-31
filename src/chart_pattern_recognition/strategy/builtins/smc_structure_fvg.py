"""策略：BOS / CHoCH 结构突破 × 同向 FVG。

规则
----
- 结构事件：已确认摆动点的收盘突破；`BOS` 与 `CHoCH` 都算，方向取 `trend_after`
  （多头突破做多、空头突破做空）。
- 入场：突破根当根形成同向 FVG → 当根收盘入场；当根没有 → 下一根收盘若形成
  同向 FVG，则在下一根收盘入场；仍未出现则本次事件不交易。
- 止损：入场价 ∓ `stop_pct`（默认 1%）。
- 止盈：无固定目标；浮盈达到 1R 后止损移到保本，并按 `trail_r` 倍 R 追踪
  （默认 1R = 1%），只收紧不放宽。
- 持仓：每笔独立，`max_concurrent` 限制同时持有笔数（默认 3）；同根多空冲突
  整根放弃。
- 信号只使用当根及以前的收盘价；撮合由 `engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.fvg import Fvg, FvgSide, detect_fvgs
from ...analysis.structure_events import (
    StructureEvent,
    TrendBias,
    detect_structure_events,
)
from ...analysis.swings import detect_swings
from ...core.atr import atr_series
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
    TrailingStop,
)

_OPEN = "open"
_HIGH = "high"
_LOW = "low"
_CLOSE = "close"
_FVG_MAX_AGE = 1


def plan_signals(
    events: Sequence[StructureEvent],
    fvgs: Sequence[Fvg],
    close: NDArray[np.float64],
    *,
    stop_pct: float = 0.01,
    trail_r: float = 1.0,
    max_concurrent: int = 3,
) -> SignalFrame:
    """把结构事件与 FVG 装配成信号；纯函数，便于合成数据测试。"""
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    n = int(close_arr.shape[0])
    by_formation: dict[int, list[Fvg]] = {}
    for fvg in fvgs:
        by_formation.setdefault(fvg.formed_index, []).append(fvg)
    candidates: dict[int, set[int]] = {}

    for event in events:
        direction = _direction(event.trend_after)
        if direction == 0:
            continue
        side = FvgSide.BULLISH if direction > 0 else FvgSide.BEARISH
        for offset in (0, 1):
            index = event.index + offset
            if not 0 <= index < n:
                break
            if any(fvg.side is side for fvg in by_formation.get(index, ())):
                candidates.setdefault(index, set()).add(direction)
                break

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    stop = np.full(n, np.nan, dtype=np.float64)
    for index, directions in candidates.items():
        if len(directions) != 1:
            continue
        direction = next(iter(directions))
        price = float(close_arr[index])
        if not np.isfinite(price) or price <= 0.0:
            continue
        if direction > 0:
            entry_long[index] = True
        else:
            entry_short[index] = True
        stop[index] = price * (1.0 - direction * stop_pct)

    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=np.zeros(n, dtype=np.bool_),
        exit_short=np.zeros(n, dtype=np.bool_),
        barriers=Barriers(
            stop=stop,
            target=np.full(n, np.nan, dtype=np.float64),
            deadline=np.full(n, -1, dtype=np.int64),
            trail=TrailingStop(breakeven_r=1.0, trail_r=trail_r),
        ),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
        max_concurrent=max_concurrent,
    )


def _direction(trend: TrendBias) -> int:
    if trend is TrendBias.BULLISH:
        return 1
    if trend is TrendBias.BEARISH:
        return -1
    return 0


class SmcStructureFvg:
    """BOS / CHoCH 后同向 FVG 入场，1% 止损 + 1R 追踪止盈。"""

    id: str = "smc_structure_fvg"
    name: str = "SMC 结构突破 × FVG"
    description: str = (
        "BOS/CHoCH 收盘突破后，突破根或下一根形成同向 FVG 时市价入场；"
        "入场价 1% 止损，+1R 后保本并按默认 1R（1%）追踪止盈；"
        "每笔独立，最多同时 3 笔。"
    )
    version: str = "1.0.0"
    family: str = "strategy-smc-structure-fvg"
    hypothesis_id: str = "SMC_STRUCTURE_FVG"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("15m", "1h", "4h")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="atr_period",
            label="ATR/摆动点周期",
            kind="int",
            default=8,
            min=2,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="min_gap_atr",
            label="FVG 最小缺口（ATR 倍数）",
            kind="float",
            default=0.25,
            min=0.0,
            max=2.0,
            step=0.05,
        ),
        ParamSpec(
            name="stop_pct",
            label="止损比例",
            kind="float",
            default=0.01,
            min=0.001,
            max=0.2,
            step=0.001,
        ),
        ParamSpec(
            name="trail_r",
            label="追踪距离（R 倍数，1=1%）",
            kind="float",
            default=1.0,
            min=0.1,
            max=10.0,
            step=0.1,
        ),
        ParamSpec(
            name="max_concurrent",
            label="最大同时持仓",
            kind="int",
            default=3,
            min=1,
            max=20,
            step=1,
        ),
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
        open_ = frame[_OPEN].to_numpy(dtype=np.float64)
        high = frame[_HIGH].to_numpy(dtype=np.float64)
        low = frame[_LOW].to_numpy(dtype=np.float64)
        close = frame[_CLOSE].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=period)
        events = detect_structure_events(
            detect_swings(frame, atr),
            open_,
            close,
        )
        # 只消费 FVG 的形成根；年龄与失效不影响“突破根/下一根是否出现缺口”。
        fvgs = detect_fvgs(
            high,
            low,
            close,
            atr,
            min_gap_atr=float(params["min_gap_atr"]),
            max_age_bars=_FVG_MAX_AGE,
        )
        return plan_signals(
            events,
            fvgs,
            close,
            stop_pct=float(params["stop_pct"]),
            trail_r=float(params["trail_r"]),
            max_concurrent=int(params["max_concurrent"]),
        )
