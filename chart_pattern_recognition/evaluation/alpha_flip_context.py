"""AlphaTrend 翻转前的技术面上下文：诊断报告（探索性，不写 evidence）。

要回答的问题
------------
`is_breakout` 由空翻多 / 多翻空时，**翻转前已经可见**的 MACD、量能、OBV、
MFI 背离与摆动结构，能不能区分"会走远"的翻转与"立刻被反手"的翻转？

口径
----
- 信号与持仓：与 `alpha_breakout_5m.flip_trades` 一致 —— 突破根收盘入场，
  下一反向突破根收盘平仓；单仓、永远在场。方向由 `trend` 符号决定。
- 风险单位：入场根 ATR（period=8，与 AlphaTrend 内部一致）。
  ``r_gross = direction * (exit - entry) / ATR``，
  ``r_net = r_gross - cost * entry / ATR``。默认往返成本 14bp。
- 特征只使用 ``<= entry_index`` 的 K 线：入场价就是该根收盘，因此不存在前视。
- 摆动点与背离复用 `analysis.swings` / `analysis.divergence`，只取
  ``confirm_index <= entry_index`` 的最近事件。
- 这是**单变量分层诊断**：分箱只描述条件分布，AUC 的 p 值用 Mann-Whitney
  正态近似并做 BH-FDR 校正。任何"用这些特征过滤信号"的实盘假设，都必须按
  项目规范重新预注册，不能直接用本报告的某个分箱当策略。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_flip_context \
    --market usdm --interval 4h
```
只读 ``.data/klines/{market}/`` 缓存，写
``.data/trade-review/ALPHA_FLIP_CONTEXT_{market}_{interval}.md/.json``。
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..alpha_trend_indicator import alpha_trend_indicator
from ..analysis.divergence import DivergenceEvent, detect_divergences
from ..analysis.swings import detect_swings
from ..atr import atr_series, ema_series
from ..instruments import Instrument, Market
from ..oscillators import mfi_series
from ..zigzag import PivotKind
from .alpha_breakout_structure import (
    DEFAULT_STRUCTURE_SPEC,
    StructureSpec,
    SwingTimeline,
)
from .alpha_breakout_structure import (
    extract_features as extract_structure_features,
)
from .history import load_cached_frame
from .stats import StatsConfig, summarize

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
_STATS = StatsConfig(min_samples=30)
_MIN_BIN_SAMPLES = 20

NUMERIC_FEATURES: tuple[str, ...] = (
    "macd_line_atr",
    "macd_hist_atr",
    "macd_hist_slope_atr",
    "macd_cross_age",
    "mfi_signed",
    "vol_ratio",
    "vol_z",
    "obv_slope",
    "atr_pct_rank",
    "breakout_margin_atr",
    "range_pos",
    "range_width_atr",
    "compression",
    "trend_align",
    "macd_line_align",
    "macd_hist_align",
    "mfi_align",
    "structure_align",
)

CATEGORICAL_FEATURES: tuple[str, ...] = (
    "mfi_divergence",
    "macd_divergence",
)


@dataclass(frozen=True, slots=True)
class ContextSpec:
    """特征窗口与成本参数；诊断口径一旦固定，不在同一批样本上反复调参。"""

    atr_period: int = 8
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    mfi_period: int = 14
    ema_trend: int = 200
    short_window: int = 20
    long_window: int = 100
    volatility_window: int = 500
    divergence_lookback: int = 100
    cost: float = _COST
    train_split: float = 0.7
    structure: StructureSpec = DEFAULT_STRUCTURE_SPEC

    def __post_init__(self) -> None:
        if self.atr_period < 2:
            raise ValueError("atr_period 必须 >= 2")
        if not 0 < self.macd_fast < self.macd_slow:
            raise ValueError("MACD 需要 0 < fast < slow")
        if self.macd_signal < 1:
            raise ValueError("macd_signal 必须 >= 1")
        if self.mfi_period < 2:
            raise ValueError("mfi_period 必须 >= 2")
        if self.ema_trend < 2:
            raise ValueError("ema_trend 必须 >= 2")
        if self.short_window < 2 or self.long_window <= self.short_window:
            raise ValueError("需要 2 <= short_window < long_window")
        if self.volatility_window < 2:
            raise ValueError("volatility_window 必须 >= 2")
        if self.divergence_lookback < 1:
            raise ValueError("divergence_lookback 必须 >= 1")
        if self.cost < 0.0:
            raise ValueError("cost 不能为负")
        if not 0.0 < self.train_split < 1.0:
            raise ValueError("train_split 必须在 (0, 1) 内")

    @property
    def min_index(self) -> int:
        """所有滚动窗口都走完、特征可取的最早下标。"""
        return max(
            self.atr_period + 2,
            self.macd_slow + self.macd_signal,
            self.ema_trend,
            self.volatility_window + 1,
            self.long_window + 1,
            self.structure.min_index,
        )


DEFAULT_CONTEXT_SPEC = ContextSpec()


@dataclass(frozen=True, slots=True)
class FlipFeatures:
    """翻转根收盘时可见的技术面上下文（全部为因果特征）。"""

    macd_line_atr: float
    macd_hist_atr: float
    macd_hist_slope_atr: float
    macd_cross_age: float
    trend_align: float
    macd_line_align: float
    macd_hist_align: float
    mfi_signed: float
    mfi_align: float
    vol_ratio: float
    vol_z: float
    obv_slope: float
    atr_pct_rank: float
    breakout_margin_atr: float
    range_pos: float
    range_width_atr: float
    compression: float
    structure_align: float
    mfi_divergence: str
    macd_divergence: str


@dataclass(frozen=True, slots=True)
class FlipSample:
    """一次翻转交易及其入场时的上下文特征。"""

    symbol: str
    entry_index: int
    exit_index: int
    entry_time: int
    direction: int
    bars: int
    entry_price: float
    atr: float
    r_gross: float
    r_net: float
    features: FlipFeatures

    @property
    def is_win(self) -> bool:
        return self.r_net > 0.0

    def value(self, name: str) -> float:
        return float(getattr(self.features, name))

    def label(self, name: str) -> str:
        return str(getattr(self.features, name))


@dataclass(frozen=True, slots=True)
class DivergenceIndex:
    """按 ``confirm_index`` 排序的背离事件索引，回答"当时最后一条已确认背离"。"""

    events: tuple[DivergenceEvent, ...]
    confirm: NDArray[np.int64]

    @classmethod
    def from_events(cls, events: Sequence[DivergenceEvent]) -> DivergenceIndex:
        ordered = tuple(sorted(events, key=lambda item: item.confirm_index))
        confirm = np.array([item.confirm_index for item in ordered], dtype=np.int64)
        return cls(events=ordered, confirm=confirm)

    def label(self, index: int, *, direction: int, lookback: int) -> str:
        """返回 ``{kind}_{aligned|opposite}``；窗口外或未确认返回 ``none``。"""
        position = bisect_right(self.confirm, index)
        if position == 0:
            return "none"
        event = self.events[position - 1]
        if index - event.confirm_index > lookback:
            return "none"
        align = "aligned" if direction * event.direction > 0 else "opposite"
        return f"{event.kind.value}_{align}"


@dataclass(frozen=True, slots=True)
class FeatureContext:
    """整段行情预计算的特征序列，避免每个事件重复 O(n) 计算。"""

    atr: NDArray[np.float64]
    macd_line: NDArray[np.float64]
    macd_hist: NDArray[np.float64]
    macd_cross_age: NDArray[np.float64]
    mfi: NDArray[np.float64]
    obv: NDArray[np.float64]
    log_volume: NDArray[np.float64]
    ema_trend: NDArray[np.float64]
    atr_pct: NDArray[np.float64]
    highs: SwingTimeline
    lows: SwingTimeline
    mfi_divergences: DivergenceIndex
    macd_divergences: DivergenceIndex


@dataclass(frozen=True, slots=True)
class Bin:
    """一个特征分箱的条件分布。"""

    label: str
    n: int
    win_rate: float
    mean_gross: float
    mean_net: float
    median_net: float


def macd_series(
    close: NDArray[np.float64],
    *,
    fast: int,
    slow: int,
    signal: int,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """返回 MACD 线、信号线、柱状图；warmup 区为 NaN。

    复用 `ema_series` 的唯一 EMA 算术；信号线在 MACD 线首个有效值之后重新播种，
    因此不存在"用 NaN 参与 EMA"的隐式填充。
    """
    if not 0 < fast < slow:
        raise ValueError("MACD 需要 0 < fast < slow")
    if signal < 1:
        raise ValueError("signal 必须 >= 1")

    line = ema_series(close, period=fast) - ema_series(close, period=slow)
    signal_line = np.full(close.shape, np.nan, dtype=np.float64)
    valid = np.flatnonzero(np.isfinite(line))
    if valid.size >= signal:
        signal_line[valid] = ema_series(line[valid], period=signal)
    return line, signal_line, line - signal_line


def obv_series(
    close: NDArray[np.float64],
    volume: NDArray[np.float64],
) -> NDArray[np.float64]:
    """能量潮：收盘涨记正量、跌记负量，首根为 0。"""
    if close.shape != volume.shape:
        raise ValueError("close 与 volume 长度必须一致")
    if close.size == 0:
        return np.zeros(0, dtype=np.float64)
    direction = np.sign(np.diff(close, prepend=close[0]))
    return np.cumsum(direction * volume).astype(np.float64)


def flip_r(
    *,
    direction: int,
    entry_price: float,
    exit_price: float,
    atr: float,
    cost: float,
) -> tuple[float, float]:
    """按入场 ATR 归一化的毛 / 净 R。"""
    if direction not in (-1, 1):
        raise ValueError("direction 必须是 ±1")
    if not math.isfinite(atr) or atr <= 0.0:
        raise ValueError("atr 必须为正的有限数")
    gross = direction * (exit_price - entry_price) / atr
    net = gross - cost * entry_price / atr
    return gross, net


def build_context(frame: DataFrame, spec: ContextSpec = DEFAULT_CONTEXT_SPEC) -> FeatureContext:
    """预计算整段行情的指标与结构事件。"""
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)

    atr = atr_series(high, low, close, period=spec.atr_period)
    mfi = mfi_series(high, low, close, volume, period=spec.mfi_period)
    line, _signal, histogram = macd_series(
        close, fast=spec.macd_fast, slow=spec.macd_slow, signal=spec.macd_signal
    )
    swings = detect_swings(frame, atr)
    return FeatureContext(
        atr=atr,
        macd_line=line,
        macd_hist=histogram,
        macd_cross_age=_cross_age(histogram),
        mfi=mfi,
        obv=obv_series(close, volume),
        log_volume=np.log1p(volume),
        ema_trend=ema_series(close, period=spec.ema_trend),
        atr_pct=atr / close,
        highs=SwingTimeline.of(swings, PivotKind.HIGH),
        lows=SwingTimeline.of(swings, PivotKind.LOW),
        mfi_divergences=DivergenceIndex.from_events(
            detect_divergences(swings, mfi, atr).events
        ),
        macd_divergences=DivergenceIndex.from_events(
            detect_divergences(swings, histogram, atr).events
        ),
    )


def _cross_age(histogram: NDArray[np.float64]) -> NDArray[np.float64]:
    """柱状图当前符号已连续保持多少根；符号翻转当根为 0。"""
    age = np.full(histogram.shape, np.nan, dtype=np.float64)
    last_sign = 0.0
    current = 0.0
    for index in range(histogram.size):
        value = float(histogram[index])
        if not math.isfinite(value):
            continue
        sign = 1.0 if value > 0.0 else (-1.0 if value < 0.0 else 0.0)
        if sign == 0.0 or last_sign == 0.0 or sign != last_sign:
            current = 0.0
        else:
            current += 1.0
        age[index] = current
        last_sign = sign
    return age


def build_samples(
    frame: DataFrame,
    symbol: str,
    spec: ContextSpec = DEFAULT_CONTEXT_SPEC,
) -> list[FlipSample]:
    """把整段行情的 `is_breakout` 翻转翻译成带上下文特征的样本。"""
    out = alpha_trend_indicator(frame, atr_multiple=1.0, period=spec.atr_period)
    breakout = out["is_breakout"].to_numpy(dtype=np.bool_)
    trend = out["trend"].to_numpy(dtype=np.int64)
    times = frame["time"].to_numpy(dtype=np.int64)
    close = frame["close"].to_numpy(dtype=np.float64)
    context = build_context(frame, spec)

    samples: list[FlipSample] = []
    for left, right in itertools.pairwise(np.flatnonzero(breakout)):
        entry_index = int(left)
        exit_index = int(right)
        direction = 1 if trend[entry_index] > 0 else -1
        features = extract_features(frame, context, entry_index, direction, spec)
        if features is None:
            continue
        gross, net = flip_r(
            direction=direction,
            entry_price=float(close[entry_index]),
            exit_price=float(close[exit_index]),
            atr=float(context.atr[entry_index]),
            cost=spec.cost,
        )
        samples.append(
            FlipSample(
                symbol=symbol,
                entry_index=entry_index,
                exit_index=exit_index,
                entry_time=int(times[entry_index]),
                direction=direction,
                bars=exit_index - entry_index,
                entry_price=float(close[entry_index]),
                atr=float(context.atr[entry_index]),
                r_gross=gross,
                r_net=net,
                features=features,
            )
        )
    return samples


def extract_features(
    frame: DataFrame,
    context: FeatureContext,
    index: int,
    direction: int,
    spec: ContextSpec = DEFAULT_CONTEXT_SPEC,
) -> FlipFeatures | None:
    """计算 ``index`` 根收盘时的上下文；窗口不足或关键值为 NaN 时返回 None。"""
    if index < spec.min_index or index >= len(frame):
        return None

    atr_now = float(context.atr[index])
    macd_line = float(context.macd_line[index])
    macd_hist = float(context.macd_hist[index])
    mfi_now = float(context.mfi[index])
    ema_now = float(context.ema_trend[index])
    if not (
        math.isfinite(atr_now)
        and atr_now > 0.0
        and math.isfinite(macd_line)
        and math.isfinite(macd_hist)
        and math.isfinite(mfi_now)
        and math.isfinite(ema_now)
    ):
        return None

    structure = extract_structure_features(
        frame,
        context.atr,
        index,
        direction,
        context.highs,
        context.lows,
        spec.structure,
    )
    if structure is None:
        return None

    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)
    short = slice(index - spec.short_window, index)
    long = slice(index - spec.long_window, index)
    mean_short = float(volume[short].mean())
    mean_long = float(volume[long].mean())
    std_long = float(context.log_volume[long].std())
    vol_ratio = float(volume[index] / mean_short) if mean_short > 0.0 else float("nan")
    vol_z = (
        float((context.log_volume[index] - context.log_volume[long].mean()) / std_long)
        if std_long > 0.0
        else float("nan")
    )
    obv_slope = (
        direction * float(context.obv[index] - context.obv[index - spec.long_window])
        / (spec.long_window * mean_long)
        if mean_long > 0.0
        else float("nan")
    )

    rank_window = context.atr_pct[index - spec.volatility_window : index]
    finite_rank = rank_window[np.isfinite(rank_window)]
    atr_pct_rank = (
        float(np.count_nonzero(finite_rank < float(context.atr_pct[index])) / finite_rank.size)
        if finite_rank.size > 0
        else float("nan")
    )

    return FlipFeatures(
        macd_line_atr=macd_line / atr_now,
        macd_hist_atr=macd_hist / atr_now,
        macd_hist_slope_atr=(macd_hist - float(context.macd_hist[index - 3])) / atr_now,
        macd_cross_age=float(context.macd_cross_age[index]),
        trend_align=float(direction * np.sign(float(close[index]) - ema_now)),
        macd_line_align=float(direction * np.sign(macd_line)),
        macd_hist_align=float(direction * np.sign(macd_hist)),
        mfi_signed=direction * (mfi_now - 50.0),
        mfi_align=float(direction * np.sign(mfi_now - 50.0)),
        vol_ratio=vol_ratio,
        vol_z=vol_z,
        obv_slope=obv_slope,
        atr_pct_rank=atr_pct_rank,
        breakout_margin_atr=structure.breakout_margin_atr,
        range_pos=structure.range_pos,
        range_width_atr=structure.range_width_atr,
        compression=structure.compression,
        structure_align=direction * structure.structure_dir,
        mfi_divergence=context.mfi_divergences.label(
            index, direction=direction, lookback=spec.divergence_lookback
        ),
        macd_divergence=context.macd_divergences.label(
            index, direction=direction, lookback=spec.divergence_lookback
        ),
    )


def _quantile_edges(values: NDArray[np.float64]) -> NDArray[np.float64]:
    finite = values[np.isfinite(values)]
    if finite.size < 2:
        return np.empty(0, dtype=np.float64)
    return np.unique(np.quantile(finite, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]))


def _bin_position(value: float, edges: NDArray[np.float64]) -> int:
    """返回分箱下标；非有限值返回 -1（缺失桶）。越界值钳在首/末箱。"""
    if not math.isfinite(value):
        return -1
    if edges.size < 2:
        return 0
    position = int(np.searchsorted(edges, value, side="right")) - 1
    return min(max(position, 0), edges.size - 2)


def _bin_label(position: int, edges: NDArray[np.float64]) -> str:
    if edges.size < 2:
        return "[全部]"
    low = float(edges[position])
    high = float(edges[position + 1])
    bracket = "]" if position == edges.size - 2 else ")"
    return f"[{low:.4g}, {high:.4g}{bracket}"


def _make_bin(label: str, samples: Sequence[FlipSample]) -> Bin:
    n = len(samples)
    if n == 0:
        return Bin(label=label, n=0, win_rate=0.0, mean_gross=0.0, mean_net=0.0, median_net=0.0)
    net = np.array([sample.r_net for sample in samples], dtype=np.float64)
    gross = np.array([sample.r_gross for sample in samples], dtype=np.float64)
    return Bin(
        label=label,
        n=n,
        win_rate=float(np.count_nonzero(net > 0.0) / n),
        mean_gross=float(gross.mean()),
        mean_net=float(net.mean()),
        median_net=float(np.median(net)),
    )


def quintile_bins(samples: Sequence[FlipSample], name: str) -> list[Bin]:
    """按特征五分位分箱；NaN 单独成桶。边界左闭右开，末箱右闭。"""
    values = np.array([sample.value(name) for sample in samples], dtype=np.float64)
    edges = _quantile_edges(values)
    positions = np.array([_bin_position(float(value), edges) for value in values], dtype=np.int64)
    count = max(edges.size - 1, 1)
    bins = [
        _make_bin(
            _bin_label(position, edges),
            [sample for sample, pos in zip(samples, positions, strict=True) if pos == position],
        )
        for position in range(count)
    ]
    missing = [
        sample for sample, pos in zip(samples, positions, strict=True) if pos == -1
    ]
    if missing:
        bins.append(_make_bin("缺失", missing))
    return bins


def categorical_bins(samples: Sequence[FlipSample], name: str) -> list[Bin]:
    """按字符串特征分桶，按标签字典序输出。"""
    groups: dict[str, list[FlipSample]] = {}
    for sample in samples:
        groups.setdefault(sample.label(name), []).append(sample)
    return [_make_bin(label, groups[label]) for label in sorted(groups)]


def auc(winners: ArrayLike, losers: ArrayLike) -> float:
    """胜率方向的秩和 AUC：随机取一笔盈利与一笔亏损，前者特征更大的概率。"""
    win = np.asarray(winners, dtype=np.float64).reshape(-1)
    lose = np.asarray(losers, dtype=np.float64).reshape(-1)
    win = win[np.isfinite(win)]
    lose = lose[np.isfinite(lose)]
    if win.size == 0 or lose.size == 0:
        return float("nan")
    combined = np.concatenate([win, lose])
    ranks = pd.Series(combined).rank(method="average").to_numpy(dtype=np.float64)
    rank_sum = float(ranks[: win.size].sum())
    return (rank_sum - win.size * (win.size + 1) / 2.0) / (win.size * lose.size)


def auc_p_value(auc_value: float, n_winners: int, n_losers: int) -> float:
    """Mann-Whitney 正态近似的双侧 p 值。"""
    if n_winners <= 0 or n_losers <= 0 or not math.isfinite(auc_value):
        return 1.0
    standard_error = math.sqrt((n_winners + n_losers + 1) / (12.0 * n_winners * n_losers))
    z_value = (auc_value - 0.5) / standard_error
    return min(1.0, math.erfc(abs(z_value) / math.sqrt(2.0)))


def bh_fdr(p_values: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg 校正，返回与输入同序的 q 值。"""
    count = len(p_values)
    if count == 0:
        return []
    order = sorted(range(count), key=lambda index: p_values[index])
    adjusted = [1.0] * count
    running = 1.0
    for rank in range(count - 1, -1, -1):
        index = order[rank]
        value = p_values[index] * count / (rank + 1)
        running = min(running, value)
        adjusted[index] = min(running, 1.0)
    return adjusted


