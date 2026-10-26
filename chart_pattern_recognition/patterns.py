"""L4a 经典图表形态识别。

输入是 zigzag 折点、ATR 与收盘价，输出可解释的形态命中。设计约束见
`.memory/02-domain-model.md` 与 `.memory/03-coding-design.md`：

- 直接消费原始折点窗口，不做腿合并：肩部、颈线第二触点与末折点都必须保留。
- 几何谓词与状态机分离：matcher 只描述形状，`_finalize` 统一计算突破、时点与评分。
- 只用 `confirm_index` 与 ``<= settled_index`` 的收盘价，不读取未来。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import isfinite
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .zigzag import PivotKind, ZigzagPivot


class PatternKind(StrEnum):
    """支持的形态类型。"""

    HEAD_SHOULDERS_TOP = "head_shoulders_top"
    HEAD_SHOULDERS_BOTTOM = "head_shoulders_bottom"
    DOUBLE_TOP = "double_top"
    DOUBLE_BOTTOM = "double_bottom"
    SYMMETRIC_TRIANGLE = "symmetric_triangle"
    RISING_WEDGE = "rising_wedge"
    FALLING_WEDGE = "falling_wedge"


class PatternDirection(StrEnum):
    """形态的方向含义。"""

    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


class PatternStatus(StrEnum):
    """形态状态：已确认突破 / 仍在形成。"""

    CONFIRMED = "confirmed"
    FORMING = "forming"


class FormingReason(StrEnum):
    """形成中的原因。"""

    UNCONFIRMED_VERTEX = "unconfirmed_vertex"
    NO_BREAKOUT = "no_breakout"


class VertexRole(StrEnum):
    """关键点在形态中的角色。"""

    LEFT_SHOULDER = "left_shoulder"
    HEAD = "head"
    RIGHT_SHOULDER = "right_shoulder"
    NECKLINE = "neckline"
    FIRST_PEAK = "first_peak"
    SECOND_PEAK = "second_peak"
    FIRST_TROUGH = "first_trough"
    SECOND_TROUGH = "second_trough"
    HIGH = "high"
    LOW = "low"


class GuideRole(StrEnum):
    """骨架线角色。"""

    NECKLINE = "neckline"
    UPPER = "upper"
    LOWER = "lower"


PATTERN_NAMES: dict[PatternKind, str] = {
    PatternKind.HEAD_SHOULDERS_TOP: "头肩顶",
    PatternKind.HEAD_SHOULDERS_BOTTOM: "头肩底",
    PatternKind.DOUBLE_TOP: "双顶",
    PatternKind.DOUBLE_BOTTOM: "双底",
    PatternKind.SYMMETRIC_TRIANGLE: "对称三角形",
    PatternKind.RISING_WEDGE: "上升楔形",
    PatternKind.FALLING_WEDGE: "下降楔形",
}


@dataclass(frozen=True, slots=True)
class PatternSpec:
    """形态识别的全部容差与门槛，集中配置，禁止散落到 matcher。"""

    min_leg_bars: int = 2
    min_leg_atr: float = 0.3
    max_span_bars: int = 300
    max_breakout_bars: int = 60
    max_forming_age_bars: int = 60
    max_patterns: int = 100
    hs_head_clearance_atr: float = 0.5
    hs_shoulder_equal_atr: float = 1.0
    hs_neck_tilt_atr: float = 1.0
    double_peak_equal_atr: float = 0.5
    double_depth_atr: float = 1.0
    double_prior_leg_atr: float = 1.0
    triangle_step_atr: float = 0.25
    triangle_max_width_ratio: float = 0.6
    wedge_step_atr: float = 0.2
    wedge_max_width_ratio: float = 0.75
    min_width_atr: float = 0.3
    cross_kind_score_margin: float = 0.15


DEFAULT_PATTERN_SPEC = PatternSpec()


@dataclass(frozen=True, slots=True)
class PatternVertex:
    """形态关键点，index 与 ZigzagPivot.index 同口径。"""

    index: int
    price: float
    role: VertexRole
    kind: PivotKind


@dataclass(frozen=True, slots=True)
class PatternGuide:
    """形态骨架线；端点已按确认/当前时点延伸。"""

    role: GuideRole
    start_index: int
    start_price: float
    end_index: int
    end_price: float


@dataclass(frozen=True, slots=True)
class PatternMatch:
    """一次形态命中。"""

    id: str
    kind: PatternKind
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None
    score: float
    start_index: int
    end_index: int
    confirmed_at_index: int | None
    points: tuple[PatternVertex, ...]
    guides: tuple[PatternGuide, ...]


def guide_value_at(guide: PatternGuide, index: int) -> float:
    """在 guide 的锚点直线上取 `index` 处的价格。"""
    span = guide.end_index - guide.start_index
    if span == 0:
        return guide.start_price
    ratio = (index - guide.start_index) / span
    return guide.start_price + (guide.end_price - guide.start_price) * ratio


def neckline_price(pattern: PatternMatch, index: int) -> float | None:
    """形态颈线在 `index` 处的价格；没有颈线时返回 None。"""
    for guide in pattern.guides:
        if guide.role is GuideRole.NECKLINE:
            return guide_value_at(guide, index)
    return None


@dataclass(frozen=True, slots=True)
class _Line:
    """带两个锚点的直线，可按 K 线下标线性取值。"""

    role: GuideRole
    start_index: int
    start_price: float
    end_index: int
    end_price: float

    def value_at(self, index: int) -> float:
        span = self.end_index - self.start_index
        if span == 0:
            return self.start_price
        ratio = (index - self.start_index) / span
        return self.start_price + (self.end_price - self.start_price) * ratio


@dataclass(frozen=True, slots=True)
class _Trigger:
    """突破条件：收盘价越过 line 的指定一侧。"""

    line: _Line
    side: Literal["above", "below"]
    direction: PatternDirection


@dataclass(frozen=True, slots=True)
class _Candidate:
    """matcher 产出的几何候选，尚未判定状态与时点。"""

    kind: PatternKind
    direction: PatternDirection
    score: float
    window: tuple[ZigzagPivot, ...]
    points: tuple[PatternVertex, ...]
    guides: tuple[_Line, ...]
    triggers: tuple[_Trigger, ...]


_Matcher = Callable[
    [tuple[ZigzagPivot, ...], ZigzagPivot | None, NDArray[np.float64], PatternSpec],
    _Candidate | None,
]


def detect_patterns(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    close: ArrayLike,
    *,
    settled_index: int | None = None,
    spec: PatternSpec = DEFAULT_PATTERN_SPEC,
) -> list[PatternMatch]:
    """在折点窗口上识别经典形态。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间升序的折点；最后一条可以是未确认的临时折点。
    atr : ArrayLike
        与 `close` 等长的 ATR，用于跨品种归一化。
    close : ArrayLike
        收盘价序列，突破判定只使用收盘价。
    settled_index : int, optional
        最后一根已收盘 K 线的下标；默认 ``len(close) - 2``。
    spec : PatternSpec, optional
        容差与门槛。

    Returns
    -------
    list[PatternMatch]
        按 `end_index` 降序，同类型重叠窗口已去重。

    Raises
    ------
    ValueError
        `atr` / `close` 长度不一致、非一维，或折点下标/方向不合法。
    """
    close_arr = np.asarray(close, dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    if close_arr.ndim != 1 or atr_arr.ndim != 1:
        raise ValueError("close/atr 必须是一维数组")
    if close_arr.shape[0] != atr_arr.shape[0]:
        raise ValueError("close/atr 长度必须一致")
    if close_arr.shape[0] == 0:
        return []

    _validate_pivots(pivots, int(close_arr.shape[0]))

    resolved = int(close_arr.shape[0]) - 2 if settled_index is None else settled_index
    settled = min(resolved, int(close_arr.shape[0]) - 1)
    if settled < 0 or len(pivots) < 3:
        return []

    pivot_seq = list(pivots)
    candidates: list[_Candidate] = []
    for start in range(len(pivot_seq)):
        prior = pivot_seq[start - 1] if start > 0 else None
        for size, matcher in _MATCHERS:
            if start + size > len(pivot_seq):
                continue
            window = tuple(pivot_seq[start : start + size])
            candidate = matcher(window, prior, atr_arr, spec)
            if candidate is not None:
                candidates.append(candidate)

    matches = [
        final
        for candidate in candidates
        if (final := _finalize(candidate, atr_arr, close_arr, settled, spec))
        is not None
    ]
    deduped = dedupe_patterns(matches, spec)
    deduped.sort(key=lambda match: (match.end_index, match.id), reverse=True)
    return deduped[: spec.max_patterns]


def _validate_pivots(pivots: Sequence[ZigzagPivot], length: int) -> None:
    previous_index = -1
    previous_kind: PivotKind | None = None
    for pivot in pivots:
        if not 0 <= pivot.index < length:
            raise ValueError(f"折点 index 超出 close 范围: {pivot.index}")
        if pivot.index <= previous_index:
            raise ValueError("折点 index 必须严格递增")
        if previous_kind is not None and pivot.kind is previous_kind:
            raise ValueError("折点 kind 必须交替")
        previous_index = pivot.index
        previous_kind = pivot.kind


def _atr_value(atr: NDArray[np.float64], index: int) -> float | None:
    value = float(atr[index])
    if not isfinite(value) or value <= 0.0:
        return None
    return value


def _window_ok(
    window: Sequence[ZigzagPivot],
    a: float,
    spec: PatternSpec,
) -> bool:
    if window[-1].index - window[0].index > spec.max_span_bars:
        return False
    for left, right in pairwise(window):
        if right.index - left.index < spec.min_leg_bars:
            return False
        if abs(right.price - left.price) / a < spec.min_leg_atr:
            return False
    return True


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _closeness(value: float, tolerance: float) -> float:
    if tolerance <= 0.0:
        return 0.0 if value > 0.0 else 1.0
    return _clamp(1.0 - value / tolerance)


def _abundance(value: float, threshold: float) -> float:
    if threshold <= 0.0:
        return 1.0
    return _clamp(value / (threshold * 2.0))


def _symmetry(left: int, right: int) -> float:
    if left <= 0 and right <= 0:
        return 1.0
    longest = max(left, right)
    if longest == 0:
        return 1.0
    return min(left, right) / longest


def _vertex(pivot: ZigzagPivot, role: VertexRole) -> PatternVertex:
    return PatternVertex(
        index=pivot.index,
        price=pivot.price,
        role=role,
        kind=pivot.kind,
    )


def _plain_points(window: Sequence[ZigzagPivot]) -> tuple[PatternVertex, ...]:
    """三角/楔形的关键点：按时间顺序保留全部折点。"""
    return tuple(
        _vertex(pivot, VertexRole.HIGH if pivot.kind is PivotKind.HIGH else VertexRole.LOW)
        for pivot in window
    )


def _match_head_shoulders_top(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    del prior
    expected = (PivotKind.HIGH, PivotKind.LOW, PivotKind.HIGH, PivotKind.LOW, PivotKind.HIGH)
    if tuple(pivot.kind for pivot in window) != expected:
        return None
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None

    left, neck_left, head, neck_right, right = window
    clearance = (head.price - max(left.price, right.price)) / a
    if clearance < spec.hs_head_clearance_atr:
        return None
    shoulder_diff = abs(left.price - right.price) / a
    if shoulder_diff > spec.hs_shoulder_equal_atr:
        return None
    neck_diff = abs(neck_left.price - neck_right.price) / a
    if neck_diff > spec.hs_neck_tilt_atr:
        return None

    neckline = _Line(
        role=GuideRole.NECKLINE,
        start_index=neck_left.index,
        start_price=neck_left.price,
        end_index=neck_right.index,
        end_price=neck_right.price,
    )
    score = (
        _abundance(clearance, spec.hs_head_clearance_atr)
        + _closeness(shoulder_diff, spec.hs_shoulder_equal_atr)
        + _closeness(neck_diff, spec.hs_neck_tilt_atr)
        + _symmetry(head.index - left.index, right.index - head.index)
    ) / 4.0
    return _Candidate(
        kind=PatternKind.HEAD_SHOULDERS_TOP,
        direction=PatternDirection.BEARISH,
        score=_clamp(score),
        window=window,
        points=(
            _vertex(left, VertexRole.LEFT_SHOULDER),
            _vertex(neck_left, VertexRole.NECKLINE),
            _vertex(head, VertexRole.HEAD),
            _vertex(neck_right, VertexRole.NECKLINE),
            _vertex(right, VertexRole.RIGHT_SHOULDER),
        ),
        guides=(neckline,),
        triggers=(_Trigger(neckline, "below", PatternDirection.BEARISH),),
    )


def _match_head_shoulders_bottom(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    del prior
    expected = (PivotKind.LOW, PivotKind.HIGH, PivotKind.LOW, PivotKind.HIGH, PivotKind.LOW)
    if tuple(pivot.kind for pivot in window) != expected:
        return None
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None

    left, neck_left, head, neck_right, right = window
    clearance = (min(left.price, right.price) - head.price) / a
    if clearance < spec.hs_head_clearance_atr:
        return None
    shoulder_diff = abs(left.price - right.price) / a
    if shoulder_diff > spec.hs_shoulder_equal_atr:
        return None
    neck_diff = abs(neck_left.price - neck_right.price) / a
    if neck_diff > spec.hs_neck_tilt_atr:
        return None

    neckline = _Line(
        role=GuideRole.NECKLINE,
        start_index=neck_left.index,
        start_price=neck_left.price,
        end_index=neck_right.index,
        end_price=neck_right.price,
    )
    score = (
        _abundance(clearance, spec.hs_head_clearance_atr)
        + _closeness(shoulder_diff, spec.hs_shoulder_equal_atr)
        + _closeness(neck_diff, spec.hs_neck_tilt_atr)
        + _symmetry(head.index - left.index, right.index - head.index)
    ) / 4.0
    return _Candidate(
        kind=PatternKind.HEAD_SHOULDERS_BOTTOM,
        direction=PatternDirection.BULLISH,
        score=_clamp(score),
        window=window,
        points=(
            _vertex(left, VertexRole.LEFT_SHOULDER),
            _vertex(neck_left, VertexRole.NECKLINE),
            _vertex(head, VertexRole.HEAD),
            _vertex(neck_right, VertexRole.NECKLINE),
            _vertex(right, VertexRole.RIGHT_SHOULDER),
        ),
        guides=(neckline,),
        triggers=(_Trigger(neckline, "above", PatternDirection.BULLISH),),
    )


def _match_double_top(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    expected = (PivotKind.HIGH, PivotKind.LOW, PivotKind.HIGH)
    if tuple(pivot.kind for pivot in window) != expected or prior is None:
        return None
    if prior.kind is not PivotKind.LOW:
        return None
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None
    if prior.index > window[0].index:
        return None
    if window[0].index - prior.index < spec.min_leg_bars:
        return None

    first, trough, second = window
    if abs(first.price - second.price) / a > spec.double_peak_equal_atr:
        return None
    if (min(first.price, second.price) - trough.price) / a < spec.double_depth_atr:
        return None
    prior_leg = (first.price - prior.price) / a
    if prior_leg < spec.double_prior_leg_atr:
        return None

    neckline = _Line(
        role=GuideRole.NECKLINE,
        start_index=first.index,
        start_price=trough.price,
        end_index=second.index,
        end_price=trough.price,
    )
    score = (
        _closeness(abs(first.price - second.price) / a, spec.double_peak_equal_atr)
        + _abundance((min(first.price, second.price) - trough.price) / a, spec.double_depth_atr)
        + _abundance(prior_leg, spec.double_prior_leg_atr)
        + _symmetry(trough.index - first.index, second.index - trough.index)
    ) / 4.0
    return _Candidate(
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
        score=_clamp(score),
        window=window,
        points=(
            _vertex(first, VertexRole.FIRST_PEAK),
            _vertex(trough, VertexRole.NECKLINE),
            _vertex(second, VertexRole.SECOND_PEAK),
        ),
        guides=(neckline,),
        triggers=(_Trigger(neckline, "below", PatternDirection.BEARISH),),
    )


def _match_double_bottom(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    expected = (PivotKind.LOW, PivotKind.HIGH, PivotKind.LOW)
    if tuple(pivot.kind for pivot in window) != expected or prior is None:
        return None
    if prior.kind is not PivotKind.HIGH:
        return None
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None
    if prior.index > window[0].index:
        return None
    if window[0].index - prior.index < spec.min_leg_bars:
        return None

    first, peak, second = window
    if abs(first.price - second.price) / a > spec.double_peak_equal_atr:
        return None
    if (peak.price - max(first.price, second.price)) / a < spec.double_depth_atr:
        return None
    prior_leg = (prior.price - first.price) / a
    if prior_leg < spec.double_prior_leg_atr:
        return None

    neckline = _Line(
        role=GuideRole.NECKLINE,
        start_index=first.index,
        start_price=peak.price,
        end_index=second.index,
        end_price=peak.price,
    )
    score = (
        _closeness(abs(first.price - second.price) / a, spec.double_peak_equal_atr)
        + _abundance((peak.price - max(first.price, second.price)) / a, spec.double_depth_atr)
        + _abundance(prior_leg, spec.double_prior_leg_atr)
        + _symmetry(peak.index - first.index, second.index - peak.index)
    ) / 4.0
    return _Candidate(
        kind=PatternKind.DOUBLE_BOTTOM,
        direction=PatternDirection.BULLISH,
        score=_clamp(score),
        window=window,
        points=(
            _vertex(first, VertexRole.FIRST_TROUGH),
            _vertex(peak, VertexRole.NECKLINE),
            _vertex(second, VertexRole.SECOND_TROUGH),
        ),
        guides=(neckline,),
        triggers=(_Trigger(neckline, "above", PatternDirection.BULLISH),),
    )


def _split_extremes(
    window: tuple[ZigzagPivot, ...],
) -> tuple[tuple[ZigzagPivot, ...], tuple[ZigzagPivot, ...]] | None:
    if len(window) != 6:
        return None
    if window[0].kind is PivotKind.HIGH:
        highs = (window[0], window[2], window[4])
        lows = (window[1], window[3], window[5])
    else:
        highs = (window[1], window[3], window[5])
        lows = (window[0], window[2], window[4])
    return highs, lows


def _descending(points: Sequence[ZigzagPivot], step: float, a: float) -> bool:
    return all((left.price - right.price) / a >= step for left, right in pairwise(points))


def _ascending(points: Sequence[ZigzagPivot], step: float, a: float) -> bool:
    return all((right.price - left.price) / a >= step for left, right in pairwise(points))


def _match_symmetric_triangle(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    del prior
    split = _split_extremes(window)
    if split is None:
        return None
    highs, lows = split
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None
    if not _descending(highs, spec.triangle_step_atr, a):
        return None
    if not _ascending(lows, spec.triangle_step_atr, a):
        return None

    width_start = highs[0].price - lows[0].price
    width_end = highs[2].price - lows[2].price
    if width_start <= 0.0 or width_end <= 0.0:
        return None
    if width_end < spec.min_width_atr * a:
        return None
    if width_end > spec.triangle_max_width_ratio * width_start:
        return None

    upper = _Line(
        role=GuideRole.UPPER,
        start_index=highs[0].index,
        start_price=highs[0].price,
        end_index=highs[2].index,
        end_price=highs[2].price,
    )
    lower = _Line(
        role=GuideRole.LOWER,
        start_index=lows[0].index,
        start_price=lows[0].price,
        end_index=lows[2].index,
        end_price=lows[2].price,
    )
    if not _last_vertex_inside(upper, lower, highs, lows):
        return None
    high_steps = [
        (highs[k].price - highs[k + 1].price) / a for k in range(2)
    ]
    low_steps = [(lows[k + 1].price - lows[k].price) / a for k in range(2)]
    convergence = 1.0 - width_end / (spec.triangle_max_width_ratio * width_start)
    score = (
        _abundance(min(high_steps + low_steps), spec.triangle_step_atr)
        + _clamp(convergence)
        + _symmetry(highs[1].index - highs[0].index, highs[2].index - highs[1].index)
    ) / 3.0
    return _Candidate(
        kind=PatternKind.SYMMETRIC_TRIANGLE,
        direction=PatternDirection.NEUTRAL,
        score=_clamp(score),
        window=window,
        points=_plain_points(window),
        guides=(upper, lower),
        triggers=(
            _Trigger(upper, "above", PatternDirection.BULLISH),
            _Trigger(lower, "below", PatternDirection.BEARISH),
        ),
    )


def _last_vertex_inside(
    upper: _Line,
    lower: _Line,
    highs: Sequence[ZigzagPivot],
    lows: Sequence[ZigzagPivot],
) -> bool:
    """末顶点必须仍在两条轨道之间，避免轨道在形态结束前已经交叉。"""
    return (
        upper.value_at(lows[2].index) > lows[2].price
        and lower.value_at(highs[2].index) < highs[2].price
    )


def _wedge_slopes(
    highs: Sequence[ZigzagPivot],
    lows: Sequence[ZigzagPivot],
    a: float,
) -> tuple[float, float]:
    high_span = highs[2].index - highs[0].index
    low_span = lows[2].index - lows[0].index
    high_slope = (highs[2].price - highs[0].price) / high_span / a
    low_slope = (lows[2].price - lows[0].price) / low_span / a
    return high_slope, low_slope


def _match_wedge(
    window: tuple[ZigzagPivot, ...],
    atr: NDArray[np.float64],
    spec: PatternSpec,
    *,
    rising: bool,
) -> _Candidate | None:
    split = _split_extremes(window)
    if split is None:
        return None
    highs, lows = split
    a = _atr_value(atr, window[-1].index)
    if a is None or not _window_ok(window, a, spec):
        return None

    if rising:
        if not _ascending(highs, spec.wedge_step_atr, a):
            return None
        if not _ascending(lows, spec.wedge_step_atr, a):
            return None
        direction = PatternDirection.BEARISH
        kind = PatternKind.RISING_WEDGE
        trigger_line_role = GuideRole.LOWER
        side: Literal["above", "below"] = "below"
    else:
        if not _descending(highs, spec.wedge_step_atr, a):
            return None
        if not _descending(lows, spec.wedge_step_atr, a):
            return None
        direction = PatternDirection.BULLISH
        kind = PatternKind.FALLING_WEDGE
        trigger_line_role = GuideRole.UPPER
        side = "above"

    width_start = highs[0].price - lows[0].price
    width_end = highs[2].price - lows[2].price
    if width_start <= 0.0 or width_end <= 0.0:
        return None
    if width_end < spec.min_width_atr * a:
        return None
    if width_end > spec.wedge_max_width_ratio * width_start:
        return None

    high_slope, low_slope = _wedge_slopes(highs, lows, a)
    gap = low_slope - high_slope
    if gap < 0.02:
        return None

    upper = _Line(
        role=GuideRole.UPPER,
        start_index=highs[0].index,
        start_price=highs[0].price,
        end_index=highs[2].index,
        end_price=highs[2].price,
    )
    lower = _Line(
        role=GuideRole.LOWER,
        start_index=lows[0].index,
        start_price=lows[0].price,
        end_index=lows[2].index,
        end_price=lows[2].price,
    )
    if not _last_vertex_inside(upper, lower, highs, lows):
        return None
    trigger_line = lower if trigger_line_role is GuideRole.LOWER else upper
    steps = [
        abs(highs[k + 1].price - highs[k].price) / a for k in range(2)
    ] + [abs(lows[k + 1].price - lows[k].price) / a for k in range(2)]
    convergence = 1.0 - width_end / (spec.wedge_max_width_ratio * width_start)
    score = (
        _abundance(min(steps), spec.wedge_step_atr)
        + _clamp(convergence)
        + _clamp(gap / 0.1)
        + _symmetry(highs[1].index - highs[0].index, highs[2].index - highs[1].index)
    ) / 4.0
    return _Candidate(
        kind=kind,
        direction=direction,
        score=_clamp(score),
        window=window,
        points=_plain_points(window),
        guides=(upper, lower),
        triggers=(_Trigger(trigger_line, side, direction),),
    )


def _match_rising_wedge(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    del prior
    return _match_wedge(window, atr, spec, rising=True)


def _match_falling_wedge(
    window: tuple[ZigzagPivot, ...],
    prior: ZigzagPivot | None,
    atr: NDArray[np.float64],
    spec: PatternSpec,
) -> _Candidate | None:
    del prior
    return _match_wedge(window, atr, spec, rising=False)


_MATCHERS: tuple[tuple[int, _Matcher], ...] = (
    (3, _match_double_top),
    (3, _match_double_bottom),
    (5, _match_head_shoulders_top),
    (5, _match_head_shoulders_bottom),
    (6, _match_symmetric_triangle),
    (6, _match_rising_wedge),
    (6, _match_falling_wedge),
)


def _find_break(
    trigger: _Trigger,
    last_index: int,
    close: NDArray[np.float64],
    settled: int,
    max_bars: int,
) -> int | None:
    start = last_index + 1
    end = min(settled, last_index + max_bars)
    for index in range(start, end + 1):
        value = trigger.line.value_at(index)
        price = float(close[index])
        if trigger.side == "above" and price > value:
            return index
        if trigger.side == "below" and price < value:
            return index
    return None


def _finalize(
    candidate: _Candidate,
    atr: NDArray[np.float64],
    close: NDArray[np.float64],
    settled: int,
    spec: PatternSpec,
) -> PatternMatch | None:
    window = candidate.window
    last = window[-1]
    a = _atr_value(atr, last.index)
    if a is None:
        return None

    confirm_indices = [
        int(pivot.confirm_index)
        for pivot in window
        if pivot.confirm_index is not None
    ]
    ready = (
        len(confirm_indices) == len(window)
        and all(pivot.confirmed for pivot in window)
        and max(confirm_indices, default=0) <= settled
    )
    max_confirm = max(confirm_indices) if ready else None

    break_index: int | None = None
    break_trigger: _Trigger | None = None
    for trigger in candidate.triggers:
        found = _find_break(
            trigger,
            last.index,
            close,
            settled,
            spec.max_breakout_bars,
        )
        if found is not None and (break_index is None or found < break_index):
            break_index = found
            break_trigger = trigger

    if ready and max_confirm is not None and break_index is not None and break_trigger is not None:
        status = PatternStatus.CONFIRMED
        reason: FormingReason | None = None
        confirmed_at = max(break_index, max_confirm)
        direction = break_trigger.direction
        strength = min(
            1.0,
            abs(float(close[break_index]) - break_trigger.line.value_at(break_index)) / a,
        )
        score = _clamp(0.8 * candidate.score + 0.2 * strength)
    else:
        if last.index < settled - spec.max_forming_age_bars:
            return None
        status = PatternStatus.FORMING
        reason = (
            FormingReason.UNCONFIRMED_VERTEX
            if not ready
            else FormingReason.NO_BREAKOUT
        )
        confirmed_at = None
        direction = candidate.direction
        score = _clamp(candidate.score)

    guide_end = max(last.index, confirmed_at if confirmed_at is not None else settled)
    guides = tuple(
        PatternGuide(
            role=guide.role,
            start_index=guide.start_index,
            start_price=guide.start_price,
            end_index=guide_end,
            end_price=guide.value_at(guide_end),
        )
        for guide in candidate.guides
    )
    return PatternMatch(
        id=f"{candidate.kind}-{window[0].index}-{last.index}",
        kind=candidate.kind,
        direction=direction,
        status=status,
        forming_reason=reason,
        score=score,
        start_index=window[0].index,
        end_index=last.index,
        confirmed_at_index=confirmed_at,
        points=candidate.points,
        guides=guides,
    )


def dedupe_patterns(
    matches: list[PatternMatch],
    spec: PatternSpec,
) -> list[PatternMatch]:
    """同类型按共享折点抑制；跨类型按包含关系保留主导结构。"""
    ordered = sorted(
        matches,
        key=lambda match: (match.score, match.end_index),
        reverse=True,
    )
    same_kind_kept: list[PatternMatch] = []
    seen: dict[PatternKind, list[set[int]]] = {}
    for match in ordered:
        indices = {point.index for point in match.points}
        same_kind = seen.setdefault(match.kind, [])
        if any(len(indices & previous) >= 2 for previous in same_kind):
            continue
        same_kind.append(indices)
        same_kind_kept.append(match)

    kept: list[PatternMatch] = []
    for candidate in sorted(
        same_kind_kept,
        key=lambda match: (
            -(match.end_index - match.start_index),
            -match.score,
            -match.end_index,
        ),
    ):
        drop = False
        index = 0
        while index < len(kept):
            existing = kept[index]
            if candidate.kind is existing.kind:
                index += 1
                continue
            relation = _containment(candidate, existing)
            if relation == 0:
                index += 1
                continue
            if relation > 0:
                large, small = existing, candidate
            else:
                large, small = candidate, existing
            if _prefer_small(small, large, spec):
                if large is existing:
                    kept.pop(index)
                    continue
                drop = True
                break
            if small is candidate:
                drop = True
                break
            kept.pop(index)
            continue
        if not drop:
            kept.append(candidate)
    return kept


def _containment(a: PatternMatch, b: PatternMatch) -> int:
    """1 = b 包含 a；-1 = a 包含 b；0 = 无严格包含。"""
    a_indices = {point.index for point in a.points}
    b_indices = {point.index for point in b.points}
    if a_indices < b_indices:
        return 1
    if b_indices < a_indices:
        return -1
    return 0


def _prefer_small(
    small: PatternMatch,
    large: PatternMatch,
    spec: PatternSpec,
) -> bool:
    """包含关系下是否保留较小窗口：确认优先，或分数显著更高。"""
    if small.status is PatternStatus.CONFIRMED and large.status is PatternStatus.FORMING:
        return True
    if small.status is PatternStatus.FORMING and large.status is PatternStatus.CONFIRMED:
        return False
    return small.score > large.score + spec.cross_kind_score_margin
