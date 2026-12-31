"""AlphaTrend 翻转前兆链（Phase 0，诊断）。

要回答的问题
------------
AlphaTrend 的 ``is_breakout`` 翻转确认时，行情往往已经走了一段。翻转前的
三个**因果可见**事件能否更早给出同方向信号，以及"提前入场"要付出什么代价：

1. ``MFI_GATE``：MFI 下穿 50（多头段）或上穿 50（空头段）——alpha 棘轮从
   托底切换为压顶/压底的**必要条件**，最早的前兆。
2. ``ALPHA_BREAK``：收盘首次跌破 ``alpha_value``（多头段）或首次站上
   ``alpha_value``（空头段）——棘轮线被收盘穿越，但棘轮仍可能扛住。
3. ``ALPHA_TURN``：``alpha_value`` 首次停止沿趋势方向推进（多头段首次不再
   上升 / 空头段首次不再下降）——棘轮开始走平或拐头，离翻转最近的前兆。

同时给出 ``FLIP`` 参考组（现状入场）与 ``CONTROL`` 同趋势段随机时点对照。

口径
----
- 趋势段：``alpha_trend_indicator`` 的 ``trend`` 符号；同符号连续 K 线为一段。
  每段只取每类前兆的**第一次**出现，避免同一前兆在段内重复计数。
- MFI 用与 AlphaTrend 内部完全相同的周期（``atr_period``，默认 8），
  因为门控就是 ``mfi >= 50``；不能用 ``oscillators.mfi_series`` 的默认 14。
- 前兆只使用 ``<= event_index`` 的 K 线；翻转根、领先根数与事件→翻转的
  价格变化是**事后标签**，仅用于诊断，不构成实时规则。
- 领先根数：``flip_index - event_index``。翻转率：在事件后仍有
  ``flip_horizon`` 根行情的样本中，下一次翻转落在 ``flip_horizon`` 内的比例。
- 前向尺：从事件收盘、按**预期翻转方向**（当前趋势的反方向）计算未来
  ``horizon`` 根内的 MFE / MAE（ATR 计），以及固定 ``stop_atr`` 止损、
  1R/2R/3R 目标、``horizon`` 根时间屏障的净 R（往返成本默认 14bp）。
- 结构止损宽度：事件收盘到趋势段极值（多头段最高 high / 空头段最低 low）
  的距离（ATR 计）。这里用的是事件时点**已经走出**的极值；趋势尚未结束时
  它会低估最终结构止损宽度，不能直接当作风险上限。
- 对照：同一趋势段内、距任一类前兆至少 ``control_gap`` 根、且距段末至少
  ``control_gap`` 根的时点，按等距抽样；方向同样按预期翻转方向。

这是**描述性诊断**：不写 evidence、不启动前向验证、不接 live。任何基于本
报告某个前兆的入场规则，都必须按项目规范重新预注册，并在独立样本验证。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_flip_lead \
    --market usdm --interval 4h
```
只读 ``.data/klines/{market}/`` 缓存，写
``.data/trade-review/ALPHA_FLIP_LEAD_{market}_{interval}.md/.json``。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.alpha_trend_indicator import alpha_trend_indicator
from ..core.atr import atr_series
from ..core.instruments import Instrument, Market
from ..core.oscillators import mfi_series
from ..research.stats import Distribution, StatsConfig, compare, summarize
from .history import load_cached_frame

_MARKET = Market.USDM
_INTERVAL = "4h"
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
_FEE = 0.0005
_SLIPPAGE = 0.0002
_COST = 2.0 * (_FEE + _SLIPPAGE)

class PrecursorKind(StrEnum):
    """翻转前兆 / 参考组 / 对照组。"""

    MFI_GATE = "mfi_gate"
    ALPHA_BREAK = "alpha_break"
    ALPHA_TURN = "alpha_turn"
    FLIP = "flip"
    CONTROL = "control"


_PRECURSOR_KINDS = (
    PrecursorKind.MFI_GATE,
    PrecursorKind.ALPHA_BREAK,
    PrecursorKind.ALPHA_TURN,
)
_COMPARISON_KINDS = (*_PRECURSOR_KINDS, PrecursorKind.FLIP)

_LABELS: dict[PrecursorKind, str] = {
    PrecursorKind.MFI_GATE: "MFI 下穿 50",
    PrecursorKind.ALPHA_BREAK: "收盘破 alpha",
    PrecursorKind.ALPHA_TURN: "alpha 停止推进",
    PrecursorKind.FLIP: "翻转确认（参考）",
    PrecursorKind.CONTROL: "同段随机对照",
}


@dataclass(frozen=True, slots=True)
class LeadSpec:
    """前兆链与反应尺的固定参数；Phase 0 之后不得在同一批样本上调参。"""

    atr_period: int = 8
    atr_multiple: float = 1.0
    warmup: int = 50
    horizon: int = 20
    flip_horizon: int = 10
    stop_atr: float = 1.0
    targets: tuple[float, ...] = (1.0, 2.0, 3.0)
    cost: float = _COST
    max_controls: int = 5
    control_gap: int = 5
    seed: int = 0
    min_samples: int = 30

    def __post_init__(self) -> None:
        if self.atr_period < 2:
            raise ValueError("atr_period 必须 >= 2")
        if self.atr_multiple <= 0.0:
            raise ValueError("atr_multiple 必须为正")
        if self.warmup < self.atr_period + 2:
            raise ValueError("warmup 必须覆盖 ATR 与 alpha 种子")
        if self.horizon < 1:
            raise ValueError("horizon 必须 >= 1")
        if self.flip_horizon < 1:
            raise ValueError("flip_horizon 必须 >= 1")
        if self.stop_atr <= 0.0:
            raise ValueError("stop_atr 必须为正")
        if not self.targets or any(target <= 0.0 for target in self.targets):
            raise ValueError("targets 必须非空且全部为正")
        if self.cost < 0.0:
            raise ValueError("cost 不能为负")
        if self.max_controls < 1:
            raise ValueError("max_controls 必须 >= 1")
        if self.control_gap < 0:
            raise ValueError("control_gap 不能为负")
        if self.min_samples < 1:
            raise ValueError("min_samples 必须 >= 1")


DEFAULT_LEAD_SPEC = LeadSpec()


@dataclass(frozen=True, slots=True)
class Segment:
    """一个同向趋势段（闭区间）。"""

    start: int
    end: int
    direction: int


@dataclass(frozen=True, slots=True)
class LeadEvent:
    """一次前兆 / 翻转参考 / 随机对照事件。"""

    symbol: str
    kind: PrecursorKind
    event_index: int
    entry_time: int
    segment_direction: int
    direction: int
    flip_index: int | None
    lead_bars: int | None
    flip_within: bool
    observable: bool
    extreme_gap_atr: float
    event_to_flip_atr: float
    mfe: float
    mae: float
    net_r: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class GroupSummary:
    """一个前兆组的领先性与前向结果。"""

    kind: PrecursorKind
    n: int
    observable_n: int
    flip_within_n: int
    flip_rate: float
    lead_bars_median: float
    lead_bars_mean: float
    event_to_flip_median: float
    event_to_flip_mean: float
    extreme_gap_median: float
    stop_le_3_share: float
    mfe_mean: float
    mae_mean: float
    net_r_mean: tuple[float, ...]
    net_r_win_rate: tuple[float, ...]
    net_r_ci_low: tuple[float, ...]
    net_r_ci_high: tuple[float, ...]
    breadth: tuple[int, ...]
    symbols_with_data: int


@dataclass(frozen=True, slots=True)
class Comparison:
    """前兆组相对同段随机对照的均值差。"""

    kind: PrecursorKind
    metric: str
    event_mean: float
    control_mean: float
    lift: float
    p_value: float
    sufficient: bool


@dataclass(frozen=True, slots=True)
class LeadReport:
    """一次翻转前兆链诊断的完整结果。"""

    market: str
    interval: str
    start: str
    end: str
    cost: float
    spec: LeadSpec
    groups: tuple[GroupSummary, ...]
    comparisons: tuple[Comparison, ...]
    by_symbol: tuple[tuple[str, tuple[GroupSummary, ...]], ...]
    by_direction: tuple[tuple[int, tuple[GroupSummary, ...]], ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "market": self.market,
            "interval": self.interval,
            "start": self.start,
            "end": self.end,
            "cost_per_trade": self.cost,
            "spec": asdict(self.spec),
            "groups": [_group_dict(group) for group in self.groups],
            "comparisons": [
                _comparison_dict(comparison) for comparison in self.comparisons
            ],
            "by_symbol": [
                {
                    "symbol": symbol,
                    "groups": [_group_dict(group) for group in groups],
                }
                for symbol, groups in self.by_symbol
            ],
            "by_direction": [
                {
                    "direction": direction,
                    "groups": [_group_dict(group) for group in groups],
                }
                for direction, groups in self.by_direction
            ],
        }


def trend_segments(
    sign: ArrayLike, *, min_index: int = 0
) -> tuple[Segment, ...]:
    """按趋势符号切分连续段；0（warmup）被跳过。"""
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


def mfi_gate_index(mfi: ArrayLike, segment: Segment) -> int | None:
    """段内 MFI 首次逆向穿越 50 的下标。

    多头段要求 ``prev >= 50`` 且 ``current < 50``；空头段镜像。
    """
    values = np.asarray(mfi, dtype=np.float64).reshape(-1)
    end = min(segment.end, int(values.size) - 1)
    for index in range(segment.start + 1, end + 1):
        current = float(values[index])
        previous = float(values[index - 1])
        if not (math.isfinite(current) and math.isfinite(previous)):
            continue
        if segment.direction > 0:
            if current < 50.0 <= previous:
                return index
        elif current > 50.0 >= previous:
            return index
    return None


def alpha_break_index(
    close: ArrayLike, alpha: ArrayLike, segment: Segment
) -> int | None:
    """段内收盘首次逆向穿越 ``alpha_value`` 的下标（要求前一根仍在趋势侧）。"""
    close_values = np.asarray(close, dtype=np.float64).reshape(-1)
    alpha_values = np.asarray(alpha, dtype=np.float64).reshape(-1)
    if close_values.size != alpha_values.size:
        raise ValueError("close 与 alpha 长度必须一致")
    end = min(segment.end, int(close_values.size) - 1)
    for index in range(segment.start + 1, end + 1):
        current_close = float(close_values[index])
        current_alpha = float(alpha_values[index])
        previous_close = float(close_values[index - 1])
        previous_alpha = float(alpha_values[index - 1])
        if not (
            math.isfinite(current_close)
            and math.isfinite(current_alpha)
            and math.isfinite(previous_close)
            and math.isfinite(previous_alpha)
        ):
            continue
        if segment.direction > 0:
            if previous_close >= previous_alpha and current_close < current_alpha:
                return index
        elif previous_close <= previous_alpha and current_close > current_alpha:
            return index
    return None


def alpha_turn_index(alpha: ArrayLike, segment: Segment) -> int | None:
    """段内 alpha 首次停止顺势推进的下标。

    多头段取首次 ``current <= previous``（棘轮不再上升），空头段取首次
    ``current >= previous``（棘轮不再下降）。走平与拐头都算，因为走平是
    棘轮失去推进力的第一根可见信号。
    """
    values = np.asarray(alpha, dtype=np.float64).reshape(-1)
    end = min(segment.end, int(values.size) - 1)
    for index in range(segment.start + 1, end + 1):
        current = float(values[index])
        previous = float(values[index - 1])
        if not (math.isfinite(current) and math.isfinite(previous)):
            continue
        if segment.direction > 0:
            if current <= previous:
                return index
        elif current >= previous:
            return index
    return None


def forward_excursion(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    index: int,
    direction: int,
    horizon: int,
) -> tuple[float, float]:
    """从 ``index`` 收盘开始、按 ``direction`` 计的 MFE / MAE（ATR 计）。

    MFE 为正，MAE 为负（不利方向）。窗口不含入场根，最多 ``horizon`` 根；
    数据不足时返回 ``(0, 0)``。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    if not (
        high_arr.size == low_arr.size == close_arr.size == atr_arr.size
    ):
        raise ValueError("high/low/close/atr 长度必须一致")
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 ±1")
    if horizon < 1:
        raise ValueError("horizon 必须 >= 1")
    last = int(close_arr.size) - 1
    stop = min(index + horizon, last)
    if index < 0 or index >= close_arr.size or stop <= index:
        return 0.0, 0.0
    unit = float(atr_arr[index])
    entry = float(close_arr[index])
    if not (math.isfinite(unit) and unit > 0.0 and math.isfinite(entry)):
        return 0.0, 0.0
    if direction > 0:
        mfe = (float(np.max(high_arr[index + 1 : stop + 1])) - entry) / unit
        mae = (float(np.min(low_arr[index + 1 : stop + 1])) - entry) / unit
    else:
        mfe = (entry - float(np.min(low_arr[index + 1 : stop + 1]))) / unit
        mae = (entry - float(np.max(high_arr[index + 1 : stop + 1]))) / unit
    return mfe, mae