def best_bin_holdout(
    samples: Sequence[FlipSample],
    name: str,
    split_time: int,
    *,
    min_samples: int = _STATS.min_samples,
    min_bin: int = _MIN_BIN_SAMPLES,
) -> tuple[Bin, Bin] | None:
    """训练段挑净收益最高的分箱，用同一分位边界在 holdout 重算。"""
    train = [sample for sample in samples if sample.entry_time < split_time]
    test = [sample for sample in samples if sample.entry_time >= split_time]
    if len(train) < min_samples or len(test) < min_samples:
        return None

    train_values = np.array([sample.value(name) for sample in train], dtype=np.float64)
    edges = _quantile_edges(train_values)
    if edges.size < 2:
        return None
    positions = np.array(
        [_bin_position(float(value), edges) for value in train_values], dtype=np.int64
    )
    candidates: list[tuple[int, Bin]] = []
    for position in range(edges.size - 1):
        members = [
            sample
            for sample, pos in zip(train, positions, strict=True)
            if pos == position
        ]
        if len(members) >= min_bin:
            candidates.append((position, _make_bin(_bin_label(position, edges), members)))
    if not candidates:
        return None

    position, best = max(candidates, key=lambda item: item[1].mean_net)
    held_members = [
        sample
        for sample in test
        if _bin_position(sample.value(name), edges) == position
    ]
    return best, _make_bin(best.label, held_members)


