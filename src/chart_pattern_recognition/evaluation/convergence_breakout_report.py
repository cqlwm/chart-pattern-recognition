"""收敛区间突破后未来走势：聚合统计与 Markdown 报告。

离线脚本，只读本地 ``.data/klines/{market}`` 缓存与回放结果，不联网、不改库。

用法::

    uv run python -m chart_pattern_recognition.evaluation.convergence_breakout_report \\
        --intervals 4h,1d,1h,30m,15m
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.convergence import ConvergenceDirection, ConvergenceState
from ..core.instruments import interval_slug
from .convergence_breakout import (
    EVENT_HORIZON,
    FORWARD_WINDOWS,
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    BreakoutSample,
    ControlSample,
    FrameAnalysis,
    WindowOutcome,
    analyze_frame,
)

__all__ = [
    "BaselineRow",
    "BreakoutGroupSummary",
    "ControlGroupSummary",
    "EventSummary",
    "IntervalCoverage",
    "IntervalSummary",
    "ReportSummary",
    "StageBucketRow",
    "WindowSummary",
    "aggregate",
    "load_analyses",
    "main",
    "render_markdown",
]

INTERVAL_ORDER: tuple[str, ...] = ("1d", "4h", "1h", "30m", "15m")
GROUP_ORDER: tuple[str, ...] = (GROUP_4PT, GROUP_6PT, GROUP_4TO6)
_DIRECTIONS: tuple[ConvergenceDirection, ...] = (
    ConvergenceDirection.UP,
    ConvergenceDirection.DOWN,
)
_GROUP_LABELS: dict[str, str] = {
    GROUP_4PT: "4点",
    GROUP_6PT: "6点（首发）",
    GROUP_4TO6: "4→6升级",
}
_DIR_LABELS: dict[ConvergenceDirection, str] = {
    ConvergenceDirection.UP: "向上",
    ConvergenceDirection.DOWN: "向下",
}


@dataclass(frozen=True, slots=True)
class IntervalCoverage:
    """一个周期的数据覆盖与样本量。"""

    interval: str
    symbols: int
    bars_median: int
    first_time: int
    last_time: int
    episodes: int
    breakouts: int
    controls: int
    censored: int


@dataclass(frozen=True, slots=True)
class WindowSummary:
    bars: int
    n: int
    mean_ret_pct: float | None
    median_ret_pct: float | None
    hit_rate: float | None
    mean_unit: float | None
    median_unit: float | None


@dataclass(frozen=True, slots=True)
class EventSummary:
    n: int
    mfe_pct: float | None
    mae_pct: float | None
    mfe_unit: float | None
    mae_unit: float | None
    reach_rate: float | None
    mean_bars_to_target: float | None
    false_rate: float | None
    mean_bars_to_false: float | None
    reverse_rate: float | None
    mean_stage_horizon: float | None
    stage_gain_rate: float | None


@dataclass(frozen=True, slots=True)
class BreakoutGroupSummary:
    interval: str
    group: str
    direction: str
    n: int
    windows: tuple[WindowSummary, ...]
    events: EventSummary | None


@dataclass(frozen=True, slots=True)
class StageBucketRow:
    interval: str
    dimension: str
    direction: str
    bucket: str
    n: int
    mean_ret_5: float | None
    hit_5: float | None
    mean_ret_20: float | None
    hit_20: float | None
    reach_rate: float | None


@dataclass(frozen=True, slots=True)
class ControlGroupSummary:
    interval: str
    state: str
    n: int
    windows: tuple[WindowSummary, ...]
    mfe_up_pct: float | None
    mfe_down_pct: float | None
    reach_up_rate: float | None
    reach_down_rate: float | None


@dataclass(frozen=True, slots=True)
class BaselineRow:
    interval: str
    symbols: int
    n_bars: int
    windows: dict[str, tuple[float | None, float | None]]
    mfe_up_pct: float | None
    mfe_down_pct: float | None


@dataclass(frozen=True, slots=True)
class IntervalSummary:
    coverage: IntervalCoverage
    breakouts: tuple[BreakoutGroupSummary, ...]
    stages: tuple[StageBucketRow, ...]
    controls: tuple[ControlGroupSummary, ...]
    baseline: BaselineRow


@dataclass(frozen=True, slots=True)
class ReportSummary:
    intervals: tuple[IntervalSummary, ...]


def load_analyses(
    *,
    cache_dir: Path,
    market: str,
    intervals: Sequence[str],
    min_bars: int = 300,
) -> list[FrameAnalysis]:
    """读取本地缓存并逐个 (symbol, interval) 回放 + 计算指标。"""
    analyses: list[FrameAnalysis] = []
    for interval in intervals:
        slug = interval_slug(interval)
        for path in sorted((cache_dir / market).glob(f"*_{slug}.parquet")):
            symbol = path.stem.rsplit("_", 1)[0]
            frame = pd.read_parquet(path)
            if len(frame) < min_bars:
                continue
            analyses.append(analyze_frame(symbol, interval, frame))
    return analyses


def aggregate(analyses: Sequence[FrameAnalysis]) -> ReportSummary:
    """把逐 (symbol, interval) 的分析结果聚合成报告数据。"""
    by_interval: dict[str, list[FrameAnalysis]] = defaultdict(list)
    for item in analyses:
        by_interval[item.interval].append(item)
    summaries: list[IntervalSummary] = []
    for interval in _ordered_intervals(by_interval):
        items = by_interval[interval]
        summaries.append(_interval_summary(interval, items))
    return ReportSummary(intervals=tuple(summaries))


def _ordered_intervals(by_interval: dict[str, list[FrameAnalysis]]) -> list[str]:
    known = [iv for iv in INTERVAL_ORDER if iv in by_interval]
    extra = sorted(iv for iv in by_interval if iv not in INTERVAL_ORDER)
    return known + extra


def _interval_summary(interval: str, items: Sequence[FrameAnalysis]) -> IntervalSummary:
    breakouts = [sample for item in items for sample in item.breakouts]
    controls = [sample for item in items for sample in item.controls]
    bars = sorted(item.bars for item in items)
    coverage = IntervalCoverage(
        interval=interval,
        symbols=len(items),
        bars_median=bars[len(bars) // 2] if bars else 0,
        first_time=min((item.first_time for item in items), default=0),
        last_time=max((item.last_time for item in items), default=0),
        episodes=sum(item.episodes for item in items),
        breakouts=len(breakouts),
        controls=len(controls),
        censored=sum(item.censored_open for item in items),
    )
    return IntervalSummary(
        coverage=coverage,
        breakouts=tuple(_breakout_groups(interval, breakouts)),
        stages=tuple(_stage_rows(interval, breakouts)),
        controls=tuple(_control_groups(interval, controls)),
        baseline=_baseline_row(interval, items),
    )


def _breakout_groups(
    interval: str, samples: Sequence[BreakoutSample]
) -> list[BreakoutGroupSummary]:
    buckets: dict[tuple[str, str], list[BreakoutSample]] = defaultdict(list)
    for sample in samples:
        buckets[(sample.group, sample.direction.value)].append(sample)
    rows: list[BreakoutGroupSummary] = []
    for group in GROUP_ORDER:
        for direction in _DIRECTIONS:
            group_samples = buckets.get((group, direction.value), [])
            if not group_samples:
                continue
            rows.append(
                BreakoutGroupSummary(
                    interval=interval,
                    group=group,
                    direction=direction.value,
                    n=len(group_samples),
                    windows=tuple(
                        _window_summary(bars, [s.windows for s in group_samples])
                        for bars in FORWARD_WINDOWS
                    ),
                    events=_event_summary(group_samples),
                )
            )
    return rows


def _window_summary(
    bars: int, window_sets: Sequence[tuple[WindowOutcome, ...]]
) -> WindowSummary:
    outcomes = [w for windows in window_sets for w in windows if w.bars == bars]
    returns = [w.signed_ret_pct for w in outcomes]
    units = [w.unit_multiple for w in outcomes]
    return WindowSummary(
        bars=bars,
        n=len(outcomes),
        mean_ret_pct=_mean(returns),
        median_ret_pct=_median(returns),
        hit_rate=_rate([w.hit for w in outcomes]),
        mean_unit=_mean(units),
        median_unit=_median(units),
    )


def _event_summary(samples: Sequence[BreakoutSample]) -> EventSummary | None:
    full = [s for s in samples if s.mfe_pct is not None]
    if not full:
        return None
    reached = [s for s in full if s.reach_1x]
    failed = [s for s in full if s.false_breakout]
    staged = [s for s in full if s.stage_gain_at_horizon is not None]
    return EventSummary(
        n=len(full),
        mfe_pct=_mean([s.mfe_pct for s in full if s.mfe_pct is not None]),
        mae_pct=_mean([s.mae_pct for s in full if s.mae_pct is not None]),
        mfe_unit=_mean([s.mfe_width for s in full if s.mfe_width is not None]),
        mae_unit=_mean([s.mae_width for s in full if s.mae_width is not None]),
        reach_rate=_rate([s.reach_1x for s in full]),
        mean_bars_to_target=_mean(
            [float(s.bars_to_1x) for s in reached if s.bars_to_1x is not None]
        ),
        false_rate=_rate([s.false_breakout for s in full]),
        mean_bars_to_false=_mean(
            [float(s.bars_to_false) for s in failed if s.bars_to_false is not None]
        ),
        reverse_rate=_rate([s.reverse_break for s in full]),
        mean_stage_horizon=_mean(
            [float(s.stage_at_horizon) for s in staged if s.stage_at_horizon is not None]
        ),
        stage_gain_rate=_rate(
            [
                (s.stage_gain_at_horizon or 0) > 0
                for s in staged
            ]
        ),
    )


def _stage_rows(interval: str, samples: Sequence[BreakoutSample]) -> list[StageBucketRow]:
    rows: list[StageBucketRow] = []
    for direction in _DIRECTIONS:
        directed = [s for s in samples if s.direction is direction]
        if not directed:
            continue
        buckets: list[tuple[str, str, list[BreakoutSample]]] = [
            ("at_breakout", "0", [s for s in directed if s.stage_at_breakout == 0]),
            ("at_breakout", "1", [s for s in directed if s.stage_at_breakout == 1]),
            ("at_breakout", "2+", [s for s in directed if s.stage_at_breakout >= 2]),
            (
                "gain_in_horizon",
                "有新增",
                [s for s in directed if (s.stage_gain_at_horizon or 0) > 0],
            ),
            (
                "gain_in_horizon",
                "无新增",
                [s for s in directed if s.stage_gain_at_horizon == 0],
            ),
        ]
        for dimension, bucket, items in buckets:
            if not items:
                continue
            rows.append(
                StageBucketRow(
                    interval=interval,
                    dimension=dimension,
                    direction=direction.value,
                    bucket=bucket,
                    n=len(items),
                    mean_ret_5=_window_field(items, 5, "mean"),
                    hit_5=_window_field(items, 5, "hit"),
                    mean_ret_20=_window_field(items, 20, "mean"),
                    hit_20=_window_field(items, 20, "hit"),
                    reach_rate=_rate([s.reach_1x for s in items if s.reach_1x is not None]),
                )
            )
    return rows


def _window_field(
    samples: Sequence[BreakoutSample], bars: int, field: str
) -> float | None:
    outcomes: list[WindowOutcome] = []
    for sample in samples:
        for window in sample.windows:
            if window.bars == bars:
                outcomes.append(window)
    if field == "mean":
        return _mean([w.signed_ret_pct for w in outcomes])
    return _rate([w.hit for w in outcomes])


def _control_groups(
    interval: str, samples: Sequence[ControlSample]
) -> list[ControlGroupSummary]:
    rows: list[ControlGroupSummary] = []
    for state in (
        ConvergenceState.EXPIRED.value,
        ConvergenceState.INVALIDATED.value,
        "all",
    ):
        if state == "all":
            items = list(samples)
        else:
            items = [s for s in samples if s.terminal_state.value == state]
        if not items:
            continue
        rows.append(
            ControlGroupSummary(
                interval=interval,
                state=state,
                n=len(items),
                windows=tuple(
                    _window_summary(bars, [s.windows for s in items])
                    for bars in FORWARD_WINDOWS
                ),
                mfe_up_pct=_mean(
                    [s.mfe_up_pct for s in items if s.mfe_up_pct is not None]
                ),
                mfe_down_pct=_mean(
                    [s.mfe_down_pct for s in items if s.mfe_down_pct is not None]
                ),
                reach_up_rate=_rate(
                    [s.reach_up_1atr for s in items if s.reach_up_1atr is not None]
                ),
                reach_down_rate=_rate(
                    [
                        s.reach_down_1atr
                        for s in items
                        if s.reach_down_1atr is not None
                    ]
                ),
            )
        )
    return rows


def _baseline_row(interval: str, items: Sequence[FrameAnalysis]) -> BaselineRow:
    totals: dict[int, list[float]] = {}
    up_totals: dict[int, list[float]] = {}
    up_mfe: list[float] = []
    down_mfe: list[float] = []
    total_bars = 0
    for item in items:
        total_bars += item.bars
        base = item.baseline
        for bars, (count, mean, up_rate) in base.windows.items():
            bucket = totals.setdefault(bars, [0.0, 0.0])
            bucket[0] += float(count)
            bucket[1] += mean * count
            up_bucket = up_totals.setdefault(bars, [0.0, 0.0])
            up_bucket[0] += float(count)
            up_bucket[1] += up_rate * count
        if base.mfe_up_pct is not None:
            up_mfe.append(base.mfe_up_pct)
        if base.mfe_down_pct is not None:
            down_mfe.append(base.mfe_down_pct)
    merged: dict[str, tuple[float | None, float | None]] = {}
    for bars in FORWARD_WINDOWS:
        if bars in totals:
            count, weighted = totals[bars]
            if count <= 0.0:
                continue
            _, up_weighted = up_totals[bars]
            merged[str(bars)] = (weighted / count, up_weighted / count)
    return BaselineRow(
        interval=interval,
        symbols=len(items),
        n_bars=total_bars,
        windows=merged,
        mfe_up_pct=_mean(up_mfe),
        mfe_down_pct=_mean(down_mfe),
    )


def _mean(values: Sequence[float | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    return float(np.mean(clean)) if clean else None


def _median(values: Sequence[float | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    return float(np.median(clean)) if clean else None


def _rate(values: Sequence[bool | None]) -> float | None:
    clean = [bool(v) for v in values if v is not None]
    return float(np.count_nonzero(clean)) / len(clean) if clean else None


# ------------------------------------------------------------------ Markdown


def _fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100.0:.1f}%"


def _fmt_ret(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2f}%"


def _fmt_mult(value: float | None) -> str:
    return "—" if value is None else f"×{value:.2f}"


def _fmt_num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d")


def render_markdown(summary: ReportSummary, *, generated_at: datetime) -> str:
    """把聚合结果渲染成 Markdown 报告。"""
    lines: list[str] = []
    lines.append("# 收敛区间突破后未来走势统计（USDM 历史回放）")
    lines.append("")
    lines.append(f"- 生成时间：{generated_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append("- 数据来源：`.data/klines/usdm` 本地缓存（只含已收盘 K 线）")
    lines.append("- 回放逻辑：镜像收敛扫描器生命周期（`evaluation/convergence_replay.py`）")
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append("- **主口径**：收盘突破结构边界（`broken_out`，方向 = 突破方向）；"
                 "折点锚点突破等级 `breakout_stage` 只作辅助维度。")
    lines.append("- **确认级别分组**：`4点`（突破时仍是 4 点结构）、"
                 "`6点（首发）`（首次发现即 6 点结构）、`4→6升级`（4 点起步、升级到 6 点后突破）。")
    lines.append("- **入场与尺度**：突破当根收盘价为入场价，区间高度 = 突破当根上边界 − 下边界。")
    lines.append(f"- **固定窗口**：突破后 {{ {', '.join(str(b) for b in FORWARD_WINDOWS)} }} 根；"
                 "收益带突破方向符号，同时给百分比与区间高度倍数。")
    lines.append(f"- **事件指标**（视界 {EVENT_HORIZON} 根，只用收盘价）：MFE / MAE、"
                 "到达 1× 区间高度、假突破（收盘回到突破边界内侧）、反向突破对侧边界、"
                 "视界内折点突破等级（stage）演进。")
    lines.append("- **对照组**：未发生边界突破即终结（`expired` / `invalidated`）的候选，"
                 "以终结当根收盘为基准，统计无方向前瞻走势（尺度为 ATR 倍数）。")
    lines.append("- **未计交易成本**（手续费、滑点、资金费率）；同一时刻多个周期互相重叠，样本不独立。")
    lines.append("")
    lines.append("## 数据覆盖")
    lines.append("")
    lines.append("| 周期 | 标的数 | 每标的K线中位数 | 数据起止 | 回放候选 | 边界突破样本 | 对照样本 | 数据末未结论 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for interval in summary.intervals:
        c = interval.coverage
        lines.append(
            f"| {c.interval} | {c.symbols} | {c.bars_median} | "
            f"{_fmt_day(c.first_time)} ~ {_fmt_day(c.last_time)} | "
            f"{c.episodes} | {c.breakouts} | {c.controls} | {c.censored} |"
        )
    lines.append("")
    for interval in summary.intervals:
        lines.extend(_render_interval(interval))
    return "\n".join(lines).rstrip() + "\n"


def _render_interval(interval: IntervalSummary) -> list[str]:
    lines: list[str] = []
    iv = interval.coverage.interval
    lines.append(f"### {iv}")
    lines.append("")
    if not interval.breakouts:
        lines.append("无边界突破样本。")
        lines.append("")
    else:
        lines.append("#### 固定窗口收益（带方向，%）")
        lines.append("")
        header = "| 分组 | 方向 | n | " + " | ".join(
            f"{bars}根 均值(胜率)" for bars in FORWARD_WINDOWS
        ) + " |"
        lines.append(header)
        lines.append("| --- | --- | --- | " + " | ".join("---" for _ in FORWARD_WINDOWS) + " |")
        for row in interval.breakouts:
            cells: list[str] = []
            for bars in FORWARD_WINDOWS:
                window = _window(row.windows, bars)
                cells.append(
                    f"{_fmt_ret(window.mean_ret_pct)} ({_fmt_pct(window.hit_rate)})"
                    if window is not None
                    else "—"
                )
            lines.append(
                f"| {_GROUP_LABELS.get(row.group, row.group)} | "
                f"{_DIR_LABELS.get(ConvergenceDirection(row.direction), row.direction)} | "
                f"{row.n} | " + " | ".join(cells) + " |"
            )
        lines.append("")
        missing = [g for g in GROUP_ORDER if not any(row.group == g for row in interval.breakouts)]
        if missing:
            names = "、".join(f"`{_GROUP_LABELS[g]}`" for g in missing)
            lines.append(f"> 注：本周期回放中 {names} 组为 0 样本，表格不列该组。")
            lines.append("")
        lines.append("#### 固定窗口平均区间高度倍数（带方向）")
        lines.append("")
        lines.append(
            "| 分组 | 方向 | " + " | ".join(f"{b}根" for b in FORWARD_WINDOWS) + " |"
        )
        lines.append("| --- | --- | " + " | ".join("---" for _ in FORWARD_WINDOWS) + " |")
        for row in interval.breakouts:
            cells: list[str] = []
            for bars in FORWARD_WINDOWS:
                window = _window(row.windows, bars)
                cells.append("—" if window is None else _fmt_mult(window.mean_unit))
            lines.append(
                f"| {_GROUP_LABELS.get(row.group, row.group)} | "
                f"{_DIR_LABELS.get(ConvergenceDirection(row.direction), row.direction)} | "
                + " | ".join(cells)
                + " |"
            )
        lines.append("")
        lines.append(f"#### 事件指标（视界 {EVENT_HORIZON} 根）")
        lines.append("")
        lines.append(
            "| 分组 | 方向 | n | MFE% | MAE% | MFE×区间 | MAE×区间 | 到1×率 | "
            "平均到达根数 | 假突破率 | 平均假突破根数 | 反向突破率 | 期末stage均值 | stage提升占比 |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        for row in interval.breakouts:
            event = row.events
            if event is None:
                lines.append(
                    f"| {_GROUP_LABELS.get(row.group, row.group)} | "
                    f"{_DIR_LABELS.get(ConvergenceDirection(row.direction), row.direction)} | "
                    f"{row.n} | 数据不足 | | | | | | | | | | |"
                )
                continue
            lines.append(
                f"| {_GROUP_LABELS.get(row.group, row.group)} | "
                f"{_DIR_LABELS.get(ConvergenceDirection(row.direction), row.direction)} | "
                f"{event.n} | {_fmt_num(event.mfe_pct)} | {_fmt_num(event.mae_pct)} | "
                f"{_fmt_mult(event.mfe_unit)} | {_fmt_mult(event.mae_unit)} | "
                f"{_fmt_pct(event.reach_rate)} | {_fmt_num(event.mean_bars_to_target, 1)} | "
                f"{_fmt_pct(event.false_rate)} | {_fmt_num(event.mean_bars_to_false, 1)} | "
                f"{_fmt_pct(event.reverse_rate)} | {_fmt_num(event.mean_stage_horizon)} | "
                f"{_fmt_pct(event.stage_gain_rate)} |"
            )
        lines.append("")
        if interval.stages:
            lines.append("#### 折点突破等级（辅助维度）")
            lines.append("")
            lines.append(
                "| 维度 | 桶 | 方向 | n | 5根均值% | 5根胜率 | 20根均值% | 20根胜率 | 到1×率 |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for row in interval.stages:
                dimension = "突破时stage" if row.dimension == "at_breakout" else "视界内stage变化"
                lines.append(
                    f"| {dimension} | {row.bucket} | "
                    f"{_DIR_LABELS.get(ConvergenceDirection(row.direction), row.direction)} | "
                    f"{row.n} | {_fmt_ret(row.mean_ret_5)} | {_fmt_pct(row.hit_5)} | "
                    f"{_fmt_ret(row.mean_ret_20)} | {_fmt_pct(row.hit_20)} | "
                    f"{_fmt_pct(row.reach_rate)} |"
                )
            lines.append("")
    if interval.controls:
        lines.append("#### 对照组（未突破即终结，无方向）")
        lines.append("")
        lines.append(
            "| 终态 | n | 1根均值% | 3根均值% | 5根均值% | 10根均值% | 20根均值% | "
            "20根上涨占比 | MFE上行% | MFE下行% | 触及+1ATR | 触及-1ATR |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        for row in interval.controls:
            cells: list[str] = []
            for bars in FORWARD_WINDOWS:
                window = _window(row.windows, bars)
                cells.append(_fmt_ret(window.mean_ret_pct) if window is not None else "—")
            w20 = _window(row.windows, 20)
            lines.append(
                f"| {row.state} | {row.n} | " + " | ".join(cells) + " | "
                f"{_fmt_pct(w20.hit_rate) if w20 is not None else '—'} | "
                f"{_fmt_num(row.mfe_up_pct)} | {_fmt_num(row.mfe_down_pct)} | "
                f"{_fmt_pct(row.reach_up_rate)} | {_fmt_pct(row.reach_down_rate)} |"
            )
        lines.append("")
    base = interval.baseline
    lines.append("#### 无方向基准（同周期全体 bar）")
    lines.append("")
    lines.append(
        "| 标的数 | K线总数 | 3根均值% | 5根均值% | 10根均值% | 20根均值% | "
        "20根上涨占比 | 平均最大上行% | 平均最大下行% |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    b3, b5, b10, b20 = (base.windows.get(str(b)) for b in (3, 5, 10, 20))
    lines.append(
        f"| {base.symbols} | {base.n_bars} | "
        f"{_fmt_ret(b3[0]) if b3 else '—'} | {_fmt_ret(b5[0]) if b5 else '—'} | "
        f"{_fmt_ret(b10[0]) if b10 else '—'} | {_fmt_ret(b20[0]) if b20 else '—'} | "
        f"{_fmt_pct(b20[1]) if b20 else '—'} | {_fmt_num(base.mfe_up_pct)} | "
        f"{_fmt_num(base.mfe_down_pct)} |"
    )
    lines.append("")
    return lines


def _window(windows: Sequence[WindowSummary], bars: int) -> WindowSummary | None:
    for window in windows:
        if window.bars == bars:
            return window
    return None


# ------------------------------------------------------------------ CLI


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="收敛区间突破后未来走势统计")
    parser.add_argument("--market", default="usdm")
    parser.add_argument("--cache-dir", type=Path, default=Path(".data/klines"))
    parser.add_argument("--intervals", default="4h,1d,1h,30m,15m")
    parser.add_argument("--min-bars", type=int, default=300)
    parser.add_argument("--output-dir", type=Path, default=Path(".data/trade-review"))
    parser.add_argument("--stem", default="CONVERGENCE_BREAKOUT")
    args = parser.parse_args(argv)
    intervals = [item.strip() for item in str(args.intervals).split(",") if item.strip()]
    analyses = load_analyses(
        cache_dir=args.cache_dir,
        market=str(args.market),
        intervals=intervals,
        min_bars=int(args.min_bars),
    )
    summary = aggregate(analyses)
    now = datetime.now(tz=UTC)
    markdown = render_markdown(summary, generated_at=now)
    payload = {
        "generated_at": now.isoformat(),
        "market": args.market,
        "method": {
            "windows": list(FORWARD_WINDOWS),
            "event_horizon": EVENT_HORIZON,
            "groups": list(GROUP_ORDER),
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
    print(f"收敛突破统计已写入 {md_path} 与 {json_path}")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()