def barrier_r(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    index: int,
    direction: int,
    stop_atr: float,
    target_r: float,
    horizon: int,
    cost: float,
) -> float:
    """固定 ``stop_atr`` 止损、``target_r`` 目标、``horizon`` 根屏障的净 R。

    同一根同时触及止损与目标时止损优先；到期按收盘价盯市。R 以止损距离
    ``stop_atr * ATR`` 计，成本按 ``cost * entry / (stop_atr * ATR)`` 折算。
    无法计算时返回 NaN。
    """
    high_arr = np.asarray(high, dtype=np.float64).reshape(-1)
    low_arr = np.asarray(low, dtype=np.float64).reshape(-1)
    close_arr = np.asarray(close, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    if not (
        high_arr.size == low_arr.size == close_arr.size == atr_arr.size
    ):
        raise ValueError("high/low/close/atr 长度必须一致")
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 ±1")
    if stop_atr <= 0.0 or target_r <= 0.0:
        raise ValueError("stop_atr 与 target_r 必须为正")
    if horizon < 1:
        raise ValueError("horizon 必须 >= 1")
    if cost < 0.0:
        raise ValueError("cost 不能为负")
    last = min(index + horizon, int(close_arr.size) - 1)
    if index < 0 or index >= close_arr.size or last <= index:
        return float("nan")
    unit = float(atr_arr[index])
    entry = float(close_arr[index])
    if not (math.isfinite(unit) and unit > 0.0 and math.isfinite(entry)):
        return float("nan")

    stop_distance = stop_atr * unit
    stop = entry - direction * stop_distance
    target = entry + direction * target_r * stop_distance
    gross = float("nan")
    for position in range(index + 1, last + 1):
        if direction > 0:
            hit_stop = float(low_arr[position]) <= stop
            hit_target = float(high_arr[position]) >= target
        else:
            hit_stop = float(high_arr[position]) >= stop
            hit_target = float(low_arr[position]) <= target
        if hit_stop:
            gross = -1.0
            break
        if hit_target:
            gross = target_r
            break
    if not math.isfinite(gross):
        gross = direction * (float(close_arr[last]) - entry) / stop_distance
    return gross - cost * entry / stop_distance


def _evenly_spaced(indices: Sequence[int], count: int) -> list[int]:
    """从候选下标中等距抽取至多 ``count`` 个；不足时全取。"""
    if count <= 0 or not indices:
        return []
    if len(indices) <= count:
        return list(indices)
    positions = np.linspace(0.0, float(len(indices) - 1), num=count)
    return [
        int(indices[round(float(position))]) for position in positions
    ]


def _event_for_index(
    *,
    symbol: str,
    kind: PrecursorKind,
    index: int,
    segment: Segment,
    flip_index: int | None,
    extreme_end: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    spec: LeadSpec,
) -> LeadEvent:
    """构造一个事件；所有特征只使用 ``<= index`` 的 K 线。"""
    direction = -segment.direction
    entry = float(close[index])
    unit = float(atr[index])
    if math.isfinite(unit) and unit > 0.0 and math.isfinite(entry):
        if segment.direction > 0:
            extreme = float(np.max(high[segment.start : extreme_end + 1]))
            extreme_gap = (extreme - entry) / unit
        else:
            extreme = float(np.min(low[segment.start : extreme_end + 1]))
            extreme_gap = (entry - extreme) / unit
    else:
        extreme_gap = float("nan")

    if flip_index is not None and math.isfinite(unit) and unit > 0.0:
        event_to_flip = (
            direction * (float(close[flip_index]) - entry) / unit
        )
    else:
        event_to_flip = float("nan")

    lead_bars = None if flip_index is None else flip_index - index
    flip_within = lead_bars is not None and lead_bars <= spec.flip_horizon
    observable = index + spec.flip_horizon < int(close.size)
    mfe, mae = forward_excursion(
        high,
        low,
        close,
        atr,
        index=index,
        direction=direction,
        horizon=spec.horizon,
    )
    net_r = tuple(
        barrier_r(
            high,
            low,
            close,
            atr,
            index=index,
            direction=direction,
            stop_atr=spec.stop_atr,
            target_r=target,
            horizon=spec.horizon,
            cost=spec.cost,
        )
        for target in spec.targets
    )
    return LeadEvent(
        symbol=symbol,
        kind=kind,
        event_index=index,
        entry_time=int(times[index]),
        segment_direction=segment.direction,
        direction=direction,
        flip_index=flip_index,
        lead_bars=lead_bars,
        flip_within=flip_within,
        observable=observable,
        extreme_gap_atr=extreme_gap,
        event_to_flip_atr=event_to_flip,
        mfe=mfe,
        mae=mae,
        net_r=net_r,
    )


def build_events(
    frame: DataFrame,
    symbol: str,
    spec: LeadSpec = DEFAULT_LEAD_SPEC,
) -> tuple[LeadEvent, ...]:
    """把一段行情翻译成前兆 / 翻转参考 / 随机对照事件。"""
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)

    out = alpha_trend_indicator(
        frame, atr_multiple=spec.atr_multiple, period=spec.atr_period
    )
    alpha = out["alpha_value"].to_numpy(dtype=np.float64)
    trend = out["trend"].to_numpy(dtype=np.int64)
    breakout = out["is_breakout"].to_numpy(dtype=np.bool_)
    atr = atr_series(high, low, close, period=spec.atr_period)
    # 门控用的 MFI 必须与 AlphaTrend 内部同周期，不能用 oscillators 的默认 14。
    mfi = mfi_series(high, low, close, volume, period=spec.atr_period)
    sign = np.sign(trend).astype(np.int64)
    segments = trend_segments(sign, min_index=spec.warmup)

    events: list[LeadEvent] = []
    for segment in segments:
        flip_index: int | None = segment.end + 1
        if (
            flip_index >= int(close.size)
            or not bool(breakout[flip_index])
            or int(trend[flip_index]) != -segment.direction
        ):
            flip_index = None

        finders: tuple[tuple[PrecursorKind, int | None], ...] = (
            (
                PrecursorKind.MFI_GATE,
                mfi_gate_index(mfi, segment),
            ),
            (
                PrecursorKind.ALPHA_BREAK,
                alpha_break_index(close, alpha, segment),
            ),
            (
                PrecursorKind.ALPHA_TURN,
                alpha_turn_index(alpha, segment),
            ),
        )
        precursor_indices: list[int] = []
        for kind, index in finders:
            if index is None:
                continue
            precursor_indices.append(index)
            events.append(
                _event_for_index(
                    symbol=symbol,
                    kind=kind,
                    index=index,
                    segment=segment,
                    flip_index=flip_index,
                    extreme_end=index,
                    high=high,
                    low=low,
                    close=close,
                    atr=atr,
                    times=times,
                    spec=spec,
                )
            )

        last_control = min(
            segment.end - spec.control_gap, int(close.size) - 2
        )
        eligible = [
            index
            for index in range(segment.start + 1, last_control + 1)
            if all(
                abs(index - precursor) > spec.control_gap
                for precursor in precursor_indices
            )
        ]
        for index in _evenly_spaced(eligible, spec.max_controls):
            events.append(
                _event_for_index(
                    symbol=symbol,
                    kind=PrecursorKind.CONTROL,
                    index=index,
                    segment=segment,
                    flip_index=flip_index,
                    extreme_end=index,
                    high=high,
                    low=low,
                    close=close,
                    atr=atr,
                    times=times,
                    spec=spec,
                )
            )

        if flip_index is not None:
            events.append(
                _event_for_index(
                    symbol=symbol,
                    kind=PrecursorKind.FLIP,
                    index=flip_index,
                    segment=segment,
                    flip_index=flip_index,
                    extreme_end=segment.end,
                    high=high,
                    low=low,
                    close=close,
                    atr=atr,
                    times=times,
                    spec=spec,
                )
            )

    return tuple(events)