def _period_row(year: int, label: str, samples: Sequence[FlipSample]) -> PeriodBin:
    net = np.array([sample.r_net for sample in samples], dtype=np.float64)
    return PeriodBin(
        year=year,
        label=label,
        n=len(samples),
        win_rate=float(np.count_nonzero(net > 0.0) / len(samples)),
        mean_net=float(net.mean()),
    )


def year_bins(
    samples: Sequence[FlipSample],
    name: str,
    *,
    numeric_median_split: bool = False,
    min_bin: int = _MIN_BIN_SAMPLES,
) -> tuple[PeriodBin, ...]:
    """按年份分桶；数值特征用当年中位数切成低/高两组，类别特征按标签分组。"""
    grouped: dict[int, list[FlipSample]] = {}
    for sample in samples:
        year = datetime.fromtimestamp(sample.entry_time, tz=UTC).year
        grouped.setdefault(year, []).append(sample)

    rows: list[PeriodBin] = []
    for year in sorted(grouped):
        members = grouped[year]
        if numeric_median_split:
            values = np.array([sample.value(name) for sample in members], dtype=np.float64)
            finite = values[np.isfinite(values)]
            if finite.size < 2 * min_bin:
                continue
            median = float(np.median(finite))
            low = [sample for sample in members if sample.value(name) <= median]
            high = [sample for sample in members if sample.value(name) > median]
            for label, subset in (("低", low), ("高", high)):
                if len(subset) >= min_bin:
                    rows.append(_period_row(year, label, subset))
            continue
        categories: dict[str, list[FlipSample]] = {}
        for sample in members:
            categories.setdefault(sample.label(name), []).append(sample)
        for label in sorted(categories):
            subset = categories[label]
            if len(subset) >= min_bin:
                rows.append(_period_row(year, label, subset))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class FeatureResult:
    """一个数值特征的 AUC、校正后 p 值与五分位条件分布。"""

    name: str
    auc: float
    p_value: float
    q_value: float
    bins: tuple[Bin, ...]


