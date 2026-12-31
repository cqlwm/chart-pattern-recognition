"""策略：4h 对称三角形突破延续（H-CONVERGE-001）。

规则
----
- 只交易 `PatternStatus.CONFIRMED` 的对称三角形，方向取突破方向；
- 入场 = 确认根收盘价；
- 止损 = 入场 ∓ `stop_atr` × ATR(8)，默认 1 ATR；
- 目标 = 入场 ± `target_r` × 风险距离，默认 3R；
- 时间屏障 = 确认根后 `max_hold_bars` 根，默认 72；
- 每笔独立持仓（`INDEPENDENT`），不设冷却；
- 形态识别使用 `DEFAULT_PATTERN_SPEC`，`min_score` 可由参数覆盖。

口径见 `.memory/27-preregistration-symmetric-triangle.md`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from math import isfinite

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.atr import atr_series
from ...core.patterns import (
    DEFAULT_PATTERN_SPEC,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    detect_patterns,
)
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

_ATR_PERIOD = 8
_DIRECTION_BY_PATTERN: dict[PatternDirection, int] = {
    PatternDirection.BULLISH: 1,
    PatternDirection.BEARISH: -1,
}


def build_signals(
    patterns: Sequence[PatternMatch],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    *,
    stop_atr: float,
    target_r: float,
    max_hold_bars: int,
) -> SignalFrame:
    """把已确认的对称三角形装配成信号与屏障。

    同一根出现多空冲突时整根放弃；同向重复只保留一笔。
    """
    n = len(close)
    pending: dict[int, tuple[int, float, float]] = {}
    blocked: set[int] = set()
    for pattern in patterns:
        if pattern.kind is not PatternKind.SYMMETRIC_TRIANGLE:
            continue
        if pattern.status is not PatternStatus.CONFIRMED:
            continue
        index = pattern.confirmed_at_index
        if index is None or not 0 <= index < n - 1 or index in blocked:
            continue
        direction = _DIRECTION_BY_PATTERN.get(pattern.direction)
        if direction is None:
            continue
        atr_at = float(atr[index])
        if not isfinite(atr_at) or atr_at <= 0.0:
            continue
        entry = float(close[index])
        risk = stop_atr * atr_at
        stop = entry - direction * risk
        target = entry + direction * target_r * risk
        existing = pending.get(index)
        if existing is not None:
            if existing[0] != direction:
                blocked.add(index)
                pending.pop(index, None)
            continue
        pending[index] = (direction, stop, target)

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    base = Barriers.empty(n)
    stop = base.stop.copy()
    target = base.target.copy()
    deadline = base.deadline.copy()
    for index, (direction, stop_price, target_price) in pending.items():
        stop[index] = stop_price
        target[index] = target_price
        deadline[index] = index + max_hold_bars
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
        frame_end=FrameEnd.MARK_OPEN,
    )


class SymmetricTriangleBreakout:
    """4h 对称三角形突破延续策略。"""

    id: str = "symmetric_triangle_breakout"
    name: str = "对称三角形突破"
    description: str = (
        "4h 已确认的对称三角形按突破方向入场；确认根收盘成交；"
        "1 ATR 止损、3R 目标、72 根时间屏障；每笔独立持仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-symmetric-triangle"
    hypothesis_id: str = "H-CONVERGE-001"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("4h",)
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="stop_atr",
            label="止损 ATR 倍数",
            kind="float",
            default=1.0,
            min=0.5,
            max=3.0,
            step=0.1,
        ),
        ParamSpec(
            name="target_r",
            label="目标 R 倍数",
            kind="float",
            default=3.0,
            min=1.0,
            max=5.0,
            step=0.5,
        ),
        ParamSpec(
            name="max_hold_bars",
            label="最长持仓根数",
            kind="int",
            default=72,
            min=12,
            max=200,
            step=12,
        ),
        ParamSpec(
            name="min_score",
            label="形态最低评分",
            kind="float",
            default=0.45,
            min=0.0,
            max=1.0,
            step=0.05,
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
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(
            frame["high"].to_numpy(dtype=np.float64),
            frame["low"].to_numpy(dtype=np.float64),
            close,
            period=_ATR_PERIOD,
        )
        result = zigzag_indicator(frame, period=_ATR_PERIOD)
        spec = replace(
            DEFAULT_PATTERN_SPEC,
            min_score=float(params["min_score"]),
        )
        patterns = detect_patterns(
            result.pivots,
            atr,
            close,
            settled_index=len(frame) - 2,
            spec=spec,
        )
        return build_signals(
            patterns,
            close,
            atr,
            stop_atr=float(params["stop_atr"]),
            target_r=float(params["target_r"]),
            max_hold_bars=int(params["max_hold_bars"]),
        )
