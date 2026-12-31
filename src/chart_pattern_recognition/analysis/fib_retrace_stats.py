"""笔确认后的斐波那契回撤统计（结构事实层）。

口径见 `.memory/32-preregistration-fib-retrace.md`：

- 事件 = 三根连续已确认 zigzag 腿：前一笔 `base` + 反向的 `retrace`（反弹/回调）。
- 比例 = `(retrace_end - base_end) / (base_start - base_end)`；分母为负时比值仍为正。
- 只用 `confirmed=True` 且 `confirm_index <= as_of_index` 的腿构成事件。
- 后续第 k 根同向笔按腿序 `i + 2k` 取；未确认或晚于 `as_of_index` 记右截尾。
- 刺破 = 该腿 `[start_index, end_index]` 内逐根 `low`（下降）/ `high`（上升）
  严格越过前一笔端点；腿内极值即腿 `pivot.price`，因此与端点比较等价。
- 相邻事件共享腿，样本不独立；本模块只产出结构事实，不做显著性判断。
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind, ZigzagSegment

__all__ = [
    "DEFAULT_FIB_RETRACE_SPEC",
    "FibRetraceEvent",
    "FibRetraceScan",
    "FibRetraceSpec",
    "StrokePierce",
    "bucket_for_ratio",
    "bucket_labels",
    "scan_fib_retraces",
    "spec_hash",
]


@dataclass(frozen=True, slots=True)
class FibRetraceSpec:
    """统计参数；`fib-retrace-v1` 之后不得原地调参。"""

    version: str = "fib-retrace-v1"
    levels: tuple[float, ...] = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
    horizons: tuple[int, ...] = (1, 2, 3)

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if len(self.levels) < 2:
            raise ValueError("levels 至少需要两个边界")
        if any(not isfinite(level) for level in self.levels):
            raise ValueError("levels 必须全部有限")
        if tuple(sorted(set(self.levels))) != self.levels:
            raise ValueError("levels 必须严格递增且不重复")
        if self.levels[0] != 0.0:
            raise ValueError("levels 首个边界必须为 0")
        if self.levels[-1] <= 0.0:
            raise ValueError("levels 末个边界必须为正")
        if not self.horizons:
            raise ValueError("horizons 不能为空")
        if self.horizons != tuple(range(1, len(self.horizons) + 1)):
            raise ValueError("horizons 必须是从 1 开始的连续整数")


DEFAULT_FIB_RETRACE_SPEC = FibRetraceSpec()


@dataclass(frozen=True, slots=True)
class StrokePierce:
    """第 k 根同向笔的刺破结果。

    Attributes
    ----------
    horizon : int
        第几根同向笔（1 起）。
    observed : bool
        该笔是否已确认且早于 as_of；False 表示右截尾，不计入分母。
    pierced : bool | None
        段内逐根 low/high 是否严格越过前一笔端点；未观测时为 None。
    pivot_index : int | None
        该腿极值根；未观测时为 None。
    pivot_price : float | None
        该腿极值；未观测时为 None。
    segment_start : int | None
        腿首根（含）。
    segment_end : int | None
        腿末根（含）。
    """

    horizon: int
    observed: bool
    pierced: bool | None
    pivot_index: int | None
    pivot_price: float | None
    segment_start: int | None
    segment_end: int | None


@dataclass(frozen=True, slots=True)
class FibRetraceEvent:
    """一根笔确认后的回撤事件。"""

    direction: int
    base_start_price: float
    base_end_price: float
    retrace_end_price: float
    ratio: float
    bucket: str
    confirm_index: int
    strokes: tuple[StrokePierce, ...]


@dataclass(frozen=True, slots=True)
class FibRetraceScan:
    """扫描结果与跳过计数。"""

    events: tuple[FibRetraceEvent, ...]
    skipped_incomplete: int
    skipped_zero_amplitude: int
    skipped_nonfinite: int


def bucket_for_ratio(
    ratio: float,
    levels: tuple[float, ...] = DEFAULT_FIB_RETRACE_SPEC.levels,
) -> str:
    """把回撤比例归入左闭右开的 Fib 桶；`<0` 与 `>=最高边界` 单列。

    Raises
    -----------
    ValueError
        比例或边界非有限。
    """
    if not isfinite(ratio):
        raise ValueError("ratio 必须有限")
    if any(not isfinite(level) for level in levels):
        raise ValueError("levels 必须全部有限")
    if ratio < levels[0]:
        return f"<{_format_level(levels[0])}~{_format_level(levels[0])}"
    index = bisect_right(levels, ratio)
    if index >= len(levels):
        return f">={_format_level(levels[-1])}"
    return (
        f"{_format_level(levels[index - 1])}~{_format_level(levels[index])}"
    )


def bucket_labels(
    levels: tuple[float, ...] = DEFAULT_FIB_RETRACE_SPEC.levels,
) -> tuple[str, ...]:
    """按 levels 生成有序桶标签，与 `bucket_for_ratio` 的输出一致。"""
    if len(levels) < 2:
        raise ValueError("levels 至少需要两个边界")
    labels = [f"<{_format_level(levels[0])}~{_format_level(levels[0])}"]
    for lower, upper in pairwise(levels):
        labels.append(f"{_format_level(lower)}~{_format_level(upper)}")
    labels.append(f">={_format_level(levels[-1])}")
    return tuple(labels)


def scan_fib_retraces(
    segments: Sequence[ZigzagSegment],
    high: ArrayLike,
    low: ArrayLike,
    *,
    spec: FibRetraceSpec = DEFAULT_FIB_RETRACE_SPEC,
    as_of_index: int | None = None,
) -> FibRetraceScan:
    """扫描全部回撤事件与后续同向笔的刺破结果。

    Parameters
    ----------
    segments : Sequence[ZigzagSegment]
        按时间升序的 zigzag 腿；可含未确认末段，由本函数按 `as_of` 判定。
    high, low : ArrayLike
        与行情等长的最高价 / 最低价序列。
    spec : FibRetraceSpec
        分桶边界与后续笔数。
    as_of_index : int, optional
        最后一根已收盘 K 线；缺省为 `len(high) - 2`。

    Raises
    -------
    ValueError
        价格序列长度不一致，或 `as_of_index` 越界。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    if high_arr.shape[0] != low_arr.shape[0]:
        raise ValueError("high / low 长度必须一致")
    n = int(high_arr.shape[0])
    if n == 0:
        return FibRetraceScan((), 0, 0, 0)
    settled = n - 2
    if as_of_index is not None:
        if not 0 <= as_of_index < n:
            raise ValueError(f"as_of_index 超出范围: {as_of_index}")
        settled = as_of_index

    events: list[FibRetraceEvent] = []
    skipped_incomplete = 0
    skipped_zero = 0
    skipped_nonfinite = 0

    for i in range(1, len(segments) - 1):
        previous = segments[i - 1]
        base = segments[i]
        retrace = segments[i + 1]
        if not (
            _is_known(previous, settled)
            and _is_known(base, settled)
            and _is_known(retrace, settled)
        ):
            continue

        kinds = (previous.pivot.kind, base.pivot.kind, retrace.pivot.kind)
        if kinds[0] is kinds[1] or kinds[1] is kinds[2]:
            skipped_incomplete += 1
            continue

        base_start = float(previous.pivot.price)
        base_end = float(base.pivot.price)
        retrace_end = float(retrace.pivot.price)
        if not (
            isfinite(base_start) and isfinite(base_end) and isfinite(retrace_end)
        ):
            skipped_nonfinite += 1
            continue
        amplitude = base_start - base_end
        if amplitude == 0.0:
            skipped_zero += 1
            continue

        direction = -1 if base.pivot.kind is PivotKind.LOW else 1
        ratio = (retrace_end - base_end) / amplitude
        confirm_index = retrace.pivot.confirm_index
        if confirm_index is None:
            continue

        strokes: list[StrokePierce] = []
        censored = False
        for horizon in spec.horizons:
            position = i + 2 * horizon
            if censored or position >= len(segments):
                strokes.append(_unobserved(horizon))
                censored = True
                continue
            stroke = segments[position]
            if (
                stroke.pivot.kind is not base.pivot.kind
                or not _is_known(stroke, settled)
            ):
                strokes.append(_unobserved(horizon))
                censored = True
                continue
            pierced = _pierced(
                stroke,
                direction=direction,
                level=base_end,
                high=high_arr,
                low=low_arr,
            )
            strokes.append(
                StrokePierce(
                    horizon=horizon,
                    observed=True,
                    pierced=pierced,
                    pivot_index=stroke.pivot.index,
                    pivot_price=float(stroke.pivot.price),
                    segment_start=stroke.start_index,
                    segment_end=stroke.end_index,
                )
            )

        events.append(
            FibRetraceEvent(
                direction=direction,
                base_start_price=base_start,
                base_end_price=base_end,
                retrace_end_price=retrace_end,
                ratio=ratio,
                bucket=bucket_for_ratio(ratio, spec.levels),
                confirm_index=int(confirm_index),
                strokes=tuple(strokes),
            )
        )

    return FibRetraceScan(
        events=tuple(events),
        skipped_incomplete=skipped_incomplete,
        skipped_zero_amplitude=skipped_zero,
        skipped_nonfinite=skipped_nonfinite,
    )


