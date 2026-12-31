"""区间收敛（对称三角形）结构识别：4 点预警、6 点确认、顶点到期与突破。

口径与 `.memory/02-domain-model.md` 的形态定义一致：

- 只消费已确认折点，且 ``confirm_index <= settled_index``；未确认折点不参与。
- 对称三角形 = 高点严格递减 + 低点严格递增，且末顶点仍在两条轨道之间。
- 4 点（2 高 + 2 低）只作「形成中」预警；6 点（3 高 + 3 低）才是可交易候选。
- 边界一律用**绝对时间**（UTC epoch 秒）表示，不用窗口下标：扫描窗口每次都会
  向前滑动，下标不可跨 tick 复用，绝对时间才可持久化与去重。
- 顶点之后结构失效：``bars_to_apex <= 0`` 不再产生新结构，已存候选由
  ``structure_state`` 判为过期。

本模块只做结构事实，不产生交易信号；4 点预警在策略层不得当作入场依据。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from ..core.intervals import bars_between
from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "ACTIVE_STATES",
    "DEFAULT_CONVERGENCE_SPEC",
    "TRACKED_STATES",
    "ConvergenceAnchor",
    "ConvergenceBreakout",
    "ConvergenceDirection",
    "ConvergenceDisposition",
    "ConvergenceEvaluation",
    "ConvergenceEventKind",
    "ConvergenceLevel",
    "ConvergenceSort",
    "ConvergenceSpec",
    "ConvergenceState",
    "ConvergenceStructure",
    "bars_to_apex",
    "boundary_values",
    "evaluate_convergence",
    "structure_state",
    "track_breakouts",
]


class ConvergenceLevel(StrEnum):
    """结构完整度：4 点只是预警，6 点才是确认。"""

    WARNING_4PT = "warning_4pt"
    CONFIRMED_6PT = "confirmed_6pt"


class ConvergenceState(StrEnum):
    """结构生命周期状态。"""

    FORMING = "forming"
    APPROACHING = "approaching"
    BROKEN_OUT = "broken_out"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"


class ConvergenceDirection(StrEnum):
    """突破方向。"""

    UP = "up"
    DOWN = "down"


class ConvergenceDisposition(StrEnum):
    """人工处置；与结构状态正交，互不覆盖。"""

    NONE = "none"
    HANDLED = "handled"
    IGNORED = "ignored"


class ConvergenceSort(StrEnum):
    """候选板排序方式：成交额降序或发现时间倒序。"""

    VOLUME = "volume"
    TIME = "time"


class ConvergenceEventKind(StrEnum):
    """事件表取值。"""

    CREATED = "created"
    UPGRADED = "upgraded"
    APPROACHED = "approached"
    BROKEN_OUT = "broken_out"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"
    HANDLED = "handled"
    IGNORED = "ignored"
    FAVORITED = "favorited"
    UNFAVORITED = "unfavorited"
    BREAKOUT = "breakout"


ACTIVE_STATES: frozenset[ConvergenceState] = frozenset(
    {ConvergenceState.FORMING, ConvergenceState.APPROACHING}
)
#: 默认候选板展示的监控中状态：已突破仍继续跟踪折点等级。
TRACKED_STATES: frozenset[ConvergenceState] = frozenset(
    {
        ConvergenceState.FORMING,
        ConvergenceState.APPROACHING,
        ConvergenceState.BROKEN_OUT,
    }
)
TERMINAL_STATES: frozenset[ConvergenceState] = frozenset(
    {
        ConvergenceState.INVALIDATED,
        ConvergenceState.EXPIRED,
    }
)


@dataclass(frozen=True, slots=True)
class ConvergenceSpec:
    """收敛结构识别的全部容差与门槛，集中配置。"""

    min_leg_bars: int = 2
    min_leg_atr: float = 0.3
    triangle_step_atr: float = 0.25
    max_width_ratio: float = 0.85
    min_width_atr: float = 0.3
    max_span_bars: int = 400
    max_apex_bars: int = 500
    min_score: float = 0.45
    approach_bars: int = 12
    max_stale_pivots: int = 2

    def __post_init__(self) -> None:
        if self.min_leg_bars < 1:
            raise ValueError("min_leg_bars 必须 >= 1")
        if not 0.0 < self.max_width_ratio <= 1.0:
            raise ValueError("max_width_ratio 必须在 (0, 1]")
        if self.max_stale_pivots < 0:
            raise ValueError("max_stale_pivots 不能为负")
        if self.approach_bars < 0:
            raise ValueError("approach_bars 不能为负")


DEFAULT_CONVERGENCE_SPEC = ConvergenceSpec()


@dataclass(frozen=True, slots=True)
class ConvergenceAnchor:
    """一个结构锚点：绝对时间 + 价格 + 折点类型。"""

    time: int
    price: float
    kind: PivotKind


@dataclass(frozen=True, slots=True)
class ConvergenceStructure:
    """一条收敛结构；所有时间字段都是 UTC epoch 秒。"""

    level: ConvergenceLevel
    anchors: tuple[ConvergenceAnchor, ...]
    upper_slope: float
    lower_slope: float
    apex_time: int
    width_start: float
    width_end: float
    score: float
    bars_to_apex: int
    #: 末锚点 `confirm_index` 所在 bar 的开盘时间；突破扫描的时点下界。
    known_at: int

    @property
    def first_anchor_time(self) -> int:
        return self.anchors[0].time

    @property
    def last_anchor_time(self) -> int:
        return self.anchors[-1].time


@dataclass(frozen=True, slots=True)
class ConvergenceBreakout:
    """一次折点价格突破；`stage` 是整个候选的累计等级。"""

    stage: int
    direction: ConvergenceDirection
    time: int
    price: float
    level: float


@dataclass(frozen=True, slots=True)
class ConvergenceEvaluation:
    """一次判定的结果：结构 + 当前状态 + 两侧边界价。"""

    state: ConvergenceState
    structure: ConvergenceStructure
    direction: ConvergenceDirection | None
    upper_price: float
    lower_price: float


def evaluate_convergence(
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    interval: str,
    settled_index: int,
    spec: ConvergenceSpec = DEFAULT_CONVERGENCE_SPEC,
) -> ConvergenceEvaluation | None:
    """在已确认折点上寻找最近的收敛结构。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间升序的折点；未确认折点会被忽略。
    close, atr, times : NDArray
        与行情等长的一维数组；`times` 为 UTC epoch 秒。
    interval : str
        周期，用于把顶点时间换算成剩余根数。
    settled_index : int
        最后一根已收盘 K 线的下标。

    Returns
    -------
    ConvergenceEvaluation | None
        没有有效结构时返回 None；顶点已过也返回 None（不产生新候选）。
    """
    close_arr = np.asarray(close, dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    time_arr = np.asarray(times, dtype=np.int64)
    size = close_arr.shape[0]
    if atr_arr.shape != (size,) or time_arr.shape != (size,):
        raise ValueError("close / atr / times 必须等长")
    if not 0 <= settled_index < size:
        raise ValueError("settled_index 越界")

    confirmed = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= settled_index
        and pivot.index <= settled_index
    ]
    if len(confirmed) < 4:
        return None

    settled_time = int(time_arr[settled_index])
    last_start = len(confirmed) - spec.max_stale_pivots
    for end in range(len(confirmed), last_start - 1, -1):
        for width in (6, 4):
            start = end - width
            if start < 0:
                continue
            structure = _fit(
                confirmed[start:end],
                atr_arr,
                time_arr,
                settled_time=settled_time,
                interval=interval,
                spec=spec,
            )
            if structure is None or structure.bars_to_apex <= 0:
                continue
            evaluation = _evaluate(
                structure,
                close=float(close_arr[settled_index]),
                at_time=settled_time,
                spec=spec,
            )
            if evaluation is not None:
                return evaluation
    return None


def structure_state(
    structure: ConvergenceStructure,
    *,
    close: float,
    now: int,
) -> ConvergenceEvaluation | None:
    """对已存结构做续判：只判收盘边界突破，不再自动过期。

    顶点之后两条轨道已经交叉，边界不再有效，因此直接返回 None；候选保留，
    折点突破等级仍由 `track_breakouts` 独立累计。
    """
    values = boundary_values(structure, at_time=now)
    if values is None:
        return None
    upper, lower = values
    if now >= structure.apex_time:
        return None
    if close > upper:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.UP,
            upper_price=upper,
            lower_price=lower,
        )
    if close < lower:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.DOWN,
            upper_price=upper,
            lower_price=lower,
        )
    return None


def track_breakouts(
    structure: ConvergenceStructure,
    close: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    settled_index: int,
) -> tuple[ConvergenceBreakout, ...]:
    """从结构可知时点起，按收盘价累计折点突破等级。

    - 只使用 `known_at` 之后（含）的已收盘 bar，禁止回填到更早的 bar；
    - 上涨看 HIGH 锚点，按价格从低到高依次突破；下跌看 LOW 锚点，按价格从高到低；
    - 每突破一个尚未突破的锚点价格，等级 +1；同一根可连续升级；
    - 等级只升不降，函数本身无状态，调用方按返回结果取最大值落库。
    """
    close_arr = np.asarray(close, dtype=np.float64)
    time_arr = np.asarray(times, dtype=np.int64)
    size = close_arr.shape[0]
    if time_arr.shape != (size,):
        raise ValueError("close / times 必须等长")
    if not 0 <= settled_index < size:
        raise ValueError("settled_index 越界")
    if structure.known_at <= 0:
        return ()

    start = int(np.searchsorted(time_arr, structure.known_at, side="left"))
    if start > settled_index:
        return ()

    highs = sorted(
        anchor.price
        for anchor in structure.anchors
        if anchor.kind is PivotKind.HIGH
    )
    lows = sorted(
        (
            anchor.price
            for anchor in structure.anchors
            if anchor.kind is PivotKind.LOW
        ),
        reverse=True,
    )
    high_index = 0
    low_index = 0
    stage = 0
    events: list[ConvergenceBreakout] = []
    for index in range(start, settled_index + 1):
        price = float(close_arr[index])
        bar_time = int(time_arr[index])
        while high_index < len(highs) and price > highs[high_index]:
            stage += 1
            events.append(
                ConvergenceBreakout(
                    stage=stage,
                    direction=ConvergenceDirection.UP,
                    time=bar_time,
                    price=price,
                    level=highs[high_index],
                )
            )
            high_index += 1
        while low_index < len(lows) and price < lows[low_index]:
            stage += 1
            events.append(
                ConvergenceBreakout(
                    stage=stage,
                    direction=ConvergenceDirection.DOWN,
                    time=bar_time,
                    price=price,
                    level=lows[low_index],
                )
            )
            low_index += 1
    return tuple(events)


def boundary_values(
    structure: ConvergenceStructure, *, at_time: int
) -> tuple[float, float] | None:
    """在 `at_time` 求上下边界价格；锚点缺失时返回 None。"""
    upper_anchor = _first_anchor(structure.anchors, PivotKind.HIGH)
    lower_anchor = _first_anchor(structure.anchors, PivotKind.LOW)
    if upper_anchor is None or lower_anchor is None:
        return None
    upper = upper_anchor.price + structure.upper_slope * (
        at_time - upper_anchor.time
    )
    lower = lower_anchor.price + structure.lower_slope * (
        at_time - lower_anchor.time
    )
    if not (isfinite(upper) and isfinite(lower)):
        return None
    return upper, lower


def bars_to_apex(*, apex_time: int, now: int, interval: str) -> int:
    """从 `now` 所在根到顶点所在根的剩余根数；顶点已过为负。"""
    return bars_between(interval, now, apex_time) - 1


def _evaluate(
    structure: ConvergenceStructure,
    *,
    close: float,
    at_time: int,
    spec: ConvergenceSpec,
) -> ConvergenceEvaluation | None:
    """把结构 + 当根收盘翻译成状态；边界缺失时返回 None。"""
    values = boundary_values(structure, at_time=at_time)
    if values is None:
        return None
    upper, lower = values
    if close > upper:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.UP,
            upper_price=upper,
            lower_price=lower,
        )
    if close < lower:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.DOWN,
            upper_price=upper,
            lower_price=lower,
        )
    state = (
        ConvergenceState.APPROACHING
        if structure.bars_to_apex <= spec.approach_bars
        else ConvergenceState.FORMING
    )
    return ConvergenceEvaluation(
        state=state,
        structure=structure,
        direction=None,
        upper_price=upper,
        lower_price=lower,
    )


def _fit(
    window: Sequence[ZigzagPivot],
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    settled_time: int,
    interval: str,
    spec: ConvergenceSpec,
) -> ConvergenceStructure | None:
    """对一段折点窗口做几何拟合；不满足收敛谓词时返回 None。"""
    size = len(window)
    if size not in (4, 6):
        return None
    kinds = [pivot.kind for pivot in window]
    for left_kind, right_kind in pairwise(kinds):
        if left_kind is right_kind:
            return None

    if kinds[0] is PivotKind.HIGH:
        highs = tuple(window[0::2])
        lows = tuple(window[1::2])
    else:
        highs = tuple(window[1::2])
        lows = tuple(window[0::2])
    if len(highs) * 2 != size or len(lows) != len(highs):
        return None

    if window[-1].index - window[0].index > spec.max_span_bars:
        return None

    a = _atr_value(atr, window[-1].index)
    if a is None:
        return None
    for left, right in pairwise(window):
        if right.index - left.index < spec.min_leg_bars:
            return None
        if abs(right.price - left.price) / a < spec.min_leg_atr:
            return None

    if not _strictly_descending(highs, a):
        return None
    if not _strictly_ascending(lows, a):
        return None

    width_start = highs[0].price - lows[0].price
    width_end = highs[-1].price - lows[-1].price
    if width_start <= 0.0 or width_end <= 0.0:
        return None
    if width_end >= width_start:
        return None
    if width_end > spec.max_width_ratio * width_start:
        return None
    if width_end < spec.min_width_atr * a:
        return None

    upper_slope = _slope(highs, times)
    lower_slope = _slope(lows, times)
    if upper_slope is None or lower_slope is None:
        return None
    if upper_slope >= 0.0 or lower_slope <= 0.0:
        return None

    apex = _apex_time(
        highs[0], upper_slope, lows[0], lower_slope, times
    )
    if apex is None:
        return None
    last_time = int(times[window[-1].index])
    if apex <= last_time:
        return None
    if bars_to_apex(apex_time=apex, now=last_time, interval=interval) > spec.max_apex_bars:
        return None

    score = _score(highs, lows, a, width_start, width_end, spec)
    if score < spec.min_score:
        return None

    anchors = tuple(
        ConvergenceAnchor(
            time=int(times[pivot.index]), price=pivot.price, kind=pivot.kind
        )
        for pivot in window
    )
    confirm_index = window[-1].confirm_index
    if confirm_index is None:
        return None
    return ConvergenceStructure(
        level=(
            ConvergenceLevel.CONFIRMED_6PT
            if size == 6
            else ConvergenceLevel.WARNING_4PT
        ),
        anchors=anchors,
        upper_slope=upper_slope,
        lower_slope=lower_slope,
        apex_time=apex,
        width_start=width_start,
        width_end=width_end,
        score=score,
        bars_to_apex=bars_to_apex(
            apex_time=apex, now=settled_time, interval=interval
        ),
        known_at=int(times[confirm_index]),
    )


def _score(
    highs: Sequence[ZigzagPivot],
    lows: Sequence[ZigzagPivot],
    atr: float,
    width_start: float,
    width_end: float,
    spec: ConvergenceSpec,
) -> float:
    """收敛度 / 步长 / 对称性三项均值；口径与 `patterns` 的三角形评分一致。"""
    convergence = _clamp(
        1.0 - width_end / (spec.max_width_ratio * width_start)
    )
    high_steps = [
        (highs[index].price - highs[index + 1].price) / atr
        for index in range(len(highs) - 1)
    ]
    low_steps = [
        (lows[index + 1].price - lows[index].price) / atr
        for index in range(len(lows) - 1)
    ]
    steps = high_steps + low_steps
    abundance = _clamp(min(steps) / (spec.triangle_step_atr * 2.0))
    symmetry = _symmetry(
        highs[-1].index - highs[0].index,
        lows[-1].index - lows[0].index,
    )
    return _clamp((convergence + abundance + symmetry) / 3.0)


def _slope(
    points: Sequence[ZigzagPivot], times: NDArray[np.int64]
) -> float | None:
    first = points[0]
    last = points[-1]
    span = int(times[last.index]) - int(times[first.index])
    if span <= 0:
        return None
    return (last.price - first.price) / span


def _apex_time(
    upper: ZigzagPivot,
    upper_slope: float,
    lower: ZigzagPivot,
    lower_slope: float,
    times: NDArray[np.int64],
) -> int | None:
    """两条边界线的交点时间；平行或非有限时返回 None。"""
    upper_time = int(times[upper.index])
    lower_time = int(times[lower.index])
    denominator = upper_slope - lower_slope
    if denominator == 0.0:
        return None
    numerator = (
        (lower.price - upper.price)
        + upper_slope * upper_time
        - lower_slope * lower_time
    )
    apex = numerator / denominator
    if not isfinite(apex):
        return None
    return round(apex)


def _first_anchor(
    anchors: Sequence[ConvergenceAnchor], kind: PivotKind
) -> ConvergenceAnchor | None:
    for anchor in anchors:
        if anchor.kind is kind:
            return anchor
    return None


def _atr_value(atr: NDArray[np.float64], index: int) -> float | None:
    if index < 0 or index >= atr.shape[0]:
        return None
    value = float(atr[index])
    if not isfinite(value) or value <= 0.0:
        return None
    return value


def _strictly_descending(points: Sequence[ZigzagPivot], atr: float) -> bool:
    return all(
        (left.price - right.price) / atr > _STRICT_STEP
        for left, right in pairwise(points)
    )


def _strictly_ascending(points: Sequence[ZigzagPivot], atr: float) -> bool:
    return all(
        (right.price - left.price) / atr > _STRICT_STEP
        for left, right in pairwise(points)
    )


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _symmetry(left: int, right: int) -> float:
    longest = max(left, right)
    if longest <= 0:
        return 1.0
    return min(left, right) / longest


_STRICT_STEP = 1e-9