@dataclass(frozen=True, slots=True)
class HoldoutResult:
    """训练段最优箱 → holdout 的稳定性。"""

    name: str
    train: Bin
    holdout: Bin


@dataclass(frozen=True, slots=True)
class PeriodBin:
    """某个年份内的条件分布，用于判断分箱差异是否跨年稳定。"""

    year: int
    label: str
    n: int
    win_rate: float
    mean_net: float


@dataclass(frozen=True, slots=True)
class Report:
    """一次诊断的完整结果。"""

    market: str
    interval: str
    start: str
    end: str
    cost: float
    samples: int
    winners: int
    win_rate: float
    mean_gross: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    by_direction: tuple[Bin, ...]
    by_symbol: tuple[Bin, ...]
    by_year: tuple[Bin, ...]
    numeric: tuple[FeatureResult, ...]
    categorical: dict[str, tuple[Bin, ...]]
    holdout: tuple[HoldoutResult, ...]
    stability: dict[str, tuple[PeriodBin, ...]]

    def to_dict(self) -> dict[str, object]:
        return {
            "market": self.market,
            "interval": self.interval,
            "start": self.start,
            "end": self.end,
            "cost_per_trade": self.cost,
            "samples": self.samples,
            "winners": self.winners,
            "win_rate": self.win_rate,
            "mean_gross_r": self.mean_gross,
            "mean_net_r": self.mean_net,
            "median_net_r": self.median_net,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "by_direction": [asdict(item) for item in self.by_direction],
            "by_symbol": [asdict(item) for item in self.by_symbol],
            "by_year": [asdict(item) for item in self.by_year],
            "numeric": [
                {
                    "name": item.name,
                    "auc": item.auc,
                    "p_value": item.p_value,
                    "q_value": item.q_value,
                    "bins": [asdict(bin_) for bin_ in item.bins],
                }
                for item in self.numeric
            ],
            "categorical": {
                name: [asdict(bin_) for bin_ in bins]
                for name, bins in self.categorical.items()
            },
            "holdout": [
                {
                    "name": item.name,
                    "train": asdict(item.train),
                    "holdout": asdict(item.holdout),
                }
                for item in self.holdout
            ],
            "stability": {
                name: [asdict(row) for row in rows]
                for name, rows in self.stability.items()
            },
        }


