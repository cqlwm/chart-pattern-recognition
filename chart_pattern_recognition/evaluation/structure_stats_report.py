"""Zigzag 包含结构统计：事件样本、未来结构、突破、基线与多品种聚合。

口径见 `analysis/structure_stats.py` 与 `.memory/02-domain-model.md`：

- 事件 = 三笔窗口首尾同向笔，后一笔高点更高且低点更低（扩散 / 包含）。
- 未来 N 笔从包含笔终点折点的 `confirm_index` 起算；3 / 5 / 7 / 9 笔。
- 未来结构用窗口内首末高点/低点比较；区间按高低点中点位移再分方向。
- 突破只看收盘价严格越过包含结构上/下沿。
- 基线 = 同品种、同端点类型（HIGH / LOW）的非事件折点，未来 N 笔结构分布。
- 相邻窗口只保留首个不重叠事件；统计为诊断性，不写 evidence、不构成策略证据。

输出：`.data/trade-review/STRUCTURE_CONTAINMENT_{market}_{interval}.md/.json`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.structure_stats import (
    DEFAULT_STRUCTURE_STATS_SPEC,
    BreakoutSide,
    ForwardShape,
    StructureStatsSpec,
    breakout_outcome,
    measure_forward,
    scan_containments,
)
from ..atr import atr_series
from ..instruments import Market
from ..zigzag import PivotKind, zigzag_indicator
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_DEFAULT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_REQUIRED_COLUMNS = ("high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class ForwardSample:
    """一个包含事件 × 一个未来笔数的结果。"""

    symbol: str
    direction: int
    horizon: int
    confirm_index: int
    confirm_time: int
    upper: float
    lower: float
    height_atr: float
    shape: ForwardShape
    net_change_atr: float
    first_side: BreakoutSide | None
    first_stroke: int | None
    bars_to_first: int | None
    up_breakout: bool
    down_breakout: bool
    end_index: int
    end_time: int


@dataclass(frozen=True, slots=True)
class BaselineSample:
    """同端点类型非事件折点的未来结构。"""

    symbol: str
    pivot_kind: PivotKind
    horizon: int
    shape: ForwardShape
    net_change_atr: float


@dataclass(frozen=True, slots=True)
class SymbolScan:
    """一个品种的扫描结果与数据覆盖。"""

    symbol: str
    rows: int
    start_time: int
    end_time: int
    event_count: int
    samples: tuple[ForwardSample, ...]
    baselines: tuple[BaselineSample, ...]


@dataclass(frozen=True, slots=True)
class ShapeCounts:
    """未来结构计数。"""

    rising: int = 0
    falling: int = 0
    converging: int = 0
    expanding: int = 0
    range_up: int = 0
    range_down: int = 0
    range_flat: int = 0

    @property
    def total(self) -> int:
        return (
            self.rising
            + self.falling
            + self.converging
            + self.expanding
            + self.range_up
            + self.range_down
            + self.range_flat
        )

    @classmethod
    def from_shapes(cls, shapes: Sequence[ForwardShape]) -> ShapeCounts:
        counts: Counter[ForwardShape] = Counter(shapes)
        return cls(
            rising=counts[ForwardShape.RISING],
            falling=counts[ForwardShape.FALLING],
            converging=counts[ForwardShape.CONVERGING],
            expanding=counts[ForwardShape.EXPANDING],
            range_up=counts[ForwardShape.RANGE_UP],
            range_down=counts[ForwardShape.RANGE_DOWN],
            range_flat=counts[ForwardShape.RANGE_FLAT],
        )


@dataclass(frozen=True, slots=True)
class BaselineSummary:
    """一个端点类型 × 笔数的基线分布。"""

    pivot_kind: PivotKind
    direction: int
    horizon: int
    n: int
    shapes: ShapeCounts
    trend_rate: float | None
    broad_rate: float | None


@dataclass(frozen=True, slots=True)
class DirectionSummary:
    """一个包含方向 × 笔数的汇总。"""

    direction: int
    horizon: int
    n: int
    shapes: ShapeCounts
    trend_hit: int
    trend_rate: float | None
    trend_ci: tuple[float, float] | None
    broad_hit: int
    broad_rate: float | None
    broad_ci: tuple[float, float] | None
    breakout_hit: int
    breakout_rate: float | None
    breakout_ci: tuple[float, float] | None
    opposite_breakout: int
    opposite_rate: float | None
    no_breakout: int
    first_up: int
    first_down: int
    first_none: int
    first_same: int
    first_same_rate: float | None
    first_opposite: int
    first_opposite_rate: float | None
    median_bars_to_first: float | None
    baseline_n: int
    baseline_trend_rate: float | None
    baseline_broad_rate: float | None
    trend_lift: float | None
    broad_lift: float | None
    positive_symbols: int
    eligible_symbols: int


@dataclass(frozen=True, slots=True)
class SymbolSummary:
    """一个品种 × 方向 × 笔数的汇总。"""

    symbol: str
    direction: int
    horizon: int
    n: int
    trend_hit: int
    trend_rate: float | None
    broad_rate: float | None
    breakout_rate: float | None
    baseline_n: int
    baseline_trend_rate: float | None
    trend_lift: float | None


@dataclass(frozen=True, slots=True)
class AggregateReport:
    """按方向 × 笔数、品种、基线三组汇总。"""

    overall: tuple[DirectionSummary, ...]
    by_symbol: tuple[SymbolSummary, ...]
    baselines: tuple[BaselineSummary, ...]


def spec_hash(
    spec: StructureStatsSpec,
    interval: str,
) -> str:
    """冻结规则指纹；任何口径改动都会改变指纹。"""
    payload = {
        "version": spec.version,
        "horizons": list(spec.horizons),
        "flat_atr": spec.flat_atr,
        "interval": interval,
        "event": "3_stroke_containment",
        "forward": "first_last_high_low_midpoint",
        "breakout": "close_strict",
        "baseline": "same_kind_non_event_pivot",
        "overlap": "first_non_overlapping",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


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
    spec: StructureStatsSpec = DEFAULT_STRUCTURE_STATS_SPEC,
    settled_index: int | None = None,
) -> SymbolScan:
    """扫描一个品种的包含事件、未来样本与同端点基线。"""
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if len(bars) < 10:
        return SymbolScan(
            symbol=symbol,
            rows=len(bars),
            start_time=0,
            end_time=0,
            event_count=0,
            samples=(),
            baselines=(),
        )

    settled = len(bars) - 2 if settled_index is None else settled_index
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = (
        bars["time"].to_numpy(dtype=np.int64)
        if "time" in bars.columns
        else np.arange(len(bars), dtype=np.int64)
    )

    result = zigzag_indicator(bars)
    atr = atr_series(high, low, close, period=8)
    scan = scan_containments(result.pivots, as_of_index=settled)
    visible = [
        pivot
        for pivot in result.pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= settled
    ]
    position = {pivot.index: index for index, pivot in enumerate(visible)}
    event_end_indices = {event.end_index for event in scan.events}

    samples: list[ForwardSample] = []
    for event in scan.events:
        start = position.get(event.end_index)
        if start is None:
            continue
        atr_value = float(atr[event.confirm_index])
        if not math.isfinite(atr_value) or atr_value <= 0.0:
            continue
        height_atr = (event.upper - event.lower) / atr_value
        for horizon in spec.horizons:
            window = visible[start : start + horizon + 1]
            if len(window) < horizon + 1:
                continue
            outcome = measure_forward(
                window,
                atr_value=atr_value,
                settled_index=settled,
                spec=spec,
            )
            if outcome is None:
                continue
            breakout = breakout_outcome(
                event,
                window,
                close=close,
                settled_index=settled,
            )
            if breakout is None:
                continue
            samples.append(
                ForwardSample(
                    symbol=symbol,
                    direction=event.direction,
                    horizon=horizon,
                    confirm_index=event.confirm_index,
                    confirm_time=int(times[event.confirm_index]),
                    upper=event.upper,
                    lower=event.lower,
                    height_atr=height_atr,
                    shape=outcome.shape,
                    net_change_atr=outcome.net_change_atr,
                    first_side=breakout.first_side,
                    first_stroke=breakout.first_stroke,
                    bars_to_first=breakout.bars_to_first,
                    up_breakout=breakout.up,
                    down_breakout=breakout.down,
                    end_index=outcome.end_index,
                    end_time=int(times[outcome.end_index]),
                )
            )

    baselines: list[BaselineSample] = []
    for kind in (PivotKind.HIGH, PivotKind.LOW):
        for pivot in visible:
            if pivot.kind is not kind or pivot.index in event_end_indices:
                continue
            start = position[pivot.index]
            confirm = pivot.confirm_index
            if confirm is None:
                continue
            atr_value = float(atr[confirm])
            if not math.isfinite(atr_value) or atr_value <= 0.0:
                continue
            for horizon in spec.horizons:
                window = visible[start : start + horizon + 1]
                if len(window) < horizon + 1:
                    continue
                outcome = measure_forward(
                    window,
                    atr_value=atr_value,
                    settled_index=settled,
                    spec=spec,
                )
                if outcome is None:
                    continue
                baselines.append(
                    BaselineSample(
                        symbol=symbol,
                        pivot_kind=kind,
                        horizon=horizon,
                        shape=outcome.shape,
                        net_change_atr=outcome.net_change_atr,
                    )
                )

    return SymbolScan(
        symbol=symbol,
        rows=len(bars),
        start_time=int(times[0]),
        end_time=int(times[-1]),
        event_count=len(scan.events),
        samples=tuple(samples),
        baselines=tuple(baselines),
    )


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """Wilson 比例置信区间；`total=0` 返回 None。"""
    if total < 0:
        raise ValueError("total 不能为负")
    if successes < 0 or successes > total:
        raise ValueError("successes 必须在 [0, total] 内")
    if total == 0:
        return None
    proportion = successes / total
    denominator = 1.0 + z * z / total
    center = (proportion + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt(
            proportion * (1.0 - proportion) / total
            + z * z / (4.0 * total * total)
        )
        / denominator
    )
    return (max(0.0, center - half), min(1.0, center + half))


def aggregate_samples(
    samples: Sequence[ForwardSample],
    baselines: Sequence[BaselineSample],
    *,
    horizons: Sequence[int],
    min_symbol_n: int = 30,
) -> AggregateReport:
    """按方向 × 笔数聚合，并给出同端点基线、lift 与品种广度。"""
    if min_symbol_n < 1:
        raise ValueError("min_symbol_n 必须为正")

    baseline_rows: list[BaselineSummary] = []
    for kind in (PivotKind.HIGH, PivotKind.LOW):
        direction = 1 if kind is PivotKind.HIGH else -1
        for horizon in horizons:
            group = [
                item
                for item in baselines
                if item.pivot_kind is kind and item.horizon == horizon
            ]
            if not group:
                continue
            counts = ShapeCounts.from_shapes([item.shape for item in group])
            baseline_rows.append(
                BaselineSummary(
                    pivot_kind=kind,
                    direction=direction,
                    horizon=horizon,
                    n=len(group),
                    shapes=counts,
                    trend_rate=_trend_rate(direction, counts),
                    broad_rate=_broad_rate(direction, counts),
                )
            )

    overall: list[DirectionSummary] = []
    by_symbol: list[SymbolSummary] = []
    for direction in (1, -1):
        kind = PivotKind.HIGH if direction == 1 else PivotKind.LOW
        for horizon in horizons:
            group = [
                item
                for item in samples
                if item.direction == direction and item.horizon == horizon
            ]
            if not group:
                continue
            counts = ShapeCounts.from_shapes([item.shape for item in group])
            trend_hit = _trend_hit(direction, counts)
            broad_hit = _broad_hit(direction, counts)
            breakout_hit = _breakout_hit(direction, group)
            opposite_breakout = _opposite_breakout(direction, group)
            baseline_group = [
                item
                for item in baselines
                if item.pivot_kind is kind and item.horizon == horizon
            ]
            baseline_counts = ShapeCounts.from_shapes(
                [item.shape for item in baseline_group]
            )
            baseline_trend_rate = _trend_rate(direction, baseline_counts)
            baseline_broad_rate = _broad_rate(direction, baseline_counts)
            trend_rate = trend_hit / len(group)
            broad_rate = broad_hit / len(group)
            breakout_rate = breakout_hit / len(group)
            opposite_rate = opposite_breakout / len(group)
            first_up = sum(
                1
                for item in group
                if item.first_side is BreakoutSide.UP
            )
            first_down = sum(
                1
                for item in group
                if item.first_side is BreakoutSide.DOWN
            )
            first_same = first_up if direction == 1 else first_down
            first_opposite = first_down if direction == 1 else first_up
            bars = [
                item.bars_to_first
                for item in group
                if item.bars_to_first is not None
            ]

            symbols = sorted({item.symbol for item in group})
            eligible_symbols = 0
            positive_symbols = 0
            for symbol in symbols:
                symbol_group = [
                    item for item in group if item.symbol == symbol
                ]
                symbol_baseline = [
                    item
                    for item in baseline_group
                    if item.symbol == symbol
                ]
                symbol_counts = ShapeCounts.from_shapes(
                    [item.shape for item in symbol_group]
                )
                symbol_trend_rate = _trend_rate(direction, symbol_counts)
                symbol_broad_rate = _broad_rate(direction, symbol_counts)
                symbol_baseline_counts = ShapeCounts.from_shapes(
                    [item.shape for item in symbol_baseline]
                )
                symbol_baseline_trend = _trend_rate(
                    direction, symbol_baseline_counts
                )
                by_symbol.append(
                    SymbolSummary(
                        symbol=symbol,
                        direction=direction,
                        horizon=horizon,
                        n=len(symbol_group),
                        trend_hit=_trend_hit(direction, symbol_counts),
                        trend_rate=symbol_trend_rate,
                        broad_rate=symbol_broad_rate,
                        breakout_rate=(
                            _breakout_hit(direction, symbol_group)
                            / len(symbol_group)
                        ),
                        baseline_n=len(symbol_baseline),
                        baseline_trend_rate=symbol_baseline_trend,
                        trend_lift=(
                            None
                            if symbol_trend_rate is None
                            or symbol_baseline_trend is None
                            else symbol_trend_rate - symbol_baseline_trend
                        ),
                    )
                )
                if (
                    len(symbol_group) >= min_symbol_n
                    and len(symbol_baseline) > 0
                    and symbol_baseline_trend is not None
                ):
                    eligible_symbols += 1
                    if symbol_trend_rate is not None and (
                        symbol_trend_rate > symbol_baseline_trend
                    ):
                        positive_symbols += 1

            overall.append(
                DirectionSummary(
                    direction=direction,
                    horizon=horizon,
                    n=len(group),
                    shapes=counts,
                    trend_hit=trend_hit,
                    trend_rate=trend_rate,
                    trend_ci=wilson_interval(trend_hit, len(group)),
                    broad_hit=broad_hit,
                    broad_rate=broad_rate,
                    broad_ci=wilson_interval(broad_hit, len(group)),
                    breakout_hit=breakout_hit,
                    breakout_rate=breakout_rate,
                    breakout_ci=wilson_interval(
                        breakout_hit, len(group)
                    ),
                    opposite_breakout=opposite_breakout,
                    opposite_rate=opposite_rate,
                    no_breakout=sum(
                        1 for item in group if item.first_side is None
                    ),
                    first_up=first_up,
                    first_down=first_down,
                    first_none=sum(
                        1 for item in group if item.first_side is None
                    ),
                    first_same=first_same,
                    first_same_rate=first_same / len(group),
                    first_opposite=first_opposite,
                    first_opposite_rate=first_opposite / len(group),
                    median_bars_to_first=(
                        float(statistics.median(bars)) if bars else None
                    ),
                    baseline_n=len(baseline_group),
                    baseline_trend_rate=baseline_trend_rate,
                    baseline_broad_rate=baseline_broad_rate,
                    trend_lift=(
                        None
                        if baseline_trend_rate is None
                        else trend_rate - baseline_trend_rate
                    ),
                    broad_lift=(
                        None
                        if baseline_broad_rate is None
                        else broad_rate - baseline_broad_rate
                    ),
                    positive_symbols=positive_symbols,
                    eligible_symbols=eligible_symbols,
                )
            )

    return AggregateReport(
        overall=tuple(overall),
        by_symbol=tuple(by_symbol),
        baselines=tuple(baseline_rows),
    )


def render_markdown(
    report: AggregateReport,
    *,
    market: str,
    interval: str,
    generated_at: str,
    spec: StructureStatsSpec,
    fingerprint: str,
    scans: Sequence[SymbolScan] = (),
) -> str:
    """渲染可直接放进 `.data/trade-review/` 的诊断报告。"""
    market_label = "USDT 永续" if market == "usdm" else "现货"
    lines = [
        f"# Zigzag 包含结构统计（{market_label} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则指纹：`{fingerprint}`",
        f"- 未来笔数：{', '.join(str(item) for item in spec.horizons)}",
        f"- 走平阈值：{spec.flat_atr:.2f} ATR",
        f"- 包含事件：{sum(scan.event_count for scan in scans)}",
        f"- 未来样本：{sum(len(scan.samples) for scan in scans)}",
        "",
        "## 口径",
        "",
        "- 三笔窗口：首尾同向笔，后一笔高点更高且低点更低即包含。",
        "- 事件可知时点 = 包含笔终点折点的 `confirm_index`；未来 N 笔从该时点起算。",
        (
            "- 未来结构：比较窗口内首末高点/低点；差异 ≤ 阈值视为走平，落入区间；"
            "区间按首末高低点中点位移分偏上 / 偏下。"
        ),
        (
            "- 突破：收盘价严格越过包含结构上沿 / 下沿，影线不算；窗口为未来 N 笔价格路径。"
            "预测向 / 反向突破只表示窗口内是否曾发生，二者不互斥；"
            "首次同向 / 首次反向 / 未突破才是互斥分区。"
        ),
        "- 基线：同品种、同端点类型（HIGH / LOW）的非事件折点，未来 N 笔结构分布。",
        (
            "- 相邻窗口只保留首个不重叠事件；样本窗口重叠，置信区间仅描述性，"
            "不作显著性结论。"
        ),
        "",
        "## 未来结构分布",
        "",
        "| 方向 | N | n | 上升 | 下降 | 收敛 | 扩散 | 区间↑ | 区间↓ | 区间→ |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    if not report.overall:
        lines.append("| — | — | 0 | — | — | — | — | — | — | — |")
    for row in report.overall:
        cells = [
            _direction(row.direction),
            str(row.horizon),
            str(row.n),
            _cell(row.shapes.rising, row.n),
            _cell(row.shapes.falling, row.n),
            _cell(row.shapes.converging, row.n),
            _cell(row.shapes.expanding, row.n),
            _cell(row.shapes.range_up, row.n),
            _cell(row.shapes.range_down, row.n),
            _cell(row.shapes.range_flat, row.n),
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines.extend(
        [
            "",
            "## 方向命中与基线",
            "",
            (
                "| 方向 | N | 趋势命中 | 95% CI | 广义命中 | 基线趋势 | 趋势 lift | "
                "基线广义 | 广义 lift | 品种广度 |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if not report.overall:
        lines.append("| — | — | — | — | — | — | — | — | — | — |")
    for row in report.overall:
        cells = [
            _direction(row.direction),
            str(row.horizon),
            _pct(row.trend_rate),
            _ci(row.trend_ci),
            _pct(row.broad_rate),
            _pct(row.baseline_trend_rate),
            _signed(row.trend_lift),
            _pct(row.baseline_broad_rate),
            _signed(row.broad_lift),
            f"{row.positive_symbols}/{row.eligible_symbols}",
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines.extend(
        [
            "",
            "## 突破",
            "",
            (
                "| 方向 | N | 预测向突破 | 反向突破 | 首次同向 | 首次反向 | "
                "未突破 | 首破中位根数 |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if not report.overall:
        lines.append("| — | — | — | — | — | — | — | — |")
    for row in report.overall:
        cells = [
            _direction(row.direction),
            str(row.horizon),
            _pct(row.breakout_rate),
            _pct(row.opposite_rate),
            _pct(row.first_same_rate),
            _pct(row.first_opposite_rate),
            _pct(
                None
                if row.n == 0
                else row.no_breakout / row.n
            ),
            "—"
            if row.median_bars_to_first is None
            else f"{row.median_bars_to_first:.0f}",
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines.extend(
        [
            "",
            "## 基线结构分布",
            "",
            "| 端点 | N | n | 上升 | 下降 | 收敛 | 扩散 | 区间↑ | 区间↓ | 区间→ |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if not report.baselines:
        lines.append("| — | — | 0 | — | — | — | — | — | — | — |")
    for row in report.baselines:
        cells = [
            "HIGH" if row.pivot_kind is PivotKind.HIGH else "LOW",
            str(row.horizon),
            str(row.n),
            _cell(row.shapes.rising, row.n),
            _cell(row.shapes.falling, row.n),
            _cell(row.shapes.converging, row.n),
            _cell(row.shapes.expanding, row.n),
            _cell(row.shapes.range_up, row.n),
            _cell(row.shapes.range_down, row.n),
            _cell(row.shapes.range_flat, row.n),
        ]
        lines.append("| " + " | ".join(cells) + " |")

    main_horizon = 5 if 5 in spec.horizons else spec.horizons[0]
    symbol_rows = [
        row for row in report.by_symbol if row.horizon == main_horizon
    ]
    if symbol_rows:
        lines.extend(
            [
                "",
                f"## 分品种（N={main_horizon}）",
                "",
                "| 品种 | 方向 | n | 趋势命中 | 基线趋势 | lift | 预测向突破 |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for row in symbol_rows:
            cells = [
                row.symbol,
                _direction(row.direction),
                str(row.n),
                _pct(row.trend_rate),
                _pct(row.baseline_trend_rate),
                _signed(row.trend_lift),
                _pct(row.breakout_rate),
            ]
            lines.append("| " + " | ".join(cells) + " |")

    if scans:
        lines.extend(
            [
                "",
                "## 数据覆盖",
                "",
                "| 品种 | 根数 | 起 | 止 | 包含事件 | 未来样本 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for scan in scans:
            cells = [
                scan.symbol,
                str(scan.rows),
                _format_time(scan.start_time),
                _format_time(scan.end_time),
                str(scan.event_count),
                str(len(scan.samples)),
            ]
            lines.append("| " + " | ".join(cells) + " |")

    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- **趋势命中**：未来结构与包含笔方向一致（上升笔包含看上升，下降笔包含看下降）。",
            "- **广义命中**：趋势命中 + 区间同向（上升笔包含看区间↑，下降笔包含看区间↓）。",
            (
                "- **预测向突破**：窗口内曾收盘突破包含结构的同向边界；"
                "**反向突破**：窗口内曾突破另一侧；两者可以同时为真。"
            ),
            "- **首次同向 / 首次反向 / 未突破**：按窗口内第一次收盘突破的方向分区，互斥。",
            (
                "- **边界距离偏差**：预测向边界通常是包含笔终点，离事件确认更近；"
                "any-time 预测向突破率会随 N 机械上升，不能单独当作方向证据。"
                "方向性应看趋势 lift 与首次同向率。"
            ),
            (
                "- **趋势 lift** = 事件趋势命中率 − 同端点类型基线趋势率；"
                ">0 表示包含结构相对同类折点有额外方向信息。"
            ),
            "- 品种广度 = 满足 `n ≥ min_symbol_n` 且趋势 lift > 0 的品种数 / 可比较品种数。",
            "- `n < 30` 的格子只作描述；本报告不写 evidence、不构成策略证据。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zigzag 包含结构统计")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="5m")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    parser.add_argument(
        "--horizons",
        default="3,5,7,9",
        help="逗号分隔的未来笔数（必须为 >=3 的奇数）",
    )
    parser.add_argument("--flat-atr", type=float, default=0.25)
    parser.add_argument("--min-symbol-n", type=int, default=30)
    args = parser.parse_args(argv)

    market = Market(args.market)
    horizons = tuple(
        int(item.strip())
        for item in str(args.horizons).split(",")
        if item.strip()
    )
    spec = StructureStatsSpec(
        horizons=horizons,
        flat_atr=float(args.flat_atr),
    )
    symbols = [
        item.strip()
        for item in str(args.symbols).split(",")
        if item.strip()
    ]

    scans: list[SymbolScan] = []
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {market.value}")
            continue
        scans.append(scan_symbol(symbol, bars, spec=spec))

    samples = [item for scan in scans for item in scan.samples]
    baselines = [item for scan in scans for item in scan.baselines]
    if not samples:
        print("没有包含事件样本")
        return 0

    report = aggregate_samples(
        samples,
        baselines,
        horizons=spec.horizons,
        min_symbol_n=args.min_symbol_n,
    )
    fingerprint = spec_hash(spec, args.interval)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        report,
        market=market.value,
        interval=args.interval,
        generated_at=generated_at,
        spec=spec,
        fingerprint=fingerprint,
        scans=scans,
    )

    payload = {
        "generated_at": generated_at,
        "spec": {
            "version": spec.version,
            "horizons": list(spec.horizons),
            "flat_atr": spec.flat_atr,
        },
        "spec_hash": fingerprint,
        "market": market.value,
        "interval": args.interval,
        "symbols": symbols,
        "scans": [
            {
                "symbol": scan.symbol,
                "rows": scan.rows,
                "start_time": scan.start_time,
                "end_time": scan.end_time,
                "events": scan.event_count,
                "samples": len(scan.samples),
                "baselines": len(scan.baselines),
            }
            for scan in scans
        ],
        "overall": [asdict(row) for row in report.overall],
        "by_symbol": [asdict(row) for row in report.by_symbol],
        "baselines": [
            {
                **asdict(row),
                "pivot_kind": row.pivot_kind.name,
            }
            for row in report.baselines
        ],
        "samples": [
            {
                "symbol": item.symbol,
                "direction": item.direction,
                "horizon": item.horizon,
                "confirm_time": item.confirm_time,
                "upper": item.upper,
                "lower": item.lower,
                "height_atr": item.height_atr,
                "shape": item.shape.value,
                "net_change_atr": item.net_change_atr,
                "first_side": (
                    None if item.first_side is None else item.first_side.value
                ),
                "first_stroke": item.first_stroke,
                "bars_to_first": item.bars_to_first,
                "up_breakout": item.up_breakout,
                "down_breakout": item.down_breakout,
                "end_time": item.end_time,
            }
            for item in samples
        ],
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"STRUCTURE_CONTAINMENT_{market.value}_{args.interval}"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    print(markdown)
    print(f"包含结构统计已写入 {markdown_path} 与 {json_path}")
    return 0


def _trend_rate(
    direction: int,
    counts: ShapeCounts,
) -> float | None:
    if counts.total == 0:
        return None
    hit = counts.rising if direction == 1 else counts.falling
    return hit / counts.total


def _broad_rate(
    direction: int,
    counts: ShapeCounts,
) -> float | None:
    if counts.total == 0:
        return None
    hit = (
        counts.rising + counts.range_up
        if direction == 1
        else counts.falling + counts.range_down
    )
    return hit / counts.total


def _trend_hit(direction: int, counts: ShapeCounts) -> int:
    return counts.rising if direction == 1 else counts.falling


def _broad_hit(direction: int, counts: ShapeCounts) -> int:
    return (
        counts.rising + counts.range_up
        if direction == 1
        else counts.falling + counts.range_down
    )


def _breakout_hit(
    direction: int,
    group: Sequence[ForwardSample],
) -> int:
    if direction == 1:
        return sum(1 for item in group if item.up_breakout)
    return sum(1 for item in group if item.down_breakout)


def _opposite_breakout(
    direction: int,
    group: Sequence[ForwardSample],
) -> int:
    if direction == 1:
        return sum(1 for item in group if item.down_breakout)
    return sum(1 for item in group if item.up_breakout)


def _direction(direction: int) -> str:
    return "上升笔包含" if direction == 1 else "下降笔包含"


def _cell(count: int, total: int) -> str:
    if total == 0:
        return "0"
    return f"{count} ({count / total:.0%})"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1%}"


def _ci(value: tuple[float, float] | None) -> str:
    return "—" if value is None else f"{value[0]:.1%}–{value[1]:.1%}"


def _format_time(value: int) -> str:
    if value <= 0:
        return "—"
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d %H:%M")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
