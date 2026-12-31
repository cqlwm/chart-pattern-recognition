"""挤压动量（Squeeze Momentum）基率扫描（squeeze-momentum-scan-v1）。

探索计划见 `.memory/91-squeeze-momentum-exploration-plan.md`。只读本地行情缓存
`.data/klines`，写 `.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}.md/.json`；
不写 evidence、不追加 trials.jsonl、不进策略、不改前端。

事件根 i 的 known_at 是第 i 根收盘：`build_facts` 逐点因果，`tally_facts` 只把
i+1..i+k 的结果与 i 及之前的信息配对；`n < min_samples` 的格只报计数，不出概率。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from ..core.atr import atr_series
from ..core.instruments import InstrumentParseError, Market
from ..core.squeeze_momentum import SqueezeState, squeeze_momentum
from ..research.stats import wilson_interval
from .corpus import market_path

SCAN_VERSION = "squeeze-momentum-scan-v1"
DEFAULT_WINDOWS: tuple[int, ...] = (3, 5, 10)
DEFAULT_SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
DEFAULT_DATA_DIR = Path(".data")
DEFAULT_OUTPUT_DIR = Path(".data/trade-review")
_REQUIRED_COLUMNS = frozenset({"time", "high", "low", "close"})

__all__ = [
    "DEFAULT_SYMBOLS",
    "DEFAULT_WINDOWS",
    "SCAN_VERSION",
    "BaselineKey",
    "BaselineKind",
    "CellSpec",
    "CellStatus",
    "MomentumQuadrant",
    "RateCell",
    "ReleaseEvent",
    "ScanFamily",
    "ScanResult",
    "ScanSpec",
    "SqueezeRun",
    "StateSummary",
    "SymbolCellTally",
    "SymbolFacts",
    "SymbolSummary",
    "SymbolTallyResult",
    "aggregate",
    "build_facts",
    "build_payload",
    "lift_interval",
    "load_bars",
    "main",
    "momentum_quadrants",
    "release_events",
    "render_markdown",
    "report_stem",
    "scan_interval",
    "squeeze_runs",
    "tally_facts",
]


class MomentumQuadrant(IntEnum):
    """动量柱四态，对应副图四色；`INVALID` 表示 warmup/NaN。"""

    INVALID = -1
    UP_RISE = 0  # 亮绿：val > 0 且 val > prev
    UP_FALL = 1  # 深绿：val > 0 且 val <= prev
    DOWN_FALL = 2  # 红：val <= 0 且 val < prev
    DOWN_RECOVER = 3  # 暗红：val <= 0 且 val >= prev


class ScanFamily(StrEnum):
    """探索计划里的假设族（与报告 JSON 的 family 字段一致）。"""

    EXPANSION = "squeeze_expansion"
    RELEASE_DIRECTION = "squeeze_release_direction"
    QUADRANT = "squeeze_quadrant"
    FLIP = "squeeze_flip"
    ZERO_CROSS = "squeeze_zero_cross"


class BaselineKind(StrEnum):
    """同口径基线：同一批有效 bar 上无条件的结果命中率。"""

    UP = "up"
    DOWN = "down"
    ATR_UP = "atr_up"


class CellStatus(StrEnum):
    OK = "OK"
    INSUFFICIENT = "INSUFFICIENT"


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
class BaselineKey:
    kind: BaselineKind
    window_bars: int


@dataclass(frozen=True, slots=True)
class CellSpec:
    family: ScanFamily
    condition: str
    outcome: str
    window_bars: int
    baseline: BaselineKey

    @property
    def window_label(self) -> str:
        return f"未来{self.window_bars}根"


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


@dataclass(frozen=True, slots=True)
class SymbolCellTally:
    """单品种在一个格/基线键上的计数与按年拆分（year -> (n, successes)）。"""

    n: int
    successes: int
    by_year: Mapping[int, tuple[int, int]]


@dataclass(frozen=True, slots=True)
class SymbolTallyResult:
    symbol: str
    bar_count: int
    momentum_start: int | None
    momentum_bars: int
    first_time: int | None
    last_time: int | None
    state_counts: Mapping[SqueezeState, int]
    runs: tuple[SqueezeRun, ...]
    cells: Mapping[CellSpec, SymbolCellTally]
    baselines: Mapping[BaselineKey, SymbolCellTally]


@dataclass(frozen=True, slots=True)
class SymbolSummary:
    symbol: str
    bars: int
    momentum_bars: int
    first_time: int | None
    last_time: int | None


@dataclass(frozen=True, slots=True)
class StateSummary:
    valid_bars: int
    on_bars: int
    none_bars: int
    off_bars: int
    squeeze_runs: int
    released_runs: int
    long_release_events: int
    mean_duration: float | None
    median_duration: float | None
    p90_duration: float | None
    max_duration: int | None


@dataclass(frozen=True, slots=True)
class RateCell:
    family: ScanFamily
    condition: str
    outcome: str
    window_bars: int
    n: int
    successes: int
    rate: float | None
    wilson_low: float | None
    wilson_high: float | None
    baseline_n: int
    baseline_successes: int
    baseline_rate: float | None
    lift: float | None
    lift_ci_low: float | None
    lift_ci_high: float | None
    status: CellStatus
    breadth: float | None
    positive_symbols: int
    eligible_symbols: int
    discovery_lift: float | None
    holdout_lift: float | None
    symbols: int

    @property
    def window_label(self) -> str:
        return f"未来{self.window_bars}根"


@dataclass(frozen=True, slots=True)
class ScanResult:
    market: Market
    interval: str
    spec: ScanSpec
    symbols: tuple[SymbolSummary, ...]
    state: StateSummary
    cells: tuple[RateCell, ...]
    radar: tuple[RateCell, ...]
    insufficient_cells: int


class _MutableTally:
    __slots__ = ("by_year", "n", "successes")

    def __init__(self) -> None:
        self.n = 0
        self.successes = 0
        self.by_year: dict[int, list[int]] = {}

    def freeze(self) -> SymbolCellTally:
        return SymbolCellTally(
            n=self.n,
            successes=self.successes,
            by_year={
                year: (pair[0], pair[1]) for year, pair in sorted(self.by_year.items())
            },
        )


# ---------------------------------------------------------------------------
# 规则原语
# ---------------------------------------------------------------------------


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


def lift_interval(
    successes: int,
    n: int,
    baseline_successes: int,
    baseline_n: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """lift 的 Wald 95% 区间，与 `research/base_rates.py::lift_ci` 同式。

    `se = sqrt(p1(1-p1)/n + p0(1-p0)/baseline_n)`，区间截断在 `[-1, 1]`；
    方差为 0 时退化为点；任一边无样本时返回 None。
    """
    if n <= 0 or baseline_n <= 0:
        return None
    p1 = successes / n
    p0 = baseline_successes / baseline_n
    lift = p1 - p0
    variance = p1 * (1.0 - p1) / n + p0 * (1.0 - p0) / baseline_n
    if variance <= 0.0:
        return (lift, lift)
    half = z * math.sqrt(variance)
    return (max(-1.0, lift - half), min(1.0, lift + half))


def _year_array(time: NDArray[np.int64]) -> NDArray[np.int64]:
    seconds = np.asarray(time, dtype=np.int64)
    years = seconds.astype("datetime64[s]").astype("datetime64[Y]").astype(np.int64)
    return years + 1970


# ---------------------------------------------------------------------------
# facts 与计数
# ---------------------------------------------------------------------------


def build_facts(symbol: str, bars: pd.DataFrame, spec: ScanSpec) -> SymbolFacts:
    """把 OHLCV 表转成因果事实数组（指标 + ATR14 + 四态）。"""
    missing = _REQUIRED_COLUMNS - set(bars.columns)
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


def _record_mask[K](
    store: dict[K, _MutableTally],
    key: K,
    years: NDArray[np.int64],
    mask: NDArray[np.bool_],
    success: NDArray[np.bool_],
) -> None:
    indices = np.flatnonzero(mask)
    if indices.size == 0:
        return
    entry = store.get(key)
    if entry is None:
        entry = _MutableTally()
        store[key] = entry
    entry.n += int(indices.size)
    entry.successes += int(np.count_nonzero(success[indices]))
    selected_years = years[indices]
    selected_success = success[indices]
    for year_value in np.unique(selected_years):
        year_mask = selected_years == year_value
        pair = entry.by_year.get(int(year_value))
        if pair is None:
            pair = [0, 0]
            entry.by_year[int(year_value)] = pair
        pair[0] += int(np.count_nonzero(year_mask))
        pair[1] += int(np.count_nonzero(selected_success & year_mask))


def tally_facts(facts: SymbolFacts, spec: ScanSpec) -> SymbolTallyResult:
    """按冻结口径把单品种事实数组记成事件格与同口径基线计数。"""
    n = int(facts.close.size)
    for name, array in (
        ("time", facts.time),
        ("atr", facts.atr),
        ("momentum", facts.momentum),
        ("state", facts.state),
        ("quadrant", facts.quadrant),
    ):
        if int(array.size) != n:
            raise ValueError(f"SymbolFacts.{name} 与 close 长度不一致")
    # 最后一根通常未收盘：所有判定、状态画像和基线的右边界都止于 n - 2。
    settled_end = max(n - 1, 0)
    settled_state = facts.state[:settled_end]
    runs_all = squeeze_runs(settled_state)
    first_time = int(facts.time[0]) if n > 0 else None
    last_time = int(facts.time[-1]) if n > 0 else None
    finite = np.isfinite(facts.momentum[:settled_end])
    finite_indices = np.flatnonzero(finite)
    if finite_indices.size == 0:
        return SymbolTallyResult(
            symbol=facts.symbol,
            bar_count=n,
            momentum_start=None,
            momentum_bars=0,
            first_time=first_time,
            last_time=last_time,
            state_counts={},
            runs=(),
            cells={},
            baselines={},
        )
    start = int(finite_indices[0])
    runs = tuple(
        run
        for run in runs_all
        if (run.released and run.end + 1 >= start)
        or (not run.released and run.end >= start)
    )
    state_counts: dict[SqueezeState, int] = {
        SqueezeState.ON: 0,
        SqueezeState.NONE: 0,
        SqueezeState.OFF: 0,
    }
    for raw in facts.state[start:settled_end]:
        state_counts[SqueezeState(int(raw))] += 1

    years = _year_array(facts.time)
    close = facts.close
    atr = facts.atr
    momentum = facts.momentum
    quadrant = facts.quadrant
    releases = release_events(settled_state)
    release_indices = np.array([event.index for event in releases], dtype=np.int64)
    release_durations = np.array([event.duration for event in releases], dtype=np.int64)

    cell_store: dict[CellSpec, _MutableTally] = {}
    baseline_store: dict[BaselineKey, _MutableTally] = {}

    for window in spec.windows:
        if window <= 0:
            raise ValueError(f"window 必须为正，实际 {window}")
        limit = settled_end - window
        if limit <= start:
            continue
        win_len = limit - start
        window_years = years[start:limit]
        window_mask = np.ones(win_len, dtype=np.bool_)
        up_key = BaselineKey(BaselineKind.UP, window)
        down_key = BaselineKey(BaselineKind.DOWN, window)
        atr_key = BaselineKey(BaselineKind.ATR_UP, window)

        close_now = close[start:limit]
        close_future = close[start + window : limit + window]
        up_flags = close_future > close_now
        down_flags = close_future < close_now
        atr_now = atr[start:limit]
        atr_future = atr[start + window : limit + window]
        atr_valid = np.isfinite(atr_now) & np.isfinite(atr_future)
        with np.errstate(invalid="ignore"):
            atr_up_flags = (atr_future > atr_now) & atr_valid
        _record_mask(baseline_store, up_key, window_years, window_mask, up_flags)
        _record_mask(baseline_store, down_key, window_years, window_mask, down_flags)
        _record_mask(baseline_store, atr_key, window_years, atr_valid, atr_up_flags)

        q_window = quadrant[start:limit]
        quadrant_cells: tuple[
            tuple[MomentumQuadrant, str, str, BaselineKey, NDArray[np.bool_]], ...
        ] = (
            (
                MomentumQuadrant.UP_RISE,
                "动量四态·亮绿",
                "上涨",
                up_key,
                up_flags,
            ),
            (
                MomentumQuadrant.UP_FALL,
                "动量四态·深绿",
                "上涨",
                up_key,
                up_flags,
            ),
            (
                MomentumQuadrant.DOWN_FALL,
                "动量四态·红",
                "下跌",
                down_key,
                down_flags,
            ),
            (
                MomentumQuadrant.DOWN_RECOVER,
                "动量四态·暗红",
                "下跌",
                down_key,
                down_flags,
            ),
        )
        for code, condition, outcome, baseline, flags in quadrant_cells:
            cell = CellSpec(ScanFamily.QUADRANT, condition, outcome, window, baseline)
            _record_mask(cell_store, cell, window_years, q_window == int(code), flags)

        previous_q = np.full(win_len, int(MomentumQuadrant.INVALID), dtype=np.int8)
        if start > 0:
            previous_q[:] = quadrant[start - 1 : limit - 1]
        flip_cells: tuple[
            tuple[
                MomentumQuadrant,
                MomentumQuadrant,
                str,
                str,
                BaselineKey,
                NDArray[np.bool_],
            ],
            ...,
        ] = (
            (
                MomentumQuadrant.UP_RISE,
                MomentumQuadrant.UP_FALL,
                "动量转弱·亮绿→深绿",
                "下跌",
                down_key,
                down_flags,
            ),
            (
                MomentumQuadrant.UP_FALL,
                MomentumQuadrant.UP_RISE,
                "动量转强·深绿→亮绿",
                "上涨",
                up_key,
                up_flags,
            ),
            (
                MomentumQuadrant.DOWN_FALL,
                MomentumQuadrant.DOWN_RECOVER,
                "空头减速·红→暗红",
                "上涨",
                up_key,
                up_flags,
            ),
            (
                MomentumQuadrant.DOWN_RECOVER,
                MomentumQuadrant.DOWN_FALL,
                "空头加速·暗红→红",
                "下跌",
                down_key,
                down_flags,
            ),
        )
        for prev_code, code, condition, outcome, baseline, flags in flip_cells:
            cell = CellSpec(ScanFamily.FLIP, condition, outcome, window, baseline)
            flip_mask = (previous_q == int(prev_code)) & (q_window == int(code))
            _record_mask(cell_store, cell, window_years, flip_mask, flags)

        m_window = momentum[start:limit]
        previous_momentum = np.full(win_len, np.nan, dtype=np.float64)
        if start > 0:
            previous_momentum[:] = momentum[start - 1 : limit - 1]
        with np.errstate(invalid="ignore"):
            up_cross = (previous_momentum <= 0.0) & (m_window > 0.0)
            down_cross = (previous_momentum >= 0.0) & (m_window < 0.0)
        _record_mask(
            cell_store,
            CellSpec(ScanFamily.ZERO_CROSS, "动量上穿零轴", "上涨", window, up_key),
            window_years,
            up_cross,
            up_flags,
        )
        _record_mask(
            cell_store,
            CellSpec(ScanFamily.ZERO_CROSS, "动量下穿零轴", "下跌", window, down_key),
            window_years,
            down_cross,
            down_flags,
        )

        if release_indices.size:
            in_range = (release_indices >= start) & (release_indices < limit)
            positions = release_indices[in_range] - start
            if positions.size:
                release_mask = np.zeros(win_len, dtype=np.bool_)
                release_mask[positions] = True
                long_mask = np.zeros(win_len, dtype=np.bool_)
                long_positions = positions[
                    release_durations[in_range] >= spec.long_squeeze_bars
                ]
                long_mask[long_positions] = True
                _record_mask(
                    cell_store,
                    CellSpec(
                        ScanFamily.EXPANSION,
                        "挤压释放",
                        "ATR14上升",
                        window,
                        atr_key,
                    ),
                    window_years,
                    release_mask & atr_valid,
                    atr_up_flags,
                )
                if long_positions.size:
                    _record_mask(
                        cell_store,
                        CellSpec(
                            ScanFamily.EXPANSION,
                            f"挤压释放·持续≥{spec.long_squeeze_bars}根",
                            "ATR14上升",
                            window,
                            atr_key,
                        ),
                        window_years,
                        long_mask & atr_valid,
                        atr_up_flags,
                    )
                _record_mask(
                    cell_store,
                    CellSpec(
                        ScanFamily.RELEASE_DIRECTION,
                        "挤压释放·动量为正",
                        "上涨",
                        window,
                        up_key,
                    ),
                    window_years,
                    release_mask & (m_window > 0.0),
                    up_flags,
                )
                _record_mask(
                    cell_store,
                    CellSpec(
                        ScanFamily.RELEASE_DIRECTION,
                        "挤压释放·动量为负",
                        "下跌",
                        window,
                        down_key,
                    ),
                    window_years,
                    release_mask & (m_window < 0.0),
                    down_flags,
                )

    return SymbolTallyResult(
        symbol=facts.symbol,
        bar_count=n,
        momentum_start=start,
        momentum_bars=settled_end - start,
        first_time=first_time,
        last_time=last_time,
        state_counts=state_counts,
        runs=runs,
        cells={key: value.freeze() for key, value in cell_store.items()},
        baselines={key: value.freeze() for key, value in baseline_store.items()},
    )


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------


def _split_lift(
    per_symbol: Mapping[str, SymbolCellTally],
    baseline_by_symbol: Mapping[str, SymbolCellTally],
    year: int,
) -> float | None:
    event_n = 0
    event_success = 0
    base_n = 0
    base_success = 0
    for symbol, counts in per_symbol.items():
        pair = counts.by_year.get(year)
        if pair is not None:
            event_n += pair[0]
            event_success += pair[1]
        baseline = baseline_by_symbol.get(symbol)
        if baseline is not None:
            base_pair = baseline.by_year.get(year)
            if base_pair is not None:
                base_n += base_pair[0]
                base_success += base_pair[1]
    if event_n == 0 or base_n == 0:
        return None
    return event_success / event_n - base_success / base_n


def _build_rate_cell(
    cell_spec: CellSpec,
    spec: ScanSpec,
    tallies: Sequence[SymbolTallyResult],
) -> RateCell:
    per_symbol: dict[str, SymbolCellTally] = {}
    baseline_by_symbol: dict[str, SymbolCellTally] = {}
    for tally in tallies:
        counts = tally.cells.get(cell_spec)
        if counts is not None:
            per_symbol[tally.symbol] = counts
        baseline = tally.baselines.get(cell_spec.baseline)
        if baseline is not None:
            baseline_by_symbol[tally.symbol] = baseline
    n = sum(counts.n for counts in per_symbol.values())
    successes = sum(counts.successes for counts in per_symbol.values())
    baseline_n = sum(item.n for item in baseline_by_symbol.values())
    baseline_successes = sum(item.successes for item in baseline_by_symbol.values())
    status = CellStatus.OK if n >= spec.min_samples else CellStatus.INSUFFICIENT

    if status is CellStatus.INSUFFICIENT:
        return RateCell(
            family=cell_spec.family,
            condition=cell_spec.condition,
            outcome=cell_spec.outcome,
            window_bars=cell_spec.window_bars,
            n=n,
            successes=successes,
            rate=None,
            wilson_low=None,
            wilson_high=None,
            baseline_n=baseline_n,
            baseline_successes=baseline_successes,
            baseline_rate=None,
            lift=None,
            lift_ci_low=None,
            lift_ci_high=None,
            status=status,
            breadth=None,
            positive_symbols=0,
            eligible_symbols=0,
            discovery_lift=None,
            holdout_lift=None,
            symbols=len(per_symbol),
        )

    eligible = 0
    positive = 0
    for symbol, counts in per_symbol.items():
        baseline = baseline_by_symbol.get(symbol)
        if baseline is None or baseline.n <= 0 or counts.n < spec.min_breadth_n:
            continue
        eligible += 1
        if counts.successes / counts.n > baseline.successes / baseline.n:
            positive += 1
    breadth = positive / eligible if eligible > 0 else None

    rate = successes / n
    wilson = wilson_interval(successes, n)
    baseline_rate = baseline_successes / baseline_n if baseline_n > 0 else None
    lift = None if baseline_rate is None else rate - baseline_rate
    interval_ci = (
        lift_interval(successes, n, baseline_successes, baseline_n)
        if baseline_rate is not None
        else None
    )
    return RateCell(
        family=cell_spec.family,
        condition=cell_spec.condition,
        outcome=cell_spec.outcome,
        window_bars=cell_spec.window_bars,
        n=n,
        successes=successes,
        rate=rate,
        wilson_low=None if wilson is None else wilson[0],
        wilson_high=None if wilson is None else wilson[1],
        baseline_n=baseline_n,
        baseline_successes=baseline_successes,
        baseline_rate=baseline_rate,
        lift=lift,
        lift_ci_low=None if interval_ci is None else interval_ci[0],
        lift_ci_high=None if interval_ci is None else interval_ci[1],
        status=status,
        breadth=breadth,
        positive_symbols=positive,
        eligible_symbols=eligible,
        discovery_lift=_split_lift(per_symbol, baseline_by_symbol, spec.discovery_year),
        holdout_lift=_split_lift(per_symbol, baseline_by_symbol, spec.holdout_year),
        symbols=len(per_symbol),
    )


def _is_radar_cell(cell: RateCell) -> bool:
    return (
        cell.status is CellStatus.OK
        and cell.lift_ci_low is not None
        and cell.lift_ci_low > 0.0
        and cell.breadth is not None
        and cell.breadth >= 0.5
        and cell.discovery_lift is not None
        and cell.discovery_lift > 0.0
        and cell.holdout_lift is not None
        and cell.holdout_lift > 0.0
    )


def aggregate(
    market: Market,
    interval: str,
    spec: ScanSpec,
    tallies: Sequence[SymbolTallyResult],
) -> ScanResult:
    """把各品种计数汇总成报告：每格计数/概率/CI/lift/广度/分段/雷达。"""
    family_order = {family: index for index, family in enumerate(ScanFamily)}
    cell_keys: list[CellSpec] = []
    seen: set[CellSpec] = set()
    for tally in tallies:
        for key in tally.cells:
            if key not in seen:
                seen.add(key)
                cell_keys.append(key)
    cell_keys.sort(
        key=lambda item: (
            family_order[item.family],
            item.condition,
            item.window_bars,
        )
    )
    cells = tuple(_build_rate_cell(key, spec, tallies) for key in cell_keys)
    ok_cells = [cell for cell in cells if cell.status is CellStatus.OK]
    radar = tuple(
        sorted(
            (cell for cell in ok_cells if _is_radar_cell(cell)),
            key=lambda cell: (
                -(cell.lift_ci_low if cell.lift_ci_low is not None else 0.0),
                -(cell.lift if cell.lift is not None else 0.0),
                cell.condition,
                cell.window_bars,
            ),
        )
    )

    on_bars = sum(tally.state_counts.get(SqueezeState.ON, 0) for tally in tallies)
    none_bars = sum(tally.state_counts.get(SqueezeState.NONE, 0) for tally in tallies)
    off_bars = sum(tally.state_counts.get(SqueezeState.OFF, 0) for tally in tallies)
    valid_bars = sum(tally.momentum_bars for tally in tallies)
    all_runs = [run for tally in tallies for run in tally.runs]
    durations = np.array([run.duration for run in all_runs], dtype=np.float64)
    if durations.size > 0:
        mean_duration: float | None = float(durations.mean())
        median_duration: float | None = float(np.percentile(durations, 50))
        p90_duration: float | None = float(np.percentile(durations, 90))
        max_duration: int | None = int(durations.max())
    else:
        mean_duration = None
        median_duration = None
        p90_duration = None
        max_duration = None
    released = [run for run in all_runs if run.released]
    state = StateSummary(
        valid_bars=valid_bars,
        on_bars=on_bars,
        none_bars=none_bars,
        off_bars=off_bars,
        squeeze_runs=len(all_runs),
        released_runs=len(released),
        long_release_events=sum(
            1 for run in released if run.duration >= spec.long_squeeze_bars
        ),
        mean_duration=mean_duration,
        median_duration=median_duration,
        p90_duration=p90_duration,
        max_duration=max_duration,
    )
    symbols = tuple(
        SymbolSummary(
            symbol=tally.symbol,
            bars=tally.bar_count,
            momentum_bars=tally.momentum_bars,
            first_time=tally.first_time,
            last_time=tally.last_time,
        )
        for tally in tallies
    )
    return ScanResult(
        market=market,
        interval=interval,
        spec=spec,
        symbols=symbols,
        state=state,
        cells=cells,
        radar=radar,
        insufficient_cells=len(cells) - len(ok_cells),
    )


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _pp(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}pp"


def _pp_ci(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "—"
    return f"[{low * 100:+.1f}, {high * 100:+.1f}]pp"


def _wilson_text(cell: RateCell) -> str:
    if cell.wilson_low is None or cell.wilson_high is None:
        return "—"
    return f"[{cell.wilson_low * 100:.1f}%, {cell.wilson_high * 100:.1f}%]"


def _breadth_text(cell: RateCell) -> str:
    if cell.breadth is None:
        return "—"
    return (
        f"{cell.breadth * 100:.0f}% ({cell.positive_symbols}/{cell.eligible_symbols})"
    )


def _date(ts: int | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d")


def _cell_row(cell: RateCell, *, with_family: bool = False) -> str:
    baseline = (
        "—"
        if cell.baseline_rate is None
        else (f"{_pct(cell.baseline_rate)} ({cell.baseline_n})")
    )
    columns = [
        cell.condition,
        cell.outcome,
        cell.window_label,
        str(cell.n),
        _pct(cell.rate),
        _wilson_text(cell),
        baseline,
        _pp(cell.lift),
        _pp_ci(cell.lift_ci_low, cell.lift_ci_high),
        _breadth_text(cell),
        _pp(cell.discovery_lift),
        _pp(cell.holdout_lift),
    ]
    if with_family:
        columns.insert(0, cell.family.value)
    return "| " + " | ".join(columns) + " |"


_CELL_HEADER = (
    "| 情况 | 结果 | 窗 | n | 命中率 | 95% Wilson | 基线 | lift | lift 95% CI | "
    "广度 | 2025 lift | 2026 lift |"
)
_CELL_SEPARATOR = (
    "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | ---: |"
)


def render_markdown(result: ScanResult, *, generated_at: str) -> str:
    spec = result.spec
    total_bars = sum(item.bars for item in result.symbols)
    momentum_bars = sum(item.momentum_bars for item in result.symbols)
    first_times = [
        item.first_time for item in result.symbols if item.first_time is not None
    ]
    last_times = [
        item.last_time for item in result.symbols if item.last_time is not None
    ]
    start_date = _date(min(first_times)) if first_times else "—"
    end_date = _date(max(last_times)) if last_times else "—"
    state = result.state
    valid = state.valid_bars
    ok_cells = [cell for cell in result.cells if cell.status is CellStatus.OK]

    lines: list[str] = [
        f"# 挤压动量基率扫描 · {result.market.value} {result.interval}",
        "",
        f"生成时间：{generated_at} · 口径指纹：`{spec.fingerprint()}`（`{spec.version}`）",
        "",
        (
            f"- 口径：BB({spec.bb_length}, {spec.bb_multiple:g}×stdev) / "
            f"KC({spec.kc_length}, {spec.kc_multiple:g}×ATR) / "
            f"ATR{spec.atr_period} / 窗 {list(spec.windows)} 根 / "
            f"长挤压 ≥ {spec.long_squeeze_bars} 根 / n ≥ {spec.min_samples} 出概率 / "
            f"广度门槛 n_sym ≥ {spec.min_breadth_n}"
        ),
        (f"- 分段：discovery={spec.discovery_year}，holdout={spec.holdout_year}"),
        (
            f"- 样本：{len(result.symbols)} 个品种，{total_bars} 根 bar，"
            f"动量有效 {momentum_bars} 根；{start_date} → {end_date}（UTC）"
        ),
        (
            "- 纪律：只读探索，不写 evidence、不追加 trials.jsonl、不进策略、不是信号；"
            f"n < {spec.min_samples} 的格只报计数。"
        ),
        "",
        "| 品种 | bar 数 | 动量有效 | 数据范围（UTC） |",
        "| --- | ---: | ---: | --- |",
    ]
    for item in result.symbols:
        lines.append(
            f"| {item.symbol} | {item.bars} | {item.momentum_bars} | "
            f"{_date(item.first_time)} → {_date(item.last_time)} |"
        )

    lines += [
        "",
        "## 1. 状态画像（动量有效区间内）",
        "",
        "| 指标 | 值 |",
        "| --- | ---: |",
        f"| 挤压中 ON | {state.on_bars} ({_pct(state.on_bars / valid if valid else None)}) |",
        f"| 无挤压 NONE | {state.none_bars} ({_pct(state.none_bars / valid if valid else None)}) |",
        f"| 已释放 OFF | {state.off_bars} ({_pct(state.off_bars / valid if valid else None)}) |",
        f"| 挤压段数（ON 连续段） | {state.squeeze_runs} |",
        f"| 已释放段（ON→OFF） | {state.released_runs} |",
        f"| 长挤压释放（≥{spec.long_squeeze_bars} 根） | {state.long_release_events} |",
    ]
    if (
        state.mean_duration is None
        or state.median_duration is None
        or state.p90_duration is None
    ):
        duration_text = "—"
    else:
        duration_text = (
            f"{state.mean_duration:.1f} / {state.median_duration:.1f} / "
            f"{state.p90_duration:.1f} / {state.max_duration}"
        )
    lines.append(f"| 持续时长 均值 / 中位 / P90 / 最大（根） | {duration_text} |")

    lines += [
        "",
        "## 2. 雷达候选（描述性筛选，非验证）",
        "",
        (
            "判据：status=OK、lift 95% CI 下界 > 0、广度 ≥ 0.5、"
            f"{spec.discovery_year} lift > 0、{spec.holdout_year} lift > 0。"
        ),
        "",
    ]
    if not result.radar:
        lines.append("本轮无雷达候选（0 格）。")
    else:
        lines.append(
            "| 族 | 情况 | 结果 | 窗 | n | 命中率 | 95% Wilson | 基线 | lift | "
            "lift 95% CI | 广度 | 2025 lift | 2026 lift |"
        )
        lines.append(
            "| --- | --- | --- | --- | ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | ---: |"
        )
        for cell in result.radar:
            lines.append(_cell_row(cell, with_family=True))

    lines += [
        "",
        f"## 3. 全部可测格（status=OK）：{len(ok_cells)} 格",
        "",
    ]
    if not ok_cells:
        lines.append("无可测格（全部格 n < min_samples 或没有事件）。")
    else:
        families = [
            family
            for family in ScanFamily
            if any(cell.family is family for cell in ok_cells)
        ]
        for family in families:
            lines.append(f"### {family.value}")
            lines.append("")
            lines.append(_CELL_HEADER)
            lines.append(_CELL_SEPARATOR)
            for cell in ok_cells:
                if cell.family is family:
                    lines.append(_cell_row(cell))
            lines.append("")

    lines += [
        f"## 4. 样本不足格（status=INSUFFICIENT）：{result.insufficient_cells} 格",
        "",
        "只报计数，不出概率/CI/lift/广度；每格计数见同名 JSON 的 cells（status=INSUFFICIENT）。",
        "",
        "## 5. 纪律",
        "",
        "- 本报告是描述层探索：事件根 known_at 为第 i 根收盘，结果窗 i+1..i+k，无未来函数。",
        "- 事件窗可重叠，CI 为描述性近似，不是正式假设检验；多重比较未校正。",
        "- 不写 evidence、不追加 trials.jsonl、不进策略、不改前端；预注册只能走 base_rate_gate。",
        "",
    ]
    return "\n".join(lines)


def _cell_payload(cell: RateCell) -> dict[str, Any]:
    return {
        "family": cell.family.value,
        "condition": cell.condition,
        "outcome": cell.outcome,
        "window": cell.window_label,
        "window_bars": cell.window_bars,
        "n": cell.n,
        "successes": cell.successes,
        "rate": cell.rate,
        "wilson_low": cell.wilson_low,
        "wilson_high": cell.wilson_high,
        "baseline_n": cell.baseline_n,
        "baseline_successes": cell.baseline_successes,
        "baseline_rate": cell.baseline_rate,
        "lift": cell.lift,
        "lift_ci_low": cell.lift_ci_low,
        "lift_ci_high": cell.lift_ci_high,
        "status": cell.status.value,
        "breadth": cell.breadth,
        "positive_symbols": cell.positive_symbols,
        "eligible_symbols": cell.eligible_symbols,
        "discovery_lift": cell.discovery_lift,
        "holdout_lift": cell.holdout_lift,
        "symbols": cell.symbols,
    }


def build_payload(result: ScanResult, *, generated_at: str) -> dict[str, Any]:
    spec_payload: dict[str, Any] = asdict(result.spec)
    spec_payload["windows"] = list(result.spec.windows)
    spec_payload["fingerprint"] = result.spec.fingerprint()
    return {
        "version": result.spec.version,
        "generated_at": generated_at,
        "market": result.market.value,
        "interval": result.interval,
        "spec": spec_payload,
        "symbols": [
            {
                "symbol": item.symbol,
                "bars": item.bars,
                "momentum_bars": item.momentum_bars,
                "first_time": item.first_time,
                "last_time": item.last_time,
            }
            for item in result.symbols
        ],
        "state": asdict(result.state),
        "cells": [_cell_payload(cell) for cell in result.cells],
        "radar": [
            f"{cell.family.value} | {cell.condition} | {cell.outcome} | {cell.window_label}"
            for cell in result.radar
        ],
        "insufficient_cells": result.insufficient_cells,
        "notes": [
            "只读探索：不写 evidence、不追加 trials.jsonl、不进策略、不改前端。",
            f"n < {result.spec.min_samples} 的格只报计数（rate/lift/CI/广度均为 null）。",
            "事件根 known_at 为第 i 根收盘，结果窗 i+1..i+k；事件窗可重叠，CI 为描述性近似。",
        ],
    }


# ---------------------------------------------------------------------------
# 读缓存与 CLI
# ---------------------------------------------------------------------------


def load_bars(
    data_dir: Path,
    market: Market,
    symbol: str,
    interval: str,
) -> pd.DataFrame | None:
    """只读本地 K 线缓存；缺失或脏 symbol 返回 None。"""
    try:
        path = market_path(symbol, interval, market, data_dir=data_dir)
    except InstrumentParseError:
        return None
    if not path.exists():
        return None
    frame = pd.read_parquet(path)
    if not _REQUIRED_COLUMNS.issubset(frame.columns):
        return None
    return frame.sort_values("time").reset_index(drop=True)


def scan_interval(
    data_dir: Path,
    market: Market,
    interval: str,
    symbols: Sequence[str],
    spec: ScanSpec,
) -> ScanResult | None:
    """扫描一个市场/周期；没有任何可用缓存时返回 None。"""
    tallies: list[SymbolTallyResult] = []
    for symbol in symbols:
        frame = load_bars(data_dir, market, symbol, interval)
        if frame is None or frame.empty:
            continue
        try:
            facts = build_facts(symbol, frame, spec)
        except ValueError:
            continue
        tallies.append(tally_facts(facts, spec))
    if not tallies:
        return None
    return aggregate(market, interval, spec, tallies)


def _report_tag(spec: ScanSpec) -> str:
    defaults = ScanSpec()
    parts: list[str] = []
    if not math.isclose(
        spec.bb_multiple, defaults.bb_multiple, rel_tol=0.0, abs_tol=1e-12
    ):
        parts.append(f"bb{spec.bb_multiple:g}")
    if spec.windows != defaults.windows:
        parts.append("k" + "-".join(str(item) for item in spec.windows))
    return "" if not parts else "_" + "_".join(parts)


def report_stem(market: Market, interval: str, spec: ScanSpec) -> str:
    return f"SQUEEZE_MOMENTUM_{market.value}_{interval}{_report_tag(spec)}"


def _parse_windows(raw: str) -> tuple[int, ...]:
    try:
        values = tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"windows 非法：{raw}") from error
    if not values or any(value <= 0 for value in values):
        raise argparse.ArgumentTypeError("windows 必须是正整数逗号列表")
    return values


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    defaults = ScanSpec()
    parser = argparse.ArgumentParser(description="挤压动量基率扫描（只读探索）")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--market",
        default=Market.SPOT.value,
        choices=(Market.SPOT.value, Market.USDM.value),
    )
    parser.add_argument("--intervals", default="4h,1h", help="逗号分隔的周期")
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--bb-multiple", type=float, default=defaults.bb_multiple)
    parser.add_argument("--windows", type=_parse_windows, default=DEFAULT_WINDOWS)
    parser.add_argument(
        "--long-squeeze-bars", type=int, default=defaults.long_squeeze_bars
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.bb_multiple <= 0.0:
        parser.error("--bb-multiple 必须为正")
    if args.long_squeeze_bars <= 0:
        parser.error("--long-squeeze-bars 必须为正")

    market = Market(args.market)
    symbols = [part.strip() for part in args.symbols.split(",") if part.strip()]
    intervals = [part.strip() for part in args.intervals.split(",") if part.strip()]
    spec = ScanSpec(
        bb_multiple=float(args.bb_multiple),
        windows=tuple(args.windows),
        long_squeeze_bars=int(args.long_squeeze_bars),
    )
    generated_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for interval in intervals:
        result = scan_interval(args.data_dir, market, interval, symbols, spec)
        if result is None:
            print(f"[skip] {market.value} {interval}: 无可用行情缓存")
            continue
        stem = report_stem(market, interval, spec)
        markdown_path = args.output_dir / f"{stem}.md"
        json_path = args.output_dir / f"{stem}.json"
        _atomic_write(markdown_path, render_markdown(result, generated_at=generated_at))
        _atomic_write(
            json_path,
            json.dumps(
                build_payload(result, generated_at=generated_at),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        print(f"[ok] {market.value} {interval}: {markdown_path} / {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