def _mean(values: Sequence[float]) -> float:
    finite = [float(value) for value in values if math.isfinite(value)]
    return float(np.mean(finite)) if finite else float("nan")


def _median(values: Sequence[float]) -> float:
    finite = [float(value) for value in values if math.isfinite(value)]
    return float(np.median(finite)) if finite else float("nan")


def _summarize(values: Sequence[float], spec: LeadSpec) -> Distribution | None:
    finite = [float(value) for value in values if math.isfinite(value)]
    if not finite:
        return None
    return summarize(
        finite, StatsConfig(min_samples=spec.min_samples, seed=spec.seed)
    )


def summarize_group(
    kind: PrecursorKind,
    events: Sequence[LeadEvent],
    spec: LeadSpec = DEFAULT_LEAD_SPEC,
) -> GroupSummary:
    """汇总一个前兆组的领先性与前向结果。"""
    if not events:
        empty = tuple(float("nan") for _ in spec.targets)
        zeros = tuple(0 for _ in spec.targets)
        return GroupSummary(
            kind=kind,
            n=0,
            observable_n=0,
            flip_within_n=0,
            flip_rate=float("nan"),
            lead_bars_median=float("nan"),
            lead_bars_mean=float("nan"),
            event_to_flip_median=float("nan"),
            event_to_flip_mean=float("nan"),
            extreme_gap_median=float("nan"),
            stop_le_3_share=float("nan"),
            mfe_mean=float("nan"),
            mae_mean=float("nan"),
            net_r_mean=empty,
            net_r_win_rate=empty,
            net_r_ci_low=empty,
            net_r_ci_high=empty,
            breadth=zeros,
            symbols_with_data=0,
        )

    observable = [event for event in events if event.observable]
    hits = [event for event in observable if event.flip_within]
    flip_rate = len(hits) / len(observable) if observable else float("nan")
    lead_values = [
        float(event.lead_bars)
        for event in events
        if event.lead_bars is not None
    ]
    event_to_flip = [
        event.event_to_flip_atr for event in events
    ]
    gaps = [event.extreme_gap_atr for event in events]
    finite_gaps = [value for value in gaps if math.isfinite(value)]
    stop_le_3 = (
        sum(1 for value in finite_gaps if value <= 3.0) / len(finite_gaps)
        if finite_gaps
        else float("nan")
    )

    net_means: list[float] = []
    net_wins: list[float] = []
    net_ci_low: list[float] = []
    net_ci_high: list[float] = []
    breadth: list[int] = []
    symbols = sorted({event.symbol for event in events})
    for position in range(len(spec.targets)):
        values = [
            event.net_r[position]
            for event in events
            if math.isfinite(event.net_r[position])
        ]
        distribution = _summarize(values, spec)
        net_means.append(_mean(values))
        net_wins.append(
            sum(1 for value in values if value > 0.0) / len(values)
            if values
            else float("nan")
        )
        net_ci_low.append(
            distribution.ci_low if distribution is not None else float("nan")
        )
        net_ci_high.append(
            distribution.ci_high if distribution is not None else float("nan")
        )
        positive = 0
        for symbol in symbols:
            symbol_values = [
                event.net_r[position]
                for event in events
                if event.symbol == symbol
                and math.isfinite(event.net_r[position])
            ]
            if symbol_values and _mean(symbol_values) > 0.0:
                positive += 1
        breadth.append(positive)

    return GroupSummary(
        kind=kind,
        n=len(events),
        observable_n=len(observable),
        flip_within_n=len(hits),
        flip_rate=flip_rate,
        lead_bars_median=_median(lead_values),
        lead_bars_mean=_mean(lead_values),
        event_to_flip_median=_median(event_to_flip),
        event_to_flip_mean=_mean(event_to_flip),
        extreme_gap_median=_median(gaps),
        stop_le_3_share=stop_le_3,
        mfe_mean=_mean([event.mfe for event in events]),
        mae_mean=_mean([event.mae for event in events]),
        net_r_mean=tuple(net_means),
        net_r_win_rate=tuple(net_wins),
        net_r_ci_low=tuple(net_ci_low),
        net_r_ci_high=tuple(net_ci_high),
        breadth=tuple(breadth),
        symbols_with_data=len(symbols),
    )


