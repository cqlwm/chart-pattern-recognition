"""逐笔筹码峰探索探针（探索性诊断，只读本地缓存，不写 evidence / trials）。

口径见 `analysis/leg_chips.py`（`leg-chip-distribution-v1`）与 `.memory/04-evaluation.md`：

- 对每个品种用 `pipeline.build_dataset` 生成 ZigZag 折点、ATR、EMA 与 Episode；
- 用 `build_leg_chips` 计算全部逐笔筹码，把「终点折点 = 当前 Episode 折点」的
  已确认上一笔筹码作为特征挂到 Episode 行（`known_index == confirm_index`，
  天然满足 `known_at`）；特征只用截至入场根的信息；
- 输出：样本覆盖、基线、特征分布（与段长 / ATR% 的 Spearman）、每个特征的分位
  lift 表，以及同笔 placebo（把 POC 换成随机价位 / 笔中点后重算同一张表）；
- 显著性用按 UTC 月份分块的时间块 bootstrap（同月跨品种样本同进同出）。
- `--focus [feature]` 输出单特征定向稳健性：分年份/方向/regime/品种的 Q1-Q5 稳健性、
  阈值化复核、控制峰数/ATR%/段长的 OLS 条件差，以及 `top_peak_share` 的同笔权重置换
  placebo 与 `poc_pos` 负向差复核。

本模块只生成假设，不构成策略证据；不修改 `evidence/` 或 `trials.jsonl`。
"""

from __future__ import annotations

import argparse
import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.chip_distribution import ChipBin
from ..analysis.leg_chips import (
    DEFAULT_LEG_CHIP_SPEC,
    LegChip,
    LegChipSpec,
    build_leg_chips,
)
from ..core.instruments import Market, interval_slug
from ..market.klines_store import drop_forming
from ..pipelines.pipeline import build_dataset
from ..research.episodes import Episode
from .corpus import market_path, spot_files, usdm_files

__all__ = [
    "CORE_FEATURES",
    "DEFAULT_BOOTSTRAP",
    "DEFAULT_FOCUS_THRESHOLD",
    "DEFAULT_FOCUS_THRESHOLDS",
    "DEFAULT_INTERVAL",
    "DEFAULT_QUANTILES",
    "DEFAULT_SEED",
    "DEFAULT_SYMBOLS",
    "FEATURE_LABELS",
    "FOCUS_DEFAULT_FEATURE",
    "PLACEBO_COMPARE_FEATURES",
    "PLACEBO_FEATURES",
    "PROBE_VERSION",
    "BucketRow",
    "ControlledRow",
    "FeatureLift",
    "FeatureSummary",
    "LegFeatureRow",
    "SpreadCi",
    "SubgroupRow",
    "SymbolProbe",
    "ThresholdRow",
    "chips_above_price",
    "cluster_bootstrap_spread",
    "controlled_difference",
    "feature_summary",
    "main",
    "probe_symbol",
    "quantile_lift",
    "render_focus_text",
    "render_text",
    "resolve_symbols",
    "subgroup_spreads",
    "threshold_lift",
]

PROBE_VERSION = "leg-chip-probe-v1"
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
DEFAULT_INTERVAL = "4h"
DEFAULT_QUANTILES = 5
DEFAULT_BOOTSTRAP = 300
DEFAULT_SEED = 20261229
FOCUS_DEFAULT_FEATURE = "top_peak_share"
DEFAULT_FOCUS_THRESHOLDS: tuple[float, ...] = (0.5, 0.6, 0.7, 0.8)
DEFAULT_FOCUS_THRESHOLD = 0.7

FEATURE_LABELS: dict[str, str] = {
    "poc_pos": "POC位置",
    "avg_cost_pos": "均价位置",
    "poc_share": "POC占比",
    "top_peak_share": "主峰占比",
    "placebo_peak_share": "PLACEBO-置换峰占比",
    "peak_count": "峰数",
    "entry_vs_poc_atr": "入场距POC(ATR)",
    "chips_above_entry": "入场上方筹码占比",
    "poc_shift_atr": "POC位移(ATR)",
    "poc_in_prev_peak": "POC落入前笔峰区",
    "top_peak_overlap": "主峰重叠比例",
    "random_level_pos": "PLACEBO-随机价位位置",
    "entry_vs_random_atr": "PLACEBO-入场距随机价位",
    "entry_vs_mid_atr": "PLACEBO-入场距笔中点",
}
CORE_FEATURES: tuple[str, ...] = (
    "poc_pos",
    "avg_cost_pos",
    "poc_share",
    "top_peak_share",
    "peak_count",
    "entry_vs_poc_atr",
    "chips_above_entry",
    "poc_shift_atr",
    "poc_in_prev_peak",
    "top_peak_overlap",
)
PLACEBO_FEATURES: tuple[str, ...] = (
    "random_level_pos",
    "entry_vs_random_atr",
    "entry_vs_mid_atr",
    "placebo_peak_share",
)
PLACEBO_COMPARE_FEATURES: tuple[str, ...] = (
    "poc_pos",
    "random_level_pos",
    "entry_vs_poc_atr",
    "entry_vs_mid_atr",
    "entry_vs_random_atr",
)


@dataclass(frozen=True, slots=True)
class LegFeatureRow:
    """一个已判定 Episode 及其上一笔已确认筹码特征（`known_at` 对齐）。"""

    symbol: str
    episode_id: str
    confirm_time: int
    direction: int
    regime: str
    label_atr: float
    label_sign: int | None
    r_net: float
    poc_pos: float
    avg_cost_pos: float
    poc_share: float
    top_peak_share: float
    placebo_peak_share: float
    peak_count: int
    entry_vs_poc_atr: float
    chips_above_entry: float
    poc_shift_atr: float | None
    poc_in_prev_peak: bool | None
    top_peak_overlap: float | None
    random_level_pos: float
    entry_vs_random_atr: float
    entry_vs_mid_atr: float
    segment_bars: int
    atr_pct: float


@dataclass(frozen=True, slots=True)
class SymbolProbe:
    """一个品种的探针结果与数据覆盖。"""

    symbol: str
    rows: int
    first_time: int | None
    last_time: int | None
    episodes: int
    resolved: int
    features: tuple[LegFeatureRow, ...]


@dataclass(frozen=True, slots=True)
class BucketRow:
    """一个分位桶的统计；空桶各统计量为 None。"""

    bucket: int
    low: float | None
    high: float | None
    n: int
    mean_label_atr: float | None
    hit_rate: float | None
    mean_r_net: float | None
    win_rate: float | None


@dataclass(frozen=True, slots=True)
class FeatureLift:
    """一个特征的分位 lift 表（仅含该特征非空样本）。"""

    name: str
    label: str
    n: int
    baseline_label_atr: float | None
    baseline_hit_rate: float | None
    baseline_r_net: float | None
    baseline_win_rate: float | None
    buckets: tuple[BucketRow, ...]
    spread_label_atr: float | None
    spread_r_net: float | None


@dataclass(frozen=True, slots=True)
class FeatureSummary:
    """一个特征的非空分布及与混淆量的 Spearman 相关。"""

    name: str
    label: str
    n: int
    mean: float | None
    std: float | None
    minimum: float | None
    median: float | None
    maximum: float | None
    corr_segment_bars: float | None
    corr_atr_pct: float | None


@dataclass(frozen=True, slots=True)
class SpreadCi:
    """顶桶-底桶差的按时间块 bootstrap 95% CI。"""

    label_low: float | None
    label_high: float | None
    r_low: float | None
    r_high: float | None


@dataclass(frozen=True, slots=True)
class SubgroupRow:
    """一个分样本组内该特征 Q1/Q5 顶-底差。"""

    group: str
    n: int
    spread_label_atr: float | None
    spread_r_net: float | None


