"""AlphaTrend `alpha_value` 回踩事件研究（Phase 0，诊断）。

要回答的问题
------------
在 4h 趋势中，价格首次回踩 `alpha_value` 之后，随后的有利/不利偏移是否
优于**同一趋势段内没有触碰该线**的时点？这是"alpha 能否当支撑/阻力"的
最低成本检验，不涉及低级别入场与止盈。

口径
----
- 趋势：`alpha_trend_indicator` 的 `trend` 符号；同符号连续 K 线为一个趋势段。
- 水平：使用**上一根已收盘 K 线**的 ``alpha_value`` 与 ATR，当前 K 线内冻结。
  这样不会用回踩 K 线自身的 low 来定义支撑位。
- 回踩：多头 ``low <= level + k * ATR`` 且前一根收盘在线上方；空头镜像。
  每个趋势段只取**第一次**回踩。
- 反应尺：从回踩根收盘开始，未来 ``horizon`` 根内的 MFE / MAE（ATR 计），
  以及 +1 ATR / +2 ATR 与 -1 ATR 的先后竞速（同一根同时触及按止损优先）。
- 对照：同一趋势段内、前一根收盘仍在线正确一侧、且未触碰该线的 K 线；
  每段最多取 ``max_controls`` 个，与事件做段级配对。
- 止损宽度：从事件收盘到下一次 HTF 趋势翻转收盘的距离（ATR 计），
  以及到"收盘越过 alpha ± buffer"的距离。
- 这是描述性诊断，不做策略结论；任何过滤规则必须重新预注册。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_pullback_report
```
只读 ``.data/klines/usdm/`` 的 4h 缓存，写
``.data/trade-review/ALPHA_PULLBACK_BASE_RATE_usdm_4h.md/.json``。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.alpha_trend_indicator import alpha_trend_indicator
from ..core.atr import atr_series
from ..core.instruments import Instrument, Market
from ..research.stats import StatsConfig, summarize
from .history import load_cached_frame

_INTERVAL = "4h"
_MARKET = Market.USDM
_CACHE_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_STATS = StatsConfig(min_samples=30)


@dataclass(frozen=True, slots=True)
class PullbackSpec:
    """回踩事件与反应尺的固定参数；Phase 0 之后不得在同一批样本上调参。"""

    atr_period: int = 8
    atr_multiple: float = 1.0
    touch_k: float = 0.15
    near_k: float = 0.6
    hold_buffer: float = 0.25
    break_buffer: float = 0.5
    horizon: int = 40
    max_controls: int = 5
    control_gap: int = 5
    warmup: int = 50

    def __post_init__(self) -> None:
        if self.atr_period < 2:
            raise ValueError("atr_period 必须 >= 2")
        if self.atr_multiple <= 0.0:
            raise ValueError("atr_multiple 必须为正")
        if self.touch_k < 0.0 or self.hold_buffer < 0.0 or self.break_buffer < 0.0:
            raise ValueError("容差参数不能为负")
        if self.near_k <= self.touch_k:
            raise ValueError("near_k 必须大于 touch_k")
        if self.horizon < 1:
            raise ValueError("horizon 必须 >= 1")
        if self.max_controls < 1:
            raise ValueError("max_controls 必须 >= 1")
        if self.control_gap < 0:
            raise ValueError("control_gap 不能为负")
        if self.warmup < self.atr_period + 2:
            raise ValueError("warmup 必须覆盖 ATR 种子")


DEFAULT_PULLBACK_SPEC = PullbackSpec()


@dataclass(frozen=True, slots=True)
class Segment:
    """一个同向趋势段（闭区间）。"""

    start: int
    end: int
    direction: int


@dataclass(frozen=True, slots=True)
class Outcome:
    """一次回踩事件或它的同时段对照点。"""

    symbol: str
    index: int
    entry_time: int
    direction: int
    segment_start: int
    bars_since_start: int
    level: float
    depth_atr: float
    held: bool
    touched: bool
    kind: str
    mfe: float
    mae: float
    race_1: int
    race_2: int
    flip_distance: float
    break_distance: float


@dataclass(frozen=True, slots=True)
class SymbolScan:
    """单个品种的扫描结果。"""

    segments: int
    events: tuple[Outcome, ...]
    controls: tuple[Outcome, ...]
    nears: tuple[Outcome, ...]


def trend_segments(sign: ArrayLike, *, min_index: int = 0) -> tuple[Segment, ...]:
    """按趋势符号切分连续段；isdigit 0 的 warmup 区域被跳过。"""
    values = np.asarray(sign, dtype=np.int64).reshape(-1)
    count = int(values.size)
    segments: list[Segment] = []
    index = max(min_index, 0)
    while index < count:
        direction = int(values[index])
        if direction == 0:
            index += 1
            continue
        end = index
        while end + 1 < count and int(values[end + 1]) == direction:
            end += 1
        segments.append(Segment(start=index, end=end, direction=direction))
        index = end + 1
    return tuple(segments)


def first_touch(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    alpha: ArrayLike,
    atr: ArrayLike,
    segment: Segment,
    *,
    touch_k: float,
) -> int | None:
    """返回趋势段内第一次回踩 alpha 的 K 线下标；没有则 None。"""
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    alpha_arr = np.asarray(alpha, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    for index in range(segment.start + 1, segment.end + 1):
        level = float(alpha_arr[index - 1])
        unit = float(atr_arr[index - 1])
        if not (math.isfinite(level) and math.isfinite(unit) and unit > 0.0):
            continue
        previous_close = float(close_arr[index - 1])
        if segment.direction > 0:
            if previous_close <= level:
                continue
            if float(low_arr[index]) <= level + touch_k * unit:
                return index
        else:
            if previous_close >= level:
                continue
            if float(high_arr[index]) >= level - touch_k * unit:
                return index
    return None


def held_at_close(
    *,
    close: float,
    level: float,
    atr: float,
    direction: int,
    buffer: float,
) -> bool:
    """事件收盘是否仍守在 alpha 线附近（未有效跌破/突破）。"""
    if direction > 0:
        return close >= level - buffer * atr
    return close <= level + buffer * atr


def forward_excursion(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    index: int,
    direction: int,
    horizon: int,
    end: int,
) -> tuple[float, float]:
    """未来窗口内的 MFE / MAE（ATR 计，含方向）。"""
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    unit = float(np.asarray(atr, dtype=np.float64).reshape(-1)[index])
    stop = min(index + horizon, end)
    if stop <= index or unit <= 0.0:
        return 0.0, 0.0
    entry = float(close_arr[index])
    if direction > 0:
        mfe = (float(high_arr[index + 1 : stop + 1].max()) - entry) / unit
        mae = (float(low_arr[index + 1 : stop + 1].min()) - entry) / unit
    else:
        mfe = (entry - float(low_arr[index + 1 : stop + 1].min())) / unit
        mae = (entry - float(high_arr[index + 1 : stop + 1].max())) / unit
    return mfe, mae


def race_outcome(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    index: int,
    direction: int,
    target_atr: float,
    horizon: int,
    end: int,
) -> int:
    """+target / -1 ATR 竞速：命中目标返回 +1，先止损返回 -1，超时 0。"""
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    unit = float(np.asarray(atr, dtype=np.float64).reshape(-1)[index])
    if unit <= 0.0:
        return 0
    entry = float(close_arr[index])
    target = entry + direction * target_atr * unit
    stop = entry - direction * unit
    stop_index = min(index + horizon, end)
    for position in range(index + 1, stop_index + 1):
        if direction > 0:
            hit_stop = float(low_arr[position]) <= stop
            hit_target = float(high_arr[position]) >= target
        else:
            hit_stop = float(high_arr[position]) >= stop
            hit_target = float(low_arr[position]) <= target
        if hit_stop:
            return -1
        if hit_target:
            return 1
    return 0


def flip_distance(
    close: ArrayLike,
    atr: ArrayLike,
    sign: ArrayLike,
    *,
    index: int,
    direction: int,
) -> float:
    """从事件收盘到下一次 HTF 趋势翻转收盘的有符号 ATR 距离。"""
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    unit = float(np.asarray(atr, dtype=np.float64).reshape(-1)[index])
    sign_arr = np.asarray(sign, dtype=np.int64).reshape(-1)
    if unit <= 0.0:
        return float("nan")
    entry = float(close_arr[index])
    for position in range(index + 1, int(sign_arr.size)):
        value = int(sign_arr[position])
        if value != 0 and value != direction:
            return direction * (float(close_arr[position]) - entry) / unit
    return float("nan")


def line_break_distance(
    close: ArrayLike,
    atr: ArrayLike,
    *,
    index: int,
    direction: int,
    level: float,
    buffer: float,
) -> float:
    """从事件收盘到首次收盘越过 alpha±buffer 的有符号 ATR 距离。"""
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    unit = float(np.asarray(atr, dtype=np.float64).reshape(-1)[index])
    if unit <= 0.0:
        return float("nan")
    for position in range(index + 1, int(close_arr.size)):
        deviation = direction * (float(close_arr[position]) - level) / unit
        if deviation < -buffer:
            return deviation
    return float("nan")


def _outcome(
    *,
    symbol: str,
    index: int,
    entry_time: int,
    direction: int,
    segment: Segment,
    level: float,
    atr_value: float,
    close_value: float,
    touched: bool,
    kind: str,
    held: bool,
    mfe: float,
    mae: float,
    race_1: int,
    race_2: int,
    flip: float,
    break_distance: float,
) -> Outcome:
    return Outcome(
        symbol=symbol,
        index=index,
        entry_time=entry_time,
        direction=direction,
        segment_start=segment.start,
        bars_since_start=index - segment.start,
        level=level,
        depth_atr=direction * (level - close_value) / atr_value,
        held=held,
        touched=touched,
        kind=kind,
        mfe=mfe,
        mae=mae,
        race_1=race_1,
        race_2=race_2,
        flip_distance=flip,
        break_distance=break_distance,
    )


def _control_indices(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    alpha: NDArray[np.float64],
    atr: NDArray[np.float64],
    segment: Segment,
    event_index: int | None,
    spec: PullbackSpec,
) -> list[int]:
    eligible: list[int] = []
    for index in range(segment.start + 1, segment.end):
        level = float(alpha[index - 1])
        unit = float(atr[index - 1])
        if not (math.isfinite(level) and math.isfinite(unit) and unit > 0.0):
            continue
        if event_index is not None and abs(index - event_index) <= spec.control_gap:
            continue
        previous_close = float(close[index - 1])
        if segment.direction > 0:
            if previous_close <= level:
                continue
            if float(low[index]) <= level + spec.touch_k * unit:
                continue
        else:
            if previous_close >= level:
                continue
            if float(high[index]) >= level - spec.touch_k * unit:
                continue
        eligible.append(index)
    if len(eligible) <= spec.max_controls:
        return eligible
    positions = np.linspace(0, len(eligible) - 1, spec.max_controls)
    return [eligible[round(position)] for position in positions]


def near_miss_index(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    alpha: ArrayLike,
    atr: ArrayLike,
    segment: Segment,
    *,
    touch_k: float,
    near_k: float,
) -> int | None:
    """返回趋势段内第一次"接近但未触碰"alpha 的 K 线，用作价格位置对照。"""
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    alpha_arr = np.asarray(alpha, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    for index in range(segment.start + 1, segment.end):
        level = float(alpha_arr[index - 1])
        unit = float(atr_arr[index - 1])
        if not (math.isfinite(level) and math.isfinite(unit) and unit > 0.0):
            continue
        previous_close = float(close_arr[index - 1])
        if segment.direction > 0:
            if previous_close <= level:
                continue
            distance = (float(low_arr[index]) - level) / unit
        else:
            if previous_close >= level:
                continue
            distance = (level - float(high_arr[index])) / unit
        if touch_k < distance <= near_k:
            return index
    return None


def scan_symbol(
    frame: DataFrame,
    symbol: str,
    spec: PullbackSpec = DEFAULT_PULLBACK_SPEC,
) -> SymbolScan:
    """扫描一个品种的趋势段、首次回踩、近失对照与同时段对照。"""
    out = alpha_trend_indicator(
        frame, atr_multiple=spec.atr_multiple, period=spec.atr_period
    )
    close = frame["close"].to_numpy(dtype=np.float64)
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)
    alpha = out["alpha_value"].to_numpy(dtype=np.float64)
    trend = out["trend"].to_numpy(dtype=np.int64)
    sign = np.sign(trend).astype(np.int64)
    atr = atr_series(high, low, close, period=spec.atr_period)

    segments = trend_segments(sign, min_index=spec.warmup)
    events: list[Outcome] = []
    controls: list[Outcome] = []
    nears: list[Outcome] = []

    def context_outcome(index: int, kind: str) -> Outcome:
        level = float(alpha[index - 1])
        unit = float(atr[index])
        mfe, mae = forward_excursion(
            high,
            low,
            close,
            atr,
            index=index,
            direction=segment.direction,
            horizon=spec.horizon,
            end=segment.end,
        )
        return _outcome(
            symbol=symbol,
            index=index,
            entry_time=int(times[index]),
            direction=segment.direction,
            segment=segment,
            level=level,
            atr_value=unit,
            close_value=float(close[index]),
            touched=False,
            kind=kind,
            held=held_at_close(
                close=float(close[index]),
                level=level,
                atr=unit,
                direction=segment.direction,
                buffer=spec.hold_buffer,
            ),
            mfe=mfe,
            mae=mae,
            race_1=race_outcome(
                high,
                low,
                close,
                atr,
                index=index,
                direction=segment.direction,
                target_atr=1.0,
                horizon=spec.horizon,
                end=segment.end,
            ),
            race_2=race_outcome(
                high,
                low,
                close,
                atr,
                index=index,
                direction=segment.direction,
                target_atr=2.0,
                horizon=spec.horizon,
                end=segment.end,
            ),
            flip=float("nan"),
            break_distance=float("nan"),
        )

    for segment in segments:
        event_index = first_touch(
            high, low, close, alpha, atr, segment, touch_k=spec.touch_k
        )
        for index in _control_indices(
            high=high,
            low=low,
            close=close,
            alpha=alpha,
            atr=atr,
            segment=segment,
            event_index=event_index,
            spec=spec,
        ):
            controls.append(context_outcome(index, "control"))
        near_index = near_miss_index(
            high,
            low,
            close,
            alpha,
            atr,
            segment,
            touch_k=spec.touch_k,
            near_k=spec.near_k,
        )
        if near_index is not None:
            nears.append(context_outcome(near_index, "near"))
        if event_index is None:
            continue
        level = float(alpha[event_index - 1])
        unit = float(atr[event_index])
        close_value = float(close[event_index])
        mfe, mae = forward_excursion(
            high,
            low,
            close,
            atr,
            index=event_index,
            direction=segment.direction,
            horizon=spec.horizon,
            end=segment.end,
        )
        events.append(
            _outcome(
                symbol=symbol,
                index=event_index,
                entry_time=int(times[event_index]),
                direction=segment.direction,
                segment=segment,
                level=level,
                atr_value=unit,
                close_value=close_value,
                touched=True,
                kind="touch",
                held=held_at_close(
                    close=close_value,
                    level=level,
                    atr=unit,
                    direction=segment.direction,
                    buffer=spec.hold_buffer,
                ),
                mfe=mfe,
                mae=mae,
                race_1=race_outcome(
                    high,
                    low,
                    close,
                    atr,
                    index=event_index,
                    direction=segment.direction,
                    target_atr=1.0,
                    horizon=spec.horizon,
                    end=segment.end,
                ),
                race_2=race_outcome(
                    high,
                    low,
                    close,
                    atr,
                    index=event_index,
                    direction=segment.direction,
                    target_atr=2.0,
                    horizon=spec.horizon,
                    end=segment.end,
                ),
                flip=flip_distance(
                    close,
                    atr,
                    sign,
                    index=event_index,
                    direction=segment.direction,
                ),
                break_distance=line_break_distance(
                    close,
                    atr,
                    index=event_index,
                    direction=segment.direction,
                    level=level,
                    buffer=spec.break_buffer,
                ),
            )
        )
    return SymbolScan(
        segments=len(segments),
        events=tuple(events),
        controls=tuple(controls),
        nears=tuple(nears),
    )


@dataclass(frozen=True, slots=True)
class Reaction:
    """一组样本的反应分布。"""

    label: str
    n: int
    mean_mfe: float
    median_mfe: float
    mean_mae: float
    median_mae: float
    share_mfe_1: float
    share_target_1: float
    share_target_2: float


@dataclass(frozen=True, slots=True)
class Lift:
    """段级配对的事件 − 对照差值。"""

    metric: str
    segments: int
    mean_diff: float
    ci_low: float
    ci_high: float


@dataclass(frozen=True, slots=True)
class Distance:
    """距离分布（ATR 计）。"""

    label: str
    n: int
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    share_gt_3: float


@dataclass(frozen=True, slots=True)
class Report:
    market: str
    interval: str
    start: str
    end: str
    segments: int
    events: int
    touch_rate: float
    bars_to_touch_p50: float
    reactions: tuple[Reaction, ...]
    lifts: tuple[Lift, ...]
    flip: Distance
    breaks: Distance
    depth: Distance
    by_year: tuple[Reaction, ...]
    alpha_support: bool


def _reaction(label: str, rows: list[Outcome]) -> Reaction:
    if not rows:
        return Reaction(label, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    mfe = np.array([row.mfe for row in rows], dtype=np.float64)
    mae = np.array([row.mae for row in rows], dtype=np.float64)
    return Reaction(
        label=label,
        n=len(rows),
        mean_mfe=float(mfe.mean()),
        median_mfe=float(np.median(mfe)),
        mean_mae=float(mae.mean()),
        median_mae=float(np.median(mae)),
        share_mfe_1=float(np.mean(mfe >= 1.0)),
        share_target_1=float(np.mean([row.race_1 == 1 for row in rows])),
        share_target_2=float(np.mean([row.race_2 == 1 for row in rows])),
    )


def _distance(label: str, values: list[float]) -> Distance:
    array = np.array([value for value in values if math.isfinite(value)], dtype=np.float64)
    if array.size == 0:
        nan = float("nan")
        return Distance(label, 0, nan, nan, nan, nan, nan, nan)
    quantiles = np.percentile(array, [10, 25, 50, 75, 90])
    return Distance(
        label=label,
        n=int(array.size),
        p10=float(quantiles[0]),
        p25=float(quantiles[1]),
        p50=float(quantiles[2]),
        p75=float(quantiles[3]),
        p90=float(quantiles[4]),
        share_gt_3=float(np.mean(np.abs(array) > 3.0)),
    )


def _paired(
    events: list[Outcome],
    controls: list[Outcome],
    metric: str,
    label: str,
) -> Lift | None:
    grouped: dict[tuple[str, int], list[Outcome]] = {}
    for control in controls:
        grouped.setdefault((control.symbol, control.segment_start), []).append(control)
    differences: list[float] = []
    for event in events:
        mirror = grouped.get((event.symbol, event.segment_start))
        if not mirror:
            continue
        event_value = float(getattr(event, metric))
        control_value = float(np.mean([getattr(item, metric) for item in mirror]))
        differences.append(event_value - control_value)
    if len(differences) < _STATS.min_samples:
        return None
    summary = summarize(differences, _STATS)
    return Lift(
        metric=label,
        segments=len(differences),
        mean_diff=summary.mean,
        ci_low=summary.ci_low,
        ci_high=summary.ci_high,
    )


def analyze(
    scans: dict[str, SymbolScan],
    *,
    market: str,
    interval: str,
    spec: PullbackSpec = DEFAULT_PULLBACK_SPEC,
) -> Report:
    segments = sum(scan.segments for scan in scans.values())
    events = [event for scan in scans.values() for event in scan.events]
    controls = [item for scan in scans.values() for item in scan.controls]
    nears = [item for scan in scans.values() for item in scan.nears]
    if not events:
        raise ValueError("没有产生任何回踩事件")

    reactions = [
        _reaction("全部", events),
        _reaction("多头", [event for event in events if event.direction > 0]),
        _reaction("空头", [event for event in events if event.direction < 0]),
        _reaction("守住", [event for event in events if event.held]),
        _reaction("跌破/突破", [event for event in events if not event.held]),
        _reaction("接近未触碰", nears),
        _reaction("随机对照（同段）", controls),
    ]
    lifts = [
        lift
        for lift in (
            _paired(events, controls, "mfe", "MFE 差（随机对照）"),
            _paired(events, controls, "mae", "MAE 差（随机对照）"),
            _paired(events, controls, "race_1", "+1ATR 差（随机对照）"),
            _paired(events, nears, "mfe", "MFE 差（近失对照）"),
            _paired(events, nears, "mae", "MAE 差（近失对照）"),
            _paired(events, nears, "race_1", "+1ATR 差（近失对照）"),
        )
        if lift is not None
    ]

    years = sorted({datetime.fromtimestamp(event.entry_time, tz=UTC).year for event in events})
    by_year = tuple(
        _reaction(
            str(year),
            [event for event in events if datetime.fromtimestamp(event.entry_time, tz=UTC).year == year],
        )
        for year in years
    )

    support = False
    mfe_near = next((lift for lift in lifts if lift.metric == "MFE 差（近失对照）"), None)
    target_near = next(
        (lift for lift in lifts if lift.metric == "+1ATR 差（近失对照）"), None
    )
    if mfe_near is not None and target_near is not None:
        support = mfe_near.ci_low > 0.0 and target_near.ci_low > 0.0

    times = sorted(event.entry_time for event in events)
    return Report(
        market=market,
        interval=interval,
        start=datetime.fromtimestamp(times[0], tz=UTC).isoformat(),
        end=datetime.fromtimestamp(times[-1], tz=UTC).isoformat(),
        segments=segments,
        events=len(events),
        touch_rate=len(events) / segments if segments else 0.0,
        bars_to_touch_p50=float(np.median([event.bars_since_start for event in events])),
        reactions=tuple(reactions),
        lifts=tuple(lifts),
        flip=_distance("到 HTF 翻转", [event.flip_distance for event in events]),
        breaks=_distance("越过 alpha±buffer", [event.break_distance for event in events]),
        depth=_distance("回踩深度", [event.depth_atr for event in events]),
        by_year=by_year,
        alpha_support=support,
    )


def _markdown(report: Report) -> str:
    lines = [
        "# AlphaTrend alpha_value 回踩事件研究（Phase 0）",
        "",
        f"- 市场 / 周期：{report.market} / {report.interval}",
        f"- 区间：{report.start} → {report.end}",
        (
            f"- 趋势段：{report.segments}；首次回踩事件：{report.events}"
            f"（{report.touch_rate:.1%} 的趋势段至少回踩一次）"
        ),
        f"- 从段开始到首次回踩的中位根数：{report.bars_to_touch_p50:.0f}",
        "",
        (
            "> 反应尺为未来 40 根 4h K 线的 MFE/MAE 与 ±1/2 ATR 竞速，"
            "不含低级别入场、不含成本。"
        ),
        "",
        "## 反应分布",
        "",
        "| 分组 | n | 均值 MFE | 中位 MFE | 均值 MAE | 中位 MAE | MFE≥1ATR | +1ATR 命中 | +2ATR 命中 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in report.reactions:
        lines.append(
            f"| {item.label} | {item.n} | {item.mean_mfe:+.2f} | {item.median_mfe:+.2f} | "
            f"{item.mean_mae:+.2f} | {item.median_mae:+.2f} | "
            f"{item.share_mfe_1:.1%} | {item.share_target_1:.1%} | {item.share_target_2:.1%} |"
        )

    lines += [
        "",
        "## 段级配对：回踩 − 同段对照",
        "",
        (
            "> 随机对照会因“回踩=更低的入场价”天然占优；近失对照（距线 0.15–0.6 ATR、"
            "未触碰）才是判断 alpha 是否有特殊支撑作用的关键比较。"
        ),
        "",
        "| 指标 | 有效段数 | 均值差 | 95% CI |",
        "| --- | ---: | ---: | --- |",
    ]
    for item in report.lifts:
        lines.append(
            f"| {item.metric} | {item.segments} | {item.mean_diff:+.3f} | "
            f"[{item.ci_low:+.3f}, {item.ci_high:+.3f}] |"
        )

    lines += [
        "",
        "## 止损与破线距离（ATR）",
        "",
        "| 距离 | n | P10 | P25 | P50 | P75 | P90 | >3ATR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in (report.flip, report.breaks, report.depth):
        lines.append(
            f"| {item.label} | {item.n} | {item.p10:+.2f} | {item.p25:+.2f} | "
            f"{item.p50:+.2f} | {item.p75:+.2f} | {item.p90:+.2f} | {item.share_gt_3:.1%} |"
        )

    lines += [
        "",
        "## 分年",
        "",
        "| 年份 | n | 均值 MFE | 中位 MFE | 均值 MAE | +1ATR 命中 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in report.by_year:
        lines.append(
            f"| {item.label} | {item.n} | {item.mean_mfe:+.2f} | {item.median_mfe:+.2f} | "
            f"{item.mean_mae:+.2f} | {item.share_target_1:.1%} |"
        )

    lines += [
        "",
        "## 判定",
        "",
        f"- alpha 作为支撑/阻力：{'有初步证据' if report.alpha_support else '没有足够证据'}",
        "  （要求对“近失对照”的 MFE 差与 +1ATR 差，段级配对 95% CI 下界均 > 0）。",
        "",
    ]
    return "\n".join(lines)


def _print(report: Report) -> None:
    print(
        f"{report.market} {report.interval}: segments={report.segments} events={report.events} "
        f"touch_rate={report.touch_rate:.1%}"
    )
    for item in report.reactions:
        print(
            f"{item.label:<10} n={item.n:>5} MFE={item.mean_mfe:+.2f} "
            f"MAE={item.mean_mae:+.2f} +1ATR={item.share_target_1:.1%}"
        )
    for item in report.lifts:
        print(
            f"{item.metric:<14} diff={item.mean_diff:+.3f} "
            f"CI=[{item.ci_low:+.3f},{item.ci_high:+.3f}] n={item.segments}"
        )
    print(
        f"翻转止损 P50={report.flip.p50:+.2f} P75={report.flip.p75:+.2f} "
        f">3ATR={report.flip.share_gt_3:.1%}; "
        f"破线 P50={report.breaks.p50:+.2f}"
    )
    print(f"alpha_support={report.alpha_support}")


def main(
    symbols: tuple[str, ...] = _SYMBOLS,
    *,
    market: Market = _MARKET,
    interval: str = _INTERVAL,
    cache_dir: Path = _CACHE_DIR,
    output_dir: Path = _OUTPUT_DIR,
    spec: PullbackSpec = DEFAULT_PULLBACK_SPEC,
) -> None:
    scans: dict[str, SymbolScan] = {}
    for symbol in symbols:
        frame = load_cached_frame(
            Instrument(market, symbol), interval, cache_dir=cache_dir
        )
        scans[symbol] = scan_symbol(frame, symbol, spec)
        print(
            f"{symbol:<10} bars={len(frame):>7} segments={scans[symbol].segments:>5} "
            f"events={len(scans[symbol].events):>5}"
        )

    report = analyze(scans, market=market.value, interval=interval, spec=spec)
    _print(report)

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"ALPHA_PULLBACK_BASE_RATE_{market.value}_{interval}"
    (path := output_dir / f"{stem}.json").write_text(
        json.dumps(asdict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    path.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    print(f"written: {path}")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AlphaTrend alpha_value 回踩事件研究")
    parser.add_argument("--market", choices=[item.value for item in Market], default="usdm")
    parser.add_argument("--interval", default=_INTERVAL)
    parser.add_argument("--symbols", default=",".join(_SYMBOLS))
    return parser.parse_args(argv)


if __name__ == "__main__":
    parsed = _parse_args(sys.argv[1:])
    main(
        tuple(parsed.symbols.split(",")),
        market=Market(parsed.market),
        interval=parsed.interval,
    )
