"""市场结构框架 v1（MSF）：原始笔、三笔结构、重叠区与结构突破。

口径见 `.memory/34-market-structure-framework.md`（`msf-v1.1`）：

- **原始笔**：相邻两个 Zigzag 折点之间的价格段，不做最小腿长过滤或合并；
  与 L3.5 的量化腿 `legs.py` 不是同一个对象。
- **可知时点**：笔的 `known_at` = 终点折点 `confirm_index`；三笔结构的 `known_at`
  = 末折点 `confirm_index`。末笔/末结构为 `provisional`，不参与突破扫描。
- **三笔结构**：复用 `structure_stats.classify_window` 的四折点分类，不重写；
  本模块只补方向、结构高低、重叠区与状态。
- **重叠区**：三条笔价格区间的交集 `[max(下沿), min(上沿)]`，严格 `max < min`；
  `overlap_ratio = 宽度 / 结构高度`，用来区分趋势（窄重叠）与盘整（宽重叠）。
- **结构突破**：收盘越过结构上/下沿；顺形状趋势为 `BOS`，逆形状趋势为 `CHoCH`，
  收敛/扩散（无趋势）按 `structure_breakout` 的约定记为 `BOS`。形状趋势在本模块
  记作 `Structure.bias`：RISING=+1、FALLING=-1、CONVERGING/EXPANDING=0；它与
  第一笔方向 `direction` 不是一回事。
  每个结构只产生首个突破，之后消费；扫描在下一个不重叠结构可知时过期。
  重叠的滚动窗口按“起点不早于上一个保留窗口的终点折点”去重，避免同一段行情
  被多个嵌套结构重复计数。
- 收盘突破，影线不算；`buffer_atr` 要求越过边界至少该 ATR 倍数。

级别代理：笔幅度 `amplitude_atr` 按 `<4 / 4–6 / 6–9 / 9–14 / >=14` 分层，
与 `structure_health`、`fib_retrace_report` 的分层一致；不做缠论递归级别。

本模块只产出结构事实与事后标签，不产生交易信号、不计算收益。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind, ZigzagPivot
from .labels import PivotLabel, pivot_label
from .structure_events import StructureEventKind
from .structure_stats import StructureWindow, WindowShape, classify_window

__all__ = [
    "DEFAULT_MARKET_STRUCTURE_SPEC",
    "MARKET_STRUCTURE_VERSION",
    "FactStatus",
    "Leg",
    "LegDegree",
    "MarketStructureSpec",
    "Overlap",
    "Structure",
    "StructureBreak",
    "build_raw_legs",
    "build_structures",
    "detect_structure_breakouts",
    "leg_degree",
]

MARKET_STRUCTURE_VERSION = "market-structure-v1"

_DEGREE_EDGES: tuple[float, ...] = (4.0, 6.0, 9.0, 14.0)


class FactStatus(StrEnum):
    """结构事实的确认状态。"""

    CONFIRMED = "confirmed"
    PROVISIONAL = "provisional"


class LegDegree(StrEnum):
    """笔幅度分层，作为级别的代理。"""

    MINOR = "minor"
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"
    MAJOR = "major"


@dataclass(frozen=True, slots=True)
class MarketStructureSpec:
    """MSF 参数；`market-structure-v1` 之后不得原地调参。"""

    version: str = MARKET_STRUCTURE_VERSION
    epsilon_atr: float = 0.1
    buffer_atr: float = 0.0
    reclaim_bars: int = 3

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.epsilon_atr < 0.0:
            raise ValueError(f"epsilon_atr 不能为负，实际 {self.epsilon_atr}")
        if self.buffer_atr < 0.0:
            raise ValueError(f"buffer_atr 不能为负，实际 {self.buffer_atr}")
        if self.reclaim_bars < 1:
            raise ValueError(f"reclaim_bars 必须 >= 1，实际 {self.reclaim_bars}")


DEFAULT_MARKET_STRUCTURE_SPEC = MarketStructureSpec()


@dataclass(frozen=True, slots=True)
class Leg:
    """相邻两个 Zigzag 折点之间的原始笔。

    Attributes
    ----------
    start_pivot / end_pivot : ZigzagPivot
        起止折点；`start_pivot.index < end_pivot.index`。
    direction : int
        `+1` 终点为 HIGH（上升笔），`-1` 终点为 LOW（下降笔）。
    known_at : int | None
        终点折点的 `confirm_index`；未确认时为 None。
    amplitude_price / amplitude_atr : float / float | None
        幅度：价格差，以及 `幅度 / ATR[known_at]`；未确认或 ATR 无效时为 None。
    bars : int
        起止极值根之间的根数。
    slope_atr_per_bar : float | None
        幅度 / 根数；未确认时为 None。
    end_label : PivotLabel
        终点折点相对**前一个同类**折点的标签；无前值或未确认时为 NA。
    status : FactStatus
        终点折点确认后为 `confirmed`。
    degree : LegDegree | None
        笔幅度分层；幅度不可归一化时为 None。
    """

    start_pivot: ZigzagPivot
    end_pivot: ZigzagPivot
    direction: int
    known_at: int | None
    amplitude_price: float
    amplitude_atr: float | None
    bars: int
    slope_atr_per_bar: float | None
    end_label: PivotLabel
    status: FactStatus
    degree: LegDegree | None

    @property
    def start_index(self) -> int:
        """笔起点的极值根。"""
        return self.start_pivot.index

    @property
    def end_index(self) -> int:
        """笔终点的极值根。"""
        return self.end_pivot.index


@dataclass(frozen=True, slots=True)
class Overlap:
    """三笔的共同价格区（中枢候选）。"""

    low: float
    high: float
    width: float
    width_atr: float | None
    ratio: float


@dataclass(frozen=True, slots=True)
class Structure:
    """三笔结构事实：`StructureWindow` 加派生字段，不复刻分类逻辑。"""

    window: StructureWindow
    legs: tuple[Leg, Leg, Leg]
    direction: int
    structure_high: float
    structure_low: float
    overlap: Overlap | None
    known_at: int | None
    status: FactStatus

    @property
    def shape(self) -> WindowShape:
        """四类窗口形状。"""
        return self.window.shape

    @property
    def bias(self) -> int:
        """形状趋势：RISING=+1、FALLING=-1、收敛/扩散=0。

        与 `direction`（第一笔方向）不是同一个概念：U-D-U 可以是上升趋势，也可以是
        下降或收敛；BOS/CHoCH 按本属性判定。
        """
        if self.shape is WindowShape.RISING:
            return 1
        if self.shape is WindowShape.FALLING:
            return -1
        return 0

    @property
    def start_index(self) -> int:
        """窗口首折点的极值根。"""
        return self.window.pivots[0].index

    @property
    def end_index(self) -> int:
        """窗口末折点的极值根。"""
        return self.window.pivots[3].index


@dataclass(frozen=True, slots=True)
class StructureBreak:
    """三笔结构边界的首次收盘突破。

    Attributes
    ----------
    structure : Structure
        被突破的结构。
    kind : StructureEventKind
        顺形状趋势 `bias` 为 `BOS`，逆形状趋势为 `CHoCH`；无趋势记 `BOS`。
    direction : int
        `+1` 上破结构高，`-1` 下破结构低。
    index / close : int / float
        突破根与收盘价。
    level_price / level_kind : float / PivotKind
        被破边界与类型（HIGH / LOW）。
    break_distance_atr : float
        收盘越过边界的距离 / ATR。
    bars_since_known : int
        突破根距离结构 `known_at` 的根数。
    reclaim_within_bars : bool | None
        事后标签：突破后 `reclaim_bars` 根内收盘是否回到边界内；样本不足为 None。
    """

    structure: Structure
    kind: StructureEventKind
    direction: int
    index: int
    close: float
    level_price: float
    level_kind: PivotKind
    break_distance_atr: float
    bars_since_known: int
    reclaim_within_bars: bool | None


def leg_degree(amplitude_atr: float | None) -> LegDegree | None:
    """按笔幅度返回级别代理；None 原样返回。

    Raises
    ------
    ValueError
        `amplitude_atr` 为负。
    """
    if amplitude_atr is None:
        return None
    if amplitude_atr < 0.0:
        raise ValueError(f"amplitude_atr 不能为负，实际 {amplitude_atr}")
    if amplitude_atr < _DEGREE_EDGES[0]:
        return LegDegree.MINOR
    if amplitude_atr < _DEGREE_EDGES[1]:
        return LegDegree.SMALL
    if amplitude_atr < _DEGREE_EDGES[2]:
        return LegDegree.MEDIUM
    if amplitude_atr < _DEGREE_EDGES[3]:
        return LegDegree.LARGE
    return LegDegree.MAJOR


def build_raw_legs(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    spec: MarketStructureSpec = DEFAULT_MARKET_STRUCTURE_SPEC,
) -> tuple[Leg, ...]:
    """把严格交替的折点序列转换成原始笔。

    Raises
    ------
    ValueError
        `atr` 不是一维、折点不在 ATR 范围内、索引非严格递增、
        折点类型不交替，或确认状态与 `confirm_index` 不一致。
    """
    atr_arr = _as_series(atr, "atr")
    _validate_pivots(pivots, atr_arr.shape[0])

    legs: list[Leg] = []
    for position in range(1, len(pivots)):
        start = pivots[position - 1]
        end = pivots[position]
        status = (
            FactStatus.CONFIRMED
            if end.confirmed and end.confirm_index is not None
            else FactStatus.PROVISIONAL
        )
        known_at = end.confirm_index if status is FactStatus.CONFIRMED else None
        amplitude_price = abs(end.price - start.price)
        amplitude_atr = None
        if known_at is not None:
            atr_value = _atr_value(atr_arr, known_at)
            if atr_value is not None:
                amplitude_atr = amplitude_price / atr_value
        bars = end.index - start.index
        legs.append(
            Leg(
                start_pivot=start,
                end_pivot=end,
                direction=1 if end.kind is PivotKind.HIGH else -1,
                known_at=known_at,
                amplitude_price=amplitude_price,
                amplitude_atr=amplitude_atr,
                bars=bars,
                slope_atr_per_bar=(
                    None if amplitude_atr is None else amplitude_atr / bars
                ),
                end_label=_leg_label(
                    pivots, position, atr_arr, known_at, spec.epsilon_atr
                ),
                status=status,
                degree=leg_degree(amplitude_atr),
            )
        )
    return tuple(legs)


def build_structures(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    spec: MarketStructureSpec = DEFAULT_MARKET_STRUCTURE_SPEC,
) -> tuple[Structure, ...]:
    """扫描全部滚动三笔窗口，返回结构事实（含 provisional 末窗口）。"""
    legs = build_raw_legs(pivots, atr, spec=spec)
    if len(pivots) < 4:
        return ()

    atr_arr = _as_series(atr, "atr")
    structures: list[Structure] = []
    for start in range(len(pivots) - 3):
        window = classify_window(pivots[start : start + 4])
        if window is None:
            continue
        known_at = (
            window.pivots[3].confirm_index
            if window.pivots[3].confirmed
            else None
        )
        structure_high = max(window.high_first, window.high_second)
        structure_low = min(window.low_first, window.low_second)
        window_legs = (
            legs[start],
            legs[start + 1],
            legs[start + 2],
        )
        structures.append(
            Structure(
                window=window,
                legs=window_legs,
                direction=1 if window.pivots[0].kind is PivotKind.LOW else -1,
                structure_high=structure_high,
                structure_low=structure_low,
                overlap=_overlap(
                    window_legs,
                    structure_high,
                    structure_low,
                    None if known_at is None else _atr_value(atr_arr, known_at),
                ),
                known_at=known_at,
                status=(
                    FactStatus.CONFIRMED
                    if known_at is not None
                    else FactStatus.PROVISIONAL
                ),
            )
        )
    return tuple(structures)


def detect_structure_breakouts(
    structures: Sequence[Structure],
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: MarketStructureSpec = DEFAULT_MARKET_STRUCTURE_SPEC,
) -> tuple[StructureBreak, ...]:
    """扫描每个已确认结构的首个边界收盘突破。

    只保留起点不早于上一个保留窗口终点折点的结构，保证同一段行情不被嵌套窗口
    重复计数；每个结构的有效期到下一个保留结构的 `known_at`（不含）。

    Raises
    ------
    ValueError
        `close` / `atr` 不是一维，或长度不一致。
    """
    close_arr = _as_series(close, "close")
    atr_arr = _as_series(atr, "atr")
    if close_arr.shape[0] != atr_arr.shape[0]:
        raise ValueError("atr 长度必须与 close 一致")
    size = close_arr.shape[0]
    if size == 0:
        return ()

    candidates: list[tuple[int, Structure]] = []
    for structure in structures:
        if structure.status is not FactStatus.CONFIRMED:
            continue
        known_at = structure.known_at
        if known_at is None or not 0 <= known_at < size:
            continue
        candidates.append((known_at, structure))
    candidates.sort(key=lambda item: (item[0], item[1].start_index))

    kept: list[tuple[int, Structure]] = []
    last_end: int | None = None
    for known_at, structure in candidates:
        if last_end is not None and structure.start_index < last_end:
            continue
        kept.append((known_at, structure))
        last_end = structure.end_index

    events: list[StructureBreak] = []
    for position, (known_at, structure) in enumerate(kept):
        scan_end = (
            kept[position + 1][0] if position + 1 < len(kept) else size
        )
        for index in range(known_at, scan_end):
            atr_value = _atr_value(atr_arr, index)
            if atr_value is None:
                continue
            value = float(close_arr[index])
            if not isfinite(value):
                continue
            threshold = spec.buffer_atr * atr_value
            if value - structure.structure_high > threshold:
                direction = 1
                level_price = structure.structure_high
                level_kind = PivotKind.HIGH
                margin = value - structure.structure_high
            elif structure.structure_low - value > threshold:
                direction = -1
                level_price = structure.structure_low
                level_kind = PivotKind.LOW
                margin = structure.structure_low - value
            else:
                continue
            events.append(
                StructureBreak(
                    structure=structure,
                    kind=_break_kind(direction, structure.bias),
                    direction=direction,
                    index=index,
                    close=value,
                    level_price=level_price,
                    level_kind=level_kind,
                    break_distance_atr=margin / atr_value,
                    bars_since_known=index - known_at,
                    reclaim_within_bars=_reclaim(
                        close_arr,
                        index,
                        level_price,
                        direction,
                        spec.reclaim_bars,
                    ),
                )
            )
            break
    return tuple(events)


def _validate_pivots(
    pivots: Sequence[ZigzagPivot],
    size: int,
) -> None:
    for position, pivot in enumerate(pivots):
        if not 0 <= pivot.index < size:
            raise ValueError(f"折点 index 越界：{pivot.index}，atr 长度 {size}")
        if pivot.confirmed:
            if pivot.confirm_index is None:
                raise ValueError(
                    f"已确认折点缺少 confirm_index：index={pivot.index}"
                )
            if not pivot.index <= pivot.confirm_index < size:
                raise ValueError(
                    f"折点 confirm_index 越界：{pivot.confirm_index}，"
                    f"atr 长度 {size}"
                )
        elif pivot.confirm_index is not None:
            raise ValueError(
                f"未确认折点不应带 confirm_index：index={pivot.index}"
            )
        if position == 0:
            continue
        previous = pivots[position - 1]
        if pivot.index <= previous.index:
            raise ValueError(
                f"折点 index 必须严格递增：{previous.index} → {pivot.index}"
            )
        if pivot.kind is previous.kind:
            raise ValueError(
                "折点类型必须交替："
                f"index={previous.index} 与 {pivot.index} 同为 {pivot.kind.name}"
            )


def _leg_label(
    pivots: Sequence[ZigzagPivot],
    position: int,
    atr: NDArray[np.float64],
    known_at: int | None,
    epsilon_atr: float,
) -> PivotLabel:
    if position < 2 or known_at is None:
        return PivotLabel.NA
    atr_value = _atr_value(atr, known_at)
    if atr_value is None:
        return PivotLabel.NA
    end = pivots[position]
    kind_name: Literal["high", "low"] = (
        "high" if end.kind is PivotKind.HIGH else "low"
    )
    return pivot_label(
        end.price,
        pivots[position - 2].price,
        atr_value,
        kind_name,
        epsilon_atr,
    )


def _overlap(
    legs: tuple[Leg, Leg, Leg],
    structure_high: float,
    structure_low: float,
    atr_value: float | None,
) -> Overlap | None:
    lower = max(
        min(leg.start_pivot.price, leg.end_pivot.price) for leg in legs
    )
    upper = min(
        max(leg.start_pivot.price, leg.end_pivot.price) for leg in legs
    )
    height = structure_high - structure_low
    if lower >= upper or height <= 0.0:
        return None
    width = upper - lower
    return Overlap(
        low=lower,
        high=upper,
        width=width,
        width_atr=None if atr_value is None else width / atr_value,
        ratio=width / height,
    )


def _break_kind(direction: int, bias: int) -> StructureEventKind:
    if bias == 0 or direction == bias:
        return StructureEventKind.BOS
    return StructureEventKind.CHOCH


def _reclaim(
    close: NDArray[np.float64],
    index: int,
    level: float,
    direction: int,
    bars: int,
) -> bool | None:
    if index + bars >= close.shape[0]:
        return None
    window = close[index + 1 : index + 1 + bars]
    if direction > 0:
        return bool(np.any(window < level))
    return bool(np.any(window > level))


def _atr_value(atr: NDArray[np.float64], index: int) -> float | None:
    value = float(atr[index])
    return value if isfinite(value) and value > 0.0 else None


def _as_series(values: ArrayLike, name: str) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须一维，实际 {array.ndim} 维")
    return array