def _metric_value(event: LeadEvent, metric: str) -> float:
    if metric == "mfe":
        return event.mfe
    if metric == "mae":
        return event.mae
    return float("nan")


def build_comparisons(
    events: Sequence[LeadEvent],
    controls: Sequence[LeadEvent],
    spec: LeadSpec = DEFAULT_LEAD_SPEC,
) -> tuple[Comparison, ...]:
    """每个前兆组 × 每个指标，相对同段随机对照做置换检验。"""
    config = StatsConfig(min_samples=spec.min_samples, seed=spec.seed)
    comparisons: list[Comparison] = []
    for kind in _COMPARISON_KINDS:
        group = [event for event in events if event.kind == kind]
        for metric in ("mfe", "mae"):
            event_values = [
                value
                for value in (_metric_value(event, metric) for event in group)
                if math.isfinite(value)
            ]
            control_values = [
                value
                for value in (
                    _metric_value(event, metric) for event in controls
                )
                if math.isfinite(value)
            ]
            if not event_values or not control_values:
                continue
            report = compare(event_values, control_values, config)
            comparisons.append(
                Comparison(
                    kind=kind,
                    metric=metric,
                    event_mean=report.pattern.mean,
                    control_mean=report.baseline.mean,
                    lift=report.lift,
                    p_value=report.p_value,
                    sufficient=report.sufficient,
                )
            )
        for position, target in enumerate(spec.targets):
            event_values = [
                event.net_r[position]
                for event in group
                if math.isfinite(event.net_r[position])
            ]
            control_values = [
                event.net_r[position]
                for event in controls
                if math.isfinite(event.net_r[position])
            ]
            if not event_values or not control_values:
                continue
            report = compare(event_values, control_values, config)
            comparisons.append(
                Comparison(
                    kind=kind,
                    metric=f"net_{target:g}R",
                    event_mean=report.pattern.mean,
                    control_mean=report.baseline.mean,
                    lift=report.lift,
                    p_value=report.p_value,
                    sufficient=report.sufficient,
                )
            )
    return tuple(comparisons)