@dataclass(frozen=True, slots=True)
class ThresholdRow:
    """单阈值高/低两组的对比与时间块 bootstrap CI。"""

    threshold: float
    n_high: int
    n_low: int
    high_label_atr: float | None
    low_label_atr: float | None
    high_r_net: float | None
    low_r_net: float | None
    label_diff: float | None
    r_diff: float | None
    label_low: float | None
    label_high: float | None
    r_low: float | None
    r_high: float | None


@dataclass(frozen=True, slots=True)
class ControlledRow:
    """阈值高/低两组在控制混淆量前后的条件差（OLS + 时间块 bootstrap）。"""

    name: str
    label: str
    threshold: float
    n: int
    n_high: int
    n_low: int
    raw_label_diff: float | None
    raw_r_diff: float | None
    adj_label_diff: float | None
    adj_label_low: float | None
    adj_label_high: float | None
    adj_r_diff: float | None
    adj_r_low: float | None
    adj_r_high: float | None


def _optional_float(value: float | None) -> float | None:
    if value is None or not isfinite(value):
        return None
    return float(value)


def _optional_bool(value: bool | None) -> float | None:
    if value is None:
        return None
    return 1.0 if value else 0.0


_FEATURE_GETTERS: dict[str, Callable[[LegFeatureRow], float | None]] = {
    "poc_pos": lambda row: _optional_float(row.poc_pos),
    "avg_cost_pos": lambda row: _optional_float(row.avg_cost_pos),
    "poc_share": lambda row: _optional_float(row.poc_share),
    "top_peak_share": lambda row: _optional_float(row.top_peak_share),
    "placebo_peak_share": lambda row: _optional_float(row.placebo_peak_share),
    "peak_count": lambda row: float(row.peak_count),
    "entry_vs_poc_atr": lambda row: _optional_float(row.entry_vs_poc_atr),
    "chips_above_entry": lambda row: _optional_float(row.chips_above_entry),
    "poc_shift_atr": lambda row: _optional_float(row.poc_shift_atr),
    "poc_in_prev_peak": lambda row: _optional_bool(row.poc_in_prev_peak),
    "top_peak_overlap": lambda row: _optional_float(row.top_peak_overlap),
    "random_level_pos": lambda row: _optional_float(row.random_level_pos),
    "entry_vs_random_atr": lambda row: _optional_float(row.entry_vs_random_atr),
    "entry_vs_mid_atr": lambda row: _optional_float(row.entry_vs_mid_atr),
}


def chips_above_price(bins: Sequence[ChipBin], price: float) -> float:
    """价格之上的筹码占比；落在格子内部时按价格线性切分该格权重。"""
    total = 0.0
    for item in bins:
        if item.high <= price:
            continue
        if item.low >= price:
            total += item.weight
            continue
        span = item.high - item.low
        if span <= 0:
            total += item.weight
        else:
            total += item.weight * (item.high - price) / span
    return total


def probe_symbol(
    symbol: str,
    frame: pd.DataFrame,
    *,
    interval: str = DEFAULT_INTERVAL,
    period: int = 8,
    atr_multiple: float = 1.0,
    spec: LegChipSpec = DEFAULT_LEG_CHIP_SPEC,
    seed: int = DEFAULT_SEED,
) -> SymbolProbe:
    """计算单品种的 Episode-筹码特征行；不触网、不写盘。"""
    if frame.empty:
        return SymbolProbe(
            symbol=symbol,
            rows=0,
            first_time=None,
            last_time=None,
            episodes=0,
            resolved=0,
            features=(),
        )
    if "time" not in frame.columns:
        raise ValueError("逐笔筹码探针需要 time 列")
    ordered = frame.sort_values("time", kind="stable").reset_index(drop=True)
    dataset = build_dataset(
        ordered,
        symbol,
        interval,
        atr_multiple=atr_multiple,
        period=period,
    )
    legs = build_leg_chips(
        dataset.pivots,
        ordered["high"],
        ordered["low"],
        ordered["close"],
        ordered["volume"],
        spec,
    )
    position_by_end: dict[int, int] = {
        leg.end_index: position for position, leg in enumerate(legs)
    }
    times = ordered["time"].to_numpy(dtype=np.int64)
    features: list[LegFeatureRow] = []
    resolved = 0
    for episode in dataset.episodes:
        if (
            episode.r_net is None
            or episode.label_atr is None
            or episode.segment_bars is None
        ):
            continue
        resolved += 1
        position = position_by_end.get(episode.pivot_index)
        if position is None:
            continue
        leg = legs[position]
        if not leg.confirmed or leg.known_index != episode.confirm_index:
            continue
        prev_leg = (
            legs[position - 1]
            if position > 0 and legs[position - 1].confirmed
            else None
        )
        row = _build_feature_row(
            episode=episode,
            leg=leg,
            prev_leg=prev_leg,
            confirm_time=int(times[episode.confirm_index]),
            seed=seed,
            spec=spec,
        )
        if row is not None:
            features.append(row)
    return SymbolProbe(
        symbol=symbol,
        rows=len(ordered),
        first_time=int(times[0]),
        last_time=int(times[-1]),
        episodes=len(dataset.episodes),
        resolved=resolved,
        features=tuple(features),
    )


def _build_feature_row(
    *,
    episode: Episode,
    leg: LegChip,
    prev_leg: LegChip | None,
    confirm_time: int,
    seed: int,
    spec: LegChipSpec,
) -> LegFeatureRow | None:
    if (
        episode.r_net is None
        or episode.label_atr is None
        or episode.segment_bars is None
        or episode.entry_price <= 0
        or episode.atr_at_entry <= 0
        or not leg.bins
    ):
        return None
    range_low = float(leg.bins[0].low)
    range_high = float(leg.bins[-1].high)
    span = range_high - range_low
    if not isfinite(span) or span <= 0:
        return None
    uniform = _uniform_hash(
        seed=seed,
        symbol=episode.symbol,
        episode_id=episode.episode_id,
    )
    random_level = range_low + uniform * span
    range_mid = (range_low + range_high) / 2.0
    atr = episode.atr_at_entry
    top_peak_share = float(leg.peaks[0].share) if leg.peaks else 0.0
    placebo_peak_share = _permuted_peak_share(
        leg,
        spec,
        seed_int=_seed_int(
            seed=seed,
            symbol=episode.symbol,
            episode_id=episode.episode_id,
            tag="permuted-peak",
        ),
    )
    poc_shift_atr: float | None = None
    poc_in_prev_peak: bool | None = None
    top_peak_overlap: float | None = None
    if prev_leg is not None:
        poc_shift_atr = (leg.poc - prev_leg.poc) / atr
        if leg.peaks and prev_leg.peaks:
            current_peak = leg.peaks[0]
            previous_peak = prev_leg.peaks[0]
            overlap = max(
                0.0,
                min(current_peak.high, previous_peak.high)
                - max(current_peak.low, previous_peak.low),
            )
            width = min(
                current_peak.high - current_peak.low,
                previous_peak.high - previous_peak.low,
            )
            if width > 0:
                top_peak_overlap = overlap / width
            poc_in_prev_peak = previous_peak.low <= leg.poc <= previous_peak.high
    return LegFeatureRow(
        symbol=episode.symbol,
        episode_id=episode.episode_id,
        confirm_time=confirm_time,
        direction=episode.direction,
        regime=episode.regime,
        label_atr=episode.label_atr,
        label_sign=episode.label_sign,
        r_net=episode.r_net,
        poc_pos=(leg.poc - range_low) / span,
        avg_cost_pos=(leg.average_cost - range_low) / span,
        poc_share=leg.poc_share,
        top_peak_share=top_peak_share,
        placebo_peak_share=placebo_peak_share,
        peak_count=len(leg.peaks),
        entry_vs_poc_atr=(episode.entry_price - leg.poc) / atr,
        chips_above_entry=chips_above_price(leg.bins, episode.entry_price),
        poc_shift_atr=poc_shift_atr,
        poc_in_prev_peak=poc_in_prev_peak,
        top_peak_overlap=top_peak_overlap,
        random_level_pos=(random_level - range_low) / span,
        entry_vs_random_atr=(episode.entry_price - random_level) / atr,
        entry_vs_mid_atr=(episode.entry_price - range_mid) / atr,
        segment_bars=episode.segment_bars,
        atr_pct=atr / episode.entry_price,
    )


