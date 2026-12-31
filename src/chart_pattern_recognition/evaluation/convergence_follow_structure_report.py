"""收敛区间突破内部首个顶点后走出顺势三笔结构的聚合统计与 Markdown 报告。

离线脚本，只读本地 ``.data/klines/{market}`` 缓存，不联网、不改库。

用法::

    uv run python -m chart_pattern_recognition.evaluation.convergence_follow_structure_report \\
        --intervals 4h,1d,1h --workers 8
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from ..analysis.convergence import ConvergenceDirection
from ..analysis.structure_stats import WindowShape
from ..core.instruments import interval_slug
from .convergence_follow_structure import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    FollowFrameAnalysis,
    FollowOutcome,
    FollowSample,
    analyze_frame,
)

__all__ = [
    "FollowRow",
    "IntervalCoverage",
    "IntervalSummary",
    "ReportSummary",
    "aggregate",
    "load_analyses",
    "main",
    "render_markdown",
]

INTERVAL_ORDER: tuple[str, ...] = ("1d", "4h", "1h", "30m", "15m")
GROUP_ORDER: tuple[str, ...] = (GROUP_4PT, GROUP_6PT, GROUP_4TO6)
ALL_GROUP = "all"
_DIRECTIONS: tuple[ConvergenceDirection, ...] = (
    ConvergenceDirection.UP,
    ConvergenceDirection.DOWN,
)
_GROUP_LABELS: dict[str, str] = {
    ALL_GROUP: "全部",
    GROUP_4PT: "4点",
    GROUP_6PT: "6点（首发）",
    GROUP_4TO6: "4→6升级",
}
_DIR_LABELS: dict[str, str] = {
    ConvergenceDirection.UP.value: "向上",
    ConvergenceDirection.DOWN.value: "向下",
}
_TABLE_HEADER = (
    "| 分组 | 方向 | n | 顺势 | 顺势率 | 上升 | 下降 | 收敛 | 扩散 | 无结构 | "
    "平均确认根数 | 删失 |"
)
_TABLE_RULE = "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"


@dataclass(frozen=True, slots=True)
class IntervalCoverage:
    """一个周期的数据覆盖与样本量。"""

    interval: str
    symbols: int
    bars_median: int
    first_time: int
    last_time: int
    episodes: int
    triggers: int
    samples: int
    skipped_duplicate: int
    censored: int


@dataclass(frozen=True, slots=True)
class FollowRow:
    """一个 (周期, 分组, 方向) 桶的统计行。

    ``n`` 是已判定样本数（成功 + 失败），删失不计入分母；``rising`` 等五列之和等于
    ``n``；``success_rate`` 为 None 表示没有已判定样本。
    """

    interval: str
    group: str
    direction: str
    n: int
    success: int
    success_rate: float | None
    rising: int
    falling: int
    converging: int
    expanding: int
    no_shape: int
    mean_bars_to_confirm: float | None
    censored: int


@dataclass(frozen=True, slots=True)
class IntervalSummary:
    coverage: IntervalCoverage
    rows: tuple[FollowRow, ...]


@dataclass(frozen=True, slots=True)
class ReportSummary:
    """报告数据：逐周期表 + 全周期合计表。"""

    intervals: tuple[IntervalSummary, ...]
    overall: tuple[FollowRow, ...]


def _ordered_intervals(
    by_interval: dict[str, list[FollowFrameAnalysis]],
) -> list[str]:
    known = [iv for iv in INTERVAL_ORDER if iv in by_interval]
    extra = sorted(iv for iv in by_interval if iv not in INTERVAL_ORDER)
    return known + extra


def _row_for(
    interval: str,
    group: str,
    direction: ConvergenceDirection,
    bucket: Sequence[FollowSample],
) -> FollowRow | None:
    if not bucket:
        return None
    judged = [s for s in bucket if s.outcome is not FollowOutcome.CENSORED]
    success = [s for s in judged if s.outcome is FollowOutcome.SUCCESS]
    counts: dict[WindowShape | None, int] = defaultdict(int)
    for sample in judged:
        counts[sample.shape] += 1
    bars = [s.bars_to_confirm for s in judged if s.bars_to_confirm is not None]
    return FollowRow(
        interval=interval,
        group=group,
        direction=direction.value,
        n=len(judged),
        success=len(success),
        success_rate=(len(success) / len(judged)) if judged else None,
        rising=counts[WindowShape.RISING],
        falling=counts[WindowShape.FALLING],
        converging=counts[WindowShape.CONVERGING],
        expanding=counts[WindowShape.EXPANDING],
        no_shape=counts[None],
        mean_bars_to_confirm=(sum(bars) / len(bars)) if bars else None,
        censored=len(bucket) - len(judged),
    )


def _breakdown_rows(
    interval: str, samples: Sequence[FollowSample]
) -> list[FollowRow]:
    rows: list[FollowRow] = []
    for direction in _DIRECTIONS:
        directed = [s for s in samples if s.direction is direction]
        for group in (ALL_GROUP, *GROUP_ORDER):
            bucket = (
                directed
                if group == ALL_GROUP
                else [s for s in directed if s.group == group]
            )
            row = _row_for(interval, group, direction, bucket)
            if row is not None:
                rows.append(row)
    return rows


def aggregate(analyses: Sequence[FollowFrameAnalysis]) -> ReportSummary:
    """把逐 (symbol, interval) 的分析结果聚合成报告数据。"""
    by_interval: dict[str, list[FollowFrameAnalysis]] = defaultdict(list)
    for item in analyses:
        by_interval[item.interval].append(item)
    summaries: list[IntervalSummary] = []
    for interval in _ordered_intervals(by_interval):
        items = by_interval[interval]
        samples = [sample for item in items for sample in item.samples]
        bars = sorted(item.bars for item in items)
        coverage = IntervalCoverage(
            interval=interval,
            symbols=len(items),
            bars_median=bars[len(bars) // 2] if bars else 0,
            first_time=min((item.first_time for item in items), default=0),
            last_time=max((item.last_time for item in items), default=0),
            episodes=sum(item.episodes for item in items),
            triggers=sum(item.triggers for item in items),
            samples=len(samples),
            skipped_duplicate=sum(item.skipped_duplicate for item in items),
            censored=sum(
                1
                for sample in samples
                if sample.outcome is FollowOutcome.CENSORED
            ),
        )
        summaries.append(
            IntervalSummary(
                coverage=coverage,
                rows=tuple(_breakdown_rows(interval, samples)),
            )
        )
    all_samples = [sample for item in analyses for sample in item.samples]
    return ReportSummary(
        intervals=tuple(summaries),
        overall=tuple(_breakdown_rows(ALL_GROUP, all_samples)),
    )


def load_analyses(
    *,
    cache_dir: Path,
    market: str,
    intervals: Sequence[str],
    min_bars: int = 300,
    workers: int = 1,
) -> list[FollowFrameAnalysis]:
    """读取本地缓存并逐个 (symbol, interval) 回放 + 统计顺势三笔结构样本。

    ``workers > 1`` 时按文件并行（进程池）；默认串行。
    """
    tasks: list[tuple[str, str, Path, int]] = []
    for interval in intervals:
        slug = interval_slug(interval)
        for path in sorted((cache_dir / market).glob(f"*_{slug}.parquet")):
            symbol = path.stem.rsplit("_", 1)[0]
            tasks.append((symbol, interval, path, min_bars))
    if workers > 1 and len(tasks) > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_analyze_cached, tasks))
    else:
        results = [_analyze_cached(task) for task in tasks]
    return [item for item in results if item is not None]


def _analyze_cached(
    task: tuple[str, str, Path, int],
) -> FollowFrameAnalysis | None:
    symbol, interval, path, min_bars = task
    frame = pd.read_parquet(path)
    if len(frame) < min_bars:
        return None
    return analyze_frame(symbol, interval, frame)


# ------------------------------------------------------------------ 渲染


def _fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _fmt_num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_day(ts: int) -> str:
    if ts <= 0:
        return "—"
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d")


def _row_line(row: FollowRow) -> str:
    return (
        f"| {_GROUP_LABELS.get(row.group, row.group)} | "
        f"{_DIR_LABELS.get(row.direction, row.direction)} | "
        f"{row.n} | {row.success} | {_fmt_pct(row.success_rate)} | "
        f"{row.rising} | {row.falling} | {row.converging} | {row.expanding} | "
        f"{row.no_shape} | {_fmt_num(row.mean_bars_to_confirm)} | "
        f"{row.censored} |"
    )


def render_markdown(summary: ReportSummary, *, generated_at: datetime) -> str:
    lines: list[str] = []
    lines.append("# 收敛区间突破内部首个顶点后走出顺势三笔结构统计")
    lines.append("")
    lines.append(
        f"> 生成时间：{generated_at.strftime('%Y-%m-%d %H:%M UTC')} ｜ "
        "数据：本地已收盘 K 线缓存离线回放（描述性统计，不构成策略证据）"
    )
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append(
        "- **触发**：收敛结构首次以**收盘价**越过最近的内部顶点（回放 `stage 1` 折点突破）："
        "向上突破取最近内部高点，向下突破取最近内部低点。"
    )
    lines.append(
        "- **三笔窗口**：以「突破内部极点的那一笔」（包含触发根的 Zigzag 腿，腿 k 覆盖 "
        "`[pivots[k-1].confirm_index, pivots[k].confirm_index - 1]`）为第 1 笔，加上之后两笔，"
        "共 3 笔 / 4 个折点（`pivots[k-1 : k+3]`）。"
    )
    lines.append(
        "- **分类**（复用 `structure_stats.classify_window`）：后高更高 + 后低更高 = 上升；"
        "后高更低 + 后低更低 = 下降；其余为收敛 / 扩散，任一侧持平为无结构。"
    )
    lines.append(
        "- **成功**：向上突破后三笔为上升；向下突破后三笔为下降；其余（逆势、收敛、扩散、"
        "无结构）为失败；第 3 笔终点折点尚未确认（数据末不足三笔）为删失，不计入成功率分母。"
    )
    lines.append(
        "- **去重**：同一方向、同一内部顶点价的触发若落在已采纳样本观察窗（触发根 → "
        "三笔窗口最后一根）内，视为同一触发被相邻/升级结构重复记录而剔除；"
        "不同顶点、不同方向的触发各自独立成样本。"
    )
    lines.append("")
    lines.append("## 数据覆盖")
    lines.append("")
    lines.append(
        "| 周期 | 标的数 | K线中位数 | 数据范围 | 回放候选 | 触发 | 采纳样本 | 重复剔除 | 删失 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for item in summary.intervals:
        c = item.coverage
        lines.append(
            f"| {c.interval} | {c.symbols} | {c.bars_median} | "
            f"{_fmt_day(c.first_time)} ~ {_fmt_day(c.last_time)} | "
            f"{c.episodes} | {c.triggers} | {c.samples} | "
            f"{c.skipped_duplicate} | {c.censored} |"
        )
    lines.append("")
    lines.append("## 全周期合计")
    lines.append("")
    if not summary.overall:
        lines.append("无触发样本。")
    else:
        lines.append(_TABLE_HEADER)
        lines.append(_TABLE_RULE)
        for row in summary.overall:
            lines.append(_row_line(row))
    lines.append("")
    for item in summary.intervals:
        lines.append(f"### {item.coverage.interval}")
        lines.append("")
        c = item.coverage
        lines.append(
            f"- 回放候选 {c.episodes} ｜ 触发 {c.triggers} ｜ 采纳样本 {c.samples} ｜ "
            f"重复剔除 {c.skipped_duplicate} ｜ 删失 {c.censored}"
        )
        lines.append("")
        if not item.rows:
            lines.append("无触发样本。")
            lines.append("")
            continue
        lines.append(_TABLE_HEADER)
        lines.append(_TABLE_RULE)
        for row in item.rows:
            lines.append(_row_line(row))
        lines.append("")
        missing = [
            g for g in GROUP_ORDER if not any(row.group == g for row in item.rows)
        ]
        if missing:
            names = "、".join(f"`{_GROUP_LABELS[g]}`" for g in missing)
            lines.append(f"> 注：本周期回放中 {names} 组为 0 样本，表格不列该组。")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ CLI


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="收敛区间突破内部首个顶点后走出顺势三笔结构统计"
    )
    parser.add_argument("--market", default="usdm")
    parser.add_argument("--cache-dir", type=Path, default=Path(".data/klines"))
    parser.add_argument("--intervals", default="4h,1d,1h,30m,15m")
    parser.add_argument("--min-bars", type=int, default=300)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--output-dir", type=Path, default=Path(".data/trade-review")
    )
    parser.add_argument("--stem", default="CONVERGENCE_FOLLOW_STRUCTURE")
    args = parser.parse_args(argv)
    intervals = [
        item.strip() for item in str(args.intervals).split(",") if item.strip()
    ]
    analyses = load_analyses(
        cache_dir=args.cache_dir,
        market=str(args.market),
        intervals=intervals,
        min_bars=int(args.min_bars),
        workers=int(args.workers),
    )
    summary = aggregate(analyses)
    now = datetime.now(tz=UTC)
    markdown = render_markdown(summary, generated_at=now)
    payload = {
        "generated_at": now.isoformat(),
        "market": args.market,
        "method": {
            "groups": [ALL_GROUP, *GROUP_ORDER],
            "directions": [d.value for d in _DIRECTIONS],
            "summary": asdict(summary),
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{args.stem}_{args.market}"
    md_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(md_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"收敛顺势三笔结构统计已写入 {md_path} 与 {json_path}")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()