def analyze(
    events: Sequence[LeadEvent],
    *,
    market: str,
    interval: str,
    spec: LeadSpec = DEFAULT_LEAD_SPEC,
) -> LeadReport:
    """汇总全部事件；事件为空时抛 ValueError。"""
    if not events:
        raise ValueError("没有产生任何样本，无法汇总")

    controls = [
        event for event in events if event.kind == PrecursorKind.CONTROL
    ]
    groups = tuple(
        summarize_group(
            kind, [event for event in events if event.kind == kind], spec
        )
        for kind in PrecursorKind
    )
    comparisons = build_comparisons(events, controls, spec)
    symbols = sorted({event.symbol for event in events})
    by_symbol = tuple(
        (
            symbol,
            tuple(
                summarize_group(
                    kind,
                    [
                        event
                        for event in events
                        if event.symbol == symbol and event.kind == kind
                    ],
                    spec,
                )
                for kind in PrecursorKind
            ),
        )
        for symbol in symbols
    )
    by_direction = tuple(
        (
            direction,
            tuple(
                summarize_group(
                    kind,
                    [
                        event
                        for event in events
                        if event.direction == direction and event.kind == kind
                    ],
                    spec,
                )
                for kind in PrecursorKind
            ),
        )
        for direction in (-1, 1)
    )
    times = sorted(event.entry_time for event in events)
    return LeadReport(
        market=market,
        interval=interval,
        start=datetime.fromtimestamp(times[0], tz=UTC).isoformat(),
        end=datetime.fromtimestamp(times[-1], tz=UTC).isoformat(),
        cost=spec.cost,
        spec=spec,
        groups=groups,
        comparisons=comparisons,
        by_symbol=by_symbol,
        by_direction=by_direction,
    )