def _uniform_hash(*, seed: int, symbol: str, episode_id: str) -> float:
    payload = f"{seed}|{symbol}|{episode_id}".encode()
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") / float(2**64)


def _seed_int(*, seed: int, symbol: str, episode_id: str, tag: str) -> int:
    payload = f"{seed}|{symbol}|{episode_id}|{tag}".encode()
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big")


def _permuted_peak_share(
    leg: LegChip,
    spec: LegChipSpec,
    *,
    seed_int: int,
) -> float:
    """同笔 bin 权重随机置换后，按同一峰口径重算最大峰占比。"""
    weights = np.asarray([item.weight for item in leg.bins], dtype=np.float64)
    if weights.size == 0 or float(weights.sum()) <= 0.0:
        return 0.0
    shuffled = np.random.default_rng(seed_int).permutation(weights)
    threshold = spec.peak_cluster_ratio * float(shuffled.max())
    best = 0.0
    running = 0.0
    for weight in shuffled:
        value = float(weight)
        if value >= threshold:
            running += value
            best = max(best, running)
        else:
            running = 0.0
    if best < spec.peak_min_share:
        return 0.0
    return best


def _feature_value(row: LegFeatureRow, name: str) -> float | None:
    getter = _FEATURE_GETTERS.get(name)
    if getter is None:
        raise ValueError(f"未知特征：{name}")
    return getter(row)


def _feature_label(name: str) -> str:
    label = FEATURE_LABELS.get(name)
    if label is None:
        raise ValueError(f"未知特征：{name}")
    return label


def _bucket_indices(
    values: NDArray[np.float64],
    quantiles: int,
) -> tuple[int, NDArray[np.intp]]:
    n = int(values.shape[0])
    q = min(quantiles, n)
    if q <= 1:
        return q, np.zeros(n, dtype=np.intp)
    inner = np.quantile(values, np.linspace(0.0, 1.0, q + 1)[1:-1])
    indices = np.asarray(
        np.searchsorted(inner, values, side="right"),
        dtype=np.intp,
    )
    return q, indices


def _mean_label(rows: Sequence[LegFeatureRow]) -> float:
    return float(np.mean([row.label_atr for row in rows]))


def _mean_r(rows: Sequence[LegFeatureRow]) -> float:
    return float(np.mean([row.r_net for row in rows]))


def _hit_rate(rows: Sequence[LegFeatureRow]) -> float | None:
    signs = [row.label_sign for row in rows if row.label_sign is not None]
    if not signs:
        return None
    return sum(1 for sign in signs if sign > 0) / len(signs)


def _win_rate(rows: Sequence[LegFeatureRow]) -> float:
    return sum(1 for row in rows if row.r_net > 0) / len(rows)


def quantile_lift(
    rows: Sequence[LegFeatureRow],
    name: str,
    *,
    quantiles: int = DEFAULT_QUANTILES,
) -> FeatureLift:
    """按特征分位分桶，给出 label_atr / 命中率 / r_net / 胜率与顶底差。"""
    if quantiles < 2:
        raise ValueError("quantiles 必须 >= 2")
    label = _feature_label(name)
    selected: list[tuple[float, LegFeatureRow]] = []
    for row in rows:
        value = _feature_value(row, name)
        if value is not None:
            selected.append((value, row))
    n = len(selected)
    if n == 0:
        return FeatureLift(
            name=name,
            label=label,
            n=0,
            baseline_label_atr=None,
            baseline_hit_rate=None,
            baseline_r_net=None,
            baseline_win_rate=None,
            buckets=(),
            spread_label_atr=None,
            spread_r_net=None,
        )
    values = np.asarray([item[0] for item in selected], dtype=np.float64)
    selected_rows = [item[1] for item in selected]
    q, indices = _bucket_indices(values, quantiles)
    buckets: list[BucketRow] = []
    for bucket in range(q):
        members = [
            selected_rows[i] for i in range(n) if int(indices[i]) == bucket
        ]
        if not members:
            buckets.append(
                BucketRow(
                    bucket=bucket,
                    low=None,
                    high=None,
                    n=0,
                    mean_label_atr=None,
                    hit_rate=None,
                    mean_r_net=None,
                    win_rate=None,
                )
            )
            continue
        bucket_values = values[indices == bucket]
        buckets.append(
            BucketRow(
                bucket=bucket,
                low=float(bucket_values.min()),
                high=float(bucket_values.max()),
                n=len(members),
                mean_label_atr=_mean_label(members),
                hit_rate=_hit_rate(members),
                mean_r_net=_mean_r(members),
                win_rate=_win_rate(members),
            )
        )
    spread_label: float | None = None
    spread_r: float | None = None
    nonempty = [bucket for bucket in buckets if bucket.n > 0]
    if len(nonempty) >= 2:
        first = nonempty[0]
        last = nonempty[-1]
        if first.mean_label_atr is not None and last.mean_label_atr is not None:
            spread_label = last.mean_label_atr - first.mean_label_atr
        if first.mean_r_net is not None and last.mean_r_net is not None:
            spread_r = last.mean_r_net - first.mean_r_net
    return FeatureLift(
        name=name,
        label=label,
        n=n,
        baseline_label_atr=_mean_label(selected_rows),
        baseline_hit_rate=_hit_rate(selected_rows),
        baseline_r_net=_mean_r(selected_rows),
        baseline_win_rate=_win_rate(selected_rows),
        buckets=tuple(buckets),
        spread_label_atr=spread_label,
        spread_r_net=spread_r,
    )


def feature_summary(
    rows: Sequence[LegFeatureRow],
    name: str,
) -> FeatureSummary:
    """特征非空样本的分布统计及与段长 / ATR% 的 Spearman 相关。"""
    label = _feature_label(name)
    pairs: list[tuple[float, LegFeatureRow]] = []
    for row in rows:
        value = _feature_value(row, name)
        if value is not None:
            pairs.append((value, row))
    n = len(pairs)
    if n == 0:
        return FeatureSummary(
            name=name,
            label=label,
            n=0,
            mean=None,
            std=None,
            minimum=None,
            median=None,
            maximum=None,
            corr_segment_bars=None,
            corr_atr_pct=None,
        )
    values = np.asarray([item[0] for item in pairs], dtype=np.float64)
    segment_bars = np.asarray(
        [float(item[1].segment_bars) for item in pairs],
        dtype=np.float64,
    )
    atr_pct = np.asarray([item[1].atr_pct for item in pairs], dtype=np.float64)
    return FeatureSummary(
        name=name,
        label=label,
        n=n,
        mean=float(values.mean()),
        std=float(values.std()),
        minimum=float(values.min()),
        median=float(np.median(values)),
        maximum=float(values.max()),
        corr_segment_bars=_spearman(values, segment_bars),
        corr_atr_pct=_spearman(values, atr_pct),
    )


