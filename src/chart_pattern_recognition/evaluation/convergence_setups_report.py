"""收敛区间候选交易模式探索的聚合统计与 Markdown 报告。

离线脚本，只读本地 ``.data/klines/{market}`` 缓存，不联网、不改库。

用法::

    uv run python -m chart_pattern_recognition.evaluation.convergence_setups_report \\
        --intervals 4h,1d,1h,30m,15m --workers 8
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

import pandas as pd

from ..core.instruments import interval_slug
from ..research.stats import block_bootstrap_ci
from .convergence_setups import (
    ARM_ORDER,
    DEFAULT_RR,
    SetupFrameAnalysis,
    SetupTrade,
    analyze_frame,
)

__all__ = [
    "ARM_ORDER",
    "INTERVAL_ORDER",
    "DirectionRow",
    "IntervalSummary",
    "ReportSummary",
    "SetupCoverage",
    "SetupRow",
    "aggregate",
    "load_analyses",
    "main",
    "render_markdown",
]

INTERVAL_ORDER: tuple[str, ...] = ("1d", "4h", "1h", "30m", "15m")
_RR_VALUES: tuple[float, ...] = DEFAULT_RR
_DIRECTION_ORDER: tuple[str, ...] = ("up", "down")
_DIRECTION_LABELS: dict[str, str] = {"up": "向上", "down": "向下"}
_BLOCK_SECONDS = 30 * 24 * 60 * 60
_TABLE_HEADER = "| 臂 | rr | n | 胜率 | 止损 | 超时 | 净均值R | 95% CI | 平均根数 |"
_TABLE_RULE = "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
_DIRECTION_HEADER = "| 臂 | rr | 突破方向 | n | 胜率 | 净均值R | 95% CI |"
_DIRECTION_RULE = "| --- | --- | --- | --- | --- | --- | --- |"


@dataclass(frozen=True, slots=True)
class SetupCoverage:
    """一个周期的数据覆盖与样本量。"""

    interval: str
    symbols: int
    bars_median: int
    first_time: int
    last_time: int
    episodes: int
    follow_triggers: int
    follow_success: int
    reverse_success: int
    trades: int
    skipped: int


@dataclass(frozen=True, slots=True)
class SetupRow:
    """一个 (臂, rr) 桶的屏障交易统计。"""

    arm: str
    rr: float
    n: int
    hits: int
    hit_rate: float | None
    stops: int
    timeouts: int
    mean_r_net: float | None
    ci_low: float | None
    ci_high: float | None
    mean_bars: float | None


@dataclass(frozen=True, slots=True)
class DirectionRow:
    """一个 (臂, rr, 突破方向) 桶的屏障交易统计。"""

    arm: str
    rr: float
    breakout_direction: str
    n: int
    hit_rate: float | None
    mean_r_net: float | None
    ci_low: float | None
    ci_high: float | None


@dataclass(frozen=True, slots=True)
class IntervalSummary:
    coverage: SetupCoverage
    rows: tuple[SetupRow, ...]


@dataclass(frozen=True, slots=True)
class ReportSummary:
    """报告数据：逐周期表 + 全周期合计表 + 分方向表。"""

    intervals: tuple[IntervalSummary, ...]
    overall: tuple[SetupRow, ...]
    by_direction: tuple[DirectionRow, ...]


# ------------------------------------------------------------------ 聚合


def _empty_row(arm: str, rr: float) -> SetupRow:
    return SetupRow(
        arm=arm,
        rr=rr,
        n=0,
        hits=0,
        hit_rate=None,
        stops=0,
        timeouts=0,
        mean_r_net=None,
        ci_low=None,
        ci_high=None,
        mean_bars=None,
    )


def _make_row(arm: str, rr: float, picked: Sequence[SetupTrade]) -> SetupRow:
    n = len(picked)
    if n == 0:
        return _empty_row(arm, rr)
    hits = sum(1 for trade in picked if trade.exit_reason == "target")
    stops = sum(1 for trade in picked if trade.exit_reason == "stop")
    mean_r = sum(trade.r_net for trade in picked) / n
    ci_low, ci_high = block_bootstrap_ci(
        [(trade.entry_time, trade.r_net) for trade in picked],
        block_seconds=_BLOCK_SECONDS,
        n_boot=2000,
        seed=0,
    )
    return SetupRow(
        arm=arm,
        rr=rr,
        n=n,
        hits=hits,
        hit_rate=hits / n,
        stops=stops,
        timeouts=n - hits - stops,
        mean_r_net=mean_r,
        ci_low=ci_low,
        ci_high=ci_high,
        mean_bars=sum(trade.bars_held for trade in picked) / n,
    )


def _rows_for(trades: Sequence[SetupTrade]) -> tuple[SetupRow, ...]:
    rows: list[SetupRow] = []
    for arm in ARM_ORDER:
        for rr in _RR_VALUES:
            picked = [t for t in trades if t.arm == arm and t.rr == rr]
            rows.append(_make_row(arm, rr, picked))
    return tuple(rows)


def _direction_rows_for(trades: Sequence[SetupTrade]) -> tuple[DirectionRow, ...]:
    rows: list[DirectionRow] = []
    for arm in ARM_ORDER:
        for rr in _RR_VALUES:
            for direction in _DIRECTION_ORDER:
                picked = [
                    t
                    for t in trades
                    if t.arm == arm
                    and t.rr == rr
                    and t.breakout_direction == direction
                ]
                if not picked:
                    continue
                n = len(picked)
                hits = sum(1 for trade in picked if trade.exit_reason == "target")
                ci_low, ci_high = block_bootstrap_ci(
                    [(trade.entry_time, trade.r_net) for trade in picked],
                    block_seconds=_BLOCK_SECONDS,
                    n_boot=2000,
                    seed=0,
                )
                rows.append(
                    DirectionRow(
                        arm=arm,
                        rr=rr,
                        breakout_direction=direction,
                        n=n,
                        hit_rate=hits / n,
                        mean_r_net=sum(trade.r_net for trade in picked) / n,
                        ci_low=ci_low,
                        ci_high=ci_high,
                    )
                )
    return tuple(rows)


def aggregate(analyses: Sequence[SetupFrameAnalysis]) -> ReportSummary:
    """把逐 (symbol, interval) 产物聚合成报告数据。"""
    if not analyses:
        return ReportSummary(intervals=(), overall=(), by_direction=())

    grouped: dict[str, list[SetupFrameAnalysis]] = {}
    for analysis in analyses:
        grouped.setdefault(analysis.interval, []).append(analysis)
    unknown = sorted(set(grouped) - set(INTERVAL_ORDER))
    ordered = [item for item in INTERVAL_ORDER if item in grouped] + unknown

    intervals: list[IntervalSummary] = []
    for interval in ordered:
        items = grouped[interval]
        coverage = SetupCoverage(
            interval=interval,
            symbols=len(items),
            bars_median=int(median(item.bars for item in items)),
            first_time=min(item.first_time for item in items),
            last_time=max(item.last_time for item in items),
            episodes=sum(item.episodes for item in items),
            follow_triggers=sum(item.follow_triggers for item in items),
            follow_success=sum(item.follow_success for item in items),
            reverse_success=sum(item.reverse_success for item in items),
            trades=sum(len(item.trades) for item in items),
            skipped=sum(item.skipped for item in items),
        )
        trades = [trade for item in items for trade in item.trades]
        intervals.append(
            IntervalSummary(coverage=coverage, rows=_rows_for(trades))
        )

    all_trades = [trade for analysis in analyses for trade in analysis.trades]
    return ReportSummary(
        intervals=tuple(intervals),
        overall=_rows_for(all_trades),
        by_direction=_direction_rows_for(all_trades),
    )


# ------------------------------------------------------------------ 读取


def load_analyses(
    *,
    cache_dir: Path,
    market: str,
    intervals: Sequence[str],
    min_bars: int = 300,
    workers: int = 1,
) -> list[SetupFrameAnalysis]:
    """读取本地缓存并逐个 (symbol, interval) 回放 + 展开候选臂交易。"""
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
) -> SetupFrameAnalysis | None:
    symbol, interval, path, min_bars = task
    frame = pd.read_parquet(path)
    if len(frame) < min_bars:
        return None
    return analyze_frame(symbol, interval, frame)


# ------------------------------------------------------------------ 渲染


def _fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _fmt_r(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _fmt_ci(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "—"
    return f"[{low:+.3f}, {high:+.3f}]"


def _fmt_num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_day(ts: int) -> str:
    if ts <= 0:
        return "—"
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d")


def _row_line(row: SetupRow) -> str:
    return (
        f"| {row.arm} | {row.rr:.1f} | {row.n} | {_fmt_pct(row.hit_rate)} | "
        f"{row.stops} | {row.timeouts} | {_fmt_r(row.mean_r_net)} | "
        f"{_fmt_ci(row.ci_low, row.ci_high)} | {_fmt_num(row.mean_bars)} |"
    )


def _direction_line(row: DirectionRow) -> str:
    label = _DIRECTION_LABELS.get(row.breakout_direction, row.breakout_direction)
    return (
        f"| {row.arm} | {row.rr:.1f} | {label} | {row.n} | "
        f"{_fmt_pct(row.hit_rate)} | {_fmt_r(row.mean_r_net)} | "
        f"{_fmt_ci(row.ci_low, row.ci_high)} |"
    )


def _total_n(rows: Sequence[SetupRow]) -> int:
    return sum(row.n for row in rows)


def render_markdown(summary: ReportSummary, *, generated_at: datetime) -> str:
    lines: list[str] = []
    lines.append("# 收敛区间候选交易模式探索（历史回放，描述性）")
    lines.append("")
    lines.append(
        f"> 生成时间：{generated_at.strftime('%Y-%m-%d %H:%M UTC')} ｜ "
        "数据：本地已收盘 K 线缓存离线回放（描述性探索，不构成策略证据）"
    )
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append(
        "- **样本来源**：沿用 `CONVERGENCE_FOLLOW_STRUCTURE` 的触发样本（收敛结构首次收盘越过"
        "内部首个顶点）与顺势三笔结构判定、`CONVERGENCE_REVERSE_BREAK` 的反向突破判定（两模块"
        "去重后的样本），以及 `CONVERGENCE_BREAKOUT` 的区间边界收盘突破样本。"
    )
    lines.append(
        "- **交易模型**：信号根收盘价入场；止损 = 入场价 ∓ 1×ATR(8)；目标 = 入场价 ± rr×ATR(8)；"
        "时间屏障 72 根（到期按收盘价出场）；同根先止损（保守）；成本 = 单边 0.05% 手续费 + "
        "0.02% 滑点（往返 14bp），从 `r_net` 扣除。"
    )
    lines.append(
        "- **胜率**：先触及目标的比例（止损、超时都算未命中）；rr=2 无成本盈亏平衡胜率 33.3%，"
        "rr=3 为 25.0%。**净均值R**：`r_net` 均值；**95% CI**：按 30 天时间块重采样"
        "（block bootstrap，2000 次，seed=0）。"
    )
    lines.append(
        "- **同根反向对照**：每个臂都有同一入场根、相反方向的反向臂"
        "（如 `stage_break` ↔ `stage_fade`）。"
    )
    lines.append("- 每个臂的入场根与方向：")
    lines.append("")
    lines.append("| 臂 | 入场根 | 方向 |")
    lines.append("| --- | --- | --- |")
    lines.append("| `stage_break` | 触发根收盘（首次收盘越过内部首个顶点） | 突破方向 |")
    lines.append("| `stage_fade` | 同上 | 反向 |")
    lines.append("| `follow_confirm` | 顺势三笔结构确认根收盘 | 突破方向 |")
    lines.append("| `follow_fade` | 同上 | 反向 |")
    lines.append("| `reverse_confirm` | 反向突破命中根收盘 | 反转方向（与突破方向相反） |")
    lines.append("| `reverse_cont` | 同上 | 原突破方向 |")
    lines.append("| `boundary_break` | 区间边界收盘突破根收盘 | 突破方向 |")
    lines.append("| `boundary_fade` | 同上 | 反向 |")
    lines.append("")
    lines.append(
        "- 说明：同一时刻多周期 / 多臂的样本互相重叠，样本不独立；这是历史回放的描述性统计，"
        "不是预注册证据，不得直接当作可交易结论。"
    )
    lines.append("")
    lines.append("## 数据覆盖")
    lines.append("")
    lines.append(
        "| 周期 | 标的数 | K线中位数 | 数据范围 | 回放候选 | 触发样本 | 顺势成功 | "
        "反向成功 | 交易数 | 跳过 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for item in summary.intervals:
        c = item.coverage
        lines.append(
            f"| {c.interval} | {c.symbols} | {c.bars_median} | "
            f"{_fmt_day(c.first_time)} ~ {_fmt_day(c.last_time)} | "
            f"{c.episodes} | {c.follow_triggers} | {c.follow_success} | "
            f"{c.reverse_success} | {c.trades} | {c.skipped} |"
        )
    lines.append("")
    lines.append("## 全周期合计")
    lines.append("")
    if not summary.overall or _total_n(summary.overall) == 0:
        lines.append("无交易样本。")
    else:
        lines.append(_TABLE_HEADER)
        lines.append(_TABLE_RULE)
        for row in summary.overall:
            lines.append(_row_line(row))
    lines.append("")
    lines.append("## 分突破方向（全周期合计）")
    lines.append("")
    if not summary.by_direction:
        lines.append("无交易样本。")
    else:
        lines.append(_DIRECTION_HEADER)
        lines.append(_DIRECTION_RULE)
        for direction_row in summary.by_direction:
            lines.append(_direction_line(direction_row))
    lines.append("")
    lines.append("## 分周期")
    lines.append("")
    for item in summary.intervals:
        lines.append(f"### {item.coverage.interval}")
        lines.append("")
        if _total_n(item.rows) == 0:
            lines.append("无交易样本。")
            lines.append("")
            continue
        lines.append(_TABLE_HEADER)
        lines.append(_TABLE_RULE)
        for row in item.rows:
            lines.append(_row_line(row))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ CLI


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="收敛区间候选交易模式探索")
    parser.add_argument("--market", default="usdm")
    parser.add_argument("--cache-dir", type=Path, default=Path(".data/klines"))
    parser.add_argument("--intervals", default="4h,1d,1h,30m,15m")
    parser.add_argument("--min-bars", type=int, default=300)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--output-dir", type=Path, default=Path(".data/trade-review")
    )
    parser.add_argument("--stem", default="CONVERGENCE_SETUPS")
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
            "arms": list(ARM_ORDER),
            "rr_values": list(_RR_VALUES),
            "block_seconds": _BLOCK_SECONDS,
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
    print(f"收敛候选交易模式探索已写入 {md_path} 与 {json_path}")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()