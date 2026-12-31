"""结构图谱：把已确认 Zigzag 折点窗口编码为 token 序列，并测量未来 N 笔方向。

口径（`structure-atlas-v1`）：

- 窗口 = 连续 `L` 条腿（`L ∈ leg_counts`），终点折点为锚点；锚点的
  `confirm_index` 是结构可知时点，不是极值 `index`。
- 每条腿编码为 `标签:幅度桶`：标签按 ATR(8) 与前一个同类已确认折点计算
  （HH/HL/LH/LL/EQH/EQL/NA）；幅度 = `|end-start| / ATR[end_index]`，
  桶边界默认 `<2 / 2-4 / 4-8 / >=8`。
- 未来 N 笔从锚点之后的下一个折点起算，终点取第 N 个未来折点的价格；
  `net_atr = (end_price - close[confirm_index]) / ATR[confirm_index]`；
  `up = net_atr > 0`。未来折点不足或未确认时记 `observed=False`，不进分母。
- 只做结构事实与统计输入，不计算收益、不产生交易信号。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind, ZigzagPivot
from .labels import PivotLabel, pivot_label

__all__ = [
    "DEFAULT_ATLAS_SPEC",
    "AtlasForward",
    "AtlasScan",
    "AtlasSpec",
    "AtlasWindow",
    "StructureToken",
    "amplitude_bucket",
    "build_atlas_windows",
    "measure_atlas_forward",
]


@dataclass(frozen=True, slots=True)
class AtlasSpec:
    """图谱参数；`structure-atlas-v1` 之后不得原地调参。"""

    version: str = "structure-atlas-v1"
    leg_counts: tuple[int, ...] = (3, 4, 5, 6)
    horizons: tuple[int, ...] = (3, 5, 7, 9)
    amplitude_edges: tuple[float, ...] = (2.0, 4.0, 8.0)
    label_epsilon_atr: float = 0.1

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not self.leg_counts:
            raise ValueError("leg_counts 不能为空")
        if any(count < 1 for count in self.leg_counts):
            raise ValueError("leg_counts 必须 >= 1")
        if tuple(sorted(set(self.leg_counts))) != self.leg_counts:
            raise ValueError("leg_counts 必须严格递增且不重复")
        if not self.horizons:
            raise ValueError("horizons 不能为空")
        if any(horizon < 1 for horizon in self.horizons):
            raise ValueError("horizons 必须 >= 1")
        if tuple(sorted(set(self.horizons))) != self.horizons:
            raise ValueError("horizons 必须严格递增且不重复")
        if not self.amplitude_edges:
            raise ValueError("amplitude_edges 不能为空")
        if any(edge <= 0.0 for edge in self.amplitude_edges):
            raise ValueError("amplitude_edges 必须为正")
        if tuple(sorted(set(self.amplitude_edges))) != self.amplitude_edges:
            raise ValueError("amplitude_edges 必须严格递增且不重复")
        if self.label_epsilon_atr < 0.0:
            raise ValueError("label_epsilon_atr 不能为负")


DEFAULT_ATLAS_SPEC = AtlasSpec()


@dataclass(frozen=True, slots=True)
class StructureToken:
    """一条腿的离散编码。"""

    label: PivotLabel
    amplitude_bucket: str
    amplitude_atr: float


@dataclass(frozen=True, slots=True)
class AtlasWindow:
    """一个已确认的 L 腿窗口。"""

    symbol: str
    interval: str
    leg_count: int
    anchor_kind: PivotKind
    anchor_position: int
    confirm_index: int
    pattern: str
    tokens: tuple[StructureToken, ...]
    pivots: tuple[ZigzagPivot, ...]


@dataclass(frozen=True, slots=True)
class AtlasForward:
    """未来 N 笔的结构结果；未观测时 up/net 为空。"""

    horizon: int
    observed: bool
    up: bool | None
    net_atr: float | None
    end_index: int | None
    end_confirm_index: int | None


@dataclass(frozen=True, slots=True)
class AtlasScan:
    """一个品种 × 周期的图谱扫描结果。"""

    visible_pivots: tuple[ZigzagPivot, ...]
    labels: tuple[PivotLabel, ...]
    windows: tuple[AtlasWindow, ...]
    spec: AtlasSpec


def amplitude_bucket(
    amplitude_atr: float,
    edges: tuple[float, ...] = DEFAULT_ATLAS_SPEC.amplitude_edges,
) -> str:
    """把 ATR 归一化幅度映射到左闭右开桶。"""
    if not isfinite(amplitude_atr):
        return "NA"
    lower_label: str | None = None
    for edge in edges:
        if amplitude_atr < edge:
            if lower_label is None:
                return f"<{_num(edge)}"
            return f"{lower_label}-{_num(edge)}"
        lower_label = _num(edge)
    return f">={lower_label}"


def build_atlas_windows(
    symbol: str,
    interval: str,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    settled_index: int,
    spec: AtlasSpec = DEFAULT_ATLAS_SPEC,
) -> AtlasScan:
    """构造全部已确认的 L 腿窗口。

    Raises
    ------
    ValueError
        折点 `index` 不严格递增，或 `kind` 不严格交替。
    """
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    visible = tuple(
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= settled_index
    )
    _validate_pivots(visible)
    if visible:
        highest_index = max(pivot.index for pivot in visible)
        if highest_index >= atr_arr.shape[0]:
            raise ValueError("ATR 长度不足以覆盖折点 index")
    labels = _labels(visible, atr_arr, spec.label_epsilon_atr)
    if len(visible) <= min(spec.leg_counts):
        return AtlasScan(visible, labels, (), spec)

    windows: list[AtlasWindow] = []
    for anchor_position in range(len(visible)):
        anchor = visible[anchor_position]
        confirm_index = anchor.confirm_index
        if confirm_index is None:
            continue
        for leg_count in spec.leg_counts:
            start = anchor_position - leg_count
            if start < 0:
                continue
            window_pivots = visible[start : anchor_position + 1]
            tokens = _tokens(
                window_pivots,
                labels,
                start,
                atr_arr,
                spec.amplitude_edges,
            )
            if tokens is None:
                continue
            pattern = "|".join(
                f"{token.label.value}:{token.amplitude_bucket}"
                for token in tokens
            )
            windows.append(
                AtlasWindow(
                    symbol=symbol,
                    interval=interval,
                    leg_count=leg_count,
                    anchor_kind=anchor.kind,
                    anchor_position=anchor_position,
                    confirm_index=confirm_index,
                    pattern=pattern,
                    tokens=tokens,
                    pivots=window_pivots,
                )
            )
    return AtlasScan(visible, labels, tuple(windows), spec)


def measure_atlas_forward(
    scan: AtlasScan,
    window: AtlasWindow,
    close: ArrayLike,
    atr: ArrayLike,
) -> tuple[AtlasForward, ...]:
    """测量窗口锚点之后的 N 笔结构结果。"""
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    if window.anchor_position >= len(scan.visible_pivots):
        raise ValueError("窗口锚点位置越界")
    if window.confirm_index < 0 or window.confirm_index >= close_arr.shape[0]:
        raise ValueError("锚点 confirm_index 越界")
    if window.confirm_index >= atr_arr.shape[0]:
        raise ValueError("ATR 长度不足以覆盖锚点 confirm_index")
    anchor_close = float(close_arr[window.confirm_index])
    scale = float(atr_arr[window.confirm_index])
    outcomes: list[AtlasForward] = []
    for horizon in scan.spec.horizons:
        future = scan.visible_pivots[
            window.anchor_position + 1 : window.anchor_position + 1 + horizon
        ]
        if len(future) < horizon:
            outcomes.append(
                AtlasForward(
                    horizon=horizon,
                    observed=False,
                    up=None,
                    net_atr=None,
                    end_index=None,
                    end_confirm_index=None,
                )
            )
            continue
        end = future[-1]
        if not isfinite(scale) or scale <= 0.0 or not isfinite(anchor_close):
            outcomes.append(
                AtlasForward(
                    horizon=horizon,
                    observed=False,
                    up=None,
                    net_atr=None,
                    end_index=end.index,
                    end_confirm_index=end.confirm_index,
                )
            )
            continue
        net_atr = (end.price - anchor_close) / scale
        outcomes.append(
            AtlasForward(
                horizon=horizon,
                observed=True,
                up=net_atr > 0.0,
                net_atr=net_atr,
                end_index=end.index,
                end_confirm_index=end.confirm_index,
            )
        )
    return tuple(outcomes)


def _tokens(
    window_pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    start: int,
    atr: np.ndarray,
    edges: tuple[float, ...],
) -> tuple[StructureToken, ...] | None:
    tokens: list[StructureToken] = []
    for offset in range(1, len(window_pivots)):
        end = window_pivots[offset]
        start_pivot = window_pivots[offset - 1]
        scale = float(atr[end.index])
        if not isfinite(scale) or scale <= 0.0:
            return None
        label = labels[start + offset]
        if label is PivotLabel.NA:
            return None
        amplitude_atr = abs(end.price - start_pivot.price) / scale
        tokens.append(
            StructureToken(
                label=label,
                amplitude_bucket=amplitude_bucket(amplitude_atr, edges),
                amplitude_atr=amplitude_atr,
            )
        )
    return tuple(tokens)


def _labels(
    pivots: Sequence[ZigzagPivot],
    atr: np.ndarray,
    epsilon_atr: float,
) -> tuple[PivotLabel, ...]:
    labels: list[PivotLabel] = []
    previous_high: ZigzagPivot | None = None
    previous_low: ZigzagPivot | None = None
    for pivot in pivots:
        if pivot.kind is PivotKind.HIGH:
            label = (
                pivot_label(
                    pivot.price,
                    previous_high.price,
                    float(atr[pivot.index]),
                    "high",
                    epsilon_atr,
                )
                if previous_high is not None
                else PivotLabel.NA
            )
            previous_high = pivot
        else:
            label = (
                pivot_label(
                    pivot.price,
                    previous_low.price,
                    float(atr[pivot.index]),
                    "low",
                    epsilon_atr,
                )
                if previous_low is not None
                else PivotLabel.NA
            )
            previous_low = pivot
        labels.append(label)
    return tuple(labels)


def _validate_pivots(pivots: Sequence[ZigzagPivot]) -> None:
    for index in range(len(pivots) - 1):
        if pivots[index + 1].index <= pivots[index].index:
            raise ValueError("折点 index 必须严格递增")
        if pivots[index + 1].kind is pivots[index].kind:
            raise ValueError("折点 kind 必须严格交替")


def _num(value: float) -> str:
    return f"{value:g}"
