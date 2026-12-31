"""实验性分型线段原型（不接入 API / 策略）。

规则（用户提案）：
- 下降笔特征序列只找顶分型；上升笔特征序列只找底分型。
- 顶/底分型按时间排序；连续同类分型取最低的底、最高的顶（同价取较晚）。
- 顶底交替连接成线段。

注意：本模块不做前三笔重叠、奇数笔、三笔破坏校验与缺口确认，
只用于与正式 `build_segments` 做边界对比，不能替换正式线段口径。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise

from .model import Bi, BiDirection
from .segment import (
    FeatureElement,
    fractal_end_bi,
    is_feature_fractal,
    merge_feature_elements,
)

__all__ = [
    "FractalKind",
    "FractalPoint",
    "FractalSegment",
    "build_fractal_segments",
    "select_extreme_points",
]


class FractalKind(StrEnum):
    TOP = "top"
    BOTTOM = "bottom"


@dataclass(frozen=True, slots=True)
class FractalPoint:
    index: int
    price: float
    kind: FractalKind


@dataclass(frozen=True, slots=True)
class FractalSegment:
    start_index: int
    start_price: float
    end_index: int
    end_price: float
    direction: BiDirection
    start_kind: FractalKind
    end_kind: FractalKind


def build_fractal_segments(bis: Sequence[Bi]) -> tuple[FractalSegment, ...]:
    """按「特征序列分型 + 顶底交替」构造实验性线段。"""
    points = select_extreme_points(_collect_fractal_points(bis))
    segments: list[FractalSegment] = []
    for start, end in pairwise(points):
        direction = (
            BiDirection.UP
            if start.kind is FractalKind.BOTTOM
            else BiDirection.DOWN
        )
        segments.append(
            FractalSegment(
                start_index=start.index,
                start_price=start.price,
                end_index=end.index,
                end_price=end.price,
                direction=direction,
                start_kind=start.kind,
                end_kind=end.kind,
            )
        )
    return tuple(segments)


def _collect_fractal_points(bis: Sequence[Bi]) -> list[FractalPoint]:
    points = _top_points(bis) + _bottom_points(bis)
    points.sort(key=lambda point: point.index)
    unique: list[FractalPoint] = []
    for point in points:
        if unique and unique[-1].index == point.index:
            unique[-1] = point
            continue
        unique.append(point)
    return unique


def _top_points(bis: Sequence[Bi]) -> list[FractalPoint]:
    elements = _elements(bis, BiDirection.DOWN)
    merged = merge_feature_elements(elements, BiDirection.UP)
    points: list[FractalPoint] = []
    for index in range(1, len(merged) - 1):
        if not is_feature_fractal(merged, index, BiDirection.UP):
            continue
        end_bi = fractal_end_bi(bis, merged[index], BiDirection.UP)
        bi = bis[end_bi]
        points.append(FractalPoint(bi.end_index, bi.end_price, FractalKind.TOP))
    return points


def _bottom_points(bis: Sequence[Bi]) -> list[FractalPoint]:
    elements = _elements(bis, BiDirection.UP)
    merged = merge_feature_elements(elements, BiDirection.DOWN)
    points: list[FractalPoint] = []
    for index in range(1, len(merged) - 1):
        if not is_feature_fractal(merged, index, BiDirection.DOWN):
            continue
        end_bi = fractal_end_bi(bis, merged[index], BiDirection.DOWN)
        bi = bis[end_bi]
        points.append(FractalPoint(bi.end_index, bi.end_price, FractalKind.BOTTOM))
    return points


def _elements(
    bis: Sequence[Bi], direction: BiDirection
) -> list[FeatureElement]:
    elements: list[FeatureElement] = []
    for index, bi in enumerate(bis):
        if bi.direction is not direction:
            continue
        elements.append(
            FeatureElement(
                high=max(bi.start_price, bi.end_price),
                low=min(bi.start_price, bi.end_price),
                first_bi=index,
                last_bi=index,
            )
        )
    return elements


def select_extreme_points(
    points: Sequence[FractalPoint],
) -> list[FractalPoint]:
    """连续同类分型只保留最低的底 / 最高的顶；同价取较晚。"""
    kept: list[FractalPoint] = []
    for point in points:
        last = kept[-1] if kept else None
        if last is None or last.kind is not point.kind:
            kept.append(point)
            continue
        if point.kind is FractalKind.BOTTOM:
            if point.price <= last.price:
                kept[-1] = point
            continue
        if point.price >= last.price:
            kept[-1] = point
    return kept
