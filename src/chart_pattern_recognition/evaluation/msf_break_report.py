"""MSF 三笔结构突破事件表：前向净 R、随机/flip 对照与主判据。

预注册：`.memory/35-preregistration-msf-structure-break.md`（`msf-break-v1`，
指纹 `099fd21d4604bfa3`）。本模块只执行预注册口径，不提供调参入口。

口径：
- 事件：`market_structure.detect_structure_breakouts`（`msf-v1.1`，首个边界收盘突破）。
- 分组：`trend`（bias != 0 且突破方向 == bias）、`counter`（反向）、`range`（bias == 0）。
- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp 往返。
- 对照 1：同品种同周期同方向随机入场，5 倍事件数。
- 对照 2：折点确认根 flip 入场（LOW 多 / HIGH 空）。
- 主格：4h × trend；7 条判据全部满足才算通过。
- 分半：≤2022 为 discovery，≥2023 为 validation。

产物：`.data/trade-review/MSF_STRUCTURE_BREAK.md` / `.json`。
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.market_structure import (
    LegDegree,
    StructureBreak,
    build_structures,
    detect_structure_breakouts,
)
from ..core.atr import atr_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from ..research.stats import block_bootstrap_ci
from .corpus import spot_path
from .excess_r import (
    Frame,
    Plan,
    bar_seconds,
    controls,
    horizon_bars,
    simulate_plan,
)
from .structure_breakout_report import excess, flip_entries, summarize

__all__ = [
    "BreakGroup",
    "Comparison",
    "Criterion",
    "PrimaryResult",
    "Report",
    "Stratum",
    "bucket_break_distance",
    "bucket_overlap",
    "bucket_since_known",
    "classify_group",
    "drop_top5_mean",
    "evaluate",
    "main",
    "primary_verdict",
    "render_markdown",
]

SPEC_FINGERPRINT = "099fd21d4604bfa3"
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
_INTERVALS = ("1h", "4h")
_CONTROL_RATIO = 5
_SEED = 20261207
_MIN_N = 30
_PRIMARY_MIN_N = 100
_SPLIT_YEAR = 2022
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "MSF_STRUCTURE_BREAK"
_DISCOVERY = "2017-2022"
_VALIDATION = "2023-2026"


class BreakGroup(StrEnum):
    """结构突破的三类机制。"""

    TREND = "trend"
    RANGE = "range"
    COUNTER = "counter"


@dataclass(frozen=True, slots=True)
class Outcome:
    """一个事件的净 R 与分组信息。"""

    symbol: str
    interval: str
    group: BreakGroup
    event: StructureBreak
    time: int
    year: int
    half: str
    r: float


@dataclass(frozen=True, slots=True)
class Criterion:
    """主判据的一条检查。"""

    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class PrimaryResult:
    """主假设的判据汇总。"""

    passed: bool
    criteria: tuple[Criterion, ...]


@dataclass(frozen=True, slots=True)
class Comparison:
    """一个 interval × group 的事件组 vs 对照。"""

    interval: str
    group: BreakGroup
    n: int
    actual: float
    actual_block_low: float
    actual_block_high: float
    win_rate: float
    random: float
    random_n: int
    excess_random: float
    excess_random_low: float
    excess_random_high: float
    flip: float
    flip_n: int
    excess_flip: float
    excess_flip_low: float
    excess_flip_high: float


@dataclass(frozen=True, slots=True)
class Stratum:
    """一个分层格子的均值。"""

    interval: str
    group: BreakGroup
    dimension: str
    bucket: str
    n: int
    mean: float


@dataclass(frozen=True, slots=True)
class Report:
    """事件表的完整产物。"""

    comparisons: tuple[Comparison, ...]
    strata: tuple[Stratum, ...]
    primary: PrimaryResult
    generated_at: str


def classify_group(direction: int, bias: int) -> BreakGroup:
    """按突破方向与形状趋势返回机制分组。

    Raises
    ------
    ValueError
        `direction` 不是 ±1，或 `bias` 不在 -1/0/1。
    """
    if direction not in (-1, 1):
        raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    if bias not in (-1, 0, 1):
        raise ValueError(f"bias 必须是 -1/0/1，实际 {bias}")
    if bias == 0:
        return BreakGroup.RANGE
    return BreakGroup.TREND if direction == bias else BreakGroup.COUNTER


def bucket_break_distance(value: float) -> str:
    if value < 0.25:
        return "<0.25"
    if value < 0.75:
        return "0.25-0.75"
    return ">=0.75"


def bucket_since_known(value: int) -> str:
    if value <= 2:
        return "<=2"
    if value <= 10:
        return "3-10"
    return ">10"


def bucket_overlap(value: float) -> str:
    if value < 0.25:
        return "<0.25"
    if value < 0.5:
        return "0.25-0.5"
    if value < 0.75:
        return "0.5-0.75"
    return ">=0.75"


def drop_top5_mean(values: Sequence[float]) -> float:
    """去掉最大的 5 个值后的均值；样本不足 6 个返回 0。"""
    array = np.asarray(values, dtype=np.float64)
    if array.size <= 5:
        return 0.0
    return float(np.sort(array)[:-5].mean())


def primary_verdict(
    *,
    n: int,
    block_low: float,
    excess_low: float,
    discovery_mean: float,
    validation_mean: float,
    drop_top5_mean: float,
    positive_symbols: int,
) -> PrimaryResult:
    """按预注册的 7 条判据给出主假设结论。"""
    criteria = (
        Criterion("n>=100", n >= _PRIMARY_MIN_N, f"n={n}"),
        Criterion("block CI", block_low > 0.0, f"low={block_low:+.3f}"),
        Criterion(
            "excess vs random", excess_low > 0.0, f"low={excess_low:+.3f}"
        ),
        Criterion(
            "discovery", discovery_mean > 0.0, f"mean={discovery_mean:+.3f}"
        ),
        Criterion(
            "validation", validation_mean > 0.0, f"mean={validation_mean:+.3f}"
        ),
        Criterion("drop top 5", drop_top5_mean > 0.0, f"mean={drop_top5_mean:+.3f}"),
        Criterion(
            "symbol breadth",
            positive_symbols >= 5,
            f"{positive_symbols}/8",
        ),
    )
    return PrimaryResult(
        passed=all(item.passed for item in criteria),
        criteria=criteria,
    )


def evaluate() -> Report:
    """跑全部品种 × 周期，返回主表、分层与主判据。"""
    comparisons: list[Comparison] = []
    strata: list[Stratum] = []
    pooled_by_interval: dict[str, dict[BreakGroup, list[Outcome]]] = {}

    for interval in _INTERVALS:
        plan = Plan(interval=interval)
        pooled: dict[BreakGroup, list[Outcome]] = {
            group: [] for group in BreakGroup
        }
        random_values: dict[BreakGroup, list[float]] = {
            group: [] for group in BreakGroup
        }
        flip_values: list[float] = []

        for symbol in _SYMBOLS:
            loaded = _load(symbol, interval)
            if loaded is None:
                continue
            frame, pivots = loaded
            events = detect_structure_breakouts(
                build_structures(pivots, frame.atr),
                frame.close,
                frame.atr,
            )
            rows = _outcomes(symbol, interval, frame, events, plan)
            flip_values.extend(_flip_values(frame, pivots, plan))

            for group in BreakGroup:
                subset = [row for row in rows if row.group is group]
                pooled[group].extend(subset)
                if not subset:
                    continue
                entries = [
                    (
                        row.symbol,
                        row.event.index,
                        row.event.direction,
                        row.time,
                    )
                    for row in subset
                ]
                rng = np.random.default_rng(
                    _SEED
                    + zlib.crc32(
                        f"{interval}:{group.value}:{symbol}".encode()
                    )
                )
                values = controls(
                    frame, entries, plan, ratio=_CONTROL_RATIO, rng=rng
                )
                random_values[group].extend(float(value) for value in values)

        pooled_by_interval[interval] = pooled
        for group in BreakGroup:
            rows = pooled[group]
            if not rows:
                continue
            comparison = _comparison(
                interval, group, rows, flip_values, random_values[group]
            )
            comparisons.append(comparison)
            strata.extend(_strata(interval, group, rows))

    primary = _primary(
        pooled_by_interval.get("4h", {}).get(BreakGroup.TREND, []),
        comparisons,
    )
    return Report(
        comparisons=tuple(comparisons),
        strata=tuple(strata),
        primary=primary,
        generated_at=datetime.now(UTC).isoformat(),
    )


def render_markdown(report: Report) -> str:
    """把报告渲染成 Markdown。"""
    lines = [
        "# MSF 三笔结构突破事件表",
        "",
        "- 预注册：`.memory/35-preregistration-msf-structure-break.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 事件：`msf-v1.1` 首个边界收盘突破；trend / range / counter 三组",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp 往返",
        "- 随机对照：同品种同周期同方向，5 倍事件数；flip 对照：折点确认根入场",
        "- 主格：4h × trend；7 条判据全部满足才算通过",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表（品种合并）",
        "",
        "| 周期 | 组 | n | 净 R [block CI] | 胜率 | 随机 R | 超额(随机) | flip R | 超额(flip) |",
        "| --- | --- | ---: | --- | ---: | ---: | --- | ---: | --- |",
    ]
    for row in report.comparisons:
        lines.append(
            f"| {row.interval} | {row.group.value} | {row.n} | "
            f"{row.actual:+.3f} [{row.actual_block_low:+.3f},{row.actual_block_high:+.3f}] | "
            f"{row.win_rate:.1%} | {row.random:+.3f} | "
            f"{_fmt_excess(row.excess_random, row.excess_random_low, row.excess_random_high)} | "
            f"{row.flip:+.3f} | "
            f"{_fmt_excess(row.excess_flip, row.excess_flip_low, row.excess_flip_high)} |"
        )

    lines.extend(
        [
            "",
            "## 主假设判据（4h × trend）",
            "",
            "| 判据 | 结果 | 数值 |",
            "| --- | --- | --- |",
        ]
    )
    for item in report.primary.criteria:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | {item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**结论：{'通过（候选，不是 edge 证明）' if report.primary.passed else '不成立'}**",
            "",
            "## 分半",
            "",
            "| 周期 | 组 | 半段 | n | 均值 R | 样本 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in report.strata:
        if row.dimension != "half":
            continue
        lines.append(
            f"| {row.interval} | {row.group.value} | {row.bucket} | {row.n} | "
            f"{row.mean:+.3f} | {'INSUFFICIENT' if row.n < _MIN_N else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 周期 | 组 | 品种 | n | 均值 R | 样本 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in report.strata:
        if row.dimension != "symbol":
            continue
        lines.append(
            f"| {row.interval} | {row.group.value} | {row.bucket} | {row.n} | "
            f"{row.mean:+.3f} | {'INSUFFICIENT' if row.n < _MIN_N else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 周期 | 组 | 年 | n | 均值 R | 样本 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in report.strata:
        if row.dimension != "year":
            continue
        lines.append(
            f"| {row.interval} | {row.group.value} | {row.bucket} | {row.n} | "
            f"{row.mean:+.3f} | {'INSUFFICIENT' if row.n < _MIN_N else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 分层（其他维度）",
            "",
            "| 周期 | 组 | 维度 | 桶 | n | 均值 R | 样本 |",
            "| --- | --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in report.strata:
        if row.dimension in ("half", "symbol", "year"):
            continue
        lines.append(
            f"| {row.interval} | {row.group.value} | {row.dimension} | {row.bucket} | "
            f"{row.n} | {row.mean:+.3f} | "
            f"{'INSUFFICIENT' if row.n < _MIN_N else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- 主格 7 条判据在预注册中写死，任一失败即不成立；不得回调参数或加过滤。",
            "- 次格只作探索；n < 30 标 INSUFFICIENT，正号只能作为下一轮预注册的线索。",
            "- `range` 组是 `bias=0` 的约定 BOS，与 `trend` 组机制不同，不能合并。",
            "- `leg3_degree` 取结构末笔的 `LegDegree`；v1 没有结构级 degree。",
            "- 超额 CI 用两样本独立近似，忽略事件重叠，偏窄，只作辅助。",
            "- spot 结果不含资金费，不能直接外推到永续。",
            "- 4h trend 与单折点 level 突破高度重叠，且长边不显著；事后诊断见",
            "  `.memory/05-research-log.md` 的 R-MSF-BREAK-001，不得把本表单独读成可交易 edge。",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = evaluate()
    path = _write(report)
    print(f"written: {path}")
    for row in report.comparisons:
        print(
            f"{row.interval:>2} {row.group.value:<7} n={row.n:<4} "
            f"净R{row.actual:+.3f} 随机{row.random:+.3f} "
            f"超额{row.excess_random:+.3f}"
        )
    print(
        "primary 4h trend:",
        "PASS" if report.primary.passed else "FAIL",
    )
    for item in report.primary.criteria:
        print(f"  {'PASS' if item.passed else 'FAIL'} {item.name}: {item.detail}")


def _load(
    symbol: str, interval: str
) -> tuple[Frame, tuple[ZigzagPivot, ...]] | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if len(raw) < 500:
        return None
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    frame = Frame(
        times=raw["time"].to_numpy(dtype=np.int64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )
    zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
    return frame, tuple(zigzag.pivots)


def _outcomes(
    symbol: str,
    interval: str,
    frame: Frame,
    events: Sequence[StructureBreak],
    plan: Plan,
) -> list[Outcome]:
    rows: list[Outcome] = []
    for event in events:
        value = simulate_plan(frame, event.index, event.direction, plan)
        if value is None:
            continue
        stamp = int(frame.times[event.index])
        year = datetime.fromtimestamp(stamp, UTC).year
        rows.append(
            Outcome(
                symbol=symbol,
                interval=interval,
                group=classify_group(
                    event.direction, event.structure.bias
                ),
                event=event,
                time=stamp,
                year=year,
                half=_DISCOVERY if year <= _SPLIT_YEAR else _VALIDATION,
                r=value,
            )
        )
    return rows


def _flip_values(
    frame: Frame,
    pivots: tuple[ZigzagPivot, ...],
    plan: Plan,
) -> list[float]:
    values: list[float] = []
    for _, index, direction, _ in flip_entries("", frame, pivots):
        value = simulate_plan(frame, index, direction, plan)
        if value is not None:
            values.append(value)
    return values


def _comparison(
    interval: str,
    group: BreakGroup,
    rows: list[Outcome],
    flips: list[float],
    random_values: list[float],
) -> Comparison:
    actual = summarize([row.r for row in rows])
    random_stats = summarize(random_values)
    flip_stats = summarize(flips)
    excess_random, low_random, high_random = excess(actual, random_stats)
    excess_flip, low_flip, high_flip = excess(actual, flip_stats)
    block_low, block_high = block_bootstrap_ci(
        [(row.time, row.r) for row in rows],
        block_seconds=horizon_bars(interval) * bar_seconds(interval),
        seed=7,
    )
    return Comparison(
        interval=interval,
        group=group,
        n=actual.n,
        actual=actual.mean,
        actual_block_low=block_low,
        actual_block_high=block_high,
        win_rate=float(np.mean([row.r > 0.0 for row in rows])),
        random=random_stats.mean,
        random_n=random_stats.n,
        excess_random=excess_random,
        excess_random_low=low_random,
        excess_random_high=high_random,
        flip=flip_stats.mean,
        flip_n=flip_stats.n,
        excess_flip=excess_flip,
        excess_flip_low=low_flip,
        excess_flip_high=high_flip,
    )


def _primary(
    rows: list[Outcome],
    comparisons: list[Comparison],
) -> PrimaryResult:
    if not rows:
        return PrimaryResult(
            passed=False,
            criteria=(
                Criterion("n>=100", False, "n=0"),
                Criterion("block CI", False, "no samples"),
                Criterion("excess vs random", False, "no samples"),
                Criterion("discovery", False, "no samples"),
                Criterion("validation", False, "no samples"),
                Criterion("drop top 5", False, "no samples"),
                Criterion("symbol breadth", False, "0/8"),
            ),
        )

    comparison = next(
        (
            row
            for row in comparisons
            if row.interval == "4h" and row.group is BreakGroup.TREND
        ),
        None,
    )
    if comparison is None:
        raise ValueError("缺少 4h trend 主表行")

    discovery = [
        row.r for row in rows if row.half == _DISCOVERY
    ]
    validation = [
        row.r for row in rows if row.half == _VALIDATION
    ]
    by_symbol: dict[str, list[float]] = {}
    for row in rows:
        by_symbol.setdefault(row.symbol, []).append(row.r)
    positive_symbols = sum(
        1
        for values in by_symbol.values()
        if len(values) >= 10 and float(np.mean(values)) > 0.0
    )
    return primary_verdict(
        n=comparison.n,
        block_low=comparison.actual_block_low,
        excess_low=comparison.excess_random_low,
        discovery_mean=float(np.mean(discovery)) if discovery else 0.0,
        validation_mean=float(np.mean(validation)) if validation else 0.0,
        drop_top5_mean=drop_top5_mean([row.r for row in rows]),
        positive_symbols=positive_symbols,
    )


def _strata(
    interval: str,
    group: BreakGroup,
    rows: list[Outcome],
) -> list[Stratum]:
    dimensions: tuple[tuple[str, Callable[[Outcome], str]], ...] = (
        ("half", lambda row: row.half),
        ("symbol", lambda row: row.symbol),
        ("year", lambda row: str(row.year)),
        ("shape", lambda row: row.event.structure.shape.value),
        (
            "direction",
            lambda row: "long" if row.event.direction > 0 else "short",
        ),
        (
            "break_distance_atr",
            lambda row: bucket_break_distance(row.event.break_distance_atr),
        ),
        (
            "bars_since_known",
            lambda row: bucket_since_known(row.event.bars_since_known),
        ),
        ("overlap_ratio", lambda row: _overlap_bucket(row)),
        ("leg3_degree", lambda row: _leg3_degree(row)),
        (
            "reclaim",
            lambda row: "unknown"
            if row.event.reclaim_within_bars is None
            else str(row.event.reclaim_within_bars).lower(),
        ),
    )
    out: list[Stratum] = []
    for name, key in dimensions:
        groups: dict[str, list[float]] = {}
        for row in rows:
            groups.setdefault(key(row), []).append(row.r)
        for bucket, values in sorted(groups.items()):
            out.append(
                Stratum(
                    interval=interval,
                    group=group,
                    dimension=name,
                    bucket=bucket,
                    n=len(values),
                    mean=float(np.mean(values)),
                )
            )
    return out


def _overlap_bucket(row: Outcome) -> str:
    overlap = row.event.structure.overlap
    return "unknown" if overlap is None else bucket_overlap(overlap.ratio)


def _leg3_degree(row: Outcome) -> str:
    degree: LegDegree | None = row.event.structure.legs[2].degree
    return "na" if degree is None else degree.value


def _write(report: Report) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "preregistration": (
                    ".memory/35-preregistration-msf-structure-break.md"
                ),
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "comparisons": [
                    {
                        "interval": row.interval,
                        "group": row.group.value,
                        "n": row.n,
                        "actual": row.actual,
                        "actual_block_ci": [
                            row.actual_block_low,
                            row.actual_block_high,
                        ],
                        "win_rate": row.win_rate,
                        "random": row.random,
                        "random_n": row.random_n,
                        "excess_random": row.excess_random,
                        "excess_random_ci": [
                            row.excess_random_low,
                            row.excess_random_high,
                        ],
                        "flip": row.flip,
                        "flip_n": row.flip_n,
                        "excess_flip": row.excess_flip,
                        "excess_flip_ci": [
                            row.excess_flip_low,
                            row.excess_flip_high,
                        ],
                    }
                    for row in report.comparisons
                ],
                "strata": [
                    {
                        "interval": row.interval,
                        "group": row.group.value,
                        "dimension": row.dimension,
                        "bucket": row.bucket,
                        "n": row.n,
                        "mean": row.mean,
                        "insufficient": row.n < _MIN_N,
                    }
                    for row in report.strata
                ],
                "primary": {
                    "passed": report.primary.passed,
                    "criteria": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.primary.criteria
                    ],
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _fmt_excess(value: float, low: float, high: float) -> str:
    return f"**{value:+.3f}** [{low:+.3f}, {high:+.3f}]"


if __name__ == "__main__":
    main()