def cluster_bootstrap_spread(
    rows: Sequence[LegFeatureRow],
    name: str,
    *,
    quantiles: int = DEFAULT_QUANTILES,
    draws: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> SpreadCi:
    """顶桶-底桶差的时间块 bootstrap 95% CI（按 UTC 月份分块）。"""
    empty = SpreadCi(None, None, None, None)
    if draws <= 0:
        return empty
    if quantiles < 2:
        raise ValueError("quantiles 必须 >= 2")
    _feature_label(name)
    selected: list[tuple[float, LegFeatureRow]] = []
    for row in rows:
        value = _feature_value(row, name)
        if value is not None:
            selected.append((value, row))
    n = len(selected)
    if n < 2:
        return empty
    values = np.asarray([item[0] for item in selected], dtype=np.float64)
    q, indices = _bucket_indices(values, quantiles)
    counts_by_bucket = np.bincount(indices, minlength=q)
    nonempty = np.flatnonzero(counts_by_bucket > 0)
    if nonempty.size < 2:
        return empty
    bottom = int(nonempty[0])
    top = int(nonempty[-1])
    block_keys = np.asarray(
        [_month_key(item[1].confirm_time) for item in selected],
        dtype=np.int64,
    )
    unique_blocks, inverse = np.unique(block_keys, return_inverse=True)
    block_count = int(unique_blocks.shape[0])
    if block_count < 2:
        return empty
    inverse_arr = np.asarray(inverse, dtype=np.intp)
    count_matrix = np.zeros((block_count, q), dtype=np.float64)
    label_sum = np.zeros((block_count, q), dtype=np.float64)
    r_sum = np.zeros((block_count, q), dtype=np.float64)
    for i, (_, row) in enumerate(selected):
        block = int(inverse_arr[i])
        bucket = int(indices[i])
        count_matrix[block, bucket] += 1.0
        label_sum[block, bucket] += row.label_atr
        r_sum[block, bucket] += row.r_net
    rng = np.random.default_rng(seed)
    label_draws: list[float] = []
    r_draws: list[float] = []
    for _ in range(draws):
        picked = rng.integers(0, block_count, size=block_count)
        counts = count_matrix[picked].sum(axis=0)
        if counts[bottom] <= 0 or counts[top] <= 0:
            continue
        label_sums = label_sum[picked].sum(axis=0)
        r_sums = r_sum[picked].sum(axis=0)
        label_draws.append(
            float(
                label_sums[top] / counts[top]
                - label_sums[bottom] / counts[bottom]
            )
        )
        r_draws.append(
            float(r_sums[top] / counts[top] - r_sums[bottom] / counts[bottom])
        )
    if not label_draws:
        return empty
    label_low, label_high = np.quantile(
        np.asarray(label_draws, dtype=np.float64),
        [0.025, 0.975],
    )
    r_low, r_high = np.quantile(
        np.asarray(r_draws, dtype=np.float64),
        [0.025, 0.975],
    )
    return SpreadCi(
        label_low=float(label_low),
        label_high=float(label_high),
        r_low=float(r_low),
        r_high=float(r_high),
    )


def subgroup_spreads(
    rows: Sequence[LegFeatureRow],
    name: str,
    *,
    group_by: str,
    quantiles: int = DEFAULT_QUANTILES,
) -> tuple[SubgroupRow, ...]:
    """按年份 / 方向 / regime / 品种分组，计算各组 Q1-Q5 顶-底差。"""
    _feature_label(name)
    if group_by not in ("year", "direction", "regime", "symbol"):
        raise ValueError(f"未知分组维度：{group_by}")
    grouped: dict[str, list[LegFeatureRow]] = {}
    for row in rows:
        key = _subgroup_key(row, group_by)
        grouped.setdefault(key, []).append(row)
    result: list[SubgroupRow] = []
    for group in sorted(grouped):
        lift = quantile_lift(grouped[group], name, quantiles=quantiles)
        result.append(
            SubgroupRow(
                group=group,
                n=lift.n,
                spread_label_atr=lift.spread_label_atr,
                spread_r_net=lift.spread_r_net,
            )
        )
    return tuple(result)


def _subgroup_key(row: LegFeatureRow, group_by: str) -> str:
    if group_by == "year":
        return datetime.fromtimestamp(row.confirm_time, tz=UTC).strftime("%Y")
    if group_by == "direction":
        return "做多" if row.direction > 0 else "做空"
    if group_by == "regime":
        return row.regime
    if group_by == "symbol":
        return row.symbol
    raise ValueError(f"未知分组维度：{group_by}")


def threshold_lift(
    rows: Sequence[LegFeatureRow],
    name: str,
    threshold: float,
    *,
    draws: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> ThresholdRow:
    """按 `feature >= threshold` 二分组，比较 label_atr / r_net 并做时间块 bootstrap。"""
    if not isfinite(threshold):
        raise ValueError("threshold 必须为有限值")
    _feature_label(name)
    selected: list[tuple[float, LegFeatureRow]] = []
    for row in rows:
        value = _feature_value(row, name)
        if value is not None:
            selected.append((value, row))
    values = np.asarray([item[0] for item in selected], dtype=np.float64)
    high_mask = values >= threshold
    n_high = int(high_mask.sum())
    n_low = int(values.shape[0] - n_high)
    label_y = np.asarray(
        [item[1].label_atr for item in selected], dtype=np.float64
    )
    r_y = np.asarray([item[1].r_net for item in selected], dtype=np.float64)
    times = np.asarray(
        [item[1].confirm_time for item in selected], dtype=np.int64
    )
    high_label = float(label_y[high_mask].mean()) if n_high > 0 else None
    low_label = float(label_y[~high_mask].mean()) if n_low > 0 else None
    high_r = float(r_y[high_mask].mean()) if n_high > 0 else None
    low_r = float(r_y[~high_mask].mean()) if n_low > 0 else None
    label_diff = (
        None if high_label is None or low_label is None else high_label - low_label
    )
    r_diff = None if high_r is None or low_r is None else high_r - low_r
    if n_high > 0 and n_low > 0:
        ci = _cluster_bootstrap_threshold(
            times,
            high_mask,
            label_y,
            r_y,
            draws=draws,
            seed=seed,
        )
    else:
        ci = SpreadCi(None, None, None, None)
    return ThresholdRow(
        threshold=threshold,
        n_high=n_high,
        n_low=n_low,
        high_label_atr=high_label,
        low_label_atr=low_label,
        high_r_net=high_r,
        low_r_net=low_r,
        label_diff=label_diff,
        r_diff=r_diff,
        label_low=ci.label_low,
        label_high=ci.label_high,
        r_low=ci.r_low,
        r_high=ci.r_high,
    )


def _cluster_bootstrap_threshold(
    times: NDArray[np.int64],
    high_mask: NDArray[np.bool_],
    label_y: NDArray[np.float64],
    r_y: NDArray[np.float64],
    *,
    draws: int,
    seed: int,
) -> SpreadCi:
    empty = SpreadCi(None, None, None, None)
    if draws <= 0 or times.size == 0:
        return empty
    if bool(high_mask.all()) or not bool(high_mask.any()):
        return empty
    block_keys = np.asarray(
        [_month_key(int(stamp)) for stamp in times], dtype=np.int64
    )
    unique_blocks, inverse = np.unique(block_keys, return_inverse=True)
    block_count = int(unique_blocks.shape[0])
    if block_count < 2:
        return empty
    inverse_arr = np.asarray(inverse, dtype=np.intp)
    high_f = high_mask.astype(np.float64)
    low_f = 1.0 - high_f
    n_high = np.asarray(
        np.bincount(inverse_arr, weights=high_f, minlength=block_count),
        dtype=np.float64,
    )
    n_low = np.asarray(
        np.bincount(inverse_arr, weights=low_f, minlength=block_count),
        dtype=np.float64,
    )
    label_high = np.asarray(
        np.bincount(inverse_arr, weights=label_y * high_f, minlength=block_count),
        dtype=np.float64,
    )
    label_low = np.asarray(
        np.bincount(inverse_arr, weights=label_y * low_f, minlength=block_count),
        dtype=np.float64,
    )
    r_high = np.asarray(
        np.bincount(inverse_arr, weights=r_y * high_f, minlength=block_count),
        dtype=np.float64,
    )
    r_low = np.asarray(
        np.bincount(inverse_arr, weights=r_y * low_f, minlength=block_count),
        dtype=np.float64,
    )
    rng = np.random.default_rng(seed)
    label_draws: list[float] = []
    r_draws: list[float] = []
    for _ in range(draws):
        picked = rng.integers(0, block_count, size=block_count)
        high_count = float(n_high[picked].sum())
        low_count = float(n_low[picked].sum())
        if high_count <= 0.0 or low_count <= 0.0:
            continue
        label_draws.append(
            float(
                label_high[picked].sum() / high_count
                - label_low[picked].sum() / low_count
            )
        )
        r_draws.append(
            float(
                r_high[picked].sum() / high_count - r_low[picked].sum() / low_count
            )
        )
    if not label_draws:
        return empty
    label_low_q, label_high_q = np.quantile(
        np.asarray(label_draws, dtype=np.float64), [0.025, 0.975]
    )
    r_low_q, r_high_q = np.quantile(
        np.asarray(r_draws, dtype=np.float64), [0.025, 0.975]
    )
    return SpreadCi(
        label_low=float(label_low_q),
        label_high=float(label_high_q),
        r_low=float(r_low_q),
        r_high=float(r_high_q),
    )


def controlled_difference(
    rows: Sequence[LegFeatureRow],
    name: str,
    threshold: float,
    *,
    draws: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> ControlledRow:
    """控制峰数、ATR%、段长后，阈值高/低组的 OLS 条件差与时间块 bootstrap CI。"""
    if not isfinite(threshold):
        raise ValueError("threshold 必须为有限值")
    label = _feature_label(name)
    selected: list[tuple[LegFeatureRow, float]] = []
    for row in rows:
        value = _feature_value(row, name)
        if value is not None:
            selected.append((row, value))
    n = len(selected)
    if n == 0:
        return ControlledRow(
            name=name,
            label=label,
            threshold=threshold,
            n=0,
            n_high=0,
            n_low=0,
            raw_label_diff=None,
            raw_r_diff=None,
            adj_label_diff=None,
            adj_label_low=None,
            adj_label_high=None,
            adj_r_diff=None,
            adj_r_low=None,
            adj_r_high=None,
        )
    feature_values = np.asarray(
        [item[1] for item in selected], dtype=np.float64
    )
    high_mask = feature_values >= threshold
    n_high = int(high_mask.sum())
    n_low = n - n_high
    label_y = np.asarray(
        [item[0].label_atr for item in selected], dtype=np.float64
    )
    r_y = np.asarray([item[0].r_net for item in selected], dtype=np.float64)
    times = np.asarray(
        [item[0].confirm_time for item in selected], dtype=np.int64
    )
    raw_label = _mask_diff(label_y, high_mask)
    raw_r = _mask_diff(r_y, high_mask)
    if n_high == 0 or n_low == 0:
        return ControlledRow(
            name=name,
            label=label,
            threshold=threshold,
            n=n,
            n_high=n_high,
            n_low=n_low,
            raw_label_diff=raw_label,
            raw_r_diff=raw_r,
            adj_label_diff=None,
            adj_label_low=None,
            adj_label_high=None,
            adj_r_diff=None,
            adj_r_low=None,
            adj_r_high=None,
        )
    order = [item[0] for item in selected]
    controls = _control_matrix(order)
    design = np.column_stack(
        [np.ones(n, dtype=np.float64), high_mask.astype(np.float64), controls]
    )
    adj_label = _ols_coef(design, label_y)
    adj_r = _ols_coef(design, r_y)
    (
        label_low,
        label_high,
        r_low,
        r_high,
    ) = _controlled_bootstrap_ci(
        design,
        label_y,
        r_y,
        high_mask,
        times,
        draws=draws,
        seed=seed,
    )
    return ControlledRow(
        name=name,
        label=label,
        threshold=threshold,
        n=n,
        n_high=n_high,
        n_low=n_low,
        raw_label_diff=raw_label,
        raw_r_diff=raw_r,
        adj_label_diff=adj_label,
        adj_label_low=label_low,
        adj_label_high=label_high,
        adj_r_diff=adj_r,
        adj_r_low=r_low,
        adj_r_high=r_high,
    )


def _mask_diff(
    values: NDArray[np.float64],
    high_mask: NDArray[np.bool_],
) -> float | None:
    if not bool(high_mask.any()) or bool(high_mask.all()):
        return None
    return float(values[high_mask].mean() - values[~high_mask].mean())


def _category_dummy_columns(values: NDArray[np.float64]) -> NDArray[np.float64]:
    unique = np.unique(values)
    n = values.shape[0]
    if unique.size <= 1:
        return np.zeros((n, 0), dtype=np.float64)
    return np.column_stack(
        [(values == unique[i]).astype(np.float64) for i in range(1, unique.size)]
    )


def _quantile_dummy_columns(
    values: NDArray[np.float64],
    *,
    buckets: int = 5,
) -> NDArray[np.float64]:
    n = values.shape[0]
    if n < 2 or float(values.max() - values.min()) == 0.0:
        return np.zeros((n, 0), dtype=np.float64)
    q = min(buckets, n)
    if q <= 1:
        return np.zeros((n, 0), dtype=np.float64)
    inner = np.quantile(values, np.linspace(0.0, 1.0, q + 1)[1:-1])
    indices = np.asarray(
        np.searchsorted(inner, values, side="right"), dtype=np.intp
    )
    columns = [
        (indices == level).astype(np.float64) for level in range(1, q)
    ]
    matrix = np.column_stack(columns)
    keep = matrix.sum(axis=0) > 0.0
    return matrix[:, keep]


def _control_matrix(rows: Sequence[LegFeatureRow]) -> NDArray[np.float64]:
    peak_count = np.asarray([float(row.peak_count) for row in rows], dtype=np.float64)
    atr_pct = np.asarray([row.atr_pct for row in rows], dtype=np.float64)
    segment_bars = np.asarray(
        [float(row.segment_bars) for row in rows], dtype=np.float64
    )
    parts = [
        _category_dummy_columns(peak_count),
        _quantile_dummy_columns(atr_pct),
        _quantile_dummy_columns(segment_bars),
    ]
    return np.column_stack(parts)


def _ols_coef(design: NDArray[np.float64], y: NDArray[np.float64]) -> float | None:
    if design.shape[0] < design.shape[1] or design.shape[1] < 2:
        return None
    if float(design[:, 1].max() - design[:, 1].min()) == 0.0:
        return None
    try:
        beta = np.linalg.lstsq(design, y, rcond=None)[0]
    except np.linalg.LinAlgError:
        return None
    value = float(beta[1])
    return value if isfinite(value) else None


def _controlled_bootstrap_ci(
    design: NDArray[np.float64],
    label_y: NDArray[np.float64],
    r_y: NDArray[np.float64],
    high_mask: NDArray[np.bool_],
    times: NDArray[np.int64],
    *,
    draws: int,
    seed: int,
) -> tuple[float | None, float | None, float | None, float | None]:
    empty: tuple[float | None, float | None, float | None, float | None] = (
        None,
        None,
        None,
        None,
    )
    if draws <= 0 or times.size == 0:
        return empty
    block_keys = np.asarray(
        [_month_key(int(stamp)) for stamp in times], dtype=np.int64
    )
    unique_blocks, inverse = np.unique(block_keys, return_inverse=True)
    block_count = int(unique_blocks.shape[0])
    if block_count < 2:
        return empty
    inverse_arr = np.asarray(inverse, dtype=np.intp)
    blocks = [
        np.flatnonzero(inverse_arr == block) for block in range(block_count)
    ]
    rng = np.random.default_rng(seed)
    label_draws: list[float] = []
    r_draws: list[float] = []
    for _ in range(draws):
        picked = rng.integers(0, block_count, size=block_count)
        indices = np.concatenate([blocks[int(block)] for block in picked])
        subset_high = high_mask[indices]
        if bool(subset_high.all()) or not bool(subset_high.any()):
            continue
        label_coef = _ols_coef(design[indices], label_y[indices])
        r_coef = _ols_coef(design[indices], r_y[indices])
        if label_coef is None or r_coef is None:
            continue
        label_draws.append(label_coef)
        r_draws.append(r_coef)
    if not label_draws:
        return empty
    label_low, label_high = np.quantile(
        np.asarray(label_draws, dtype=np.float64), [0.025, 0.975]
    )
    r_low, r_high = np.quantile(
        np.asarray(r_draws, dtype=np.float64), [0.025, 0.975]
    )
    return float(label_low), float(label_high), float(r_low), float(r_high)


def _month_key(timestamp: int) -> int:
    moment = datetime.fromtimestamp(timestamp, tz=UTC)
    return moment.year * 12 + moment.month


def _ranks(values: NDArray[np.float64]) -> NDArray[np.float64]:
    order = np.argsort(values, kind="mergesort")
    sorted_values = values[order]
    ranks = np.empty(values.shape[0], dtype=np.float64)
    i = 0
    while i < values.shape[0]:
        j = i
        while j + 1 < values.shape[0] and sorted_values[j + 1] == sorted_values[i]:
            j += 1
        average_rank = (i + j) / 2.0 + 1.0
        ranks[order[i : j + 1]] = average_rank
        i = j + 1
    return ranks


def _spearman(
    x: NDArray[np.float64],
    y: NDArray[np.float64],
) -> float | None:
    if x.shape[0] < 3:
        return None
    if float(x.std()) == 0.0 or float(y.std()) == 0.0:
        return None
    rx = _ranks(x)
    ry = _ranks(y)
    corr = float(np.corrcoef(rx, ry)[0, 1])
    return corr if isfinite(corr) else None


def _fmt(value: float | None, digits: int = 3, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _ci_text(low: float | None, high: float | None) -> str:
    return f"[{_fmt(low, signed=True)}, {_fmt(high, signed=True)}]"


def _date(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")


def _baseline_line(rows: Sequence[LegFeatureRow]) -> str:
    if not rows:
        return "n=0"
    return (
        f"n={len(rows)}，label_atr 均值={_fmt(_mean_label(rows), signed=True)}，"
        f"方向命中率={_pct(_hit_rate(rows))}，"
        f"r_net 均值={_fmt(_mean_r(rows), signed=True)}，"
        f"胜率={_pct(_win_rate(rows))}"
    )


def render_text(
    symbols: Sequence[SymbolProbe],
    *,
    market: Market,
    interval: str,
    quantiles: int = DEFAULT_QUANTILES,
    bootstrap_draws: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> str:
    """渲染探针文本报告（探索性诊断，不写 evidence）。"""
    rows = [row for probe in symbols for row in probe.features]
    lines: list[str] = [
        f"# 逐笔筹码峰探索探针（{market.value} {interval}，{PROBE_VERSION}）",
        "",
        "> 探索性诊断：只读本地缓存，不写 evidence / trials.jsonl，不构成策略证据。",
        "",
        "## 样本覆盖",
    ]
    for probe in symbols:
        span = (
            "—"
            if probe.first_time is None or probe.last_time is None
            else f"{_date(probe.first_time)} ~ {_date(probe.last_time)}"
        )
        lines.append(
            f"- {probe.symbol}: bars={probe.rows}, episodes={probe.episodes}, "
            f"resolved={probe.resolved}, features={len(probe.features)} ({span})"
        )
    lines.extend(
        [
            "",
            "## 基线",
            f"- 全部：{_baseline_line(rows)}",
            f"- 做多：{_baseline_line([row for row in rows if row.direction > 0])}",
            f"- 做空：{_baseline_line([row for row in rows if row.direction < 0])}",
            "",
            "## 特征分布（与混淆量 Spearman）",
            "特征 | n | mean | std | min | median | max | ρ(段长) | ρ(ATR%)",
        ]
    )
    for name in FEATURE_LABELS:
        summary = feature_summary(rows, name)
        if summary.n == 0:
            continue
        lines.append(
            f"{summary.label} | {summary.n} | {_fmt(summary.mean)} | "
            f"{_fmt(summary.std)} | {_fmt(summary.minimum)} | "
            f"{_fmt(summary.median)} | {_fmt(summary.maximum)} | "
            f"{_fmt(summary.corr_segment_bars)} | {_fmt(summary.corr_atr_pct)}"
        )
    lines.extend(
        [
            "",
            (
                f"## 分位 lift（Q1 低 → Q{quantiles} 高；hit=label_sign>0；"
                "win=r_net>0；CI 为按 UTC 月份时间块 bootstrap）"
            ),
            "",
        ]
    )
    for name in CORE_FEATURES:
        lift = quantile_lift(rows, name, quantiles=quantiles)
        if lift.n == 0:
            continue
        ci = cluster_bootstrap_spread(
            rows,
            name,
            quantiles=quantiles,
            draws=bootstrap_draws,
            seed=seed,
        )
        lines.append(
            f"[{lift.label}] n={lift.n} | "
            f"基准 label={_fmt(lift.baseline_label_atr, signed=True)} "
            f"hit={_pct(lift.baseline_hit_rate)} "
            f"r_net={_fmt(lift.baseline_r_net, signed=True)} "
            f"win={_pct(lift.baseline_win_rate)}"
        )
        for bucket in lift.buckets:
            if bucket.n == 0:
                lines.append(f"  Q{bucket.bucket + 1} (空)")
                continue
            lines.append(
                f"  Q{bucket.bucket + 1} "
                f"[{_fmt(bucket.low)}, {_fmt(bucket.high)}] "
                f"n={bucket.n} "
                f"label={_fmt(bucket.mean_label_atr, signed=True)} "
                f"hit={_pct(bucket.hit_rate)} "
                f"r_net={_fmt(bucket.mean_r_net, signed=True)} "
                f"win={_pct(bucket.win_rate)}"
            )
        lines.append(
            f"  顶-底: label={_fmt(lift.spread_label_atr, signed=True)} "
            f"CI=[{_fmt(ci.label_low, signed=True)}, "
            f"{_fmt(ci.label_high, signed=True)}] | "
            f"r_net={_fmt(lift.spread_r_net, signed=True)} "
            f"CI=[{_fmt(ci.r_low, signed=True)}, "
            f"{_fmt(ci.r_high, signed=True)}]"
        )
        lines.append("")
    lines.extend(
        [
            "## 同笔 placebo 对照（顶桶-底桶，时间块 bootstrap 95% CI）",
            "特征 | n | Δlabel | label CI | Δr_net | r_net CI",
        ]
    )
    for name in PLACEBO_COMPARE_FEATURES:
        lift = quantile_lift(rows, name, quantiles=quantiles)
        if lift.n == 0:
            continue
        ci = cluster_bootstrap_spread(
            rows,
            name,
            quantiles=quantiles,
            draws=bootstrap_draws,
            seed=seed,
        )
        lines.append(
            f"{lift.label} | {lift.n} | "
            f"{_fmt(lift.spread_label_atr, signed=True)} | "
            f"[{_fmt(ci.label_low, signed=True)}, "
            f"{_fmt(ci.label_high, signed=True)}] | "
            f"{_fmt(lift.spread_r_net, signed=True)} | "
            f"[{_fmt(ci.r_low, signed=True)}, "
            f"{_fmt(ci.r_high, signed=True)}]"
        )
    lines.extend(
        [
            "",
            "## 说明",
            (
                "- 探索性诊断：只读本地 klines，不写 evidence / trials.jsonl，"
                "不构成策略证据。"
            ),
            (
                "- 特征来自「上一笔」已确认筹码分布，锚定在 Episode 确认根"
                "（known_index == confirm_index，满足 known_at）。"
            ),
            "- label_atr 为无成本标签层；r_net 为三重屏障扣 14bp 往返成本后的结果。",
            (
                "- 同笔 placebo 只替换参考价位（同一笔同一批 bins），用于判断 POC "
                "是否比“随便一个价位”更有信息。"
            ),
            (
                "- 时间块 bootstrap 按 UTC 月份分块，同一月跨品种样本同进同出；"
                "未控制 regime / 笔幅 / 时长，分位表只作假设发现。"
            ),
        ]
    )
    return "\n".join(lines)


def render_focus_text(
    symbols: Sequence[SymbolProbe],
    *,
    market: Market,
    interval: str,
    feature: str = FOCUS_DEFAULT_FEATURE,
    quantiles: int = DEFAULT_QUANTILES,
    bootstrap_draws: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    threshold: float = DEFAULT_FOCUS_THRESHOLD,
    thresholds: Sequence[float] = DEFAULT_FOCUS_THRESHOLDS,
) -> str:
    """渲染单特征定向稳健性报告（探索性诊断，不写 evidence）。"""
    label = _feature_label(feature)
    rows = [row for probe in symbols for row in probe.features]
    symbol_names = ",".join(probe.symbol for probe in symbols) or "—"
    if rows:
        first_time = min(row.confirm_time for row in rows)
        last_time = max(row.confirm_time for row in rows)
        span = f"{_date(first_time)} ~ {_date(last_time)}"
    else:
        span = "—"
    lines: list[str] = [
        f"# 逐笔筹码峰定向稳健性（{label}，{market.value} {interval}，{PROBE_VERSION}）",
        "",
        "> 探索性诊断：只读本地缓存，不写 evidence / trials.jsonl，不构成策略证据。",
        "",
        "## 样本",
        f"- n={len(rows)}，品种={symbol_names}，时间范围={span}",
    ]
    original = quantile_lift(rows, feature, quantiles=quantiles)
    original_ci = cluster_bootstrap_spread(
        rows,
        feature,
        quantiles=quantiles,
        draws=bootstrap_draws,
        seed=seed,
    )
    lines.append(
        f"- 原始分位顶-底（Q{quantiles}-Q1）：n={original.n}，"
        f"Δlabel={_fmt(original.spread_label_atr, signed=True)} "
        f"CI={_ci_text(original_ci.label_low, original_ci.label_high)}，"
        f"Δr_net={_fmt(original.spread_r_net, signed=True)} "
        f"CI={_ci_text(original_ci.r_low, original_ci.r_high)}"
    )
    lines.extend(["", "## 分样本稳健性", ""])
    subgroup_blocks: list[tuple[str, tuple[SubgroupRow, ...]]] = []
    for title, group_by in (
        ("按年份", "year"),
        ("按方向", "direction"),
        ("按 regime", "regime"),
        ("按品种", "symbol"),
    ):
        items = subgroup_spreads(
            rows,
            feature,
            group_by=group_by,
            quantiles=quantiles,
        )
        subgroup_blocks.append((title, items))
        lines.append(f"### {title}")
        lines.append("分组 | n | Δlabel | Δr_net")
        if not items:
            lines.append("—")
        else:
            for item in items:
                mark = "*" if item.n < 30 else ""
                lines.append(
                    f"{item.group}{mark} | {item.n} | "
                    f"{_fmt(item.spread_label_atr, signed=True)} | "
                    f"{_fmt(item.spread_r_net, signed=True)}"
                )
        lines.append("")
    lines.append("* n<30 的小样本组只列示、不作解读。")
    lines.extend(
        [
            "",
            "## 阈值化复核（feature >= 阈值 vs < 阈值；CI 为按 UTC 月份时间块 bootstrap）",
            "阈值 | high n | low n | high label | low label | Δlabel | label 95% CI | high r_net | low r_net | Δr_net | r_net 95% CI",
        ]
    )
    threshold_rows: list[ThresholdRow] = []
    for value in thresholds:
        item = threshold_lift(
            rows,
            feature,
            float(value),
            draws=bootstrap_draws,
            seed=seed,
        )
        threshold_rows.append(item)
        lines.append(
            f"{item.threshold:.2f} | {item.n_high} | {item.n_low} | "
            f"{_fmt(item.high_label_atr, signed=True)} | "
            f"{_fmt(item.low_label_atr, signed=True)} | "
            f"{_fmt(item.label_diff, signed=True)} | "
            f"{_ci_text(item.label_low, item.label_high)} | "
            f"{_fmt(item.high_r_net, signed=True)} | "
            f"{_fmt(item.low_r_net, signed=True)} | "
            f"{_fmt(item.r_diff, signed=True)} | "
            f"{_ci_text(item.r_low, item.r_high)}"
        )
    controlled = controlled_difference(
        rows,
        feature,
        threshold,
        draws=bootstrap_draws,
        seed=seed,
    )
    lines.extend(
        [
            "",
            (
                f"## 控制混淆量（OLS：{label} 高/低哑变量 + 峰数分类哑变量 + "
                f"ATR% 五分位哑变量 + 段长五分位哑变量；阈值={threshold:.2f}）"
            ),
            "n | high | low | 原始 Δlabel | 控制后 Δlabel | 95% CI | 原始 Δr_net | 控制后 Δr_net | 95% CI",
            (
                f"{controlled.n} | {controlled.n_high} | {controlled.n_low} | "
                f"{_fmt(controlled.raw_label_diff, signed=True)} | "
                f"{_fmt(controlled.adj_label_diff, signed=True)} | "
                f"{_ci_text(controlled.adj_label_low, controlled.adj_label_high)} | "
                f"{_fmt(controlled.raw_r_diff, signed=True)} | "
                f"{_fmt(controlled.adj_r_diff, signed=True)} | "
                f"{_ci_text(controlled.adj_r_low, controlled.adj_r_high)}"
            ),
        ]
    )
    compare_names: list[str] = [feature]
    if feature == "top_peak_share":
        compare_names.append("placebo_peak_share")
    for name in ("poc_pos", "random_level_pos"):
        if name not in compare_names:
            compare_names.append(name)
    lines.extend(
        [
            "",
            "## 同笔 placebo 对照（顶-底，时间块 bootstrap 95% CI）",
            "特征 | n | Δlabel | label 95% CI | Δr_net | r_net 95% CI",
        ]
    )
    for name in compare_names:
        lift = quantile_lift(rows, name, quantiles=quantiles)
        ci = cluster_bootstrap_spread(
            rows,
            name,
            quantiles=quantiles,
            draws=bootstrap_draws,
            seed=seed,
        )
        lines.append(
            f"{lift.label} | {lift.n} | "
            f"{_fmt(lift.spread_label_atr, signed=True)} | "
            f"{_ci_text(ci.label_low, ci.label_high)} | "
            f"{_fmt(lift.spread_r_net, signed=True)} | "
            f"{_ci_text(ci.r_low, ci.r_high)}"
        )
    if feature != "poc_pos" and rows:
        lines.extend(["", "## 附：POC位置复核（负向 r_net 差）"])
        poc_values = np.asarray(
            [row.poc_pos for row in rows], dtype=np.float64
        )
        poc_cut = float(
            np.quantile(poc_values, 1.0 - 1.0 / float(quantiles))
        )
        for title, group_by in (
            ("按方向", "direction"),
            ("按年份", "year"),
            ("按品种", "symbol"),
        ):
            items = subgroup_spreads(
                rows,
                "poc_pos",
                group_by=group_by,
                quantiles=quantiles,
            )
            eligible = [
                item
                for item in items
                if item.n >= 30 and item.spread_r_net is not None
            ]
            if not eligible:
                lines.append(f"- {title}: 无 n>=30 的分组。")
                continue
            negative = sum(
                1
                for item in eligible
                if item.spread_r_net is not None and item.spread_r_net < 0.0
            )
            lines.append(
                f"- {title}: {negative}/{len(eligible)} 个 n>=30 分组 "
                "Δr_net < 0。"
            )
        poc_ctrl = controlled_difference(
            rows,
            "poc_pos",
            poc_cut,
            draws=bootstrap_draws,
            seed=seed,
        )
        lines.append(
            f"- 控制峰数/ATR%/段长后（顶层分位边界 {poc_cut:.3f}）："
            f"原始 Δr_net={_fmt(poc_ctrl.raw_r_diff, signed=True)}，"
            f"控制后 Δr_net={_fmt(poc_ctrl.adj_r_diff, signed=True)} "
            f"CI={_ci_text(poc_ctrl.adj_r_low, poc_ctrl.adj_r_high)}。"
        )
    lines.extend(["", "## 判定提示"])
    if not rows:
        lines.append("- 无可用特征行。")
    else:
        significant = [
            item
            for item in threshold_rows
            if item.r_diff is not None
            and item.r_low is not None
            and item.r_low > 0.0
        ]
        lines.append(
            f"- 阈值化: {len(significant)}/{len(threshold_rows)} 个阈值 "
            "Δr_net 95% CI 下界 > 0。"
        )
        for title, items in subgroup_blocks:
            eligible = [
                item
                for item in items
                if item.n >= 30 and item.spread_r_net is not None
            ]
            if not eligible:
                lines.append(f"- {title}: 无 n>=30 的分组。")
                continue
            positive = sum(
                1
                for item in eligible
                if item.spread_r_net is not None and item.spread_r_net > 0.0
            )
            lines.append(
                f"- {title}: {positive}/{len(eligible)} 个 n>=30 分组 "
                "Δr_net > 0。"
            )
        lines.append(
            f"- 控制后: Δlabel={_fmt(controlled.adj_label_diff, signed=True)} "
            f"CI={_ci_text(controlled.adj_label_low, controlled.adj_label_high)}，"
            f"Δr_net={_fmt(controlled.adj_r_diff, signed=True)} "
            f"CI={_ci_text(controlled.adj_r_low, controlled.adj_r_high)}。"
        )
    lines.extend(
        [
            "",
            "## 说明",
            "- 探索性诊断：只读本地 klines，不写 evidence / trials.jsonl，不构成策略证据。",
            "- 阈值表 CI 按 UTC 月份时间块 bootstrap；控制表为 OLS 条件差，自变量含特征高/低哑变量、峰数分类哑变量、ATR% 五分位哑变量、段长五分位哑变量。",
            "- PLACEBO-置换峰占比：同一笔同一批 bin 权重随机置换后，按同一峰聚类口径重算最大峰占比，保留权重边际分布但破坏价格位置结构。",
            "- n<30 的分组只列示、不作解读；全部结果未做多重比较校正，只能产出假设。",
        ]
    )
    return "\n".join(lines)


def resolve_symbols(
    market: Market,
    interval: str,
    *,
    symbols_arg: str = ",".join(DEFAULT_SYMBOLS),
    all_symbols: bool = False,
    max_symbols: int = 40,
    min_bars: int = 1500,
) -> list[str]:
    """解析待扫描品种；`all_symbols=True` 时按 K 线根数从多到少取。"""
    if not all_symbols:
        return [item.strip() for item in symbols_arg.split(",") if item.strip()]
    files = usdm_files(interval) if market is Market.USDM else spot_files(interval)
    suffix = f"_{interval_slug(interval)}.parquet"
    candidates: list[tuple[int, str]] = []
    for path in files:
        if not path.name.endswith(suffix):
            continue
        symbol = path.name[: -len(suffix)]
        bars = len(pd.read_parquet(path, columns=["time"]))
        if bars >= min_bars:
            candidates.append((bars, symbol))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [symbol for _, symbol in candidates[:max_symbols]]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="逐笔筹码峰探索探针（不写 evidence）")
    parser.add_argument(
        "--market",
        choices=[item.value for item in (Market.USDM, Market.SPOT)],
        default=Market.USDM.value,
    )
    parser.add_argument("--interval", default=DEFAULT_INTERVAL)
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
    )
    parser.add_argument("--all-symbols", action="store_true")
    parser.add_argument("--max-symbols", type=int, default=40)
    parser.add_argument("--min-bars", type=int, default=1500)
    parser.add_argument("--limit-bars", type=int, default=0)
    parser.add_argument("--period", type=int, default=8)
    parser.add_argument("--atr-multiple", type=float, default=1.0)
    parser.add_argument("--n-bins", type=int, default=48)
    parser.add_argument("--quantiles", type=int, default=DEFAULT_QUANTILES)
    parser.add_argument("--bootstrap", type=int, default=DEFAULT_BOOTSTRAP)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--focus",
        nargs="?",
        const=FOCUS_DEFAULT_FEATURE,
        default=None,
        help="输出单特征定向稳健性报告（默认 top_peak_share）",
    )
    parser.add_argument(
        "--focus-threshold",
        type=float,
        default=DEFAULT_FOCUS_THRESHOLD,
    )
    parser.add_argument(
        "--focus-thresholds",
        default=",".join(str(item) for item in DEFAULT_FOCUS_THRESHOLDS),
    )
    args = parser.parse_args(argv)
    focus = None if args.focus is None else str(args.focus)
    if focus is not None:
        try:
            _feature_label(focus)
        except ValueError as exc:
            parser.error(str(exc))
    focus_thresholds = tuple(
        float(part)
        for part in str(args.focus_thresholds).split(",")
        if part.strip()
    )

    market = Market(args.market)
    interval = str(args.interval)
    symbols = resolve_symbols(
        market,
        interval,
        symbols_arg=str(args.symbols),
        all_symbols=bool(args.all_symbols),
        max_symbols=int(args.max_symbols),
        min_bars=int(args.min_bars),
    )
    spec = LegChipSpec(n_bins=int(args.n_bins))
    now = int(time.time())
    probes: list[SymbolProbe] = []
    for symbol in symbols:
        path = market_path(symbol, interval, market)
        if not path.exists():
            print(f"[skip] {symbol}: 缺少 {path}")
            continue
        frame = drop_forming(pd.read_parquet(path), interval, now)
        limit_bars = int(args.limit_bars)
        if limit_bars > 0:
            frame = frame.tail(limit_bars).reset_index(drop=True)
        try:
            probe = probe_symbol(
                symbol,
                frame,
                interval=interval,
                period=int(args.period),
                atr_multiple=float(args.atr_multiple),
                spec=spec,
                seed=int(args.seed),
            )
        except ValueError as exc:
            print(f"[skip] {symbol}: {exc}")
            continue
        if probe.resolved == 0 or not probe.features:
            print(f"[skip] {symbol}: 无可用 Episode 或逐笔特征")
            continue
        probes.append(probe)
    if not probes:
        print("没有可用的品种")
        return 1
    if focus is not None:
        print(
            render_focus_text(
                probes,
                market=market,
                interval=interval,
                feature=focus,
                quantiles=int(args.quantiles),
                bootstrap_draws=int(args.bootstrap),
                seed=int(args.seed),
                threshold=float(args.focus_threshold),
                thresholds=focus_thresholds,
            )
        )
        return 0
    print(
        render_text(
            probes,
            market=market,
            interval=interval,
            quantiles=int(args.quantiles),
            bootstrap_draws=int(args.bootstrap),
            seed=int(args.seed),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())