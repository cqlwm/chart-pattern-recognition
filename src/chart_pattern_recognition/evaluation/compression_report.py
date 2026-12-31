"""破位前区间压缩的增量检验：分层标签置换 + 时间块 bootstrap + 双结论。

预注册：`.memory/38-preregistration-compression-break.md`
（`compression-break-v1`，指纹 `f87a9dec6d7d598c`）。

核心口径：
- 事件 = `structure_breakout.detect_structure_breaks` 的全部 level 破位；
- 压缩比 = 破位根之前 10 根区间宽度 / 40 根区间宽度（不含破位根）；
- tight = 压缩比 ≤ 0.5，loose = > 0.5；
- 结果 = 1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp；
- 推断 = 分层标签置换（5000）+ 时间块 bootstrap（2000）；
- 结论 = 压缩效应与 tight 可交易性两套三态，分别判定。

产物：`.data/trade-review/COMPRESSION_BREAK.md` / `.json`。
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from zlib import crc32

import numpy as np
import pandas as pd

from ..analysis.compression import DEFAULT_COMPRESSION_SPEC, compression_ratio
from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from .corpus import spot_path
from .excess_r import Frame, Plan, bar_seconds, controls, horizon_bars, simulate_plan
from .msf_break_report import Criterion
from .structure_breakout_report import excess, summarize

__all__ = [
    "BootResult",
    "EffectState",
    "EffectVerdict",
    "PermResult",
    "Report",
    "Sample",
    "SeriesRow",
    "TradabilityState",
    "TradabilityVerdict",
    "block_bootstrap_diff",
    "block_bootstrap_mean",
    "evaluate",
    "main",
    "make_effect_verdict",
    "make_tradability_verdict",
    "permutable_coverage",
    "render_markdown",
    "stratified_permutation",
]

SPEC_FINGERPRINT = "f87a9dec6d7d598c"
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
_TIGHT_THRESHOLD = 0.5
_N_PERM = 5000
_N_BOOT = 2000
_SEED_PERM = 20261210
_SEED_BOOT = 20261211
_SEED_RANDOM = 20261212
_SESOI = 0.10
_MIN_ARM = 300
_MIN_SYMBOL_ARM = 20
_MIN_POSITIVE_SYMBOLS = 6
_CONTROL_RATIO = 5
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "COMPRESSION_BREAK"


class EffectState(StrEnum):
    """压缩效应的三态。"""

    SUPPORTED = "supported"
    NO_EFFECT = "no_effect"
    INCONCLUSIVE = "inconclusive"


class TradabilityState(StrEnum):
    """tight 组可交易性的三态。"""

    SUPPORTED = "supported"
    NO_EDGE = "no_edge"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Sample:
    """一个 level 破位事件及其压缩分组。"""

    interval: str
    symbol: str
    year: int
    direction: int
    kind: StructureEventKind
    break_bucket: str
    compression: float
    tight: bool
    index: int
    time: int
    r: float

    @property
    def stratum(self) -> tuple[str, str, int, int, str, str]:
        """置换检验的分层键。"""
        return (
            self.interval,
            self.symbol,
            self.year,
            self.direction,
            self.kind.value,
            self.break_bucket,
        )


@dataclass(frozen=True, slots=True)
class PermResult:
    """分层标签置换结果。"""

    diff: float
    p_value: float
    n_perm: int
    n_tight: int
    n_loose: int


@dataclass(frozen=True, slots=True)
class BootResult:
    """时间块 bootstrap 结果。"""

    diff: float
    p_value: float
    low: float
    high: float
    n_boot: int


@dataclass(frozen=True, slots=True)
class EffectVerdict:
    """压缩效应结论。"""

    state: EffectState
    checks: tuple[Criterion, ...]
    note: str


@dataclass(frozen=True, slots=True)
class TradabilityVerdict:
    """tight 组可交易性结论。"""

    state: TradabilityState
    checks: tuple[Criterion, ...]
    note: str


@dataclass(frozen=True, slots=True)
class SeriesRow:
    """分周期 / 类型 / 品种 / 年的描述行。"""

    dimension: str
    bucket: str
    n_tight: int
    n_loose: int
    tight_mean: float
    loose_mean: float
    diff: float


@dataclass(frozen=True, slots=True)
class Report:
    """完整产物。"""

    n_events: int
    n_tight: int
    n_loose: int
    tight_share: float
    diff: float
    diff_low: float
    diff_high: float
    perm_p: float
    boot_p: float
    tight_mean: float
    tight_low: float
    tight_high: float
    tight_boot_p: float
    loose_mean: float
    random_mean: float
    excess_random: float
    excess_low: float
    excess_high: float
    interval_rows: tuple[SeriesRow, ...]
    kind_rows: tuple[SeriesRow, ...]
    symbol_rows: tuple[SeriesRow, ...]
    year_rows: tuple[SeriesRow, ...]
    effect: EffectVerdict
    tradability: TradabilityVerdict
    median_compression: float
    spearman: float
    generated_at: str
    coverage: float = 0.0


def permutable_coverage(samples: Sequence[Sample]) -> float:
    """分层内 tight/loose 都非空的事件占比；单臂层在置换中固定标签。"""
    if not samples:
        return 0.0
    groups: dict[tuple[str, str, int, int, str, str], list[Sample]] = {}
    for sample in samples:
        groups.setdefault(sample.stratum, []).append(sample)
    movable = 0
    for group in groups.values():
        tight = sum(1 for sample in group if sample.tight)
        if 0 < tight < len(group):
            movable += len(group)
    return movable / len(samples)


def stratified_permutation(
    samples: Sequence[Sample],
    *,
    n_perm: int = _N_PERM,
    seed: int = _SEED_PERM,
) -> PermResult:
    """层内重排 tight/loose 标签，返回合并均值差与单侧 p。"""
    prepared = _prepared_groups(samples)
    if not prepared:
        return PermResult(0.0, 1.0, n_perm, 0, 0)
    observed = _prepared_diff(prepared)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_perm, dtype=np.float64)
    for repeat in range(n_perm):
        sum_t = 0.0
        sum_l = 0.0
        n_t = 0
        n_l = 0
        for outcomes, tight, count in prepared:
            size = outcomes.size
            if count == 0 or count == size:
                mask = tight
            else:
                picked = rng.choice(size, size=count, replace=False)
                mask = np.zeros(size, dtype=bool)
                mask[picked] = True
            sum_t += float(outcomes[mask].sum())
            sum_l += float(outcomes[~mask].sum())
            n_t += count
            n_l += size - count
        draws[repeat] = sum_t / n_t - sum_l / n_l
    hits = int(np.count_nonzero(draws >= observed - 1e-12))
    return PermResult(
        diff=observed,
        p_value=(1 + hits) / (1 + n_perm),
        n_perm=n_perm,
        n_tight=sum(count for _, _, count in prepared),
        n_loose=sum(
            outcomes.size - count for outcomes, _, count in prepared
        ),
    )


def block_bootstrap_diff(
    samples: Sequence[Sample],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> BootResult:
    """按时间块重采样，返回 tight−loose 的均值差、单侧 p 与 95% CI。"""
    if not samples:
        return BootResult(0.0, 1.0, 0.0, 0.0, n_boot)
    observed = _plain_diff(samples)
    grouped: dict[str, dict[int, list[Sample]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for sample in samples:
        grouped[sample.interval][_block_index(sample)].append(sample)
    blocks: list[list[tuple[float, int, float, int]]] = []
    for interval in _INTERVALS:
        block_map = grouped.get(interval)
        if not block_map:
            continue
        rows: list[tuple[float, int, float, int]] = []
        for group in block_map.values():
            sum_t = 0.0
            n_t = 0
            sum_l = 0.0
            n_l = 0
            for sample in group:
                if sample.tight:
                    sum_t += sample.r
                    n_t += 1
                else:
                    sum_l += sample.r
                    n_l += 1
            rows.append((sum_t, n_t, sum_l, n_l))
        blocks.append(rows)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for repeat in range(n_boot):
        sum_t = 0.0
        n_t = 0
        sum_l = 0.0
        n_l = 0
        for block_list in blocks:
            size = len(block_list)
            picks = rng.integers(0, size, size=size)
            for position in picks:
                block = block_list[int(position)]
                sum_t += block[0]
                n_t += block[1]
                sum_l += block[2]
                n_l += block[3]
        draws[repeat] = (
            (sum_t / n_t - sum_l / n_l) if n_t and n_l else 0.0
        )
    low, high = np.quantile(draws, [0.025, 0.975])
    hits = int(np.count_nonzero(draws <= 0.0))
    return BootResult(
        diff=observed,
        p_value=(1 + hits) / (1 + n_boot),
        low=float(low),
        high=float(high),
        n_boot=n_boot,
    )


def block_bootstrap_mean(
    samples: Sequence[Sample],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> BootResult:
    """按时间块重采样单组均值（用于 tight 组的绝对 R）。"""
    if not samples:
        return BootResult(0.0, 1.0, 0.0, 0.0, n_boot)
    observed = float(np.mean([sample.r for sample in samples]))
    grouped: dict[str, dict[int, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for sample in samples:
        grouped[sample.interval][_block_index(sample)].append(sample.r)
    blocks: list[list[tuple[float, int]]] = []
    for interval in _INTERVALS:
        block_map = grouped.get(interval)
        if not block_map:
            continue
        blocks.append(
            [
                (float(np.sum(values)), len(values))
                for values in block_map.values()
            ]
        )
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for repeat in range(n_boot):
        total = 0.0
        count = 0
        for block_list in blocks:
            size = len(block_list)
            picks = rng.integers(0, size, size=size)
            for position in picks:
                block_sum, block_count = block_list[int(position)]
                total += block_sum
                count += block_count
        draws[repeat] = total / count if count else 0.0
    low, high = np.quantile(draws, [0.025, 0.975])
    hits = int(np.count_nonzero(draws <= 0.0))
    return BootResult(
        diff=observed,
        p_value=(1 + hits) / (1 + n_boot),
        low=float(low),
        high=float(high),
        n_boot=n_boot,
    )


def make_effect_verdict(
    *,
    n_tight: int,
    n_loose: int,
    diff: float,
    perm_p: float,
    boot_p: float,
    boot_low: float,
    boot_high: float,
    interval_diffs: Mapping[str, float],
    kind_diffs: Mapping[str, float],
    positive_symbols: int,
) -> EffectVerdict:
    """按预注册的 8 条压缩效应判据给出三态。"""
    interval_ok = len(interval_diffs) == 2 and all(
        value > 0.0 for value in interval_diffs.values()
    )
    kind_ok = len(kind_diffs) == 2 and all(
        value > 0.0 for value in kind_diffs.values()
    )
    checks = (
        Criterion("n_tight>=300", n_tight >= _MIN_ARM, f"n={n_tight}"),
        Criterion("n_loose>=300", n_loose >= _MIN_ARM, f"n={n_loose}"),
        Criterion("diff>=+0.10R", diff >= _SESOI, f"{diff:+.3f}"),
        Criterion("perm p<0.05", perm_p < 0.05, f"p={perm_p:.3f}"),
        Criterion(
            "boot p<0.05 & low>0",
            boot_p < 0.05 and boot_low > 0.0,
            f"p={boot_p:.3f}, low={boot_low:+.3f}",
        ),
        Criterion(
            "interval both>0",
            interval_ok,
            ", ".join(
                f"{key}{value:+.3f}"
                for key, value in sorted(interval_diffs.items())
            ),
        ),
        Criterion(
            "kind both>0",
            kind_ok,
            ", ".join(
                f"{key}{value:+.3f}"
                for key, value in sorted(kind_diffs.items())
            ),
        ),
        Criterion(
            "symbol breadth>=6",
            positive_symbols >= _MIN_POSITIVE_SYMBOLS,
            f"{positive_symbols}/8",
        ),
    )
    if all(item.passed for item in checks):
        return EffectVerdict(
            EffectState.SUPPORTED,
            checks,
            "通过预注册 8 条压缩效应判据；仍需 tight 组可交易性同时成立。",
        )
    if boot_high < _SESOI:
        return EffectVerdict(
            EffectState.NO_EFFECT,
            checks,
            f"diff 的 95% CI 上界 {boot_high:+.3f} < +0.10R，"
            "大于 SESOI 的压缩效应被排除。",
        )
    return EffectVerdict(
        EffectState.INCONCLUSIVE,
        checks,
        "样本或效应量不足以支持或排除 +0.10R 的压缩效应。",
    )


def make_tradability_verdict(
    *,
    mean_r: float,
    boot_low: float,
    boot_high: float,
    excess_low: float,
) -> TradabilityVerdict:
    """按预注册的 3 条 tight 可交易性判据给出三态。"""
    checks = (
        Criterion("mean R>0", mean_r > 0.0, f"{mean_r:+.3f}"),
        Criterion("bootstrap low>0", boot_low > 0.0, f"low={boot_low:+.3f}"),
        Criterion(
            "excess vs random low>0",
            excess_low > 0.0,
            f"low={excess_low:+.3f}",
        ),
    )
    if all(item.passed for item in checks):
        return TradabilityVerdict(
            TradabilityState.SUPPORTED,
            checks,
            "tight 组净 R 为正、CI 下界 >0，且优于同方向随机入场。",
        )
    if boot_high < 0.0:
        return TradabilityVerdict(
            TradabilityState.NO_EDGE,
            checks,
            f"tight 组净 R 的 95% CI 上界 {boot_high:+.3f} < 0，"
            "无可观测 edge。",
        )
    return TradabilityVerdict(
        TradabilityState.INCONCLUSIVE,
        checks,
        f"mean R {mean_r:+.3f}、95% CI "
        f"[{boot_low:+.3f},{boot_high:+.3f}]，未满足全部可交易性判据。",
    )


def evaluate() -> Report:
    """跑全部品种 × 周期，返回完整报告。"""
    samples: list[Sample] = []
    frames: dict[tuple[str, str], Frame] = {}
    for interval in _INTERVALS:
        plan = Plan(interval=interval)
        for symbol in _SYMBOLS:
            loaded = _load(symbol, interval)
            if loaded is None:
                continue
            frame, pivots = loaded
            frames[(interval, symbol)] = frame
            for event in detect_structure_breaks(
                pivots, frame.close, frame.atr
            ):
                compression = compression_ratio(
                    frame.high,
                    frame.low,
                    event.index,
                    DEFAULT_COMPRESSION_SPEC,
                )
                if compression is None:
                    continue
                value = simulate_plan(
                    frame, event.index, event.direction, plan
                )
                if value is None:
                    continue
                stamp = int(frame.times[event.index])
                samples.append(
                    Sample(
                        interval=interval,
                        symbol=symbol,
                        year=datetime.fromtimestamp(stamp, UTC).year,
                        direction=event.direction,
                        kind=event.kind,
                        break_bucket=_break_bucket(
                            event.break_distance_atr
                        ),
                        compression=compression,
                        tight=compression <= _TIGHT_THRESHOLD,
                        index=event.index,
                        time=stamp,
                        r=value,
                    )
                )

    tight_samples = [sample for sample in samples if sample.tight]
    loose_samples = [sample for sample in samples if not sample.tight]
    permutation = stratified_permutation(samples)
    bootstrap = block_bootstrap_diff(samples)
    tight_boot = block_bootstrap_mean(tight_samples)
    coverage = permutable_coverage(samples)

    control_values: list[float] = []
    for interval in _INTERVALS:
        rng = np.random.default_rng(_SEED_RANDOM + crc32(interval.encode()))
        for symbol in _SYMBOLS:
            frame = frames.get((interval, symbol))
            if frame is None:
                continue
            entries = [
                (sample.symbol, sample.index, sample.direction, sample.time)
                for sample in tight_samples
                if sample.interval == interval and sample.symbol == symbol
            ]
            values = controls(
                frame,
                entries,
                Plan(interval=interval),
                ratio=_CONTROL_RATIO,
                rng=rng,
            )
            control_values.extend(float(value) for value in values)

    actual = summarize([sample.r for sample in tight_samples])
    control = summarize(control_values)
    excess_value, excess_low, excess_high = excess(actual, control)

    interval_rows = tuple(
        _series_row(
            "interval",
            interval,
            [sample for sample in samples if sample.interval == interval],
        )
        for interval in _INTERVALS
    )
    kind_rows = tuple(
        _series_row(
            "kind",
            kind.value,
            [sample for sample in samples if sample.kind == kind],
        )
        for kind in (StructureEventKind.BOS, StructureEventKind.CHOCH)
    )
    symbol_rows = tuple(
        _series_row(
            "symbol",
            symbol,
            [sample for sample in samples if sample.symbol == symbol],
        )
        for symbol in _SYMBOLS
    )
    year_rows = tuple(
        _series_row(
            "year",
            str(year),
            [sample for sample in samples if sample.year == year],
        )
        for year in sorted({sample.year for sample in samples})
    )

    positive_symbols = sum(
        1
        for row in symbol_rows
        if row.n_tight >= _MIN_SYMBOL_ARM
        and row.n_loose >= _MIN_SYMBOL_ARM
        and row.diff > 0.0
    )
    effect = make_effect_verdict(
        n_tight=len(tight_samples),
        n_loose=len(loose_samples),
        diff=permutation.diff,
        perm_p=permutation.p_value,
        boot_p=bootstrap.p_value,
        boot_low=bootstrap.low,
        boot_high=bootstrap.high,
        interval_diffs={row.bucket: row.diff for row in interval_rows},
        kind_diffs={row.bucket: row.diff for row in kind_rows},
        positive_symbols=positive_symbols,
    )
    tradability = make_tradability_verdict(
        mean_r=tight_boot.diff,
        boot_low=tight_boot.low,
        boot_high=tight_boot.high,
        excess_low=excess_low,
    )
    compressions = [sample.compression for sample in samples]
    return Report(
        n_events=len(samples),
        n_tight=len(tight_samples),
        n_loose=len(loose_samples),
        tight_share=(
            len(tight_samples) / len(samples) if samples else 0.0
        ),
        diff=permutation.diff,
        diff_low=bootstrap.low,
        diff_high=bootstrap.high,
        perm_p=permutation.p_value,
        boot_p=bootstrap.p_value,
        tight_mean=tight_boot.diff,
        tight_low=tight_boot.low,
        tight_high=tight_boot.high,
        tight_boot_p=tight_boot.p_value,
        loose_mean=_mean([sample.r for sample in loose_samples]),
        random_mean=control.mean,
        excess_random=excess_value,
        excess_low=excess_low,
        excess_high=excess_high,
        interval_rows=interval_rows,
        kind_rows=kind_rows,
        symbol_rows=symbol_rows,
        year_rows=year_rows,
        effect=effect,
        tradability=tradability,
        median_compression=float(np.median(compressions))
        if compressions
        else 0.0,
        spearman=_spearman(compressions, [sample.r for sample in samples]),
        generated_at=datetime.now(UTC).isoformat(),
        coverage=coverage,
    )


def render_markdown(report: Report) -> str:
    """把报告渲染成 Markdown。"""
    effect_labels = {
        EffectState.SUPPORTED: "支持压缩效应",
        EffectState.NO_EFFECT: "无可观测压缩效应",
        EffectState.INCONCLUSIVE: "不确定",
    }
    tradability_labels = {
        TradabilityState.SUPPORTED: "支持可交易",
        TradabilityState.NO_EDGE: "无可观测 edge",
        TradabilityState.INCONCLUSIVE: "不确定",
    }
    lines = [
        "# 破位前区间压缩的增量检验",
        "",
        "- 预注册：`.memory/38-preregistration-compression-break.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 事件：全部 level 破位（BOS + CHoCH）",
        "- 压缩比：破位根前 10 根宽度 / 前 40 根宽度；不含破位根",
        "- tight：压缩比 ≤ 0.5；loose：> 0.5",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp 往返",
        "- 推断：分层标签置换 5000 + 时间块 bootstrap 2000；SESOI +0.10R",
        f"- 分层置换覆盖：{report.coverage:.1%}（单臂分层固定标签，不洗牌）",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表",
        "",
        "| 事件 | tight | loose | tight 占比 | diff [95% CI] | 置换 p | boot p | tight R [95% CI] | loose R | 随机 R | 超额 [95% CI] |",
        "| ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | --- |",
        (
            f"| {report.n_events} | {report.n_tight} | {report.n_loose} | "
            f"{report.tight_share:.1%} | **{report.diff:+.3f}** "
            f"[{report.diff_low:+.3f},{report.diff_high:+.3f}] | "
            f"{report.perm_p:.3f} | {report.boot_p:.3f} | "
            f"{report.tight_mean:+.3f} "
            f"[{report.tight_low:+.3f},{report.tight_high:+.3f}] | "
            f"{report.loose_mean:+.3f} | {report.random_mean:+.3f} | "
            f"{report.excess_random:+.3f} "
            f"[{report.excess_low:+.3f},{report.excess_high:+.3f}] |"
        ),
        "",
        "## 压缩效应",
        "",
        "| 检查 | 结果 | 数值 |",
        "| --- | --- | --- |",
    ]
    for item in report.effect.checks:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | "
            f"{item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**压缩效应结论：{effect_labels[report.effect.state]}**",
            "",
            report.effect.note,
            "",
            "## 可交易性",
            "",
            "| 检查 | 结果 | 数值 |",
            "| --- | --- | --- |",
        ]
    )
    for item in report.tradability.checks:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | "
            f"{item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**可交易性结论：{tradability_labels[report.tradability.state]}**",
            "",
            report.tradability.note,
            "",
            "## 分周期",
            "",
            "| 周期 | tight | loose | tight R | loose R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.interval_rows:
        lines.append(
            f"| {row.bucket} | {row.n_tight} | {row.n_loose} | "
            f"{row.tight_mean:+.3f} | {row.loose_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分类型",
            "",
            "| 类型 | tight | loose | tight R | loose R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.kind_rows:
        lines.append(
            f"| {row.bucket} | {row.n_tight} | {row.n_loose} | "
            f"{row.tight_mean:+.3f} | {row.loose_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 品种 | tight | loose | tight R | loose R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.n_tight} | {row.n_loose} | "
            f"{row.tight_mean:+.3f} | {row.loose_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 年 | tight | loose | tight R | loose R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.n_tight} | {row.n_loose} | "
            f"{row.tight_mean:+.3f} | {row.loose_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 诊断",
            "",
            f"- 压缩比中位：{report.median_compression:.3f}。",
            f"- 压缩比与净 R 的 Spearman：{report.spearman:+.3f}（描述性）。",
            "- 压缩比是破位前状态，不含破位根；0.5 阈值事先固定。",
            "",
            "## 判读",
            "",
            "- 这是条件选择检验，不是策略回测；压缩不是随机分配，p 值不是因果证明。",
            "- p ≥ 0.05 只能说明没检测到较大差异，不能说明压缩没有作用。",
            "- tight 与 loose 的波动率、趋势、流动性可能不同；分层只控制有限协变量。",
            "- spot、8 个存活品种、无资金费；结论不外推到永续或其他市场。",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = evaluate()
    path = _write(report)
    print(f"written: {path}")
    print(
        f"events {report.n_events} tight {report.n_tight} "
        f"loose {report.n_loose} tight_share {report.tight_share:.1%}"
    )
    print(
        f"diff {report.diff:+.3f} "
        f"CI [{report.diff_low:+.3f},{report.diff_high:+.3f}] "
        f"perm p={report.perm_p:.4f} boot p={report.boot_p:.4f}"
    )
    print(
        f"tight R {report.tight_mean:+.3f} "
        f"CI [{report.tight_low:+.3f},{report.tight_high:+.3f}] "
        f"loose R {report.loose_mean:+.3f} "
        f"random {report.random_mean:+.3f} "
        f"excess {report.excess_random:+.3f} "
        f"[{report.excess_low:+.3f},{report.excess_high:+.3f}]"
    )
    print(f"effect: {report.effect.state.value}")
    print(f"tradability: {report.tradability.state.value}")
    for item in report.effect.checks:
        print(f"  {'PASS' if item.passed else 'FAIL'} {item.name}: {item.detail}")
    for item in report.tradability.checks:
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


def _break_bucket(value: float) -> str:
    return "<0.5" if value < 0.5 else ">=0.5"


def _block_index(sample: Sample) -> int:
    size = horizon_bars(sample.interval) * bar_seconds(sample.interval)
    return sample.time // size


def _prepared_groups(
    samples: Sequence[Sample],
) -> list[tuple[np.ndarray, np.ndarray, int]]:
    grouped: dict[tuple[str, str, int, int, str, str], list[Sample]] = {}
    for sample in samples:
        grouped.setdefault(sample.stratum, []).append(sample)
    prepared: list[tuple[np.ndarray, np.ndarray, int]] = []
    for group in grouped.values():
        outcomes = np.asarray([sample.r for sample in group], dtype=np.float64)
        tight = np.asarray(
            [sample.tight for sample in group], dtype=np.bool_
        )
        prepared.append((outcomes, tight, int(tight.sum())))
    return prepared


def _prepared_diff(
    prepared: Sequence[tuple[np.ndarray, np.ndarray, int]],
) -> float:
    sum_t = 0.0
    n_t = 0
    sum_l = 0.0
    n_l = 0
    for outcomes, tight, count in prepared:
        sum_t += float(outcomes[tight].sum())
        sum_l += float(outcomes[~tight].sum())
        n_t += count
        n_l += outcomes.size - count
    if n_t == 0 or n_l == 0:
        return 0.0
    return sum_t / n_t - sum_l / n_l


def _plain_diff(samples: Sequence[Sample]) -> float:
    tight = [sample.r for sample in samples if sample.tight]
    loose = [sample.r for sample in samples if not sample.tight]
    if not tight or not loose:
        return 0.0
    return float(np.mean(tight)) - float(np.mean(loose))


def _series_row(
    dimension: str,
    bucket: str,
    samples: Sequence[Sample],
) -> SeriesRow:
    tight = [sample.r for sample in samples if sample.tight]
    loose = [sample.r for sample in samples if not sample.tight]
    tight_mean = _mean(tight)
    loose_mean = _mean(loose)
    return SeriesRow(
        dimension=dimension,
        bucket=bucket,
        n_tight=len(tight),
        n_loose=len(loose),
        tight_mean=tight_mean,
        loose_mean=loose_mean,
        diff=tight_mean - loose_mean,
    )


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _spearman(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) < 3 or len(left) != len(right):
        return 0.0
    x = pd.Series(left).rank(method="average").to_numpy(dtype=np.float64)
    y = pd.Series(right).rank(method="average").to_numpy(dtype=np.float64)
    if x.std() == 0.0 or y.std() == 0.0:
        return 0.0
    return float(np.corrcoef(x, y)[0, 1])


def _write(report: Report) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "preregistration": (
                    ".memory/38-preregistration-compression-break.md"
                ),
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "n_events": report.n_events,
                "n_tight": report.n_tight,
                "n_loose": report.n_loose,
                "tight_share": report.tight_share,
                "coverage": report.coverage,
                "diff": {
                    "mean": report.diff,
                    "ci": [report.diff_low, report.diff_high],
                    "perm_p": report.perm_p,
                    "boot_p": report.boot_p,
                },
                "tight": {
                    "mean": report.tight_mean,
                    "ci": [report.tight_low, report.tight_high],
                    "boot_p": report.tight_boot_p,
                },
                "loose": {"mean": report.loose_mean},
                "random": {
                    "mean": report.random_mean,
                    "excess": report.excess_random,
                    "ci": [report.excess_low, report.excess_high],
                },
                "intervals": [
                    {
                        "interval": row.bucket,
                        "n_tight": row.n_tight,
                        "n_loose": row.n_loose,
                        "tight_mean": row.tight_mean,
                        "loose_mean": row.loose_mean,
                        "diff": row.diff,
                    }
                    for row in report.interval_rows
                ],
                "kinds": [
                    {
                        "kind": row.bucket,
                        "n_tight": row.n_tight,
                        "n_loose": row.n_loose,
                        "tight_mean": row.tight_mean,
                        "loose_mean": row.loose_mean,
                        "diff": row.diff,
                    }
                    for row in report.kind_rows
                ],
                "symbols": [
                    {
                        "symbol": row.bucket,
                        "n_tight": row.n_tight,
                        "n_loose": row.n_loose,
                        "tight_mean": row.tight_mean,
                        "loose_mean": row.loose_mean,
                        "diff": row.diff,
                    }
                    for row in report.symbol_rows
                ],
                "years": [
                    {
                        "year": row.bucket,
                        "n_tight": row.n_tight,
                        "n_loose": row.n_loose,
                        "tight_mean": row.tight_mean,
                        "loose_mean": row.loose_mean,
                        "diff": row.diff,
                    }
                    for row in report.year_rows
                ],
                "diagnostics": {
                    "median_compression": report.median_compression,
                    "spearman": report.spearman,
                },
                "effect": {
                    "state": report.effect.state.value,
                    "note": report.effect.note,
                    "checks": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.effect.checks
                    ],
                },
                "tradability": {
                    "state": report.tradability.state.value,
                    "note": report.tradability.note,
                    "checks": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.tradability.checks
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


if __name__ == "__main__":
    main()