def _group_dict(group: GroupSummary) -> dict[str, object]:
    payload = asdict(group)
    payload["kind"] = group.kind.value
    return payload


def _comparison_dict(comparison: Comparison) -> dict[str, object]:
    payload = asdict(comparison)
    payload["kind"] = comparison.kind.value
    return payload


def _fmt_net(value: float) -> str:
    return "—" if not math.isfinite(value) else f"{value:+.3f}R"


def _fmt_atr(value: float) -> str:
    return "—" if not math.isfinite(value) else f"{value:+.2f} ATR"


def _fmt_number(value: float) -> str:
    return "—" if not math.isfinite(value) else f"{value:.1f}"


def _fmt_rate(value: float) -> str:
    return "—" if not math.isfinite(value) else f"{value:.1%}"


def _metric_label(metric: str) -> str:
    if metric.startswith("net_"):
        return f"{metric[4:]} 净"
    return metric.upper()


def _group_of(report: LeadReport, kind: PrecursorKind) -> GroupSummary:
    return next(group for group in report.groups if group.kind == kind)


def _net_columns(group: GroupSummary) -> str:
    return " | ".join(_fmt_net(value) for value in group.net_r_mean)


def _win_columns(group: GroupSummary) -> str:
    return "/".join(_fmt_rate(value) for value in group.net_r_win_rate)


