"""SHI v2 转移表：笔幅度层 × 比例桶 × 后续同向笔的破位率（结构事实层）。

口径见 `.memory/33-indicator-structure-health.md` 第六、七节：

- 格 = 方向 × 笔幅度层 × 比例桶 × 后续第 k 根同向笔。
- 分母 = 该格中第 k 根同向笔已观测的样本数；分子 = 其中逐根刺破 `base_end` 的样本数。
- 笔幅度 = `|base_start - base_end| / ATR[confirm_index]`，与 v1 的 L2 门槛同一分母。
- 比例桶固定为 L1 阈值 0.5 / 0.786 / 1.0；建表后不得回调（预注册第八节）。
- 表只给条件概率与 Wilson 区间；样本低于 `min_trials` 时拒绝出概率。
- 相邻事件共享腿、样本重叠；本模块不做显著性判断，校准在 evaluation 侧。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import cast

import numpy as np
from numpy.typing import ArrayLike

from .fib_retrace_stats import FibRetraceEvent

__all__ = [
    "DEFAULT_TRANSITION_SPEC",
    "TransitionCell",
    "TransitionSpec",
    "TransitionTable",
    "build_transition_table",
    "survival_probability",
    "table_from_dict",
    "table_to_dict",
    "wilson_interval",
]


def _fmt(value: float) -> str:
    return f"{value:g}" if math.isfinite(value) else "inf"


def _check_edges(edges: tuple[float, ...], name: str) -> None:
    if not edges:
        raise ValueError(f"{name} 不能为空")
    if any(not math.isfinite(edge) for edge in edges):
        raise ValueError(f"{name} 必须全部有限")
    if tuple(sorted(set(edges))) != edges:
        raise ValueError(f"{name} 必须严格递增且不重复")


@dataclass(frozen=True, slots=True)
class TransitionSpec:
    """转移表参数；建表后冻结。"""

    version: str = "shi-transition-v2"
    amplitude_edges: tuple[float, ...] = (4.0, 9.0, 14.0)
    ratio_edges: tuple[float, ...] = (0.5, 0.786, 1.0)
    horizons: tuple[int, ...] = (1, 2, 3)
    min_trials: int = 20

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        _check_edges(self.amplitude_edges, "amplitude_edges")
        _check_edges(self.ratio_edges, "ratio_edges")
        if not self.horizons:
            raise ValueError("horizons 不能为空")
        if self.horizons != tuple(range(1, len(self.horizons) + 1)):
            raise ValueError("horizons 必须是从 1 开始的连续整数")
        if self.min_trials < 1:
            raise ValueError("min_trials 必须 >= 1")


DEFAULT_TRANSITION_SPEC = TransitionSpec()


def _interval_bins(
    edges: tuple[float, ...],
    *,
    lower: float,
) -> tuple[tuple[float, float], ...]:
    """把升序边界展开成左闭右开区间；首尾用 `lower` / `inf` 兜底。"""
    bins: list[tuple[float, float]] = [(lower, edges[0])]
    bins.extend(pairwise(edges))
    bins.append((edges[-1], math.inf))
    return tuple(bins)


def _labels(
    bins: tuple[tuple[float, float], ...],
    suffix: str,
) -> tuple[str, ...]:
    labels: list[str] = []
    for index, (lower, upper) in enumerate(bins):
        if index == 0:
            labels.append(f"<{_fmt(upper)}{suffix}")
        elif math.isinf(upper):
            labels.append(f">={_fmt(lower)}{suffix}")
        else:
            labels.append(f"{_fmt(lower)}~{_fmt(upper)}{suffix}")
    return tuple(labels)


def _bin_index(
    value: float,
    bins: tuple[tuple[float, float], ...],
) -> int | None:
    if not math.isfinite(value):
        return None
    for index, (lower, upper) in enumerate(bins):
        if lower <= value < upper:
            return index
    return None


def wilson_interval(
    successes: int,
    trials: int,
    *,
    z: float = 1.96,
) -> tuple[float, float]:
    """Wilson 得分区间；`trials` 为 0 时返回全区间 `(0, 1)`。"""
    if trials <= 0:
        return (0.0, 1.0)
    p_hat = successes / trials
    denom = 1.0 + z * z / trials
    center = (p_hat + z * z / (2 * trials)) / denom
    half = z * math.sqrt(
        p_hat * (1 - p_hat) / trials + z * z / (4 * trials * trials)
    ) / denom
    return (max(0.0, center - half), min(1.0, center + half))


@dataclass(frozen=True, slots=True)
class TransitionCell:
    """一格计数；`successes / trials` 为后续第 k 根同向笔的破位率。"""

    direction: int
    amplitude_bin: str
    ratio_bin: str
    horizon: int
    successes: int
    trials: int

    @property
    def rate(self) -> float | None:
        return None if self.trials == 0 else self.successes / self.trials

    @property
    def survival(self) -> float | None:
        rate = self.rate
        return None if rate is None else 1.0 - rate

    @property
    def wilson(self) -> tuple[float, float]:
        return wilson_interval(self.successes, self.trials)


@dataclass(frozen=True, slots=True)
class TransitionTable:
    """一整套格；`cells` 覆盖全部方向 × 层 × 桶 × horizon。"""

    spec: TransitionSpec
    cells: tuple[TransitionCell, ...]
    event_count: int

    @property
    def version(self) -> str:
        return self.spec.version

    @property
    def amplitude_labels(self) -> tuple[str, ...]:
        return _labels(_interval_bins(self.spec.amplitude_edges, lower=0.0), " ATR")

    @property
    def ratio_labels(self) -> tuple[str, ...]:
        return _labels(_interval_bins(self.spec.ratio_edges, lower=-math.inf), "")

    def cell(
        self,
        *,
        direction: int,
        amplitude_atr: float,
        ratio: float,
        horizon: int = 1,
    ) -> TransitionCell | None:
        amplitude_bins = _interval_bins(self.spec.amplitude_edges, lower=0.0)
        ratio_bins = _interval_bins(self.spec.ratio_edges, lower=-math.inf)
        amplitude_index = _bin_index(amplitude_atr, amplitude_bins)
        ratio_index = _bin_index(ratio, ratio_bins)
        if amplitude_index is None or ratio_index is None:
            return None
        amplitude_label = _labels(amplitude_bins, " ATR")[amplitude_index]
        ratio_label = _labels(ratio_bins, "")[ratio_index]
        for cell in self.cells:
            if (
                cell.direction == direction
                and cell.amplitude_bin == amplitude_label
                and cell.ratio_bin == ratio_label
                and cell.horizon == horizon
            ):
                return cell
        return None

    def survival(
        self,
        *,
        direction: int,
        amplitude_atr: float,
        ratio: float,
        horizon: int = 1,
    ) -> float | None:
        """该格不被后续笔突破的概率；样本低于门槛时返回 None。"""
        cell = self.cell(
            direction=direction,
            amplitude_atr=amplitude_atr,
            ratio=ratio,
            horizon=horizon,
        )
        if cell is None or cell.trials < self.spec.min_trials:
            return None
        return cell.survival


def build_transition_table(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    spec: TransitionSpec = DEFAULT_TRANSITION_SPEC,
) -> TransitionTable:
    """按方向 × 笔幅度层 × 比例桶 × horizon 统计破位率。"""
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    amplitude_bins = _interval_bins(spec.amplitude_edges, lower=0.0)
    ratio_bins = _interval_bins(spec.ratio_edges, lower=-math.inf)
    amplitude_labels = _labels(amplitude_bins, " ATR")
    ratio_labels = _labels(ratio_bins, "")

    counts: dict[tuple[int, int, int, int], list[int]] = {}
    event_count = 0
    for event in events:
        position = event.confirm_index
        amplitude: float | None = None
        if 0 <= position < atr_arr.shape[0]:
            scale = float(atr_arr[position])
            if math.isfinite(scale) and scale > 0:
                amplitude = (
                    abs(event.base_start_price - event.base_end_price) / scale
                )
        if amplitude is None:
            continue
        amplitude_index = _bin_index(amplitude, amplitude_bins)
        ratio_index = _bin_index(event.ratio, ratio_bins)
        if amplitude_index is None or ratio_index is None:
            continue
        event_count += 1
        for stroke in event.strokes:
            key = (event.direction, amplitude_index, ratio_index, stroke.horizon)
            entry = counts.setdefault(key, [0, 0])
            if not stroke.observed:
                continue
            entry[1] += 1
            if stroke.pierced:
                entry[0] += 1

    cells: list[TransitionCell] = []
    for direction in (-1, 1):
        for amplitude_index, amplitude_label in enumerate(amplitude_labels):
            for ratio_index, ratio_label in enumerate(ratio_labels):
                for horizon in spec.horizons:
                    successes, trials = counts.get(
                        (direction, amplitude_index, ratio_index, horizon),
                        [0, 0],
                    )
                    cells.append(
                        TransitionCell(
                            direction=direction,
                            amplitude_bin=amplitude_label,
                            ratio_bin=ratio_label,
                            horizon=horizon,
                            successes=successes,
                            trials=trials,
                        )
                    )
    return TransitionTable(spec=spec, cells=tuple(cells), event_count=event_count)


def survival_probability(
    table: TransitionTable,
    *,
    amplitude_atr: float,
    ratio: float,
    direction: int = -1,
    horizon: int = 1,
) -> float | None:
    """便捷入口：按当前笔幅度与实时比例查表。"""
    return table.survival(
        direction=direction,
        amplitude_atr=amplitude_atr,
        ratio=ratio,
        horizon=horizon,
    )


def table_to_dict(table: TransitionTable) -> dict[str, object]:
    """转成可 `json.dumps` 的结构；`rate` / `survival` 由 successes/trials 派生。"""
    return {
        "version": table.spec.version,
        "amplitude_edges": list(table.spec.amplitude_edges),
        "ratio_edges": list(table.spec.ratio_edges),
        "horizons": list(table.spec.horizons),
        "min_trials": table.spec.min_trials,
        "event_count": table.event_count,
        "cells": [
            {
                "direction": cell.direction,
                "amplitude_bin": cell.amplitude_bin,
                "ratio_bin": cell.ratio_bin,
                "horizon": cell.horizon,
                "successes": cell.successes,
                "trials": cell.trials,
            }
            for cell in table.cells
        ],
    }


def _as_str(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} 必须是字符串")
    return value


def _as_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} 必须是整数")
    return value


def _as_float_tuple(value: object, name: str) -> tuple[float, ...]:
    if not isinstance(value, list):
        raise TypeError(f"{name} 必须是数组")
    items: list[float] = []
    for item in cast(list[object], value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise TypeError(f"{name} 元素必须是数字")
        items.append(float(item))
    return tuple(items)


def _as_int_tuple(value: object, name: str) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise TypeError(f"{name} 必须是数组")
    items: list[int] = []
    for item in cast(list[object], value):
        if isinstance(item, bool) or not isinstance(item, int):
            raise TypeError(f"{name} 元素必须是整数")
        items.append(item)
    return tuple(items)


def table_from_dict(data: dict[str, object]) -> TransitionTable:
    """从 JSON 结构还原；字段缺失或类型不符直接报错。"""
    for key in (
        "version",
        "amplitude_edges",
        "ratio_edges",
        "horizons",
        "min_trials",
        "event_count",
        "cells",
    ):
        if key not in data:
            raise ValueError(f"缺少字段 {key}")
    spec = TransitionSpec(
        version=_as_str(data["version"], "version"),
        amplitude_edges=_as_float_tuple(data["amplitude_edges"], "amplitude_edges"),
        ratio_edges=_as_float_tuple(data["ratio_edges"], "ratio_edges"),
        horizons=_as_int_tuple(data["horizons"], "horizons"),
        min_trials=_as_int(data["min_trials"], "min_trials"),
    )
    raw_cells = data["cells"]
    if not isinstance(raw_cells, list):
        raise TypeError("cells 必须是数组")
    cells: list[TransitionCell] = []
    for raw_item in cast(list[object], raw_cells):
        if not isinstance(raw_item, dict):
            raise TypeError("cell 必须是对象")
        raw = cast(dict[str, object], raw_item)
        for key in (
            "direction",
            "amplitude_bin",
            "ratio_bin",
            "horizon",
            "successes",
            "trials",
        ):
            if key not in raw:
                raise ValueError(f"cell 缺少字段 {key}")
        cells.append(
            TransitionCell(
                direction=_as_int(raw["direction"], "direction"),
                amplitude_bin=_as_str(raw["amplitude_bin"], "amplitude_bin"),
                ratio_bin=_as_str(raw["ratio_bin"], "ratio_bin"),
                horizon=_as_int(raw["horizon"], "horizon"),
                successes=_as_int(raw["successes"], "successes"),
                trials=_as_int(raw["trials"], "trials"),
            )
        )
    return TransitionTable(
        spec=spec,
        cells=tuple(cells),
        event_count=_as_int(data["event_count"], "event_count"),
    )
