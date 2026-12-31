"""挤压动量扫描核心原语（squeeze-momentum-scan-v1）。

从 evaluation/squeeze_momentum_report.py 抽出的共享核：规格、事实数组与规则原语，
供报告脚本与基率前向采样（research/base_rate_forward.py）共用。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from enum import IntEnum

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from ..core.atr import atr_series
from ..core.squeeze_momentum import SqueezeState, squeeze_momentum

__all__ = [
    "DEFAULT_WINDOWS",
    "REQUIRED_COLUMNS",
    "SCAN_VERSION",
    "MomentumQuadrant",
    "ReleaseEvent",
    "ScanSpec",
    "SqueezeRun",
    "SymbolFacts",
    "build_facts",
    "momentum_quadrants",
    "release_events",
    "squeeze_runs",
]


SCAN_VERSION = "squeeze-momentum-scan-v1"


DEFAULT_WINDOWS: tuple[int, ...] = (3, 5, 10)


REQUIRED_COLUMNS = frozenset({"time", "high", "low", "close"})


class MomentumQuadrant(IntEnum):
    """动量柱四态，对应副图四色；`INVALID` 表示 warmup/NaN。"""

    INVALID = -1
    UP_RISE = 0  # 亮绿：val > 0 且 val > prev
    UP_FALL = 1  # 深绿：val > 0 且 val <= prev
    DOWN_FALL = 2  # 红：val <= 0 且 val < prev
    DOWN_RECOVER = 3  # 暗红：val <= 0 且 val >= prev


@dataclass(frozen=True, slots=True)
class ScanSpec:
    """冻结口径；任何参数变化都会改变 `fingerprint()`。"""

    version: str = SCAN_VERSION
    bb_length: int = 20
    bb_multiple: float = 1.5
    kc_length: int = 20
    kc_multiple: float = 1.5
    use_true_range: bool = True
    atr_period: int = 14
    windows: tuple[int, ...] = DEFAULT_WINDOWS
    long_squeeze_bars: int = 8
    min_samples: int = 30
    min_breadth_n: int = 10
    discovery_year: int = 2025
    holdout_year: int = 2026

    def fingerprint(self) -> str:
        payload = asdict(self)
        payload["windows"] = list(self.windows)
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class SqueezeRun:
    start: int
    end: int  # 含
    released: bool  # 紧随其后首根为 OFF

    @property
    def duration(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True, slots=True)
class ReleaseEvent:
    index: int
    duration: int


@dataclass(frozen=True, slots=True)
class SymbolFacts:
    """单品种的因果事实数组，全部与输入 bar 等长。"""

    symbol: str
    time: NDArray[np.int64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]
    momentum: NDArray[np.float64]
    state: NDArray[np.int8]
    quadrant: NDArray[np.int8]


def momentum_quadrants(momentum: ArrayLike) -> NDArray[np.int8]:
    """逐 bar 四态编码；首根有效值 `prev = 0`（对齐 Pine `nz(val[1])`）。"""
    values = np.asarray(momentum, dtype=np.float64)
    if values.ndim != 1:
        raise ValueError(f"momentum 必须是一维序列，实际 {values.ndim} 维")
    finite = np.isfinite(values)
    previous = np.zeros_like(values)
    if values.size > 1:
        previous[1:] = np.where(finite[:-1], values[:-1], 0.0)
    with np.errstate(invalid="ignore"):
        up = values > 0.0
        rise = values > previous
        fall = values < previous
        codes = np.where(
            up,
            np.where(
                rise,
                int(MomentumQuadrant.UP_RISE),
                int(MomentumQuadrant.UP_FALL),
            ),
            np.where(
                fall,
                int(MomentumQuadrant.DOWN_FALL),
                int(MomentumQuadrant.DOWN_RECOVER),
            ),
        )
        result = np.where(finite, codes, int(MomentumQuadrant.INVALID))
    return result.astype(np.int8)


def squeeze_runs(state: ArrayLike) -> tuple[SqueezeRun, ...]:
    """连续 ON 的挤压段；`released` 表示紧随其后的首根为 OFF。"""
    values = np.asarray(state)
    if values.ndim != 1:
        raise ValueError(f"state 必须是一维序列，实际 {values.ndim} 维")
    on = values == int(SqueezeState.ON)
    runs: list[SqueezeRun] = []
    index = 0
    size = int(on.size)
    while index < size:
        if bool(on[index]):
            start = index
            while index + 1 < size and bool(on[index + 1]):
                index += 1
            end = index
            released = end + 1 < size and values[end + 1] == int(SqueezeState.OFF)
            runs.append(SqueezeRun(start=start, end=end, released=bool(released)))
        index += 1
    return tuple(runs)


def release_events(state: ArrayLike) -> tuple[ReleaseEvent, ...]:
    """挤压释放事件：ON → OFF 的确认根（`run.end + 1`）与其前段持续时长。"""
    return tuple(
        ReleaseEvent(index=run.end + 1, duration=run.duration)
        for run in squeeze_runs(state)
        if run.released
    )


def build_facts(symbol: str, bars: pd.DataFrame, spec: ScanSpec) -> SymbolFacts:
    """把 OHLCV 表转成因果事实数组（指标 + ATR14 + 四态）。"""
    missing = REQUIRED_COLUMNS - set(bars.columns)
    if missing:
        raise ValueError(f"bars 缺少列：{sorted(missing)}")
    if bars.empty:
        raise ValueError("bars 不能为空")
    ordered = bars.sort_values("time").reset_index(drop=True)
    time = ordered["time"].to_numpy(dtype=np.int64)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    indicator = squeeze_momentum(
        high,
        low,
        close,
        bb_length=spec.bb_length,
        bb_mult=spec.bb_multiple,
        kc_length=spec.kc_length,
        kc_mult=spec.kc_multiple,
        use_true_range=spec.use_true_range,
    )
    momentum = np.asarray(indicator.momentum, dtype=np.float64)
    state = np.asarray(indicator.state, dtype=np.int8)
    atr = atr_series(high, low, close, period=spec.atr_period)
    return SymbolFacts(
        symbol=symbol,
        time=time,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=momentum_quadrants(momentum),
    )