def analyze(
    samples: Sequence[FlipSample],
    *,
    market: str,
    interval: str,
    spec: ContextSpec = DEFAULT_CONTEXT_SPEC,
) -> Report:
    """汇总样本；样本为空时抛 ValueError。"""
    if not samples:
        raise ValueError("没有产生任何样本，无法汇总")

    net = np.array([sample.r_net for sample in samples], dtype=np.float64)
    gross = np.array([sample.r_gross for sample in samples], dtype=np.float64)
    distribution = summarize(net.tolist(), _STATS)
    winners = [sample for sample in samples if sample.is_win]
    losers = [sample for sample in samples if not sample.is_win]

    p_values: list[float] = []
    numeric: list[FeatureResult] = []
    for name in NUMERIC_FEATURES:
        win_values = [sample.value(name) for sample in winners]
        lose_values = [sample.value(name) for sample in losers]
        auc_value = auc(win_values, lose_values)
        p_value = auc_p_value(auc_value, len(win_values), len(lose_values))
        p_values.append(p_value)
        numeric.append(
            FeatureResult(
                name=name,
                auc=auc_value,
                p_value=p_value,
                q_value=1.0,
                bins=tuple(quintile_bins(samples, name)),
            )
        )
    adjusted = bh_fdr(p_values)
    numeric = [
        FeatureResult(
            name=item.name,
            auc=item.auc,
            p_value=item.p_value,
            q_value=adjusted[position],
            bins=item.bins,
        )
        for position, item in enumerate(numeric)
    ]

    times = sorted(sample.entry_time for sample in samples)
    split_time = times[min(len(times) - 1, int(len(times) * spec.train_split))]
    holdout: list[HoldoutResult] = []
    for name in NUMERIC_FEATURES:
        outcome = best_bin_holdout(samples, name, split_time)
        if outcome is not None:
            holdout.append(HoldoutResult(name=name, train=outcome[0], holdout=outcome[1]))

    start = datetime.fromtimestamp(times[0], tz=UTC).isoformat()
    end = datetime.fromtimestamp(times[-1], tz=UTC).isoformat()
    return Report(
        market=market,
        interval=interval,
        start=start,
        end=end,
        cost=spec.cost,
        samples=len(samples),
        winners=len(winners),
        win_rate=len(winners) / len(samples),
        mean_gross=float(gross.mean()),
        mean_net=distribution.mean,
        median_net=distribution.median,
        ci_low=distribution.ci_low,
        ci_high=distribution.ci_high,
        by_direction=tuple(
            _make_bin(label, [sample for sample in samples if sample.direction == value])
            for value, label in ((1, "做多"), (-1, "做空"))
        ),
        by_symbol=tuple(
            _make_bin(symbol, [sample for sample in samples if sample.symbol == symbol])
            for symbol in sorted({sample.symbol for sample in samples})
        ),
        by_year=tuple(
            _make_bin(
                str(year),
                [
                    sample
                    for sample in samples
                    if datetime.fromtimestamp(sample.entry_time, tz=UTC).year == year
                ],
            )
            for year in sorted(
                {
                    datetime.fromtimestamp(sample.entry_time, tz=UTC).year
                    for sample in samples
                }
            )
        ),
        numeric=tuple(numeric),
        categorical={
            name: tuple(categorical_bins(samples, name)) for name in CATEGORICAL_FEATURES
        },
        holdout=tuple(holdout),
        stability={
            "compression": year_bins(
                samples, "compression", numeric_median_split=True
            ),
            "macd_divergence": year_bins(samples, "macd_divergence"),
            "mfi_divergence": year_bins(samples, "mfi_divergence"),
        },
    )


