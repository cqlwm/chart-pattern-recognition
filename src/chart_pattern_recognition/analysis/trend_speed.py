"""趋势速度：最近一段已确认 zigzag 高低点的斜率与通道宽度变化。

只做图表结构量化，不产生交易信号、不写证据：

- 只使用 ``confirmed=True`` 且 ``confirm_index <= as_of_index`` 的折点。
- 从最近 ``min_pivots`` 个折点开始测量；若无法归入四类结构，再向历史扩展，
  最多使用 ``max_lookback`` 个折点。优先回答"当前这一段是什么结构"。
- 高点/低点分别对 ``log(price)`` 与 K 线下标做最小二乘回归，速度取
  ``(exp(slope) - 1) * 100``，单位为百分比/根；正数抬升，负数下降。
- 累计幅度使用窗口内首末同类折点的实际价格，不取拟合值。
- 通道宽度取两条拟合线在窗口首末的差值；负值为收敛，正值为扩散。

口径详见 `.memory/02-domain-model.md` 与 `.memory/03-coding-design.md`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import exp, expm1, isfinite, log

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "DEFAULT_TREND_SPEED_SPEC",
    "TrendShape",
    "TrendSpeed",
    "TrendSpeedSpec",
    "trend_speed",
]


class TrendShape(StrEnum):
    """高点与低点速度组合出的结构。"""

    UPTREND = "uptrend"
    DOWNTREND = "downtrend"
    CONVERGING = "converging"
    EXPANDING = "expanding"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class TrendSpeedSpec:
    """趋势速度参数；`trend-speed-v1` 之后不得原地调参。"""

    version: str = "trend-speed-v1"
    max_lookback: int = 12
    min_pivots: int = 6
    min_points_per_side: int = 2
    flat_speed_pct: float = 0.001

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.min_pivots < 4:
            raise ValueError("min_pivots 必须至少为 4")
        if self.max_lookback < self.min_pivots:
            raise ValueError("max_lookback 不能小于 min_pivots")
        if self.min_points_per_side < 2:
            raise ValueError("min_points_per_side 必须至少为 2")
        if self.flat_speed_pct < 0.0:
            raise ValueError("flat_speed_pct 不能为负")


DEFAULT_TREND_SPEED_SPEC = TrendSpeedSpec()


@dataclass(frozen=True, slots=True)
class TrendSpeed:
    """一段已确认高低点的速度事实。"""

    shape: TrendShape
    high_speed_pct: float
    low_speed_pct: float
    high_change_pct: float
    low_change_pct: float
    width_speed_pct: float | None
    width_change_pct: float | None
    high_r2: float | None
    low_r2: float | None
    high_count: int
    low_count: int
    start_index: int
    end_index: int
    upper_start: float
    upper_end: float
    lower_start: float
    lower_end: float

    @property
    def span_bars(self) -> int:
        """统计窗口覆盖的 K 线根数。"""
        return self.end_index - self.start_index


@dataclass(frozen=True, slots=True)
class _Fit:
    """log(price) 对 K 线下标的回归结果。"""

    slope: float
    intercept: float
    r2: float | None

    def value_at(self, index: int) -> float:
        return exp(self.intercept + self.slope * index)


def trend_speed(
    pivots: Sequence[ZigzagPivot],
    *,
    as_of_index: int | None = None,
    spec: TrendSpeedSpec = DEFAULT_TREND_SPEED_SPEC,
) -> TrendSpeed | None:
    """测量最近一段 zigzag 高低点的速度。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间升序的折点；未确认折点会被忽略。
    as_of_index : int, optional
        最后一根可知 K 线的下标；给出时只使用 ``confirm_index <= as_of_index``
        的折点，避免未来函数。
    spec : TrendSpeedSpec, optional
        窗口与走平阈值。

    Returns
    -------
    TrendSpeed | None
        有效折点不足、价格非正或无法拟合时返回 None。
    """
    visible = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and (as_of_index is None or pivot.confirm_index <= as_of_index)
    ]
    if len(visible) < spec.min_pivots:
        return None

    window = visible[-spec.max_lookback :]
    fallback: TrendSpeed | None = None
    for size in range(spec.min_pivots, len(window) + 1):
        measured = _measure(window[-size:], spec)
        if measured is None:
            continue
        if measured.shape is not TrendShape.MIXED:
            return measured
        fallback = measured
    return fallback


def _measure(
    window: Sequence[ZigzagPivot],
    spec: TrendSpeedSpec,
) -> TrendSpeed | None:
    highs = [pivot for pivot in window if pivot.kind is PivotKind.HIGH]
    lows = [pivot for pivot in window if pivot.kind is PivotKind.LOW]
    if (
        len(highs) < spec.min_points_per_side
        or len(lows) < spec.min_points_per_side
    ):
        return None
    if any(
        not isfinite(pivot.price) or pivot.price <= 0.0
        for pivot in window
    ):
        return None

    high_fit = _fit(highs)
    low_fit = _fit(lows)
    if high_fit is None or low_fit is None:
        return None

    high_speed = expm1(high_fit.slope) * 100.0
    low_speed = expm1(low_fit.slope) * 100.0
    start_index = window[0].index
    end_index = window[-1].index
    span = end_index - start_index
    if span <= 0:
        return None

    upper_start = high_fit.value_at(start_index)
    upper_end = high_fit.value_at(end_index)
    lower_start = low_fit.value_at(start_index)
    lower_end = low_fit.value_at(end_index)
    width_start = upper_start - lower_start
    width_end = upper_end - lower_end

    width_change: float | None = None
    width_speed: float | None = None
    if width_start > 0.0 and width_end > 0.0:
        width_change = (width_end / width_start - 1.0) * 100.0
        width_speed = ((width_end / width_start) ** (1.0 / span) - 1.0) * 100.0

    return TrendSpeed(
        shape=_classify(high_speed, low_speed, spec.flat_speed_pct),
        high_speed_pct=high_speed,
        low_speed_pct=low_speed,
        high_change_pct=(highs[-1].price / highs[0].price - 1.0) * 100.0,
        low_change_pct=(lows[-1].price / lows[0].price - 1.0) * 100.0,
        width_speed_pct=width_speed,
        width_change_pct=width_change,
        high_r2=high_fit.r2,
        low_r2=low_fit.r2,
        high_count=len(highs),
        low_count=len(lows),
        start_index=start_index,
        end_index=end_index,
        upper_start=upper_start,
        upper_end=upper_end,
        lower_start=lower_start,
        lower_end=lower_end,
    )


def _classify(high_speed: float, low_speed: float, flat: float) -> TrendShape:
    """按高低点速度符号判定结构；绝对值小于 flat 视为走平。"""
    if high_speed <= -flat and low_speed <= -flat:
        return TrendShape.DOWNTREND
    if high_speed >= flat and low_speed >= flat:
        return TrendShape.UPTREND
    if high_speed <= -flat and low_speed >= flat:
        return TrendShape.CONVERGING
    if high_speed >= flat and low_speed <= -flat:
        return TrendShape.EXPANDING
    return TrendShape.MIXED


def _fit(points: Sequence[ZigzagPivot]) -> _Fit | None:
    count = len(points)
    if count < 2:
        return None
    xs = [float(pivot.index) for pivot in points]
    ys = [log(float(pivot.price)) for pivot in points]
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx <= 0.0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    ss_res = sum(
        (y - (intercept + slope * x)) ** 2
        for x, y in zip(xs, ys, strict=True)
    )
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r2 = None if ss_tot <= 0.0 else 1.0 - ss_res / ss_tot
    return _Fit(slope=slope, intercept=intercept, r2=r2)
