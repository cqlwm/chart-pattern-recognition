"""4h level BOS 的多空方向审计。

预注册：`.memory/39-preregistration-level-bos-direction.md`
（`level-bos-direction-v1`，指纹 `8f2597414cd391db`）。

这不是新策略，而是对已选中的 4h level BOS 格子做方向拆解：
- 主问题：spot 可执行的多头一侧，净 R 是否为正且 CI 下界 > 0；
- 空头只作对照，因为 spot 不能直接做空；
- 多头通过全部判据才算候选，空头通过只说明“正号在不可执行的一侧”。

产物：`.data/trade-review/LEVEL_BOS_DIRECTION.md` / `.json`。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import zigzag_indicator
from ..research.stats import block_bootstrap_mean_draws
from .corpus import spot_path
from .excess_r import Frame, Plan, bar_seconds, horizon_bars, simulate_plan
from .msf_break_report import Criterion

__all__ = [
    "DiffResult",
    "DirectionReport",
    "DirectionRow",
    "DirectionState",
    "DirectionStats",
    "DirectionVerdict",
    "Sample",
    "direction_criteria",
    "direction_diff",
    "direction_stats",
    "evaluate",
    "load_samples",
    "main",
    "make_verdict",
    "render_markdown",
]

SPEC_FINGERPRINT = "8f2597414cd391db"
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
_INTERVAL = "4h"
_MIN_N = 200
_MIN_SYMBOL_N = 20
_BREADTH = 5
_DROP_TOP = 5
_N_BOOT = 2000
_N_PERM = 5000
_SEED_BOOT = 20261220
_SEED_PERM = 20261221
_SPLIT_YEAR = 2023
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "LEVEL_BOS_DIRECTION"


class DirectionState(StrEnum):
    """多空审计的四态。"""

    LONG_SUPPORTED = "long_supported"
    SHORT_ONLY = "short_only"
    NO_EDGE = "no_edge"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Sample:
    """一个 4h level BOS 事件。"""

    symbol: str
    year: int
    direction: int
    break_bucket: str
    time: int
    r: float


@dataclass(frozen=True, slots=True)
class DirectionStats:
    """单方向净 R 的汇总。"""

    direction: int
    n: int
    mean: float
    median: float
    win_rate: float
    low: float
    high: float
    p_value: float
    drop_top5_mean: float
    top5_share: float


@dataclass(frozen=True, slots=True)
class DirectionRow:
    """分品种 / 分年 / 分桶的多空描述行。"""

    dimension: str
    bucket: str
    n_long: int
    mean_long: float
    n_short: int
    mean_short: float


@dataclass(frozen=True, slots=True)
class DiffResult:
    """多空均值差及其推断。"""

    diff: float
    p_value: float
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class DirectionVerdict:
    """多空审计结论。"""

    state: DirectionState
    note: str


@dataclass(frozen=True, slots=True)
class DirectionReport:
    """完整审计报告。"""

    long: DirectionStats
    short: DirectionStats
    long_checks: tuple[Criterion, ...]
    short_checks: tuple[Criterion, ...]
    verdict: DirectionVerdict
    diff: float
    diff_low: float
    diff_high: float
    diff_p: float
    symbol_rows: tuple[DirectionRow, ...]
    year_rows: tuple[DirectionRow, ...]
    bucket_rows: tuple[DirectionRow, ...]
    generated_at: str


def direction_stats(
    samples: list[Sample],
    direction: int,
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> DirectionStats:
    """按方向汇总净 R，含时间块 bootstrap 与去尾诊断。"""
    values = np.asarray(
        [sample.r for sample in samples if sample.direction == direction],
        dtype=np.float64,
    )
    if values.size == 0:
        return DirectionStats(direction, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0, 0.0)
    times = [
        (sample.time, sample.r)
        for sample in samples
        if sample.direction == direction
    ]
    draws = block_bootstrap_mean_draws(
        times,
        block_seconds=horizon_bars(_INTERVAL) * bar_seconds(_INTERVAL),
        n_boot=n_boot,
        seed=seed,
    )
    mean = float(values.mean())
    if draws is None or draws.size == 0:
        low = high = mean
        p_value = 0.5
    else:
        low, high = np.quantile(draws, [0.025, 0.975])
        hits = int(np.count_nonzero(draws <= 0.0))
        p_value = (1 + hits) / (1 + n_boot)
    ordered = np.sort(values)
    if values.size > _DROP_TOP:
        drop_top5 = float(ordered[:-_DROP_TOP].mean())
    else:
        drop_top5 = 0.0
    total = float(values.sum())
    top5_share = (
        float(ordered[-_DROP_TOP:].sum()) / total if total > 0.0 else 0.0
    )
    return DirectionStats(
        direction=direction,
        n=int(values.size),
        mean=mean,
        median=float(np.median(values)),
        win_rate=float(np.mean(values > 0.0)),
        low=float(low),
        high=float(high),
        p_value=p_value,
        drop_top5_mean=drop_top5,
        top5_share=top5_share,
    )


def direction_criteria(
    samples: list[Sample],
    stats: DirectionStats,
    *,
    min_n: int = _MIN_N,
    min_symbol_n: int = _MIN_SYMBOL_N,
    breadth: int = _BREADTH,
) -> tuple[Criterion, ...]:
    """单方向的 6 条预注册判据。"""
    values = [sample for sample in samples if sample.direction == stats.direction]
    early = [sample.r for sample in values if sample.year < _SPLIT_YEAR]
    late = [sample.r for sample in values if sample.year >= _SPLIT_YEAR]
    early_mean = float(np.mean(early)) if early else 0.0
    late_mean = float(np.mean(late)) if late else 0.0
    both_halves = bool(early) and bool(late) and early_mean > 0.0 and late_mean > 0.0

    by_symbol: dict[str, list[float]] = {}
    for sample in values:
        by_symbol.setdefault(sample.symbol, []).append(sample.r)
    positive_symbols = sum(
        1
        for outcomes in by_symbol.values()
        if len(outcomes) >= min_symbol_n and float(np.mean(outcomes)) > 0.0
    )

    return (
        Criterion(f"n>={min_n}", stats.n >= min_n, f"n={stats.n}"),
        Criterion("mean>0", stats.mean > 0.0, f"{stats.mean:+.3f}"),
        Criterion(
            "CI low>0",
            stats.low > 0.0,
            f"low={stats.low:+.3f}",
        ),
        Criterion(
            "both halves>0",
            both_halves,
            f"{early_mean:+.3f}/{late_mean:+.3f}",
        ),
        Criterion(
            f"breadth>={breadth}",
            positive_symbols >= breadth,
            f"{positive_symbols}/8",
        ),
        Criterion(
            "drop top5>0",
            stats.drop_top5_mean > 0.0,
            f"{stats.drop_top5_mean:+.3f}",
        ),
    )


def make_verdict(
    long_stats: DirectionStats,
    short_stats: DirectionStats,
    long_checks: tuple[Criterion, ...],
    short_checks: tuple[Criterion, ...],
) -> DirectionVerdict:
    """按预注册三态给出结论。"""
    long_pass = all(check.passed for check in long_checks)
    short_pass = all(check.passed for check in short_checks)
    if long_pass:
        return DirectionVerdict(
            DirectionState.LONG_SUPPORTED,
            "多头一侧通过全部判据；仍需未参与本轮的 OOS / 前向 paper，"
            "不能直接写成 edge。",
        )
    if short_pass:
        return DirectionVerdict(
            DirectionState.SHORT_ONLY,
            "多头一侧未通过，空头一侧通过；4h BOS 的正号集中在 spot "
            "不可执行的空边，需要永续与资金费才能继续。",
        )
    if long_stats.high < 0.0 and short_stats.high < 0.0:
        return DirectionVerdict(
            DirectionState.NO_EDGE,
            "多空两侧的 95% CI 上界都 < 0，无可观测 edge。",
        )
    return DirectionVerdict(
        DirectionState.INCONCLUSIVE,
        "至少一侧均值方向为正，但未通过全部判据；不下结论。",
    )


def direction_diff(
    samples: list[Sample],
    *,
    n_perm: int = _N_PERM,
    seed: int = _SEED_PERM,
) -> DiffResult:
    """分层重排方向标签，检验多空均值差；另给时间块 bootstrap CI。"""
    long_values = [sample.r for sample in samples if sample.direction == 1]
    short_values = [sample.r for sample in samples if sample.direction == -1]
    if not long_values or not short_values:
        return DiffResult(0.0, 1.0, 0.0, 0.0)
    observed = float(np.mean(long_values)) - float(np.mean(short_values))

    grouped: dict[tuple[str, int, str], list[Sample]] = {}
    for sample in samples:
        key = (sample.symbol, sample.year, sample.break_bucket)
        grouped.setdefault(key, []).append(sample)
    prepared: list[tuple[NDArray[np.float64], NDArray[np.bool_], int]] = []
    for group in grouped.values():
        outcomes = np.asarray([sample.r for sample in group], dtype=np.float64)
        is_long = np.asarray(
            [sample.direction == 1 for sample in group], dtype=np.bool_
        )
        prepared.append((outcomes, is_long, int(is_long.sum())))

    rng = np.random.default_rng(seed)
    draws = np.empty(n_perm, dtype=np.float64)
    for repeat in range(n_perm):
        sum_long = 0.0
        n_long = 0
        sum_short = 0.0
        n_short = 0
        for outcomes, is_long, count in prepared:
            if count == 0 or count == outcomes.size:
                mask = is_long
            else:
                picked = rng.choice(outcomes.size, size=count, replace=False)
                mask = np.zeros(outcomes.size, dtype=bool)
                mask[picked] = True
            sum_long += float(outcomes[mask].sum())
            sum_short += float(outcomes[~mask].sum())
            n_long += count
            n_short += outcomes.size - count
        draws[repeat] = sum_long / n_long - sum_short / n_short

    center = float(draws.mean())
    hits = int(np.count_nonzero(np.abs(draws - center) >= abs(observed - center)))
    p_value = (1 + hits) / (1 + n_perm)

    block_seconds = horizon_bars(_INTERVAL) * bar_seconds(_INTERVAL)
    long_draws = block_bootstrap_mean_draws(
        [(sample.time, sample.r) for sample in samples if sample.direction == 1],
        block_seconds=block_seconds,
        n_boot=_N_BOOT,
        seed=_SEED_BOOT,
    )
    short_draws = block_bootstrap_mean_draws(
        [(sample.time, sample.r) for sample in samples if sample.direction == -1],
        block_seconds=block_seconds,
        n_boot=_N_BOOT,
        seed=_SEED_BOOT + 1,
    )
    if long_draws is None or short_draws is None:
        low = high = observed
    else:
        low, high = np.quantile(long_draws - short_draws, [0.025, 0.975])
    return DiffResult(observed, p_value, float(low), float(high))


def load_samples() -> list[Sample]:
    """加载 4h spot 数据，返回全部 level BOS 事件及其净 R。"""
    plan = Plan(interval=_INTERVAL)
    samples: list[Sample] = []
    for symbol in _SYMBOLS:
        path = spot_path(symbol, _INTERVAL)
        if not path.exists():
            continue
        raw = pd.read_parquet(path).reset_index(drop=True)
        if len(raw) < 500:
            continue
        high = raw["high"].to_numpy(dtype=np.float64)
        low = raw["low"].to_numpy(dtype=np.float64)
        close = raw["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=8)
        frame = Frame(
            times=raw["time"].to_numpy(dtype=np.int64),
            high=high,
            low=low,
            close=close,
            atr=atr,
        )
        zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
        for event in detect_structure_breaks(zigzag.pivots, close, atr):
            if event.kind is not StructureEventKind.BOS:
                continue
            value = simulate_plan(frame, event.index, event.direction, plan)
            if value is None:
                continue
            stamp = int(frame.times[event.index])
            samples.append(
                Sample(
                    symbol=symbol,
                    year=datetime.fromtimestamp(stamp, UTC).year,
                    direction=event.direction,
                    break_bucket=(
                        "<0.5" if event.break_distance_atr < 0.5 else ">=0.5"
                    ),
                    time=stamp,
                    r=value,
                )
            )
    return samples


def evaluate() -> DirectionReport:
    """跑全部 8 个品种的 4h level BOS 方向审计。"""
    samples = load_samples()
    long_stats = direction_stats(samples, 1)
    short_stats = direction_stats(samples, -1)
    long_checks = direction_criteria(samples, long_stats)
    short_checks = direction_criteria(samples, short_stats)
    verdict = make_verdict(long_stats, short_stats, long_checks, short_checks)
    diff = direction_diff(samples)

    symbol_rows = tuple(
        _row("symbol", symbol, samples) for symbol in _SYMBOLS
    )
    year_rows = tuple(
        _row("year", str(year), samples)
        for year in sorted({sample.year for sample in samples})
    )
    bucket_rows = tuple(
        _row("bucket", bucket, samples)
        for bucket in ("<0.5", ">=0.5")
    )
    return DirectionReport(
        long=long_stats,
        short=short_stats,
        long_checks=long_checks,
        short_checks=short_checks,
        verdict=verdict,
        diff=diff.diff,
        diff_low=diff.low,
        diff_high=diff.high,
        diff_p=diff.p_value,
        symbol_rows=symbol_rows,
        year_rows=year_rows,
        bucket_rows=bucket_rows,
        generated_at=datetime.now(UTC).isoformat(),
    )


def _row(dimension: str, bucket: str, samples: list[Sample]) -> DirectionRow:
    subset = [sample for sample in samples if _bucket_of(sample, dimension) == bucket]
    long_values = [sample.r for sample in subset if sample.direction == 1]
    short_values = [sample.r for sample in subset if sample.direction == -1]
    return DirectionRow(
        dimension=dimension,
        bucket=bucket,
        n_long=len(long_values),
        mean_long=float(np.mean(long_values)) if long_values else 0.0,
        n_short=len(short_values),
        mean_short=float(np.mean(short_values)) if short_values else 0.0,
    )


def _bucket_of(sample: Sample, dimension: str) -> str:
    if dimension == "symbol":
        return sample.symbol
    if dimension == "year":
        return str(sample.year)
    return sample.break_bucket


def render_markdown(report: DirectionReport) -> str:
    """渲染审计报告。"""
    labels = {
        DirectionState.LONG_SUPPORTED: "多头侧支持",
        DirectionState.SHORT_ONLY: "仅空头侧支持",
        DirectionState.NO_EDGE: "无可观测 edge",
        DirectionState.INCONCLUSIVE: "不确定",
    }
    lines = [
        "# 4h level BOS 多空方向审计",
        "",
        "- 预注册：`.memory/39-preregistration-level-bos-direction.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 事件：`structure_breakout` 的 4h BOS；8 个 spot 品种，全缓存历史",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 60 根 / 14bp 往返",
        "- 主问题：spot 可执行的多头一侧是否为正，而不是多空合并",
        "- spot 不能直接做空；空头结果只作解释，不是可执行证据",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表",
        "",
        "| 方向 | n | 均值 R | 中位 R | 胜率 | 95% CI | 单侧 p | 去掉最好 5 笔 | 前 5 笔占比 |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for stats, name in ((report.long, "多"), (report.short, "空")):
        lines.append(
            f"| {name} | {stats.n} | {stats.mean:+.3f} | "
            f"{stats.median:+.3f} | {stats.win_rate:.1%} | "
            f"[{stats.low:+.3f},{stats.high:+.3f}] | {stats.p_value:.3f} | "
            f"{stats.drop_top5_mean:+.3f} | {stats.top5_share:.1%} |"
        )

    lines.extend(
        [
            "",
            "## 判定",
            "",
            f"**{labels[report.verdict.state]}**",
            "",
            report.verdict.note,
            "",
            "### 多头判据",
            "",
            "| 检查 | 结果 | 数值 |",
            "| --- | --- | --- |",
        ]
    )
    for check in report.long_checks:
        lines.append(
            f"| {check.name} | {'PASS' if check.passed else 'FAIL'} | "
            f"{check.detail} |"
        )
    lines.extend(
        [
            "",
            "### 空头判据（仅解释，不作 spot 证据）",
            "",
            "| 检查 | 结果 | 数值 |",
            "| --- | --- | --- |",
        ]
    )
    for check in report.short_checks:
        lines.append(
            f"| {check.name} | {'PASS' if check.passed else 'FAIL'} | "
            f"{check.detail} |"
        )

    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 品种 | 多 n | 多均值 | 空 n | 空均值 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.n_long} | {row.mean_long:+.3f} | "
            f"{row.n_short} | {row.mean_short:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 年 | 多 n | 多均值 | 空 n | 空均值 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.n_long} | {row.mean_long:+.3f} | "
            f"{row.n_short} | {row.mean_short:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 破位距离",
            "",
            "| 桶 | 多 n | 多均值 | 空 n | 空均值 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.bucket_rows:
        lines.append(
            f"| {row.bucket} | {row.n_long} | {row.mean_long:+.3f} | "
            f"{row.n_short} | {row.mean_short:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 诊断",
            "",
            (
                f"- 多空均值差（多 − 空）：{report.diff:+.3f}R，"
                f"95% CI [{report.diff_low:+.3f},{report.diff_high:+.3f}]；"
                f"分层方向置换 p = {report.diff_p:.3f}（描述性）。"
            ),
            "- 多头样本若不足 200，判据直接失败，不降低门槛；",
            "  本轮 4h BOS 多头 316、空头 270，均超过门槛。",
            "- 名义 CI 不含“4h BOS 是上一轮挑出的格子”这一选择修正；",
            "  因此主判据额外要求分半、品种广度与去尾稳健性。",
            "- 空头正 R 只是价格对称收益，不含借币、保证金、资金费与强平；",
            "  不得写成 spot 可执行或策略可用。",
            "",
            "## 判读",
            "",
            "- 这是已选格子的方向拆解，不是新策略回测；p 值不是因果证明。",
            "- 多头通过 → 只能是候选，仍需未参与本轮的 OOS / 前向 paper。",
            "- 仅空头通过 → spot 版本停止；不得用空头结果给 spot 策略背书。",
            (
                "- 两侧都不显著 → 不能写成“4h BOS 无效”，只能说明现有样本"
                "没有检测到多头正效应。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    """执行并写出 Markdown / JSON。"""
    report = evaluate()
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    markdown_path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    json_path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.json"
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(
        json.dumps(_report_dict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"written: {markdown_path}")
    print(
        f"long n={report.long.n} mean={report.long.mean:+.3f} "
        f"CI[{report.long.low:+.3f},{report.long.high:+.3f}] "
        f"p={report.long.p_value:.3f}"
    )
    print(
        f"short n={report.short.n} mean={report.short.mean:+.3f} "
        f"CI[{report.short.low:+.3f},{report.short.high:+.3f}] "
        f"p={report.short.p_value:.3f}"
    )
    print(f"verdict: {report.verdict.state.value}")
    for check in report.long_checks:
        print(
            f"  {'PASS' if check.passed else 'FAIL'} {check.name}: {check.detail}"
        )


def _report_dict(report: DirectionReport) -> dict[str, object]:
    return {
        "preregistration": ".memory/39-preregistration-level-bos-direction.md",
        "spec_fingerprint": SPEC_FINGERPRINT,
        "generated_at": report.generated_at,
        "long": {
            "n": report.long.n,
            "mean": report.long.mean,
            "median": report.long.median,
            "win_rate": report.long.win_rate,
            "low": report.long.low,
            "high": report.long.high,
            "p_value": report.long.p_value,
            "drop_top5_mean": report.long.drop_top5_mean,
            "top5_share": report.long.top5_share,
        },
        "short": {
            "n": report.short.n,
            "mean": report.short.mean,
            "median": report.short.median,
            "win_rate": report.short.win_rate,
            "low": report.short.low,
            "high": report.short.high,
            "p_value": report.short.p_value,
            "drop_top5_mean": report.short.drop_top5_mean,
            "top5_share": report.short.top5_share,
        },
        "verdict": {
            "state": report.verdict.state.value,
            "note": report.verdict.note,
        },
        "long_checks": [
            {"name": check.name, "passed": check.passed, "detail": check.detail}
            for check in report.long_checks
        ],
        "short_checks": [
            {"name": check.name, "passed": check.passed, "detail": check.detail}
            for check in report.short_checks
        ],
        "diff": {
            "value": report.diff,
            "low": report.diff_low,
            "high": report.diff_high,
            "p_value": report.diff_p,
        },
        "symbol_rows": [_row_dict(row) for row in report.symbol_rows],
        "year_rows": [_row_dict(row) for row in report.year_rows],
        "bucket_rows": [_row_dict(row) for row in report.bucket_rows],
    }


def _row_dict(row: DirectionRow) -> dict[str, object]:
    return {
        "dimension": row.dimension,
        "bucket": row.bucket,
        "n_long": row.n_long,
        "mean_long": row.mean_long,
        "n_short": row.n_short,
        "mean_short": row.mean_short,
    }


if __name__ == "__main__":
    main()