def _pct(value: float) -> str:
    return f"{value:+.3f}R"


def _markdown(report: Report) -> str:
    lines = [
        "# AlphaTrend 翻转前的技术面上下文（诊断）",
        "",
        f"- 市场 / 周期：{report.market} / {report.interval}",
        f"- 区间：{report.start} → {report.end}",
        f"- 成本：往返 {report.cost * 100:.2f}%（已从净 R 中扣除）",
        (
            f"- 样本：{report.samples} 笔，盈利 {report.winners} 笔，"
            f"胜率 {report.win_rate:.1%}"
        ),
        (
            f"- 每笔毛 R：{_pct(report.mean_gross)}；净 R：{_pct(report.mean_net)}"
            f"（中位 {_pct(report.median_net)}，95% CI "
            f"[{report.ci_low:+.3f}, {report.ci_high:+.3f}]）"
        ),
        "",
        (
            "> 探索性单变量分层：分箱只描述条件分布，不代表策略。"
            " 任何实盘过滤规则必须重新预注册。"
        ),
        "",
        "## 方向与品种",
        "",
        "| 分组 | 笔数 | 胜率 | 毛 R | 净 R | 中位净 R |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in (*report.by_direction, *report.by_symbol, *report.by_year):
        lines.append(
            f"| {item.label} | {item.n} | {item.win_rate:.1%} | "
            f"{_pct(item.mean_gross)} | {_pct(item.mean_net)} | {_pct(item.median_net)} |"
        )

    lines += [
        "",
        "## 数值特征：AUC 与五分位",
        "",
        "| 特征 | AUC | p | q(BH) | 最低箱净 R | 最高箱净 R |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report.numeric:
        low = item.bins[0].mean_net if item.bins else float("nan")
        high = item.bins[-1].mean_net if item.bins else float("nan")
        lines.append(
            f"| {item.name} | {item.auc:.3f} | {item.p_value:.3g} | "
            f"{item.q_value:.3g} | {_pct(low)} | {_pct(high)} |"
        )

    for item in report.numeric:
        lines += [
            "",
            f"### {item.name}（AUC {item.auc:.3f}，q={item.q_value:.3g}）",
            "",
            "| 分箱 | 笔数 | 胜率 | 毛 R | 净 R | 中位净 R |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for bin_ in item.bins:
            lines.append(
                f"| {bin_.label} | {bin_.n} | {bin_.win_rate:.1%} | "
                f"{_pct(bin_.mean_gross)} | {_pct(bin_.mean_net)} | {_pct(bin_.median_net)} |"
            )

    lines += ["", "## 类别特征", ""]
    for name, bins in report.categorical.items():
        lines += [
            f"### {name}",
            "",
            "| 分箱 | 笔数 | 胜率 | 毛 R | 净 R | 中位净 R |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for bin_ in bins:
            lines.append(
                f"| {bin_.label} | {bin_.n} | {bin_.win_rate:.1%} | "
                f"{_pct(bin_.mean_gross)} | {_pct(bin_.mean_net)} | {_pct(bin_.median_net)} |"
            )
        lines.append("")

    lines += [
        "## 训练 → holdout 稳定性",
        "",
        "| 特征 | 训练最优箱 | 训练 n | 训练净 R | holdout n | holdout 净 R |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report.holdout:
        lines.append(
            f"| {item.name} | {item.train.label} | {item.train.n} | "
            f"{_pct(item.train.mean_net)} | {item.holdout.n} | {_pct(item.holdout.mean_net)} |"
        )

    lines += [
        "",
        "## 跨年稳定性（compression 按当年中位数分组，背离按类别）",
        "",
        "| 年份 | 特征 / 分箱 | 笔数 | 胜率 | 净 R |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, rows in report.stability.items():
        for row in rows:
            lines.append(
                f"| {row.year} | {name} / {row.label} | {row.n} | "
                f"{row.win_rate:.1%} | {_pct(row.mean_net)} |"
            )
    lines.append("")
    return "\n".join(lines)


def _print_summary(report: Report) -> None:
    print(
        f"{report.market} {report.interval}: n={report.samples} "
        f"win={report.win_rate:.1%} gross={report.mean_gross:+.3f}R "
        f"net={report.mean_net:+.3f}R CI=[{report.ci_low:+.3f},{report.ci_high:+.3f}]"
    )
    print(f"{'特征':<20}{'AUC':>8}{'q(BH)':>10}{'低箱':>9}{'高箱':>9}{'holdout':>10}")
    held = {item.name: item.holdout for item in report.holdout}
    for item in report.numeric:
        low = item.bins[0].mean_net if item.bins else float("nan")
        high = item.bins[-1].mean_net if item.bins else float("nan")
        held_value = held[item.name].mean_net if item.name in held else float("nan")
        print(
            f"{item.name:<20}{item.auc:>8.3f}{item.q_value:>10.3g}"
            f"{low:>+9.2f}{high:>+9.2f}{held_value:>+10.2f}"
        )
    for name, bins in report.categorical.items():
        print(f"\n{name}")
        for bin_ in bins:
            print(f"  {bin_.label:<18} n={bin_.n:>5} net={bin_.mean_net:+.3f}R win={bin_.win_rate:.1%}")


def main(
    symbols: Sequence[str] = _SYMBOLS,
    *,
    market: Market = Market.USDM,
    interval: str = _INTERVAL,
    cache_dir: Path = _CACHE_DIR,
    output_dir: Path = _OUTPUT_DIR,
    spec: ContextSpec = DEFAULT_CONTEXT_SPEC,
) -> None:
    samples: list[FlipSample] = []
    for symbol in symbols:
        frame = load_cached_frame(
            Instrument(market, symbol), interval, cache_dir=cache_dir
        )
        symbol_samples = build_samples(frame, symbol, spec)
        samples.extend(symbol_samples)
        print(f"{symbol:<10} bars={len(frame):>7} samples={len(symbol_samples):>5}")

    report = analyze(samples, market=market.value, interval=interval, spec=spec)
    _print_summary(report)

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"ALPHA_FLIP_CONTEXT_{market.value}_{interval}"
    (path := output_dir / f"{stem}.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    path.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    print(f"written: {path}")


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AlphaTrend 翻转上下文诊断")
    parser.add_argument("--market", choices=[market.value for market in Market], default="usdm")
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
