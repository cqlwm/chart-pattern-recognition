"""MSF 对 level BOS 的增量检验：分层置换 + 时间块 bootstrap。

预注册：`.memory/36-preregistration-msf-incremental.md`（`msf-incr-v1`，
指纹 `76af0b47210da30d`）。本模块只执行预注册口径，不提供调参入口。

核心口径：
- 基线事件 = `structure_breakout.detect_structure_breaks` 的 BOS；
- 处理 = 同根、同方向、同 level（≤0.1 ATR）存在 MSF trend 事件；
- 控制 = 同一批 level BOS 中不满足处理条件的事件；
- 估计量 = mean(R | treated) − mean(R | control)，1 ATR 止损 / 2 ATR 目标 /
  1h 200 根 / 4h 60 根 / 14bp 往返；
- 推断 = 层内置换（5000）+ 时间块 bootstrap（2000），两者都过才算支持增量；
- 结论三态：supported / no_increment / inconclusive。

产物：`.data/trade-review/MSF_INCREMENTAL.md` / `.json`。
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.market_structure import (
    StructureBreak,
    build_structures,
    detect_structure_breakouts,
)
from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from .corpus import spot_path
from .excess_r import Frame, Plan, bar_seconds, horizon_bars, simulate_plan
from .msf_break_report import Criterion

__all__ = [
    "BootResult",
    "PermResult",
    "Report",
    "Sample",
    "SeriesRow",
    "Verdict",
    "VerdictState",
    "block_bootstrap",
    "block_index",
    "bucket_break_strength",
    "evaluate",
    "is_treated",
    "main",
    "make_verdict",
    "render_markdown",
    "stratified_permutation",
    "usable_samples",
]

SPEC_FINGERPRINT = "76af0b47210da30d"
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
_N_PERM = 5000
_N_BOOT = 2000
_SEED_PERM = 20261207
_SEED_BOOT = 20261208
_MIN_TREATED = 500
_MIN_CONTROL = 500
_MIN_COVERAGE = 0.80
_SESOI = 0.10
_MIN_SYMBOL_N = 10
_MIN_POSITIVE_SYMBOLS = 6
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "MSF_INCREMENTAL"
_TREATMENT_TOLERANCE_ATR = 0.1


class VerdictState(StrEnum):
    """预注册的三态结论。"""

    SUPPORTED = "supported"
    NO_INCREMENT = "no_increment"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Sample:
    """一个 level BOS 事件及其 MSF 处理标记。"""

    interval: str
    symbol: str
    year: int
    direction: int
    break_bucket: str
    time: int
    treated: bool
    r: float

    @property
    def stratum(self) -> tuple[str, str, int, int, str]:
        """置换检验的分层键。"""
        return (
            self.interval,
            self.symbol,
            self.year,
            self.direction,
            self.break_bucket,
        )


@dataclass(frozen=True, slots=True)
class PermResult:
    """分层置换检验结果。"""

    diff: float
    p_value: float
    sd: float
    n_perm: int
    n_treated: int
    n_control: int


@dataclass(frozen=True, slots=True)
class BootResult:
    """时间块 bootstrap 结果。"""

    diff: float
    p_value: float
    low: float
    high: float
    n_boot: int


@dataclass(frozen=True, slots=True)
class Verdict:
    """三态结论与逐条检查。"""

    state: VerdictState
    checks: tuple[Criterion, ...]
    note: str


@dataclass(frozen=True, slots=True)
class SeriesRow:
    """分周期 / 分品种 / 分年的描述行。"""

    dimension: str
    bucket: str
    treated_n: int
    control_n: int
    treated_mean: float
    control_mean: float
    diff: float


@dataclass(frozen=True, slots=True)
class Report:
    """增量检验的完整产物。"""

    n_level_bos: int
    n_usable: int
    coverage: float
    treated_n: int
    control_n: int
    treated_mean: float
    control_mean: float
    perm_p: float
    perm_sd: float
    boot_p: float
    boot_low: float
    boot_high: float
    interval_rows: tuple[SeriesRow, ...]
    symbol_rows: tuple[SeriesRow, ...]
    year_rows: tuple[SeriesRow, ...]
    verdict: Verdict
    generated_at: str


def bucket_break_strength(value: float) -> str:
    return "<0.5" if value < 0.5 else ">=0.5"


def block_index(sample: Sample) -> int:
    """时间块序号：1h 200 根、4h 60 根。"""
    size = horizon_bars(sample.interval) * bar_seconds(sample.interval)
    return sample.time // size


def is_treated(
    index: int,
    direction: int,
    level_price: float,
    atr_value: float,
    msf_levels: Mapping[tuple[int, int], Sequence[float]],
    *,
    tolerance_atr: float = _TREATMENT_TOLERANCE_ATR,
) -> bool:
    """同一根、同方向、level 差 ≤ tolerance_atr 的 MSF trend 命中。"""
    if not isfinite(atr_value) or atr_value <= 0.0:
        return False
    limit = tolerance_atr * atr_value
    for price in msf_levels.get((index, direction), ()):
        if abs(price - level_price) <= limit:
            return True
    return False


def usable_samples(samples: Sequence[Sample]) -> tuple[list[Sample], float]:
    """只保留两组都非空的分层，并返回可用事件覆盖率。"""
    if not samples:
        return [], 0.0
    groups: dict[tuple[str, str, int, int, str], list[Sample]] = {}
    for sample in samples:
        groups.setdefault(sample.stratum, []).append(sample)
    usable: list[Sample] = []
    for group in groups.values():
        treated = sum(1 for sample in group if sample.treated)
        if 0 < treated < len(group):
            usable.extend(group)
    return usable, len(usable) / len(samples)


def stratified_permutation(
    samples: Sequence[Sample],
    *,
    n_perm: int = _N_PERM,
    seed: int = _SEED_PERM,
) -> PermResult:
    """层内重排 treated 标签，返回合并均值差与单侧 p。"""
    prepared = _prepared_groups(samples)
    if not prepared:
        return PermResult(0.0, 1.0, 0.0, n_perm, 0, 0)

    diff = _prepared_diff(prepared)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_perm, dtype=np.float64)
    hits = 0
    for repeat in range(n_perm):
        sum_t = 0.0
        sum_c = 0.0
        n_t = 0
        n_c = 0
        for outcomes, _treated, count in prepared:
            size = outcomes.size
            picked = rng.choice(size, size=count, replace=False)
            mask = np.zeros(size, dtype=bool)
            mask[picked] = True
            sum_t += float(outcomes[mask].sum())
            sum_c += float(outcomes[~mask].sum())
            n_t += count
            n_c += size - count
        value = sum_t / n_t - sum_c / n_c
        draws[repeat] = value
        if value >= diff - 1e-12:
            hits += 1
    sd = float(draws.std(ddof=1)) if n_perm > 1 else 0.0
    return PermResult(
        diff=diff,
        p_value=(1 + hits) / (1 + n_perm),
        sd=sd,
        n_perm=n_perm,
        n_treated=sum(count for _, _, count in prepared),
        n_control=sum(outcomes.size - count for outcomes, _, count in prepared),
    )


def block_bootstrap(
    samples: Sequence[Sample],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> BootResult:
    """按时间块重采样，返回合并均值差、单侧 p 与 95% CI。"""
    diff = _plain_diff(samples)
    blocks = _blocks(samples)
    if not blocks:
        return BootResult(diff, 1.0, diff, diff, n_boot)

    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    hits = 0
    for repeat in range(n_boot):
        sum_t = 0.0
        sum_c = 0.0
        n_t = 0
        n_c = 0
        for block_list in blocks:
            size = len(block_list)
            picked = rng.integers(0, size, size=size)
            for position in picked:
                block = block_list[int(position)]
                sum_t += block[0]
                n_t += block[1]
                sum_c += block[2]
                n_c += block[3]
        value = (sum_t / n_t - sum_c / n_c) if n_t and n_c else 0.0
        draws[repeat] = value
        if value <= 0.0:
            hits += 1
    low, high = np.quantile(draws, [0.025, 0.975])
    return BootResult(
        diff=diff,
        p_value=(1 + hits) / (1 + n_boot),
        low=float(low),
        high=float(high),
        n_boot=n_boot,
    )


def make_verdict(
    *,
    coverage: float,
    treated_n: int,
    control_n: int,
    diff: float,
    perm_p: float,
    boot_p: float,
    boot_high: float,
    interval_diffs: Mapping[str, float],
    positive_symbols: int,
) -> Verdict:
    """按预注册的 8 条检查给出三态结论。"""
    same_positive = all(value > 0.0 for value in interval_diffs.values())
    checks = (
        Criterion(
            "coverage>=80%", coverage >= _MIN_COVERAGE, f"{coverage:.1%}"
        ),
        Criterion(
            "n_treated>=500", treated_n >= _MIN_TREATED, f"n={treated_n}"
        ),
        Criterion(
            "n_control>=500", control_n >= _MIN_CONTROL, f"n={control_n}"
        ),
        Criterion("perm p<0.05", perm_p < 0.05, f"p={perm_p:.3f}"),
        Criterion("boot p<0.05", boot_p < 0.05, f"p={boot_p:.3f}"),
        Criterion("diff>=+0.10R", diff >= _SESOI, f"{diff:+.3f}"),
        Criterion(
            "interval both>0",
            same_positive,
            ", ".join(
                f"{key}{value:+.3f}"
                for key, value in sorted(interval_diffs.items())
            ),
        ),
        Criterion(
            "symbol breadth>=6",
            positive_symbols >= _MIN_POSITIVE_SYMBOLS,
            f"{positive_symbols}/8",
        ),
    )

    positive = [value for value in interval_diffs.values() if value > 0.0]
    negative = [value for value in interval_diffs.values() if value < 0.0]
    opposite = bool(positive) and bool(negative)
    if all(item.passed for item in checks):
        return Verdict(
            VerdictState.SUPPORTED,
            checks,
            "通过预注册 8 条检查；仍只是候选，不是 edge 证明。",
        )
    if opposite:
        return Verdict(
            VerdictState.INCONCLUSIVE,
            checks,
            "1h 与 4h 方向相反，合并估计无解释意义。",
        )
    if boot_high < _SESOI:
        return Verdict(
            VerdictState.NO_INCREMENT,
            checks,
            f"bootstrap 95% CI 上界 {boot_high:+.3f} < +0.10R，"
            "大于 SESOI 的增量被排除。",
        )
    return Verdict(
        VerdictState.INCONCLUSIVE,
        checks,
        "样本或效应量不足以支持或排除 +0.10R 的增量。",
    )


def evaluate() -> Report:
    """跑全部品种 × 周期，返回增量检验报告。"""
    samples: list[Sample] = []
    n_level_bos = 0
    for interval in _INTERVALS:
        plan = Plan(interval=interval)
        for symbol in _SYMBOLS:
            loaded = _load(symbol, interval)
            if loaded is None:
                continue
            frame, pivots = loaded
            rows, events = _build_samples(
                interval, symbol, frame, pivots, plan
            )
            samples.extend(rows)
            n_level_bos += events

    usable, coverage = usable_samples(samples)
    permutation = stratified_permutation(usable)
    bootstrap = block_bootstrap(usable)
    treated = [sample.r for sample in usable if sample.treated]
    control = [sample.r for sample in usable if not sample.treated]
    interval_rows = tuple(
        _series_row("interval", interval, [
            sample for sample in usable if sample.interval == interval
        ])
        for interval in _INTERVALS
    )
    symbol_rows = tuple(
        _series_row("symbol", symbol, [
            sample for sample in usable if sample.symbol == symbol
        ])
        for symbol in _SYMBOLS
    )
    year_rows = tuple(
        _series_row("year", str(year), [
            sample for sample in usable if sample.year == year
        ])
        for year in sorted({sample.year for sample in usable})
    )
    positive_symbols = sum(
        1
        for row in symbol_rows
        if row.treated_n >= _MIN_SYMBOL_N
        and row.control_n >= _MIN_SYMBOL_N
        and row.diff > 0.0
    )
    verdict = make_verdict(
        coverage=coverage,
        treated_n=len(treated),
        control_n=len(control),
        diff=permutation.diff,
        perm_p=permutation.p_value,
        boot_p=bootstrap.p_value,
        boot_high=bootstrap.high,
        interval_diffs={
            row.bucket: row.diff
            for row in interval_rows
            if row.treated_n and row.control_n
        },
        positive_symbols=positive_symbols,
    )
    return Report(
        n_level_bos=n_level_bos,
        n_usable=len(usable),
        coverage=coverage,
        treated_n=len(treated),
        control_n=len(control),
        treated_mean=float(np.mean(treated)) if treated else 0.0,
        control_mean=float(np.mean(control)) if control else 0.0,
        perm_p=permutation.p_value,
        perm_sd=permutation.sd,
        boot_p=bootstrap.p_value,
        boot_low=bootstrap.low,
        boot_high=bootstrap.high,
        interval_rows=interval_rows,
        symbol_rows=symbol_rows,
        year_rows=year_rows,
        verdict=verdict,
        generated_at=datetime.now(UTC).isoformat(),
    )


def render_markdown(report: Report) -> str:
    """把报告渲染成 Markdown。"""
    labels = {
        VerdictState.SUPPORTED: "支持的增量",
        VerdictState.NO_INCREMENT: "无可观测增量",
        VerdictState.INCONCLUSIVE: "不确定",
    }
    lines = [
        "# MSF 对 level BOS 的增量检验",
        "",
        "- 预注册：`.memory/36-preregistration-msf-incremental.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        (
            "- 基线：`structure_breakout.py` 的 level BOS；处理：同根同方向同 level"
            "（≤0.1 ATR）的 MSF trend 事件"
        ),
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp 往返",
        "- 推断：层内置换 5000 + 时间块 bootstrap 2000；SESOI +0.10R",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表",
        "",
        "| level BOS | 可用 | 覆盖 | treated n | control n | treated R | control R | diff | perm p | boot p | 95% CI |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        (
            f"| {report.n_level_bos} | {report.n_usable} | {report.coverage:.1%} | "
            f"{report.treated_n} | {report.control_n} | {report.treated_mean:+.3f} | "
            f"{report.control_mean:+.3f} | **{report.treated_mean - report.control_mean:+.3f}** | "
            f"{report.perm_p:.3f} | {report.boot_p:.3f} | "
            f"[{report.boot_low:+.3f},{report.boot_high:+.3f}] |"
        ),
        "",
        "## 主判据",
        "",
        "| 检查 | 结果 | 数值 |",
        "| --- | --- | --- |",
    ]
    for item in report.verdict.checks:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | {item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**结论：{labels[report.verdict.state]}**",
            "",
            f"{report.verdict.note}",
            "",
            "## 分周期",
            "",
            "| 周期 | treated n | control n | treated R | control R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.interval_rows:
        lines.append(
            f"| {row.bucket} | {row.treated_n} | {row.control_n} | "
            f"{row.treated_mean:+.3f} | {row.control_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 品种 | treated n | control n | treated R | control R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.treated_n} | {row.control_n} | "
            f"{row.treated_mean:+.3f} | {row.control_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 年 | treated n | control n | treated R | control R | diff |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.treated_n} | {row.control_n} | "
            f"{row.treated_mean:+.3f} | {row.control_mean:+.3f} | "
            f"{row.diff:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- 这是条件选择检验，不是策略回测；处理不是随机分配，p 值不是因果证明。",
            "- p ≥ 0.05 只能说明没检测到较大增量，不能说明结构没有增量。",
            "- 两个周期方向相反时，合并估计无解释意义。",
            "- spot、8 个存活品种、无资金费；结论不外推到永续或其他市场。",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = evaluate()
    path = _write(report)
    print(f"written: {path}")
    print(
        f"level BOS {report.n_level_bos} usable {report.n_usable} "
        f"coverage {report.coverage:.1%}"
    )
    print(
        f"treated {report.treated_n} {report.treated_mean:+.3f} | "
        f"control {report.control_n} {report.control_mean:+.3f} | "
        f"diff {report.treated_mean - report.control_mean:+.3f}"
    )
    print(
        f"perm p={report.perm_p:.4f} boot p={report.boot_p:.4f} "
        f"CI [{report.boot_low:+.3f},{report.boot_high:+.3f}]"
    )
    print("verdict:", report.verdict.state.value)
    for item in report.verdict.checks:
        print(f"  {'PASS' if item.passed else 'FAIL'} {item.name}: {item.detail}")


def _build_samples(
    interval: str,
    symbol: str,
    frame: Frame,
    pivots: tuple[ZigzagPivot, ...],
    plan: Plan,
) -> tuple[list[Sample], int]:
    level_events = [
        event
        for event in detect_structure_breaks(pivots, frame.close, frame.atr)
        if event.kind is StructureEventKind.BOS
    ]
    msf_levels: dict[tuple[int, int], list[float]] = defaultdict(list)
    for event in detect_structure_breakouts(
        build_structures(pivots, frame.atr), frame.close, frame.atr
    ):
        if _is_msf_trend(event):
            msf_levels[(event.index, event.direction)].append(
                event.level_price
            )

    samples: list[Sample] = []
    for event in level_events:
        value = simulate_plan(frame, event.index, event.direction, plan)
        if value is None:
            continue
        stamp = int(frame.times[event.index])
        samples.append(
            Sample(
                interval=interval,
                symbol=symbol,
                year=datetime.fromtimestamp(stamp, UTC).year,
                direction=event.direction,
                break_bucket=bucket_break_strength(
                    event.break_distance_atr
                ),
                time=stamp,
                treated=is_treated(
                    event.index,
                    event.direction,
                    event.level_price,
                    float(frame.atr[event.index]),
                    msf_levels,
                ),
                r=value,
            )
        )
    return samples, len(level_events)


def _is_msf_trend(event: StructureBreak) -> bool:
    bias = event.structure.bias
    return bias != 0 and event.direction == bias


def _prepared_groups(
    samples: Sequence[Sample],
) -> list[tuple[NDArray[np.float64], NDArray[np.bool_], int]]:
    grouped: dict[tuple[str, str, int, int, str], list[Sample]] = {}
    for sample in samples:
        grouped.setdefault(sample.stratum, []).append(sample)
    prepared: list[tuple[NDArray[np.float64], NDArray[np.bool_], int]] = []
    for group in grouped.values():
        outcomes = np.asarray([sample.r for sample in group], dtype=np.float64)
        treated = np.asarray(
            [sample.treated for sample in group], dtype=np.bool_
        )
        count = int(treated.sum())
        if 0 < count < len(group):
            prepared.append((outcomes, treated, count))
    return prepared


def _prepared_diff(
    prepared: Sequence[tuple[NDArray[np.float64], NDArray[np.bool_], int]],
) -> float:
    sum_t = 0.0
    sum_c = 0.0
    n_t = 0
    n_c = 0
    for outcomes, treated, count in prepared:
        sum_t += float(outcomes[treated].sum())
        sum_c += float(outcomes[~treated].sum())
        n_t += count
        n_c += outcomes.size - count
    if n_t == 0 or n_c == 0:
        return 0.0
    return sum_t / n_t - sum_c / n_c


def _plain_diff(samples: Sequence[Sample]) -> float:
    treated = [sample.r for sample in samples if sample.treated]
    control = [sample.r for sample in samples if not sample.treated]
    if not treated or not control:
        return 0.0
    return float(np.mean(treated)) - float(np.mean(control))


def _blocks(
    samples: Sequence[Sample],
) -> list[list[tuple[float, int, float, int]]]:
    grouped: dict[str, dict[int, list[Sample]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for sample in samples:
        grouped[sample.interval][block_index(sample)].append(sample)
    blocks: list[list[tuple[float, int, float, int]]] = []
    for interval in _INTERVALS:
        block_map = grouped.get(interval)
        if not block_map:
            continue
        rows: list[tuple[float, int, float, int]] = []
        for group in block_map.values():
            sum_t = 0.0
            n_t = 0
            sum_c = 0.0
            n_c = 0
            for sample in group:
                if sample.treated:
                    sum_t += sample.r
                    n_t += 1
                else:
                    sum_c += sample.r
                    n_c += 1
            rows.append((sum_t, n_t, sum_c, n_c))
        blocks.append(rows)
    return blocks


def _series_row(
    dimension: str,
    bucket: str,
    samples: Sequence[Sample],
) -> SeriesRow:
    treated = [sample.r for sample in samples if sample.treated]
    control = [sample.r for sample in samples if not sample.treated]
    treated_mean = float(np.mean(treated)) if treated else 0.0
    control_mean = float(np.mean(control)) if control else 0.0
    return SeriesRow(
        dimension=dimension,
        bucket=bucket,
        treated_n=len(treated),
        control_n=len(control),
        treated_mean=treated_mean,
        control_mean=control_mean,
        diff=treated_mean - control_mean,
    )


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


def _write(report: Report) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "preregistration": (
                    ".memory/36-preregistration-msf-incremental.md"
                ),
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "n_level_bos": report.n_level_bos,
                "n_usable": report.n_usable,
                "coverage": report.coverage,
                "treated": {
                    "n": report.treated_n,
                    "mean": report.treated_mean,
                },
                "control": {
                    "n": report.control_n,
                    "mean": report.control_mean,
                },
                "perm": {
                    "p": report.perm_p,
                    "sd": report.perm_sd,
                },
                "boot": {
                    "p": report.boot_p,
                    "ci": [report.boot_low, report.boot_high],
                },
                "intervals": [
                    {
                        "interval": row.bucket,
                        "treated_n": row.treated_n,
                        "control_n": row.control_n,
                        "treated_mean": row.treated_mean,
                        "control_mean": row.control_mean,
                        "diff": row.diff,
                    }
                    for row in report.interval_rows
                ],
                "symbols": [
                    {
                        "symbol": row.bucket,
                        "treated_n": row.treated_n,
                        "control_n": row.control_n,
                        "treated_mean": row.treated_mean,
                        "control_mean": row.control_mean,
                        "diff": row.diff,
                    }
                    for row in report.symbol_rows
                ],
                "years": [
                    {
                        "year": row.bucket,
                        "treated_n": row.treated_n,
                        "control_n": row.control_n,
                        "treated_mean": row.treated_mean,
                        "control_mean": row.control_mean,
                        "diff": row.diff,
                    }
                    for row in report.year_rows
                ],
                "verdict": {
                    "state": report.verdict.state.value,
                    "note": report.verdict.note,
                    "checks": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.verdict.checks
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