def _breadth_columns(group: GroupSummary) -> str:
    return "; ".join(
        f"{value}/{group.symbols_with_data}" for value in group.breadth
    )


def _outcome_row(group: GroupSummary) -> str:
    return (
        f"| {_LABELS[group.kind]} | {group.n} | "
        f"{_fmt_atr(group.mfe_mean)} | {_fmt_atr(group.mae_mean)} | "
        f"{_net_columns(group)} | {_win_columns(group)} | "
        f"{_breadth_columns(group)} |"
    )


def _direction_label(direction: int) -> str:
    return "做多（预期翻转向上）" if direction > 0 else "做空（预期翻转向下）"


def render_markdown(report: LeadReport) -> str:
    """把诊断结果渲染成可读的 Markdown。"""
    lines = [
        "# AlphaTrend 翻转前兆链（Phase 0 诊断）",
        "",
        f"- 市场 / 周期：{report.market} / {report.interval}",
        f"- 区间：{report.start} → {report.end}",
        (
            f"- 成本：往返 {report.cost * 100:.2f}%"
            "（已从净 R 中扣除）"
        ),
        (
            f"- 前向窗口：{report.spec.horizon} 根；"
            f"翻转判据窗口：{report.spec.flip_horizon} 根；"
            f"止损：{report.spec.stop_atr:g} ATR；"
            f"目标："
            + "/".join(f"{target:g}R" for target in report.spec.targets)
        ),
        "",
        (
            "> 描述性诊断：不写 evidence、不启动前向验证、不接 live。"
            " 任何入场规则必须重新预注册。"
        ),
        "",
        "## 领先性",
        "",
        (
            f"| 前兆 | n | 可观察 | 翻转@{report.spec.flip_horizon}根 | "
            "领先中位根数 | 事件→翻转中位 ATR | 距极值中位 ATR | "
            "结构止损≤3ATR |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for kind in PrecursorKind:
        group = _group_of(report, kind)
        lines.append(
            f"| {_LABELS[kind]} | {group.n} | {group.observable_n} | "
            f"{_fmt_rate(group.flip_rate)} | "
            f"{_fmt_number(group.lead_bars_median)} | "
            f"{_fmt_atr(group.event_to_flip_median)} | "
            f"{_fmt_atr(group.extreme_gap_median)} | "
            f"{_fmt_rate(group.stop_le_3_share)} |"
        )

    lines += [
        "",
        "## 前向结果",
        "",
        (
            "| 前兆 | n | MFE均值 | MAE均值 | "
            + " | ".join(
                f"{target:g}R净" for target in report.spec.targets
            )
            + " | 胜率 "
            + "/".join(f"{target:g}R" for target in report.spec.targets)
            + " | 广度 "
            + "/".join(f"{target:g}R" for target in report.spec.targets)
            + " |"
        ),
        "| --- | ---: | ---: | ---: | "
        + " | ".join("---:" for _ in report.spec.targets)
        + " | --- | --- |",
    ]
    for kind in PrecursorKind:
        lines.append(_outcome_row(_group_of(report, kind)))

    lines += [
        "",
        "## 对照比较",
        "",
        "| 前兆 | 指标 | 事件均值 | 对照均值 | lift | p | 样本足够 |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for comparison in report.comparisons:
        lines.append(
            f"| {_LABELS[comparison.kind]} | "
            f"{_metric_label(comparison.metric)} | "
            f"{_fmt_net(comparison.event_mean)} | "
            f"{_fmt_net(comparison.control_mean)} | "
            f"{_fmt_net(comparison.lift)} | "
            f"{comparison.p_value:.3g} | "
            f"{'是' if comparison.sufficient else '否'} |"
        )

    lines += [
        "",
        "## 按品种",
        "",
        "| 品种 | 前兆 | n | "
        + " | ".join(f"{target:g}R净" for target in report.spec.targets)
        + " |",
        "| --- | --- | ---: | "
        + " | ".join("---:" for _ in report.spec.targets)
        + " |",
    ]
    for symbol, groups in report.by_symbol:
        for group in groups:
            lines.append(
                f"| {symbol} | {_LABELS[group.kind]} | {group.n} | "
                f"{_net_columns(group)} |"
            )

    lines += [
        "",
        "## 按方向",
        "",
        "| 方向 | 前兆 | n | "
        + " | ".join(f"{target:g}R净" for target in report.spec.targets)
        + " |",
        "| --- | --- | ---: | "
        + " | ".join("---:" for _ in report.spec.targets)
        + " |",
    ]
    for direction, groups in report.by_direction:
        for group in groups:
            lines.append(
                f"| {_direction_label(direction)} | {_LABELS[group.kind]} | "
                f"{group.n} | {_net_columns(group)} |"
            )

    lines += [
        "",
        "## 读数提示",
        "",
        (
            "- “距极值”使用事件时点已经走出的段内极值；趋势尚未结束时，"
            "它会低估最终结构止损宽度。"
        ),
        (
            "- 翻转率与净 R 必须一起看：提前越多，翻转率越低，"
            "前向净 R 越接近随机对照。"
        ),
        (
            "- 事件→翻转中位 ATR 为正，说明该前兆到翻转之间价格仍在"
            "预期方向运行；为负说明前兆后先逆向运动。"
        ),
        (
            "- 只有相对对照有稳定 lift、跨品种广度足够、且结构止损可控制在"
            " 3 ATR 内的前兆，才值得进入预注册。"
        ),
        "",
    ]
    return "\n".join(lines)


def _print_summary(report: LeadReport) -> None:
    print(
        f"{report.market} {report.interval}: "
        f"cost={report.cost:.4%} horizon={report.spec.horizon} "
        f"flip_horizon={report.spec.flip_horizon}"
    )
    for kind in PrecursorKind:
        group = _group_of(report, kind)
        net = "/".join(f"{value:+.3f}" for value in group.net_r_mean)
        print(
            f"{_LABELS[kind]:<16} n={group.n:>5} "
            f"flip={_fmt_rate(group.flip_rate):>7} "
            f"lead={_fmt_number(group.lead_bars_median):>6} "
            f"gap={_fmt_atr(group.extreme_gap_median):>10} "
            f"net={net}"
        )


def main(
    symbols: Sequence[str] = _SYMBOLS,
    *,
    market: Market = _MARKET,
    interval: str = _INTERVAL,
    cache_dir: Path = _CACHE_DIR,
    output_dir: Path = _OUTPUT_DIR,
    spec: LeadSpec = DEFAULT_LEAD_SPEC,
) -> None:
    events: list[LeadEvent] = []
    for symbol in symbols:
        frame = load_cached_frame(
            Instrument(market, symbol), interval, cache_dir=cache_dir
        )
        symbol_events = build_events(frame, symbol, spec)
        events.extend(symbol_events)
        print(
            f"{symbol:<10} bars={len(frame):>7} "
            f"events={len(symbol_events):>5}"
        )

    report = analyze(
        events, market=market.value, interval=interval, spec=spec
    )
    _print_summary(report)

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"ALPHA_FLIP_LEAD_{market.value}_{interval}"
    path = output_dir / f"{stem}.json"
    path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    path.with_suffix(".md").write_text(
        render_markdown(report), encoding="utf-8"
    )
    print(f"written: {path}")


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AlphaTrend 翻转前兆链诊断"
    )
    parser.add_argument(
        "--market",
        choices=[market.value for market in Market],
        default="usdm",
    )
    parser.add_argument("--interval", default=_INTERVAL)
    parser.add_argument("--symbols", default=",".join(_SYMBOLS))
    return parser.parse_args(list(argv))


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    main(
        tuple(args.symbols.split(",")),
        market=Market(args.market),
        interval=args.interval,
    )
