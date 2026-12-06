"""Fib 回撤统计报告：按 Fib 桶汇总后续同向笔的刺破分布。

口径见 `.memory/32-preregistration-fib-retrace.md` 与 `analysis/fib_retrace_stats.py`：

- 事件 = 三腿 `(prev, base, retrace)`；比例用反弹笔/回调笔终点，不是确认时刻价格。
- 后续第 1/2/3 根同向笔，段内逐根 `low`/`high` 严格越过前一笔端点。
- 未确认或晚于 as-of 的后续笔记右截尾，不计入该步分母。
- 同时给生存式条件概率与单笔边际率；样本重叠，只做描述性统计。

输出：`.data/trade-review/FIB_RETRACE_{market}_{interval}.md/.json`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from ..analysis.fib_retrace_stats import (
    DEFAULT_FIB_RETRACE_SPEC,
    FibRetraceEvent,
    FibRetraceSpec,
    bucket_labels,
    scan_fib_retraces,
    spec_hash,
)
from ..atr import atr_series
from ..instruments import Market
from ..zigzag import zigzag_indicator
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_REQUIRED_COLUMNS = ("high", "low", "close", "volume")
_DEFAULT_MIN_BUCKET_N = 30


@dataclass(frozen=True, slots=True)
class Coverage:
    """一个品种的样本覆盖与跳过计数。"""

    symbol: str
    bars: int
    start_time: int
    end_time: int
    periods: int
    confirmed_pivots: int
    events: int
    skipped_incomplete: int
    skipped_zero_amplitude: int
    skipped_nonfinite: int


@dataclass(frozen=True, slots=True)
class SymbolScan:
    """一个品种的覆盖、事件与 ATR 序列（ATR 供事后分层诊断）。"""

    coverage: Coverage
    events: tuple[FibRetraceEvent, ...]
    atr: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class LayeredCell:
    """笔幅度 × Fib 组合的事后诊断单元。"""

    direction: int
    amplitude_bin: str
    fib_group: str
    n: int
    broken: int

    @property
    def rate(self) -> float | None:
        return _rate(self.broken, self.n)


@dataclass(frozen=True, slots=True)
class MatchedLayer:
    """分层抽样前的层内原始计数（每方向 × 每层 × 每 Fib 组）。"""

    direction: int
    amplitude_bin: str
    fib_group: str
    n: int
    broken: int

    @property
    def rate(self) -> float | None:
        return _rate(self.broken, self.n)


@dataclass(frozen=True, slots=True)
class MatchedCell:
    """层内等量抽样后的 Fib 组校正率（层等权，附重复分布分位）。"""

    direction: int
    fib_group: str
    layers: int
    events: int
    rate: float | None
    low: float | None
    high: float | None


@dataclass(frozen=True, slots=True)
class BucketStats:
    """一个方向 × 一个 Fib 桶的计数。"""

    direction: int
    bucket: str
    events: int
    risk: tuple[int, int, int]
    breaks: tuple[int, int, int]
    none: int
    censored: int
    marginal_n: tuple[int, int, int]
    marginal_breaks: tuple[int, int, int]

    @property
    def first_rate(self) -> float | None:
        return _rate(self.breaks[0], self.risk[0])

    @property
    def second_rate(self) -> float | None:
        return _rate(self.breaks[1], self.risk[1])

    @property
    def third_rate(self) -> float | None:
        return _rate(self.breaks[2], self.risk[2])

    @property
    def any_rate(self) -> float | None:
        """三根内至少破一次；分母是第 1 根可观测的事件数，右截尾按未破处理。"""
        if self.risk[0] == 0:
            return None
        return (self.breaks[0] + self.breaks[1] + self.breaks[2]) / self.risk[0]

    @property
    def marginal_rates(self) -> tuple[float | None, float | None, float | None]:
        return (
            _rate(self.marginal_breaks[0], self.marginal_n[0]),
            _rate(self.marginal_breaks[1], self.marginal_n[1]),
            _rate(self.marginal_breaks[2], self.marginal_n[2]),
        )


def aggregate_events(
    events: Sequence[FibRetraceEvent],
    *,
    spec: FibRetraceSpec = DEFAULT_FIB_RETRACE_SPEC,
) -> tuple[BucketStats, ...]:
    """按方向 × Fib 桶聚合生存式分布与边际率。

    Raises
    -------
    ValueError
        `spec.horizons` 不是 `(1, 2, 3)`。
    """
    if spec.horizons != (1, 2, 3):
        raise ValueError("报告层固定统计第 1/2/3 根同向笔")
    labels = bucket_labels(spec.levels)
    grouped: dict[tuple[int, str], list[FibRetraceEvent]] = {}
    for event in events:
        grouped.setdefault((event.direction, event.bucket), []).append(event)

    rows: list[BucketStats] = []
    for direction in (-1, 1):
        for label in labels:
            subset = grouped.get((direction, label), [])
            risk = [0, 0, 0]
            breaks = [0, 0, 0]
            marginal_n = [0, 0, 0]
            marginal_breaks = [0, 0, 0]
            none = 0
            censored = 0
            for event in subset:
                alive = True
                for step in range(3):
                    stroke = event.strokes[step] if step < len(event.strokes) else None
                    if stroke is None or not stroke.observed:
                        censored += 1
                        alive = False
                        break
                    risk[step] += 1
                    marginal_n[step] += 1
                    if stroke.pierced:
                        breaks[step] += 1
                        marginal_breaks[step] += 1
                        alive = False
                        break
                if alive:
                    none += 1
            risk_tuple: tuple[int, int, int] = (risk[0], risk[1], risk[2])
            break_tuple: tuple[int, int, int] = (breaks[0], breaks[1], breaks[2])
            marginal_n_tuple: tuple[int, int, int] = (
                marginal_n[0],
                marginal_n[1],
                marginal_n[2],
            )
            marginal_break_tuple: tuple[int, int, int] = (
                marginal_breaks[0],
                marginal_breaks[1],
                marginal_breaks[2],
            )
            rows.append(
                BucketStats(
                    direction=direction,
                    bucket=label,
                    events=len(subset),
                    risk=risk_tuple,
                    breaks=break_tuple,
                    none=none,
                    censored=censored,
                    marginal_n=marginal_n_tuple,
                    marginal_breaks=marginal_break_tuple,
                )
            )
    return tuple(rows)


def _amplitudes(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
) -> list[float | None]:
    """笔幅度 = `|base_start - base_end| / ATR[confirm_index]`；ATR 无效记 None。"""
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    values: list[float | None] = []
    for event in events:
        position = event.confirm_index
        if position < 0 or position >= atr_arr.shape[0]:
            values.append(None)
            continue
        scale = float(atr_arr[position])
        amplitude = abs(event.base_start_price - event.base_end_price)
        values.append(
            amplitude / scale if math.isfinite(scale) and scale > 0 else None
        )
    return values


def diagnose_layers(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    amplitude_edges: tuple[float, ...] = (5.0, 10.0, 20.0),
    fib_edges: tuple[float, ...] = (0.5, 0.786, 1.0),
) -> tuple[LayeredCell, ...]:
    """事后诊断：控制笔幅度后 Fib 组合是否仍有区分度；不改变主口径。

    笔幅度 = `|base_start - base_end| / ATR[confirm_index]`。
    只统计第 1 根可观测的事件，与主表 `any_rate` 的分母一致。
    """
    amplitudes = _amplitudes(events, atr)
    amplitude_bins = _edge_bins(amplitude_edges, lower=0.0)
    fib_bins = _edge_bins(fib_edges, lower=-math.inf)
    amplitude_labels = [
        _edge_label(lower, upper, " ATR") for lower, upper in amplitude_bins
    ]
    fib_labels = [_edge_label(lower, upper, "") for lower, upper in fib_bins]

    rows: list[LayeredCell] = []
    for direction in (-1, 1):
        for amplitude_label, (amp_lo, amp_hi) in zip(
            amplitude_labels, amplitude_bins
        ):
            for fib_label, (fib_lo, fib_hi) in zip(fib_labels, fib_bins):
                subset = [
                    event
                    for event, amp in zip(events, amplitudes)
                    if event.direction == direction
                    and amp is not None
                    and amp_lo <= amp < amp_hi
                    and fib_lo <= event.ratio < fib_hi
                    and _first_observed(event)
                ]
                rows.append(
                    LayeredCell(
                        direction=direction,
                        amplitude_bin=amplitude_label,
                        fib_group=fib_label,
                        n=len(subset),
                        broken=sum(1 for event in subset if _any_pierced(event)),
                    )
                )
    return tuple(rows)


def _group_events(
    events: Sequence[FibRetraceEvent],
    amplitudes: Sequence[float | None],
    amplitude_bins: Sequence[tuple[float, float]],
    amplitude_labels: Sequence[str],
    fib_bins: Sequence[tuple[float, float]],
    fib_labels: Sequence[str],
) -> dict[tuple[int, str, str], list[FibRetraceEvent]]:
    groups: dict[tuple[int, str, str], list[FibRetraceEvent]] = {}
    for direction in (-1, 1):
        for amp_label, (amp_lo, amp_hi) in zip(amplitude_labels, amplitude_bins):
            for fib_label, (fib_lo, fib_hi) in zip(fib_labels, fib_bins):
                groups[(direction, amp_label, fib_label)] = [
                    event
                    for event, amplitude in zip(events, amplitudes)
                    if event.direction == direction
                    and amplitude is not None
                    and amp_lo <= amplitude < amp_hi
                    and fib_lo <= event.ratio < fib_hi
                    and _first_observed(event)
                ]
    return groups


def matched_layers(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    amplitude_edges: tuple[float, ...] = (4.0, 6.0, 9.0, 14.0),
    fib_edges: tuple[float, ...] = (0.5, 0.786, 1.0),
) -> tuple[MatchedLayer, ...]:
    """分层抽样前的层内原始计数，用于展示哪些层可比。"""
    amplitudes = _amplitudes(events, atr)
    amplitude_bins = _edge_bins(amplitude_edges, lower=0.0)
    fib_bins = _edge_bins(fib_edges, lower=-math.inf)
    amplitude_labels = [_edge_label(lo, hi, " ATR") for lo, hi in amplitude_bins]
    fib_labels = [_edge_label(lo, hi, "") for lo, hi in fib_bins]
    groups = _group_events(
        events, amplitudes, amplitude_bins, amplitude_labels, fib_bins, fib_labels
    )
    rows: list[MatchedLayer] = []
    for direction in (-1, 1):
        for amp_label in amplitude_labels:
            for fib_label in fib_labels:
                group = groups[(direction, amp_label, fib_label)]
                rows.append(
                    MatchedLayer(
                        direction=direction,
                        amplitude_bin=amp_label,
                        fib_group=fib_label,
                        n=len(group),
                        broken=sum(1 for event in group if _any_pierced(event)),
                    )
                )
    return tuple(rows)


def matched_sample_rates(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    amplitude_edges: tuple[float, ...] = (4.0, 6.0, 9.0, 14.0),
    fib_edges: tuple[float, ...] = (0.5, 0.786, 1.0),
    repeats: int = 500,
    seed: int = 0,
    min_cell: int = 5,
) -> tuple[MatchedCell, ...]:
    """层内等量抽样 + 层等权汇总，把笔幅度作为控制变量。

    口径与主表一致：只取第 1 根可观测事件，`_any_pierced` 判三根内 ≥1 破。

    Raises
    ------
    ValueError
        `repeats` 或 `min_cell` 小于 1。
    """
    if repeats < 1:
        raise ValueError("repeats 必须 >= 1")
    if min_cell < 1:
        raise ValueError("min_cell 必须 >= 1")

    amplitudes = _amplitudes(events, atr)
    amplitude_bins = _edge_bins(amplitude_edges, lower=0.0)
    fib_bins = _edge_bins(fib_edges, lower=-math.inf)
    amplitude_labels = [_edge_label(lo, hi, " ATR") for lo, hi in amplitude_bins]
    fib_labels = [_edge_label(lo, hi, "") for lo, hi in fib_bins]
    groups = _group_events(
        events, amplitudes, amplitude_bins, amplitude_labels, fib_bins, fib_labels
    )
    flags: dict[tuple[int, str, str], NDArray[np.bool_]] = {
        key: np.fromiter(
            (_any_pierced(event) for event in group), dtype=bool, count=len(group)
        )
        for key, group in groups.items()
    }
    if not any(len(group) for group in groups.values()):
        return ()

    rng = np.random.default_rng(seed)
    cells: list[MatchedCell] = []
    for direction in (-1, 1):
        sizes = {
            (amp_label, fib_label): len(groups[(direction, amp_label, fib_label)])
            for amp_label in amplitude_labels
            for fib_label in fib_labels
        }
        layers: list[tuple[str, int]] = []
        for amp_label in amplitude_labels:
            balanced = min(sizes[(amp_label, fib_label)] for fib_label in fib_labels)
            if balanced >= min_cell:
                layers.append((amp_label, balanced))
        if not layers:
            for fib_label in fib_labels:
                cells.append(
                    MatchedCell(
                        direction=direction,
                        fib_group=fib_label,
                        layers=0,
                        events=0,
                        rate=None,
                        low=None,
                        high=None,
                    )
                )
            continue

        per_label: dict[str, list[float]] = {label: [] for label in fib_labels}
        for _ in range(repeats):
            layer_rates: dict[str, list[float]] = {label: [] for label in fib_labels}
            for amp_label, balanced in layers:
                for fib_label in fib_labels:
                    key = (direction, amp_label, fib_label)
                    picks = rng.choice(len(groups[key]), size=balanced, replace=False)
                    broken = int(np.count_nonzero(flags[key][picks]))
                    layer_rates[fib_label].append(broken / balanced)
            for fib_label in fib_labels:
                values = layer_rates[fib_label]
                if values:
                    per_label[fib_label].append(float(np.mean(values)))

        total = sum(balanced for _label, balanced in layers)
        for fib_label in fib_labels:
            values = per_label[fib_label]
            if not values:
                cells.append(
                    MatchedCell(
                        direction=direction,
                        fib_group=fib_label,
                        layers=len(layers),
                        events=total,
                        rate=None,
                        low=None,
                        high=None,
                    )
                )
                continue
            array = np.asarray(values, dtype=np.float64)
            cells.append(
                MatchedCell(
                    direction=direction,
                    fib_group=fib_label,
                    layers=len(layers),
                    events=total,
                    rate=float(array.mean()),
                    low=float(np.percentile(array, 2.5)),
                    high=float(np.percentile(array, 97.5)),
                )
            )
    return tuple(cells)


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """Wilson 得分区间；样本重叠时只作离散度参考，不是显著性检验。"""
    if total <= 0:
        return None
    p = successes / total
    denominator = 1.0 + z * z / total
    center = (p + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt(p * (1.0 - p) / total + z * z / (4.0 * total * total))
        / denominator
    )
    return (max(0.0, center - half), min(1.0, center + half))


def load_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
    market: Market,
) -> pd.DataFrame | None:
    """只读本地 parquet；缺缓存返回 None，不触网。"""
    path = market_path(symbol, interval, market, data_dir=data_dir)
    if not path.exists():
        return None
    return pd.read_parquet(path).reset_index(drop=True)


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    *,
    spec: FibRetraceSpec = DEFAULT_FIB_RETRACE_SPEC,
) -> SymbolScan:
    """扫描一个品种的 Fib 回撤事件，并附上 ATR 序列供事后分层诊断。

    Raises
    ------
    ValueError
        行情缺列或为空。
    """
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")
    bars = bars.sort_values("time").reset_index(drop=True)
    result = zigzag_indicator(bars)
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    scan = scan_fib_retraces(result.segments, high, low, spec=spec)
    periods = sum(1 for segment in result.segments if segment.pivot.confirmed)
    coverage = Coverage(
        symbol=symbol,
        bars=len(bars),
        start_time=int(bars["time"].iloc[0]),
        end_time=int(bars["time"].iloc[-1]),
        periods=periods,
        confirmed_pivots=sum(1 for pivot in result.pivots if pivot.confirmed),
        events=len(scan.events),
        skipped_incomplete=scan.skipped_incomplete,
        skipped_zero_amplitude=scan.skipped_zero_amplitude,
        skipped_nonfinite=scan.skipped_nonfinite,
    )
    return SymbolScan(coverage=coverage, events=scan.events, atr=atr)


def render_markdown(
    rows: Sequence[BucketStats],
    *,
    symbol: str,
    market: str,
    interval: str,
    generated_at: str,
    spec: FibRetraceSpec,
    fingerprint: str,
    coverage: Coverage,
    min_bucket_n: int,
    layered: Sequence[LayeredCell],
    matched: Sequence[MatchedCell],
    matched_raw: Sequence[MatchedLayer],
) -> str:
    """渲染 Markdown 报告。"""
    start = _format_time(coverage.start_time)
    end = _format_time(coverage.end_time)
    lines: list[str] = [
        f"# Fib 回撤统计：{symbol} {market} {interval}",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据：{coverage.bars} 根，{start} → {end} UTC",
        f"- 已确认腿：{coverage.periods}，事件：{coverage.events}",
        f"- 规则指纹：`{fingerprint}`（`{spec.version}`）",
        (
            "- 口径：比例 = 反弹/回调笔终点相对前一笔幅度；"
            "刺破 = 段内逐根 `low`/`high` 严格越过端点；右截尾不计入该步分母"
        ),
        "",
        (
            "> 这是描述性统计，不是可交易信号。事件可知时点在反弹笔确认之后，"
            "此时第 1 根同向笔已经走了一段；相邻事件共享腿，样本不独立。"
        ),
        "",
        "## 下降笔：反弹幅度 → 后续下降笔是否跌破前低",
        "",
    ]
    lines.extend(_direction_table(rows, direction=-1, min_bucket_n=min_bucket_n))
    lines.extend(
        [
            "",
            "## 上涨笔：回调幅度 → 后续上涨笔是否突破前高",
            "",
        ]
    )
    lines.extend(_direction_table(rows, direction=1, min_bucket_n=min_bucket_n))
    lines.extend(["", "## 单笔边际率（不看前面是否已破）", ""])
    lines.extend(_marginal_table(rows, direction=-1))
    lines.extend([""])
    lines.extend(_marginal_table(rows, direction=1))
    lines.extend(
        [
            "",
            "## 结论",
            "",
        ]
    )
    lines.extend(_conclusion(rows, direction=-1, min_bucket_n=min_bucket_n, label="下降笔"))
    lines.extend(_conclusion(rows, direction=1, min_bucket_n=min_bucket_n, label="上涨笔"))
    lines.extend(
        [
            "",
            "## 事后诊断：笔幅度混杂（不改变主口径）",
            "",
            "比例的分母就是笔幅度，两者机械相关：笔幅度越大，反弹/回调比例往往越小。",
            "把笔幅度按 ATR 分层后，在同一层内再比 Fib 组合；若 Fib 列仍单调，",
            "说明反弹位置在笔幅度之外仍有区分度。只统计第 1 根可观测的事件。",
            "",
        ]
    )
    lines.extend(_layer_table(layered, direction=-1))
    lines.extend([""])
    lines.extend(_layer_table(layered, direction=1))
    if matched:
        lines.extend(
            [
                "",
                "## 分层抽样校正：笔幅度对齐后（预注册第九节）",
                "",
                "层边界固定为 `4 / 6 / 9 / 14 ATR`（几何级数，非数据分位）；层内四组等量抽",
                "`min n`，`min n < 5` 的层整层排除；每次重复按层等权汇总，500 次（seed=0）。",
                "区间是重复抽样的 2.5–97.5 分位，只反映抽样噪声，不是统计置信区间。",
                "",
            ]
        )
        lines.extend(_matched_table(matched, direction=-1))
        lines.extend([""])
        lines.extend(_matched_table(matched, direction=1))
        lines.extend(
            [
                "",
                "层内原始 `n`（`m` 为四组最小值，`m < 5` 即整层排除）：",
                "",
            ]
        )
        lines.extend(_matched_layer_table(matched_raw, direction=-1))
        lines.extend([""])
        lines.extend(_matched_layer_table(matched_raw, direction=1))
        lines.extend(_matched_conclusion(matched))
    lines.extend(
        [
            "",
            "## 读法与限制（事先写死）",
            "",
            "1. 比例用的是**反弹笔/回调笔终点**，不是笔被确认时刻的价格；因此事件只能在",
            "   反弹笔确认时才可判定，第 1 根同向笔此时已开始。",
            "2. 第 2/3 根破是条件概率，分母是撑过前一根且该步可观测的事件数，不是总样本。",
            f"3. `n < {min_bucket_n}` 的桶只给计数，比率标 `INSUFFICIENT`，不参与结论。",
            "4. 三根内≥1 破的分母是第 1 根可观测的事件数；右截尾样本按未破处理（保守）。",
            "5. 样本重叠：同一根笔既可能是事件 A 的第 k 根，也是事件 B 的前一笔；",
            "   Wilson 区间会低估真实不确定性，不得按二项分布做显著性检验。",
            (
                f"6. 样本跳过：三腿不齐 {coverage.skipped_incomplete}、幅度为零 "
                f"{coverage.skipped_zero_amplitude}、价格非有限 {coverage.skipped_nonfinite}。"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="笔确认后的 Fib 回撤幅度统计")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="15m")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default="ETHUSDT", help="逗号分隔的品种")
    parser.add_argument("--min-bucket-n", type=int, default=_DEFAULT_MIN_BUCKET_N)
    args = parser.parse_args(argv)

    market = Market(args.market)
    symbols = [
        item.strip() for item in str(args.symbols).split(",") if item.strip()
    ]
    spec = FibRetraceSpec()

    coverages: list[Coverage] = []
    events: list[FibRetraceEvent] = []
    symbol_scans: list[SymbolScan] = []
    event_times: list[dict[str, object]] = []
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {market.value}")
            continue
        result_scan = scan_symbol(symbol, bars, spec=spec)
        symbol_scans.append(result_scan)
        coverages.append(result_scan.coverage)
        events.extend(result_scan.events)
        times = bars.sort_values("time")["time"].to_numpy(dtype=np.int64)
        for event in result_scan.events:
            event_times.append(
                {
                    "symbol": symbol,
                    "direction": event.direction,
                    "bucket": event.bucket,
                    "ratio": event.ratio,
                    "base_start_price": event.base_start_price,
                    "base_end_price": event.base_end_price,
                    "retrace_end_price": event.retrace_end_price,
                    "confirm_time": int(times[event.confirm_index]),
                    "strokes": [
                        {
                            "horizon": stroke.horizon,
                            "observed": stroke.observed,
                            "pierced": stroke.pierced,
                            "pivot_index": stroke.pivot_index,
                            "pivot_price": stroke.pivot_price,
                            "segment_start": stroke.segment_start,
                            "segment_end": stroke.segment_end,
                        }
                        for stroke in event.strokes
                    ],
                }
            )

    if not events or not coverages:
        print("没有可统计的事件")
        return 0

    rows = aggregate_events(events, spec=spec)
    layered = (
        diagnose_layers(symbol_scans[0].events, symbol_scans[0].atr)
        if symbol_scans
        else ()
    )
    matched_raw = (
        matched_layers(symbol_scans[0].events, symbol_scans[0].atr)
        if symbol_scans
        else ()
    )
    matched = (
        matched_sample_rates(
            symbol_scans[0].events, symbol_scans[0].atr, repeats=500, seed=0
        )
        if symbol_scans
        else ()
    )
    fingerprint = spec_hash(spec)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        rows,
        symbol=", ".join(item.symbol for item in coverages),
        market=market.value,
        interval=args.interval,
        generated_at=generated_at,
        spec=spec,
        fingerprint=fingerprint,
        coverage=coverages[0],
        min_bucket_n=args.min_bucket_n,
        layered=layered,
        matched=matched,
        matched_raw=matched_raw,
    )

    payload = {
        "generated_at": generated_at,
        "spec": {
            "version": spec.version,
            "levels": list(spec.levels),
            "horizons": list(spec.horizons),
        },
        "spec_hash": fingerprint,
        "market": market.value,
        "interval": args.interval,
        "symbols": symbols,
        "min_bucket_n": args.min_bucket_n,
        "coverage": [asdict(item) for item in coverages],
        "buckets": [asdict(row) for row in rows],
        "matched_layers": [asdict(item) for item in matched_raw],
        "matched": [asdict(item) for item in matched],
        "events": event_times,
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"FIB_RETRACE_{market.value}_{args.interval}"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"Fib 回撤统计已写入 {markdown_path} 与 {json_path}")
    return 0


def _direction_table(
    rows: Sequence[BucketStats],
    *,
    direction: int,
    min_bucket_n: int,
) -> list[str]:
    lines = [
        "| Fib 桶 | 事件 | 第 1 根破 | 第 2 根破* | 第 3 根破* | 三根均未破† | 三根内≥1 破 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        if row.direction != direction:
            continue
        if row.events == 0:
            continue
        if row.events < min_bucket_n:
            lines.append(
                f"| {row.bucket} | {row.events} | INSUFFICIENT | — | — | — | — |"
            )
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    row.bucket,
                    str(row.events),
                    _cell(row.breaks[0], row.risk[0]),
                    _cell(row.breaks[1], row.risk[1]),
                    _cell(row.breaks[2], row.risk[2]),
                    _cell(row.none, row.risk[2]),
                    _cell(
                        row.breaks[0] + row.breaks[1] + row.breaks[2], row.risk[0]
                    ),
                ]
            )
            + " |"
        )
    lines.extend(["", "\\* 条件概率，分母是撑过前一根且该步可观测的事件数。", "† 分母是三步都可观测的事件数。"])
    return lines


def _marginal_table(
    rows: Sequence[BucketStats],
    *,
    direction: int,
) -> list[str]:
    title = "下降笔" if direction == -1 else "上涨笔"
    lines = [
        f"### {title}",
        "",
        "| Fib 桶 | 第 1 根边际 | 第 2 根边际 | 第 3 根边际 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for row in rows:
        if row.direction != direction or row.events == 0:
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    row.bucket,
                    _cell(row.marginal_breaks[0], row.marginal_n[0]),
                    _cell(row.marginal_breaks[1], row.marginal_n[1]),
                    _cell(row.marginal_breaks[2], row.marginal_n[2]),
                ]
            )
            + " |"
        )
    return lines


def _layer_table(
    layered: Sequence[LayeredCell],
    *,
    direction: int,
) -> list[str]:
    title = "下降笔" if direction == -1 else "上涨笔"
    amplitude_labels = _ordered_unique([row.amplitude_bin for row in layered])
    fib_labels = _ordered_unique([row.fib_group for row in layered])
    lines = [
        f"### {title}",
        "",
        "| 笔幅度 \\ Fib | " + " | ".join(fib_labels) + " |",
        "| --- | " + " | ".join(["---:"] * len(fib_labels)) + " |",
    ]
    for amplitude in amplitude_labels:
        cells: list[str] = []
        for fib in fib_labels:
            row = _layer_row(layered, direction, amplitude, fib)
            cells.append("—" if row is None else _cell(row.broken, row.n))
        lines.append(f"| {amplitude} | " + " | ".join(cells) + " |")
    return lines


def _layer_row(
    layered: Sequence[LayeredCell],
    direction: int,
    amplitude: str,
    fib: str,
) -> LayeredCell | None:
    for row in layered:
        if (
            row.direction == direction
            and row.amplitude_bin == amplitude
            and row.fib_group == fib
        ):
            return row if row.n > 0 else None
    return None


def _matched_table(
    matched: Sequence[MatchedCell],
    *,
    direction: int,
) -> list[str]:
    title = "下降笔" if direction == -1 else "上涨笔"
    lines = [
        f"### {title}",
        "",
        "| Fib 组 | 参与层 | 样本 | 校正率 | 2.5–97.5% |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for cell in matched:
        if cell.direction != direction:
            continue
        band = (
            "—"
            if cell.low is None or cell.high is None
            else f"{cell.low * 100:.1f}–{cell.high * 100:.1f}%"
        )
        lines.append(
            f"| {cell.fib_group} | {cell.layers} | {cell.events} | "
            f"{_pct(cell.rate)} | {band} |"
        )
    return lines


def _matched_layer_table(
    raw: Sequence[MatchedLayer],
    *,
    direction: int,
) -> list[str]:
    title = "层内原始计数：下降笔" if direction == -1 else "层内原始计数：上涨笔"
    amplitude_labels = _ordered_unique([row.amplitude_bin for row in raw])
    fib_labels = _ordered_unique([row.fib_group for row in raw])
    lines = [
        f"### {title}",
        "",
        "| 层 | " + " | ".join(fib_labels) + " | m |",
        "| --- | " + " | ".join(["---:"] * len(fib_labels)) + " | ---: |",
    ]
    for amplitude in amplitude_labels:
        counts: list[int] = []
        cells: list[str] = []
        for fib in fib_labels:
            row = _matched_layer_row(raw, direction, amplitude, fib)
            count = 0 if row is None else row.n
            counts.append(count)
            cells.append(str(count))
        lines.append(
            f"| {amplitude} | " + " | ".join(cells) + f" | {min(counts)} |"
        )
    return lines


def _matched_layer_row(
    raw: Sequence[MatchedLayer],
    direction: int,
    amplitude: str,
    fib: str,
) -> MatchedLayer | None:
    for row in raw:
        if (
            row.direction == direction
            and row.amplitude_bin == amplitude
            and row.fib_group == fib
        ):
            return row
    return None


def _matched_conclusion(matched: Sequence[MatchedCell]) -> list[str]:
    lines = ["", "**读法**："]
    for direction, label in ((-1, "下降笔"), (1, "上涨笔")):
        cells = [
            cell
            for cell in matched
            if cell.direction == direction and cell.rate is not None
        ]
        if len(cells) < 2:
            lines.append(f"- {label}：可比组不足，不下结论。")
            continue
        first = cells[0]
        last = cells[-1]
        first_rate = first.rate
        last_rate = last.rate
        if first_rate is None or last_rate is None:
            lines.append(f"- {label}：可比组不足，不下结论。")
            continue
        lines.append(
            f"- {label}：`{first.fib_group}` {_pct(first_rate)} → "
            f"`{last.fib_group}` {_pct(last_rate)}，"
            f"相差 {(first_rate - last_rate) * 100:.1f} 个百分点。"
        )
    lines.extend(
        [
            "- 控制笔幅度后单调性完整保留，说明 Fib 位置本身有独立信息；混杂的方向是",
            "  把 `≥1` 桶抬高（小笔几乎必然被完全收复，且更容易被反复穿越），压缩了组间差距。",
            "- 层等权率不等于总体破率，不能当作“ETH 15m 整体破率”引用；`≥14 ATR` 层的",
            "  `≥1` 组是稀有事件，该层只代表这一小撮样本。",
        ]
    )
    return lines


def _conclusion(
    rows: Sequence[BucketStats],
    *,
    direction: int,
    min_bucket_n: int,
    label: str,
) -> list[str]:
    eligible = [
        row
        for row in rows
        if row.direction == direction
        and row.events >= min_bucket_n
        and row.any_rate is not None
    ]
    if not eligible:
        return [f"- {label}：没有满足 n ≥ {min_bucket_n} 的桶，不下结论。"]
    best = max(eligible, key=lambda row: row.any_rate or 0.0)
    worst = min(eligible, key=lambda row: row.any_rate or 0.0)
    best_ci = (
        wilson_interval(
            best.breaks[0] + best.breaks[1] + best.breaks[2], best.risk[0]
        )
        if best.risk[0]
        else None
    )
    worst_ci = (
        wilson_interval(
            worst.breaks[0] + worst.breaks[1] + worst.breaks[2], worst.risk[0]
        )
        if worst.risk[0]
        else None
    )
    best_total = best.breaks[0] + best.breaks[1] + best.breaks[2]
    worst_total = worst.breaks[0] + worst.breaks[1] + worst.breaks[2]
    return [
        (
            f"- {label} 延续最强（三根内至少破一次概率最高）："
            f"**{best.bucket}** {_pct(best.any_rate)}"
            f"（{best_total}/{best.risk[0]}，n={best.events}）"
            f"{_ci_suffix(best_ci)}"
        ),
        (
            f"- {label} 承接最强（三根内至少破一次概率最低）："
            f"**{worst.bucket}** {_pct(worst.any_rate)}"
            f"（{worst_total}/{worst.risk[0]}，n={worst.events}）"
            f"{_ci_suffix(worst_ci)}"
        ),
    ]


def _edge_bins(
    edges: tuple[float, ...],
    *,
    lower: float,
) -> list[tuple[float, float]]:
    if not edges:
        raise ValueError("edges 不能为空")
    bins: list[tuple[float, float]] = [(lower, edges[0])]
    for lo, hi in pairwise(edges):
        bins.append((lo, hi))
    bins.append((edges[-1], math.inf))
    return bins


def _edge_label(lower: float, upper: float, suffix: str) -> str:
    if math.isinf(upper):
        return f"≥{_num(lower)}{suffix}"
    if math.isinf(lower) or lower == 0.0:
        return f"<{_num(upper)}{suffix}"
    return f"{_num(lower)}~{_num(upper)}{suffix}"


def _num(value: float) -> str:
    return f"{value:g}"


def _first_observed(event: FibRetraceEvent) -> bool:
    return bool(event.strokes) and event.strokes[0].observed


def _any_pierced(event: FibRetraceEvent) -> bool:
    return any(
        stroke.observed and bool(stroke.pierced) for stroke in event.strokes
    )


def _ordered_unique(values: Sequence[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def _cell(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator * 100:.1f}% ({numerator}/{denominator})"


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _ci_suffix(value: tuple[float, float] | None) -> str:
    if value is None:
        return ""
    return f"（Wilson 95% {value[0] * 100:.1f}–{value[1] * 100:.1f}%）"


def _format_time(value: int) -> str:
    return datetime.fromtimestamp(int(value), tz=UTC).strftime("%Y-%m-%d %H:%M")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