def spec_hash(spec: FibRetraceSpec) -> str:
    """冻结规则指纹；任何口径改动都会改变指纹。"""
    payload = {
        "version": spec.version,
        "levels": list(spec.levels),
        "horizons": list(spec.horizons),
        "event": "confirmed_leg_triplet",
        "ratio": "retrace_end_over_base_amplitude",
        "pierce": "intra_leg_low_high_strict",
        "censor": "unconfirmed_or_after_asof",
        "overlap": "none",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


def _is_known(segment: ZigzagSegment, as_of_index: int) -> bool:
    pivot = segment.pivot
    return (
        pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= as_of_index
    )


def _unobserved(horizon: int) -> StrokePierce:
    return StrokePierce(
        horizon=horizon,
        observed=False,
        pierced=None,
        pivot_index=None,
        pivot_price=None,
        segment_start=None,
        segment_end=None,
    )


def _pierced(
    segment: ZigzagSegment,
    *,
    direction: int,
    level: float,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
) -> bool:
    n = int(low.shape[0])
    start = max(0, int(segment.start_index))
    end = min(n - 1, int(segment.end_index))
    if start > end:
        return False
    if direction == -1:
        values = low[start : end + 1]
        if values.size == 0:
            return False
        extreme = float(np.nanmin(values))
        return bool(isfinite(extreme) and extreme < level)
    values = high[start : end + 1]
    if values.size == 0:
        return False
    extreme = float(np.nanmax(values))
    return bool(isfinite(extreme) and extreme > level)


def _format_level(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"
