"""趋势突破回抽的预声明过滤器扫描。

只测四个方向、少量分箱，不做全组合搜索：

- 整理宽度 `width_atr`
- 4h 趋势强度 `trend_atr` / 斜率 `slope_atr`
- 回抽深度 `retest_depth_atr` / 等待根数 `retest_bars`
- 波动比 `vol_ratio`
- 方向 long/short、品种

每个 cell 报告 n、3R 结构止损的胜率、净均值、train/holdout 与超额；
只有 n≥100、train/holdout 都为正、超额>0 的 cell 才标 PASS。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .trend_breakout_retest import (
    BreakoutEvent,
    StopMode,
    load_trend_bars,
    scan_timeframes,
    simulate,
)

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_MIN_CELL = 100
_MIN_SPLIT = 30
_RR = 3.0


@dataclass(frozen=True, slots=True)
class FilterSample:
    """一个事件 + 结构止损 3R 的结果。"""

    event: BreakoutEvent
    entry_time: int
    r_net: float
    cost_r: float
    win: bool


@dataclass(frozen=True, slots=True)
class FilterCell:
    """一个过滤分箱的结果。"""

    dimension: str
    label: str
    n: int
    win_rate: float | None
    mean_r: float | None
    median_r: float | None
    train_mean: float | None
    holdout_mean: float | None
    edge: float | None
    passed: bool


@dataclass(frozen=True, slots=True)
class FilterReport:
    """全部单维与预声明二维组合。"""

    base: FilterCell
    groups: dict[str, tuple[FilterCell, ...]]


LOADERS: dict[str, Callable[[BreakoutEvent], str]] = {
    "width": lambda event: bucket_label(
        "width",
        event.width_atr,
        ((1.5, 2.5), (2.5, 3.5), (3.5, 4.5), (4.5, 6.01)),
    ),
    "trend": lambda event: bucket_label(
        "trend",
        event.trend_atr,
        ((-1e9, 0.0), (0.0, 2.0), (2.0, 4.0), (4.0, 1e9)),
    ),
    "slope": lambda event: bucket_label(
        "slope",
        event.slope_atr,
        ((-1e9, 0.0), (0.0, 0.5), (0.5, 1.5), (1.5, 1e9)),
    ),
    "depth": lambda event: bucket_label(
        "depth",
        event.retest_depth_atr,
        ((-1e9, 0.0), (0.0, 0.1), (0.1, 0.25), (0.25, 0.5), (0.5, 1e9)),
    ),
    "bars": lambda event: bucket_label(
        "bars",
        float(event.retest_bars),
        ((0.0, 3.0), (3.0, 7.0), (7.0, 12.0), (12.0, 20.01)),
    ),
    "vol": lambda event: bucket_label(
        "vol",
        event.vol_ratio,
        ((0.0, 0.8), (0.8, 1.2), (1.2, 1e9)),
    ),
    "direction": lambda event: "long" if event.direction > 0 else "short",
    "symbol": lambda event: event.symbol,
}

COMBOS: tuple[tuple[str, str], ...] = (
    ("width", "trend"),
    ("depth", "vol"),
    ("direction", "width"),
)


def load_samples(
    data_dir: Path,
    *,
    entry_interval: str = "1h",
    trend_interval: str = "4h",
) -> tuple[list[FilterSample], int]:
    """扫描所有品种，返回结构止损 3R 的样本与突破机会数。"""
    samples: list[FilterSample] = []
    opportunities = 0
    for path in sorted(data_dir.glob("*_1h.parquet")):
        symbol = path.stem.rsplit("_", 1)[0]
        entry_path = data_dir / f"{symbol}_{entry_interval}.parquet"
        if not entry_path.exists():
            continue
        entry_bars = pd.read_parquet(entry_path).reset_index(drop=True)
        trend_bars = load_trend_bars(data_dir, symbol, trend_interval)
        events, count = scan_timeframes(
            symbol,
            entry_bars,
            trend_bars,
            entry_interval=entry_interval,
            trend_interval=trend_interval,
        )
        opportunities += count
        for event in events:
            trade = simulate(event, entry_bars, StopMode.STRUCT, _RR)
            samples.append(
                FilterSample(
                    event=event,
                    entry_time=trade.entry_time,
                    r_net=trade.r_net,
                    cost_r=trade.cost_r,
                    win=trade.r_net > 0.0,
                )
            )
    return samples, opportunities


def build_report(samples: Sequence[FilterSample]) -> FilterReport:
    """单维与预声明二维组合。"""
    base = cell_for("base", "all", samples)
    groups: dict[str, tuple[FilterCell, ...]] = {}
    for name, loader in LOADERS.items():
        buckets: dict[str, list[FilterSample]] = {}
        for sample in samples:
            buckets.setdefault(loader(sample.event), []).append(sample)
        groups[name] = tuple(
            cell_for(name, label, bucket)
            for label, bucket in sorted(buckets.items())
        )
    for left, right in COMBOS:
        key = f"{left}×{right}"
        buckets: dict[str, list[FilterSample]] = {}
        for sample in samples:
            label = f"{LOADERS[left](sample.event)} | {LOADERS[right](sample.event)}"
            buckets.setdefault(label, []).append(sample)
        groups[key] = tuple(
            cell_for(key, label, bucket)
            for label, bucket in sorted(buckets.items())
        )
    return FilterReport(base=base, groups=groups)


def cell_for(dimension: str, label: str, samples: Sequence[FilterSample]) -> FilterCell:
    values = [sample.r_net for sample in samples]
    ordered = sorted(samples, key=lambda sample: sample.entry_time)
    split = (
        min(max(int(len(ordered) * 0.7), 1), len(ordered) - 1)
        if len(ordered) >= 2
        else len(ordered)
    )
    train = [sample.r_net for sample in ordered[:split]]
    holdout = [sample.r_net for sample in ordered[split:]]
    win = _rate([sample.win for sample in samples])
    cost = _mean([sample.cost_r for sample in samples]) or 0.0
    edge = None if win is None else win - (1.0 + cost) / (1.0 + _RR)
    passed = (
        len(samples) >= _MIN_CELL
        and len(train) >= _MIN_SPLIT
        and len(holdout) >= _MIN_SPLIT
        and edge is not None
        and edge > 0.0
        and (_mean(train) or 0.0) > 0.0
        and (_mean(holdout) or 0.0) > 0.0
    )
    return FilterCell(
        dimension=dimension,
        label=label,
        n=len(samples),
        win_rate=win,
        mean_r=_mean(values),
        median_r=_median(values),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        edge=edge,
        passed=passed,
    )


def render_markdown(report: FilterReport, generated_at: str) -> str:
    lines = [
        "# 趋势突破回抽：过滤器扫描",
        "",
        f"- 生成时间：{generated_at}",
        (
            f"- 基准：结构止损 3R；n={report.base.n}，"
            f"胜率 {_pct(report.base.win_rate)}，"
            f"净均值 {_signed(report.base.mean_r)}，"
            f"超额 {_signed(report.base.edge)}"
        ),
        "- PASS 条件：n≥100、train/holdout 各≥30 且均值>0、超额>0",
        "- 只测预声明维度与 3 个二维组合；没有做全组合搜索",
        "",
        "> 诊断，不写 evidence、不追加台账。多 cell 扫描有选择偏差，PASS 仍需新窗口验证。",
        "",
        "## 通过筛选",
        "",
    ]
    passed = [
        cell for group in report.groups.values() for cell in group if cell.passed
    ]
    if passed:
        lines.append(
            "| 维度 | cell | n | 胜率 | 净均值 | 中位 | train | holdout | 超额 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for cell in sorted(passed, key=lambda item: item.edge or -99, reverse=True):
            lines.append(_row(cell))
    else:
        lines.append("- 没有 cell 同时通过 n、train/holdout 与超额门槛。")

    for name, cells in report.groups.items():
        lines.extend(["", f"## {name}", ""])
        lines.extend(
            [
                "| cell | n | 胜率 | 净均值 | 中位 | train | holdout | 超额 | PASS |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        lines.extend(_row(cell) for cell in cells)
    return "\n".join(lines) + "\n"


def _row(cell: FilterCell) -> str:
    return (
        f"| `{cell.label}` | {cell.n} | {_pct(cell.win_rate)} | "
        f"{_signed(cell.mean_r)} | {_signed(cell.median_r)} | "
        f"{_signed(cell.train_mean)} | {_signed(cell.holdout_mean)} | "
        f"{_signed(cell.edge)} | {'✓' if cell.passed else '—'} |"
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="趋势突破回抽过滤器扫描")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--entry-interval", default="1h")
    parser.add_argument("--trend-interval", default="4h")
    args = parser.parse_args(argv)

    samples, opportunities = load_samples(
        args.data_dir,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    if not samples:
        print("没有可扫描的突破回抽样本")
        return
    report = build_report(samples)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(report, generated_at)
    payload = {
        "generated_at": generated_at,
        "opportunities": opportunities,
        "samples": len(samples),
        "base": _cell_dict(report.base),
        "groups": {
            name: [_cell_dict(cell) for cell in cells]
            for name, cells in report.groups.items()
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suffix = (
        ""
        if args.entry_interval == "1h" and args.trend_interval == "4h"
        else f"_{args.entry_interval}_{args.trend_interval}"
    )
    md = args.output_dir / f"BREAKOUT_FILTERS{suffix}.md"
    js = args.output_dir / f"BREAKOUT_FILTERS{suffix}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"过滤器扫描已写入 {md} 与 {js}")


def _cell_dict(cell: FilterCell) -> dict[str, object]:
    return {
        "dimension": cell.dimension,
        "label": cell.label,
        "n": cell.n,
        "win_rate": cell.win_rate,
        "mean_r": cell.mean_r,
        "median_r": cell.median_r,
        "train_mean": cell.train_mean,
        "holdout_mean": cell.holdout_mean,
        "edge": cell.edge,
        "passed": cell.passed,
    }


def bucket_label(
    name: str,
    value: float,
    edges: Sequence[tuple[float, float]],
) -> str:
    if not np.isfinite(value):
        return f"{name}=na"
    for low, high in edges:
        if low <= value < high:
            return f"{name}=[{_fmt(low)},{_fmt(high)})"
    return f"{name}=other"


def _fmt(value: float) -> str:
    if value <= -1e8:
        return "-inf"
    if value >= 1e8:
        return "inf"
    return f"{value:g}"


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _rate(values: Sequence[bool]) -> float | None:
    return float(np.count_nonzero(values)) / len(values) if values else None


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
