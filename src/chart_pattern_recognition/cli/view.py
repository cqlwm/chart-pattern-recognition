"""as-of 视图与稳定 JSON 契约。

`build_view` 复用 `analysis.snapshot.prepare_inputs` + `build_snapshot` 生成
as-of 事实；形态明细直接来自 `PatternMatch` 与骨架线，不重算几何。
`to_dict` 是 CLI 的稳定序列化：时间同时给 epoch 秒与 ISO UTC，禁止 NaN。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.snapshot import (
    DEFAULT_SNAPSHOT_SPEC,
    MarketSnapshot,
    SnapshotInputs,
    build_snapshot,
    prepare_inputs,
    snapshot_to_dict,
)
from ..core.patterns import (
    DEFAULT_PATTERN_SPEC,
    PATTERN_NAMES,
    PatternMatch,
    detect_patterns,
)
from .errors import CliError, ExitCode
from .loader import DataWindow
from .timeparse import format_iso


@dataclass(frozen=True, slots=True)
class AnalysisView:
    """一次分析的全部展示输入。"""

    window: DataWindow
    snapshot: MarketSnapshot
    inputs: SnapshotInputs
    patterns: tuple[PatternMatch, ...]
    as_of_index: int


def build_view(
    window: DataWindow,
    *,
    as_of_index: int | None = None,
    atr_multiple: float = 1.0,
    period: int = 8,
    ema_period: int = 200,
) -> AnalysisView:
    """在窗口上生成 as-of 视图。

    `as_of_index` 缺省为最后一根已收盘 K 线（`len - 2`，与项目口径一致）；
    显式传入时按该下标截断，保证指标与形态只看得到 `<= as_of_index` 的数据。
    """
    frame = window.frame
    n = len(frame)
    if n < 2:
        raise CliError("行情根数不足以计算指标（至少 2 根）", ExitCode.DATA)
    resolved = n - 2 if as_of_index is None else as_of_index
    if not 0 <= resolved < n:
        raise CliError(f"as_of_index={resolved} 越界（行情长度 {n}）", ExitCode.USAGE)

    inputs = prepare_inputs(
        frame,
        settled_index=resolved,
        atr_multiple=atr_multiple,
        period=period,
        ema_period=ema_period,
    )
    snapshot = build_snapshot(
        inputs,
        symbol=window.symbol,
        interval=window.interval,
        as_of_index=resolved,
        spec=DEFAULT_SNAPSHOT_SPEC,
    )
    as_of_time = int(frame["time"].iloc[resolved])
    spec = replace(DEFAULT_PATTERN_SPEC, max_patterns=100_000)
    matches = detect_patterns(
        inputs.pivots,
        inputs.atr,
        frame["close"].to_numpy(dtype=np.float64),
        settled_index=resolved,
        spec=spec,
    )
    patterns = tuple(
        pattern
        for pattern in matches
        if _inside_as_of(pattern, frame, as_of_time)
    )
    return AnalysisView(
        window=window,
        snapshot=snapshot,
        inputs=inputs,
        patterns=patterns,
        as_of_index=resolved,
    )


def _inside_as_of(
    pattern: PatternMatch,
    frame: DataFrame,
    as_of_time: int,
) -> bool:
    if not pattern.points:
        return False
    start = int(frame["time"].iloc[pattern.points[0].index])
    end = int(frame["time"].iloc[pattern.points[-1].index])
    return start <= as_of_time and end <= as_of_time


def to_dict(view: AnalysisView) -> dict[str, Any]:
    """稳定 JSON：顶层 `command/ok/data/warnings` 由命令层组装。"""
    window = view.window
    snapshot = view.snapshot
    times = window.frame["time"].to_numpy(dtype="int64")
    return {
        "symbol": snapshot.symbol,
        "interval": snapshot.interval,
        "market": window.market.value,
        "source": window.source,
        "bars": len(window.frame),
        "as_of_index": snapshot.as_of_index,
        "as_of_time": snapshot.as_of_time,
        "as_of_time_utc": (
            format_iso(int(snapshot.as_of_time)) if snapshot.as_of_time is not None else None
        ),
        "last_price": _finite(snapshot.last_price),
        "alpha_value": _finite(snapshot.alpha_value),
        "regime": {
            "vol": snapshot.regime.vol.value,
            "trend": snapshot.regime.trend.value,
            "atr_pct": _finite(snapshot.regime.atr_pct),
            "ema_distance_atr": _finite(snapshot.regime.ema_distance_atr),
        },
        "structure": {
            "state": snapshot.structure.state.value,
            "pivots": [
                {
                    "index": fact.index,
                    "time": fact.time,
                    "time_utc": format_iso(fact.time) if fact.time is not None else None,
                    "price": _finite(fact.price),
                    "kind": fact.kind.name.lower(),
                    "label": fact.label.value,
                    "amplitude_atr": _finite(fact.amplitude_atr),
                }
                for fact in snapshot.structure.pivots
            ],
            "range": (
                None
                if snapshot.structure.range is None
                else {
                    "shape": snapshot.structure.range.shape.value,
                    "location": snapshot.structure.range.location.value,
                    "high": _finite(snapshot.structure.range.high),
                    "low": _finite(snapshot.structure.range.low),
                    "width_atr": _finite(snapshot.structure.range.width_atr),
                }
            ),
        },
        "levels": [
            {
                "price": _finite(level.price),
                "kind": level.kind.value,
                "source": level.source.value,
                "time": level.time,
                "time_utc": format_iso(level.time) if level.time is not None else None,
                "distance_atr": _finite(level.distance_atr),
            }
            for level in snapshot.levels
        ],
        "patterns": [_pattern_dict(pattern, times) for pattern in view.patterns],
        "quality": {
            "bars": snapshot.quality.bars,
            "warmup_ok": snapshot.quality.warmup_ok,
            "atr_ready": snapshot.quality.atr_ready,
            "ema_ready": snapshot.quality.ema_ready,
        },
    }


def _pattern_dict(pattern: PatternMatch, times: NDArray[np.int64]) -> dict[str, Any]:
    return {
        "id": pattern.id,
        "kind": pattern.kind.value,
        "name": PATTERN_NAMES[pattern.kind],
        "direction": pattern.direction.value,
        "status": pattern.status.value,
        "score": round(float(pattern.score), 3),
        "start_time": _at(times, pattern.start_index),
        "start_time_utc": _at_iso(times, pattern.start_index),
        "end_time": _at(times, pattern.end_index),
        "end_time_utc": _at_iso(times, pattern.end_index),
        "confirmed_at_time": _at(times, pattern.confirmed_at_index),
        "confirmed_at_time_utc": _at_iso(times, pattern.confirmed_at_index),
        "points": [
            {
                "role": point.role.value,
                "kind": point.kind.name.lower(),
                "time": _at(times, point.index),
                "time_utc": _at_iso(times, point.index),
                "price": _finite(point.price),
            }
            for point in pattern.points
        ],
        "lines": [
            {
                "role": guide.role.value,
                "start_time": _at(times, guide.start_index),
                "start_price": _finite(guide.start_price),
                "end_time": _at(times, guide.end_index),
                "end_price": _finite(guide.end_price),
            }
            for guide in pattern.guides
        ],
    }


def _at(times: NDArray[np.int64], index: int | None) -> int | None:
    if index is None or not 0 <= index < times.shape[0]:
        return None
    return int(times[index])


def _at_iso(times: NDArray[np.int64], index: int | None) -> str | None:
    seconds = _at(times, index)
    return format_iso(seconds) if seconds is not None else None


def _finite(value: float | None) -> float | None:
    """None 与 NaN 统一转为 None；用于稳定 JSON。"""
    if value is None:
        return None
    return value if isfinite(value) else None


def snapshot_payload(snapshot: MarketSnapshot) -> dict[str, Any]:
    """复用 `snapshot_to_dict`，与 API 层口径一致。"""
    return snapshot_to_dict(snapshot)
