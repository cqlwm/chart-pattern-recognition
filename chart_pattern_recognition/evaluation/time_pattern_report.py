"""短时段规律报告：同品种同时段基线、前向台账、每日候选板与门禁。

口径见 `.memory/29-preregistration-transient-time-patterns.md`：

- 候选 = 北京时间小时桶 + 过去 5 天至少 4 天同向 + 方向均值 ≥ 2 倍往返成本。
- 入场 = 桶开盘，出场 = 桶收盘；净收益扣 14bp；`net > 0` 才算命中。
- 基线 = 同品种 × 同时段全样本无条件均值；事件 lift 与同时段基线比较。
- 所有候选写入 append-only JSONL；回填只是诊断，冻结后的逐日前向台账才是证据。
- 不调参、不写 evidence、不接实盘。

输出：

- 台账：`.data/transient-patterns/{market}_{interval}_ledger.jsonl`
- 报告：`.data/transient-patterns/{market}_{interval}_REPORT.md/.json`
- 候选板：`.data/transient-patterns/{market}_{interval}_board_{date}.md`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ..analysis.time_patterns import (
    DEFAULT_TIME_PATTERN_SPEC,
    SettlementStatus,
    TimeBucket,
    TimePatternCandidate,
    TimePatternSpec,
    build_buckets,
    generate_candidates,
    settle_candidate,
    settle_candidates,
)
from ..instruments import Market
from .corpus import market_path
from .stats import StatsConfig, summarize

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/transient-patterns")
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
_REQUIRED_COLUMNS = ("time", "open", "close")
# 预注册冻结日 2026-12-04；之后写入的候选才属于前向样本。
FORWARD_START = date(2026, 12, 5)


class SampleStatus(StrEnum):
    """台账投影状态。"""

    PENDING = "pending"
    SETTLED = "settled"
    MISSING = "missing"


class PatternLifecycle(StrEnum):
    """单个品种 × 小时 × 方向的淘汰状态。"""

    NEW = "new"
    WATCH = "watch"
    ACTIVE = "active"
    KILLED = "killed"


@dataclass(frozen=True, slots=True)
class PatternSample:
    """台账投影后的一行：候选 + 状态 + 结算。"""

    candidate_id: str
    candidate: TimePatternCandidate
    status: SampleStatus
    gross_return: float | None
    net_return: float | None
    hit: bool | None


@dataclass(frozen=True, slots=True)
class Baseline:
    """同品种同时段无条件基线。"""

    symbol: str
    beijing_hour: int
    n: int
    mean_return: float
    long_hit: float
    short_hit: float
    long_net_hit: float
    short_net_hit: float


@dataclass(frozen=True, slots=True)
class GateResult:
    """一条回填门禁。"""

    name: str
    passed: bool
    actual: str
    requirement: str


@dataclass(frozen=True, slots=True)
class OverallSummary:
    """全样本汇总。"""

    n: int
    missing: int
    pending: int
    days: int
    direction_hit: float | None
    direction_ci: tuple[float, float] | None
    net_hit: float | None
    net_ci: tuple[float, float] | None
    mean_gross: float | None
    mean_net: float | None
    median_net: float | None
    daily_ci: tuple[float, float] | None
    day_win_rate: float | None
    baseline_net: float | None
    baseline_hit: float | None
    lift: float | None
    positive_symbols: int
    eligible_symbols: int
    positive_hours: int
    eligible_hours: int
    gates: tuple[GateResult, ...]
    verdict: str


@dataclass(frozen=True, slots=True)
class HourSummary:
    """一个北京时间小时的汇总。"""

    beijing_hour: int
    n: int
    direction_hit: float | None
    net_hit: float | None
    mean_net: float | None
    baseline_net: float | None
    lift: float | None
    symbols: int


@dataclass(frozen=True, slots=True)
class SymbolSummary:
    """一个品种的汇总。"""

    symbol: str
    n: int
    direction_hit: float | None
    net_hit: float | None
    mean_net: float | None
    baseline_net: float | None
    lift: float | None


@dataclass(frozen=True, slots=True)
class DirectionSummary:
    """多 / 空方向的汇总。"""

    direction: int
    n: int
    direction_hit: float | None
    net_hit: float | None
    mean_net: float | None
    baseline_net: float | None
    lift: float | None


@dataclass(frozen=True, slots=True)
class AgeSummary:
    """一个候选年龄桶的汇总。"""

    label: str
    n: int
    direction_hit: float | None
    net_hit: float | None
    mean_net: float | None


@dataclass(frozen=True, slots=True)
class TimePatternReport:
    """一份短时段规律报告。"""

    overall: OverallSummary
    by_hour: tuple[HourSummary, ...]
    by_symbol: tuple[SymbolSummary, ...]
    by_direction: tuple[DirectionSummary, ...]
    by_age: tuple[AgeSummary, ...]
    lifecycle: dict[str, int]


@dataclass(frozen=True, slots=True)
class SymbolCoverage:
    """一个品种的数据覆盖。"""

    symbol: str
    rows: int
    first_date: date | None
    last_date: date | None
    buckets: int
    candidates: int
    settled: int


@dataclass(frozen=True, slots=True)
class _SettledRow:
    """已结算样本的窄化视图。"""

    sample: PatternSample
    gross: float
    net: float
    hit: bool


def spec_hash(
    spec: TimePatternSpec = DEFAULT_TIME_PATTERN_SPEC,
    market: str = "usdm",
    interval: str = "1h",
) -> str:
    """冻结规则指纹；与预注册文档一致。"""
    payload = {
        "version": spec.version,
        "market": market,
        "interval": interval,
        "timezone": "Asia/Shanghai",
        "offset_hours": spec.timezone_offset_hours,
        "buckets": spec.buckets_per_day,
        "lookback_days": spec.lookback_days,
        "min_same_days": spec.min_same_days,
        "min_edge_multiple": spec.min_edge_multiple,
        "fee": spec.fee,
        "slippage": spec.slippage,
        "entry_exit": "bucket_open_close",
        "baseline": "same_symbol_hour_unconditional",
        "age": "consecutive_same_direction",
        "kill": "last10_mean_negative_or_last3_negative_or_n20_hit_lt_50",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


def ledger_path(
    data_dir: Path,
    market: str,
    interval: str,
) -> Path:
    """台账唯一路径。"""
    return data_dir / "transient-patterns" / f"{market}_{interval}_ledger.jsonl"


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
    spec: TimePatternSpec,
    *,
    market: str = "usdm",
) -> tuple[list[TimeBucket], list[PatternSample]]:
    """扫描一个品种的桶、候选与结算，返回完整历史结果。"""
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    buckets = build_buckets(
        symbol,
        bars["time"].to_numpy(dtype=np.int64),
        bars["open"].to_numpy(dtype=np.float64),
        bars["close"].to_numpy(dtype=np.float64),
        spec,
    )
    candidates = generate_candidates(buckets, spec)
    settled = settle_candidates(candidates, buckets)
    samples = [
        PatternSample(
            candidate_id=f"{market}:{item.candidate.key}",
            candidate=item.candidate,
            status=(
                SampleStatus.SETTLED
                if item.settlement.status is SettlementStatus.SETTLED
                else SampleStatus.MISSING
            ),
            gross_return=item.settlement.gross_return,
            net_return=item.settlement.net_return,
            hit=item.settlement.hit,
        )
        for item in settled
    ]
    return buckets, samples


def build_baselines(
    buckets: Sequence[TimeBucket],
    spec: TimePatternSpec,
) -> dict[tuple[str, int], Baseline]:
    """按品种 × 北京时间小时计算无条件基线。"""
    groups: dict[tuple[str, int], list[TimeBucket]] = {}
    for bucket in buckets:
        groups.setdefault(
            (bucket.symbol, bucket.beijing_hour), []
        ).append(bucket)
    cost = spec.round_trip_cost
    baselines: dict[tuple[str, int], Baseline] = {}
    for key, items in groups.items():
        count = len(items)
        if count == 0:
            continue
        baselines[key] = Baseline(
            symbol=key[0],
            beijing_hour=key[1],
            n=count,
            mean_return=sum(item.bucket_return for item in items) / count,
            long_hit=sum(
                1 for item in items if item.bucket_return > 0.0
            )
            / count,
            short_hit=sum(
                1 for item in items if item.bucket_return < 0.0
            )
            / count,
            long_net_hit=sum(
                1 for item in items if item.bucket_return > cost
            )
            / count,
            short_net_hit=sum(
                1 for item in items if -item.bucket_return > cost
            )
            / count,
        )
    return baselines


def candidate_status(
    history: Sequence[PatternSample],
) -> PatternLifecycle:
    """按最近 10 / 3 笔与净命中率判定淘汰状态。"""
    settled = [
        item
        for item in history
        if item.status is SampleStatus.SETTLED
        and item.net_return is not None
    ]
    settled.sort(key=lambda item: item.candidate.entry_time)
    count = len(settled)
    if count == 0:
        return PatternLifecycle.NEW
    nets = [item.net_return for item in settled if item.net_return is not None]
    last_ten = nets[-10:]
    if len(last_ten) >= 10 and statistics.mean(last_ten) < 0.0:
        return PatternLifecycle.KILLED
    last_three = nets[-3:]
    if len(last_three) >= 3 and all(value < 0.0 for value in last_three):
        return PatternLifecycle.KILLED
    if count >= 20:
        hits = [
            1 for item in settled if item.hit is True
        ]
        if len(hits) / count < 0.5:
            return PatternLifecycle.KILLED
    if count < 10:
        return PatternLifecycle.WATCH
    return PatternLifecycle.ACTIVE


def aggregate_samples(
    samples: Sequence[PatternSample],
    baselines: dict[tuple[str, int], Baseline],
    spec: TimePatternSpec,
    *,
    expected_symbols: int = 8,
    min_symbol_n: int = 30,
    min_hour_n: int = 30,
) -> TimePatternReport:
    """按总体、小时、品种、方向与年龄聚合。"""
    rows = _settled_rows(samples)
    nets = [row.net for row in rows]
    grosses = [row.gross for row in rows]
    hits = [row.hit for row in rows]
    count = len(rows)
    days = len({row.sample.candidate.bucket_date for row in rows})

    mean_net = statistics.mean(nets) if nets else None
    mean_gross = statistics.mean(grosses) if grosses else None
    median_net = statistics.median(nets) if nets else None
    direction_hit = (
        sum(1 for value in grosses if value > 0.0) / count
        if count
        else None
    )
    net_hit = sum(1 for value in hits if value) / count if count else None
    direction_ci = wilson_interval(
        sum(1 for value in grosses if value > 0.0), count
    )
    net_ci = wilson_interval(sum(1 for value in hits if value), count)

    daily_ci: tuple[float, float] | None = None
    day_win_rate: float | None = None
    daily_groups: dict[date, list[float]] = {}
    for row in rows:
        daily_groups.setdefault(
            row.sample.candidate.bucket_date, []
        ).append(row.net)
    if daily_groups:
        daily_means = [
            statistics.mean(values) for values in daily_groups.values()
        ]
        distribution = summarize(
            daily_means,
            StatsConfig(block_size=3, n_boot=2_000, seed=0),
        )
        daily_ci = (distribution.ci_low, distribution.ci_high)
        day_win_rate = distribution.win_rate

    baseline_nets: list[float] = []
    baseline_hits: list[float] = []
    for row in rows:
        metrics = _baseline_metrics(row.sample, baselines, spec)
        if metrics is not None:
            baseline_nets.append(metrics[0])
            baseline_hits.append(metrics[1])
    baseline_net = (
        statistics.mean(baseline_nets) if baseline_nets else None
    )
    baseline_hit = (
        statistics.mean(baseline_hits) if baseline_hits else None
    )
    lift = (
        None
        if mean_net is None or baseline_net is None
        else mean_net - baseline_net
    )

    symbol_groups: dict[str, list[_SettledRow]] = {}
    for row in rows:
        symbol_groups.setdefault(
            row.sample.candidate.symbol, []
        ).append(row)
    eligible_symbols = sum(
        1
        for group in symbol_groups.values()
        if len(group) >= min_symbol_n
    )
    positive_symbols = sum(
        1
        for group in symbol_groups.values()
        if len(group) >= min_symbol_n
        and statistics.mean(row.net for row in group) > 0.0
    )

    hour_groups: dict[int, list[_SettledRow]] = {}
    for row in rows:
        hour_groups.setdefault(
            row.sample.candidate.beijing_hour, []
        ).append(row)
    eligible_hours = sum(
        1 for group in hour_groups.values() if len(group) >= min_hour_n
    )
    positive_hours = sum(
        1
        for group in hour_groups.values()
        if len(group) >= min_hour_n
        and statistics.mean(row.net for row in group) > 0.0
    )

    gates = (
        GateResult(
            name="样本量",
            passed=count >= 500,
            actual=str(count),
            requirement="≥500",
        ),
        GateResult(
            name="覆盖日期",
            passed=days >= 100,
            actual=str(days),
            requirement="≥100",
        ),
        GateResult(
            name="净均值",
            passed=mean_net is not None and mean_net > 0.0,
            actual=_pct(mean_net),
            requirement=">0",
        ),
        GateResult(
            name="日级 CI 下界",
            passed=daily_ci is not None and daily_ci[0] > 0.0,
            actual=_pct(None if daily_ci is None else daily_ci[0]),
            requirement=">0",
        ),
        GateResult(
            name="品种广度",
            passed=positive_symbols >= 5,
            actual=f"{positive_symbols}/{expected_symbols}",
            requirement="≥5 个为正",
        ),
        GateResult(
            name="基线 lift",
            passed=lift is not None and lift > 0.0,
            actual=_signed(lift),
            requirement=">0",
        ),
    )
    verdict = (
        "BACKFILL_PASS"
        if all(item.passed for item in gates)
        else "NO_EDGE"
    )

    overall = OverallSummary(
        n=count,
        missing=sum(
            1 for item in samples if item.status is SampleStatus.MISSING
        ),
        pending=sum(
            1 for item in samples if item.status is SampleStatus.PENDING
        ),
        days=days,
        direction_hit=direction_hit,
        direction_ci=direction_ci,
        net_hit=net_hit,
        net_ci=net_ci,
        mean_gross=mean_gross,
        mean_net=mean_net,
        median_net=median_net,
        daily_ci=daily_ci,
        day_win_rate=day_win_rate,
        baseline_net=baseline_net,
        baseline_hit=baseline_hit,
        lift=lift,
        positive_symbols=positive_symbols,
        eligible_symbols=eligible_symbols,
        positive_hours=positive_hours,
        eligible_hours=eligible_hours,
        gates=gates,
        verdict=verdict,
    )

    by_hour = tuple(
        _hour_summary(hour, hour_groups.get(hour, []), baselines, spec)
        for hour in range(24)
    )
    by_symbol = tuple(
        _symbol_summary(symbol, group, baselines, spec)
        for symbol, group in sorted(symbol_groups.items())
    )
    by_direction = tuple(
        _direction_summary(
            direction,
            [
                row
                for row in rows
                if row.sample.candidate.direction == direction
            ],
            baselines,
            spec,
        )
        for direction in (1, -1)
        if any(
            row.sample.candidate.direction == direction for row in rows
        )
    )
    by_age = tuple(
        _age_summary(label, selected)
        for label, selected in _age_groups(rows)
        if selected
    )

    pattern_groups: dict[
        tuple[str, int, int], list[PatternSample]
    ] = {}
    for item in samples:
        if item.status is not SampleStatus.SETTLED:
            continue
        key = (
            item.candidate.symbol,
            item.candidate.beijing_hour,
            item.candidate.direction,
        )
        pattern_groups.setdefault(key, []).append(item)
    lifecycle = {
        "new": 0,
        "watch": 0,
        "active": 0,
        "killed": 0,
    }
    for history in pattern_groups.values():
        lifecycle[candidate_status(history).value] += 1

    return TimePatternReport(
        overall=overall,
        by_hour=by_hour,
        by_symbol=by_symbol,
        by_direction=by_direction,
        by_age=by_age,
        lifecycle=lifecycle,
    )


def render_markdown(
    report: TimePatternReport,
    *,
    market: str,
    interval: str,
    generated_at: str,
    spec: TimePatternSpec,
    fingerprint: str,
    data_start: date | None = None,
    data_end: date | None = None,
    coverage: Sequence[SymbolCoverage] = (),
) -> str:
    """渲染回填诊断报告。"""
    market_label = "USDT 永续" if market == "usdm" else "现货"
    overall = report.overall
    lines = [
        f"# 短时段规律统计（{market_label} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则指纹：`{fingerprint}`",
        f"- 样本窗口：{data_start or '—'} → {data_end or '—'}",
        f"- 回看：{spec.lookback_days} 天，至少 {spec.min_same_days} 天同向",
        (
            f"- 方向均值门槛：{spec.min_edge_multiple:.1f} × 往返成本"
            f"（{spec.min_directional_mean:.2%}）"
        ),
        f"- 往返成本：{spec.round_trip_cost:.2%}",
        "",
        "## 总体",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        (
            f"| 已结算 / 缺失 / 待结算 | {overall.n} / {overall.missing} / "
            f"{overall.pending} |"
        ),
        f"| 覆盖日期 | {overall.days} |",
        (
            f"| 方向命中 | {_pct(overall.direction_hit)} "
            f"{_ci(overall.direction_ci)} |"
        ),
        f"| 净命中 | {_pct(overall.net_hit)} {_ci(overall.net_ci)} |",
        (
            f"| 毛均值 / 净均值 | {_signed(overall.mean_gross)} / "
            f"{_signed(overall.mean_net)} |"
        ),
        f"| 中位净收益 | {_signed(overall.median_net)} |",
        f"| 日级 3 天 block 95% CI | {_ci(overall.daily_ci)} |",
        f"| 日胜率 | {_pct(overall.day_win_rate)} |",
        f"| 同时段基线净均值 | {_signed(overall.baseline_net)} |",
        f"| 净 lift | {_signed(overall.lift)} |",
        (
            f"| 品种广度 | {overall.positive_symbols} 正 / "
            f"{overall.eligible_symbols} 可比较 |"
        ),
        (
            f"| 小时广度 | {overall.positive_hours} 正 / "
            f"{overall.eligible_hours} 可比较 |"
        ),
        f"| 结论 | **{overall.verdict}** |",
        "",
        "## 判定门槛",
        "",
        "| 门槛 | 实际 | 要求 | 结果 |",
        "| --- | --- | --- | --- |",
    ]
    for gate in overall.gates:
        lines.append(
            f"| {gate.name} | {gate.actual} | {gate.requirement} | "
            f"{'PASS' if gate.passed else 'FAIL'} |"
        )

    lines.extend(
        [
            "",
            "## 按小时",
            "",
            "| 北京小时 | n | 方向命中 | 净命中 | 净均值 | 基线净均值 | lift | 品种数 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in report.by_hour:
        lines.append(
            f"| {item.beijing_hour:02d} | {item.n} | "
            f"{_pct(item.direction_hit)} | {_pct(item.net_hit)} | "
            f"{_signed(item.mean_net)} | {_signed(item.baseline_net)} | "
            f"{_signed(item.lift)} | {item.symbols} |"
        )

    lines.extend(
        [
            "",
            "## 按品种",
            "",
            "| 品种 | n | 方向命中 | 净命中 | 净均值 | 基线净均值 | lift |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in report.by_symbol:
        lines.append(
            f"| {item.symbol} | {item.n} | {_pct(item.direction_hit)} | "
            f"{_pct(item.net_hit)} | {_signed(item.mean_net)} | "
            f"{_signed(item.baseline_net)} | {_signed(item.lift)} |"
        )

    lines.extend(
        [
            "",
            "## 按方向",
            "",
            "| 方向 | n | 方向命中 | 净命中 | 净均值 | 基线净均值 | lift |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in report.by_direction:
        lines.append(
            f"| {'多' if item.direction == 1 else '空'} | {item.n} | "
            f"{_pct(item.direction_hit)} | {_pct(item.net_hit)} | "
            f"{_signed(item.mean_net)} | {_signed(item.baseline_net)} | "
            f"{_signed(item.lift)} |"
        )

    lines.extend(
        [
            "",
            "## 年龄衰减",
            "",
            "| 年龄 | n | 方向命中 | 净命中 | 净均值 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for item in report.by_age:
        lines.append(
            f"| {item.label} | {item.n} | {_pct(item.direction_hit)} | "
            f"{_pct(item.net_hit)} | {_signed(item.mean_net)} |"
        )

    lines.extend(
        [
            "",
            "## 淘汰状态",
            "",
            f"- new：{report.lifecycle.get('new', 0)}",
            f"- watch：{report.lifecycle.get('watch', 0)}",
            f"- active：{report.lifecycle.get('active', 0)}",
            f"- killed：{report.lifecycle.get('killed', 0)}",
        ]
    )

    if coverage:
        lines.extend(
            [
                "",
                "## 数据覆盖",
                "",
                "| 品种 | 根数 | 首日 | 末日 | 桶数 | 样本 | 已结算 |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in coverage:
            lines.append(
                f"| {item.symbol} | {item.rows} | {item.first_date or '—'} | "
                f"{item.last_date or '—'} | {item.buckets} | "
                f"{item.candidates} | {item.settled} |"
            )

    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- 候选只使用过去 5 个完整北京日；候选生成时点是当日 00:00 北京时间。",
            "- 净收益已扣往返 14bp；`net > 0` 才算命中，方向命中与净命中分开看。",
            (
                "- 基线 = 同品种同时段全样本无条件均值 − 14bp；"
                "lift 为事件净均值减基线净均值。"
            ),
            "- 回填结果只作诊断，不是前向证据；只有冻结后逐日写入的台账才计入证据。",
            (
                "- 若门禁未通过，该版本无 edge；不得通过调整 K、同向天数、成本倍数"
                "或时段来救活，必须新建版本并重新预注册。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def render_board(
    candidates: Sequence[TimePatternCandidate],
    samples: Sequence[PatternSample],
    report: TimePatternReport,
    *,
    board_date: date,
    market: str,
    interval: str,
    spec: TimePatternSpec,
    fingerprint: str,
) -> str:
    """渲染次日候选板。"""
    market_label = "USDT 永续" if market == "usdm" else "现货"
    lines = [
        f"# 短时段规律每日候选板（{market_label} {interval}）",
        "",
        f"- 北京日期：{board_date.isoformat()}",
        f"- 规则指纹：`{fingerprint}`",
        (
            f"- 回看 / 同向门槛：{spec.lookback_days} 天 / "
            f"{spec.min_same_days} 天"
        ),
        f"- 方向均值门槛：{spec.min_directional_mean:.2%}",
        "",
    ]
    if report.overall.verdict != "BACKFILL_PASS":
        lines.append(
            "> 前向台账尚未通过门禁，今日候选仅记录，不建议交易。"
        )
    else:
        lines.append(
            "> 前向台账通过回填门禁；仍只允许 paper，不接实盘。"
        )
    lines.extend(
        [
            "",
            (
                "| 品种 | 北京小时 | 方向 | 5日同向 | 5日均值 | 方向均值 | "
                "年龄 | 历史 n | 净命中 | 净均值 | 状态 |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if not candidates:
        lines.append(
            "| — | — | — | — | — | — | — | — | — | — | 无候选 |"
        )
    for candidate in candidates:
        history = [
            item
            for item in samples
            if item.status is SampleStatus.SETTLED
            and item.candidate.symbol == candidate.symbol
            and item.candidate.beijing_hour == candidate.beijing_hour
            and item.candidate.direction == candidate.direction
        ]
        status = candidate_status(history)
        nets = [
            item.net_return
            for item in history
            if item.net_return is not None
        ]
        hits = [item.hit for item in history if item.hit is not None]
        net_hit = (
            sum(1 for value in hits if value) / len(hits)
            if hits
            else None
        )
        mean_net = statistics.mean(nets) if nets else None
        lines.append(
            f"| {candidate.symbol} | {candidate.beijing_hour:02d} | "
            f"{'多' if candidate.direction == 1 else '空'} | "
            f"{candidate.up_days} 上 / {candidate.down_days} 下 | "
            f"{_signed(candidate.mean_return)} | "
            f"{_signed(candidate.directional_mean)} | "
            f"{candidate.age_days} | {len(history)} | "
            f"{_pct(net_hit)} | {_signed(mean_net)} | {status.value} |"
        )
    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 候选只在北京时间该小时生效；入场 = 桶开盘，出场 = 桶收盘。",
            "- 所有候选都会写入台账；`new/watch/active/killed` 由历史前向样本决定。",
            (
                "- 状态规则：最近 10 笔净均值 < 0、最近 3 笔全亏、"
                "或 n≥20 且净命中 <50% → killed；n<10 → watch。"
            ),
            "- 本板只做 paper 记录，不构成交易建议。",
        ]
    )
    return "\n".join(lines) + "\n"


def candidate_event(
    market: str,
    interval: str,
    candidate: TimePatternCandidate,
    spec: TimePatternSpec,
    fingerprint: str,
) -> dict[str, object]:
    """候选事件；写入台账时状态为 pending。"""
    return {
        "event": "candidate",
        **_candidate_payload(candidate),
        "candidate_id": f"{market}:{candidate.key}",
        "market": market,
        "interval": interval,
        "status": SampleStatus.PENDING.value,
        "spec_version": spec.version,
        "spec_hash": fingerprint,
        "gross_return": None,
        "net_return": None,
        "hit": None,
    }


def settled_event(
    market: str,
    interval: str,
    sample: PatternSample,
    spec: TimePatternSpec,
    fingerprint: str,
) -> dict[str, object]:
    """结算事件；包含完整候选字段，便于单独回放。"""
    return {
        "event": "settled",
        **_candidate_payload(sample.candidate),
        "candidate_id": f"{market}:{sample.candidate.key}",
        "market": market,
        "interval": interval,
        "status": sample.status.value,
        "spec_version": spec.version,
        "spec_hash": fingerprint,
        "gross_return": sample.gross_return,
        "net_return": sample.net_return,
        "hit": sample.hit,
    }


def append_events(
    path: Path,
    events: Sequence[dict[str, object]],
) -> None:
    """追加写入 JSONL；不去重，调用方负责 candidate_id 幂等。"""
    if not events:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(
                json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
            )


def load_samples(path: Path) -> list[PatternSample]:
    """读取台账并按 candidate_id 投影最后一条事件。"""
    if not path.exists():
        return []
    projected: dict[str, PatternSample] = {}
    with path.open(encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                raise TypeError("台账行必须是 JSON 对象")
            payload = cast(dict[str, object], parsed)
            event = _str_field(payload, "event")
            if event not in ("candidate", "settled"):
                raise ValueError(f"未知台账事件：{event}")
            candidate = TimePatternCandidate(
                symbol=_str_field(payload, "symbol"),
                bucket_date=date.fromisoformat(
                    _str_field(payload, "bucket_date")
                ),
                beijing_hour=_int_field(payload, "beijing_hour"),
                entry_time=_int_field(payload, "entry_time"),
                exit_time=_int_field(payload, "exit_time"),
                direction=_int_field(payload, "direction"),
                up_days=_int_field(payload, "up_days"),
                down_days=_int_field(payload, "down_days"),
                mean_return=_float_field(payload, "mean_return"),
                directional_mean=_float_field(
                    payload, "directional_mean"
                ),
                age_days=_int_field(payload, "age_days"),
                cost=_float_field(payload, "cost"),
            )
            candidate_id = _str_field(payload, "candidate_id")
            if event == "candidate":
                status = SampleStatus.PENDING
            else:
                status = SampleStatus(_str_field(payload, "status"))
            projected[candidate_id] = PatternSample(
                candidate_id=candidate_id,
                candidate=candidate,
                status=status,
                gross_return=_optional_float_field(
                    payload, "gross_return"
                ),
                net_return=_optional_float_field(
                    payload, "net_return"
                ),
                hit=_optional_bool_field(payload, "hit"),
            )
    return sorted(
        projected.values(),
        key=lambda item: (
            item.candidate.entry_time,
            item.candidate_id,
        ),
    )


def next_beijing_date(now: datetime) -> date:
    """当前时刻之后的下一个北京日历日。"""
    beijing = now.astimezone(UTC) + timedelta(hours=8)
    return beijing.date() + timedelta(days=1)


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


def _settled_rows(samples: Sequence[PatternSample]) -> list[_SettledRow]:
    rows: list[_SettledRow] = []
    for sample in samples:
        if (
            sample.status is SampleStatus.SETTLED
            and sample.gross_return is not None
            and sample.net_return is not None
            and sample.hit is not None
        ):
            rows.append(
                _SettledRow(
                    sample=sample,
                    gross=sample.gross_return,
                    net=sample.net_return,
                    hit=sample.hit,
                )
            )
    return rows


def _baseline_metrics(
    sample: PatternSample,
    baselines: dict[tuple[str, int], Baseline],
    spec: TimePatternSpec,
) -> tuple[float, float, float] | None:
    baseline = baselines.get(
        (sample.candidate.symbol, sample.candidate.beijing_hour)
    )
    if baseline is None:
        return None
    direction = sample.candidate.direction
    net = direction * baseline.mean_return - spec.round_trip_cost
    hit = baseline.long_hit if direction == 1 else baseline.short_hit
    net_hit = (
        baseline.long_net_hit
        if direction == 1
        else baseline.short_net_hit
    )
    return (net, hit, net_hit)


def _hour_summary(
    hour: int,
    rows: Sequence[_SettledRow],
    baselines: dict[tuple[str, int], Baseline],
    spec: TimePatternSpec,
) -> HourSummary:
    if not rows:
        return HourSummary(hour, 0, None, None, None, None, None, 0)
    nets = [row.net for row in rows]
    grosses = [row.gross for row in rows]
    hits = [row.hit for row in rows]
    baseline_values = [
        metrics[0]
        for row in rows
        if (
            metrics := _baseline_metrics(row.sample, baselines, spec)
        )
        is not None
    ]
    mean_net = statistics.mean(nets)
    baseline_net = (
        statistics.mean(baseline_values) if baseline_values else None
    )
    return HourSummary(
        beijing_hour=hour,
        n=len(rows),
        direction_hit=sum(1 for value in grosses if value > 0.0)
        / len(rows),
        net_hit=sum(1 for value in hits if value) / len(rows),
        mean_net=mean_net,
        baseline_net=baseline_net,
        lift=(
            None if baseline_net is None else mean_net - baseline_net
        ),
        symbols=len({row.sample.candidate.symbol for row in rows}),
    )


def _symbol_summary(
    symbol: str,
    rows: Sequence[_SettledRow],
    baselines: dict[tuple[str, int], Baseline],
    spec: TimePatternSpec,
) -> SymbolSummary:
    nets = [row.net for row in rows]
    grosses = [row.gross for row in rows]
    hits = [row.hit for row in rows]
    baseline_values = [
        metrics[0]
        for row in rows
        if (
            metrics := _baseline_metrics(row.sample, baselines, spec)
        )
        is not None
    ]
    mean_net = statistics.mean(nets) if nets else None
    baseline_net = (
        statistics.mean(baseline_values) if baseline_values else None
    )
    return SymbolSummary(
        symbol=symbol,
        n=len(rows),
        direction_hit=(
            sum(1 for value in grosses if value > 0.0) / len(rows)
            if rows
            else None
        ),
        net_hit=(
            sum(1 for value in hits if value) / len(rows)
            if rows
            else None
        ),
        mean_net=mean_net,
        baseline_net=baseline_net,
        lift=(
            None
            if mean_net is None or baseline_net is None
            else mean_net - baseline_net
        ),
    )


def _direction_summary(
    direction: int,
    rows: Sequence[_SettledRow],
    baselines: dict[tuple[str, int], Baseline],
    spec: TimePatternSpec,
) -> DirectionSummary:
    nets = [row.net for row in rows]
    grosses = [row.gross for row in rows]
    hits = [row.hit for row in rows]
    baseline_values = [
        metrics[0]
        for row in rows
        if (
            metrics := _baseline_metrics(row.sample, baselines, spec)
        )
        is not None
    ]
    mean_net = statistics.mean(nets) if nets else None
    baseline_net = (
        statistics.mean(baseline_values) if baseline_values else None
    )
    return DirectionSummary(
        direction=direction,
        n=len(rows),
        direction_hit=(
            sum(1 for value in grosses if value > 0.0) / len(rows)
            if rows
            else None
        ),
        net_hit=(
            sum(1 for value in hits if value) / len(rows)
            if rows
            else None
        ),
        mean_net=mean_net,
        baseline_net=baseline_net,
        lift=(
            None
            if mean_net is None or baseline_net is None
            else mean_net - baseline_net
        ),
    )


def _age_groups(
    rows: Sequence[_SettledRow],
) -> list[tuple[str, list[_SettledRow]]]:
    buckets: dict[str, list[_SettledRow]] = {
        "1": [],
        "2": [],
        "3-5": [],
        "6-10": [],
        "11+": [],
    }
    for row in rows:
        age = row.sample.candidate.age_days
        if age == 1:
            label = "1"
        elif age == 2:
            label = "2"
        elif age <= 5:
            label = "3-5"
        elif age <= 10:
            label = "6-10"
        else:
            label = "11+"
        buckets[label].append(row)
    return list(buckets.items())


def _age_summary(
    label: str,
    rows: Sequence[_SettledRow],
) -> AgeSummary:
    nets = [row.net for row in rows]
    grosses = [row.gross for row in rows]
    hits = [row.hit for row in rows]
    return AgeSummary(
        label=label,
        n=len(rows),
        direction_hit=(
            sum(1 for value in grosses if value > 0.0) / len(rows)
            if rows
            else None
        ),
        net_hit=(
            sum(1 for value in hits if value) / len(rows)
            if rows
            else None
        ),
        mean_net=statistics.mean(nets) if nets else None,
    )


def _candidate_payload(
    candidate: TimePatternCandidate,
) -> dict[str, object]:
    return {
        "symbol": candidate.symbol,
        "bucket_date": candidate.bucket_date.isoformat(),
        "beijing_hour": candidate.beijing_hour,
        "entry_time": candidate.entry_time,
        "exit_time": candidate.exit_time,
        "direction": candidate.direction,
        "up_days": candidate.up_days,
        "down_days": candidate.down_days,
        "mean_return": candidate.mean_return,
        "directional_mean": candidate.directional_mean,
        "age_days": candidate.age_days,
        "cost": candidate.cost,
    }


def _str_field(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise TypeError(f"台账字段 {key} 必须是字符串")
    return value


def _int_field(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"台账字段 {key} 必须是整数")
    return int(value)


def _float_field(payload: dict[str, object], key: str) -> float:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"台账字段 {key} 必须是数值")
    return float(value)


def _optional_float_field(
    payload: dict[str, object],
    key: str,
) -> float | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"台账字段 {key} 必须是数值或 null")
    return float(value)


def _optional_bool_field(
    payload: dict[str, object],
    key: str,
) -> bool | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError(f"台账字段 {key} 必须是布尔或 null")
    return value


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2%}"


def _ci(value: tuple[float, float] | None) -> str:
    return "—" if value is None else f"{value[0]:.1%}–{value[1]:.1%}"


def _json_default(value: object) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"不可序列化类型：{type(value).__name__}")


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    """回填诊断或每日候选板。"""
    parser = argparse.ArgumentParser(description="短时段规律发现与每日候选")
    parser.add_argument(
        "--mode",
        choices=("backfill", "daily"),
        default="backfill",
        help="backfill：历史诊断；daily：结算待定候选并生成次日候选板",
    )
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--interval", default="1h")
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    parser.add_argument(
        "--date",
        help="daily 模式目标北京日期（YYYY-MM-DD），默认下一个北京日期",
    )
    parser.add_argument("--min-symbol-n", type=int, default=30)
    parser.add_argument("--min-hour-n", type=int, default=30)
    args = parser.parse_args(argv)

    if args.interval != "1h":
        print("v1 只支持 1h 时间桶")
        return 2
    market = Market(args.market)
    spec = DEFAULT_TIME_PATTERN_SPEC
    fingerprint = spec_hash(spec, args.market, args.interval)
    symbols = [
        item.strip()
        for item in str(args.symbols).split(",")
        if item.strip()
    ]
    scans: list[tuple[str, list[TimeBucket], list[PatternSample]]] = []
    frames: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {args.market}")
            continue
        buckets, samples = scan_symbol(
            symbol,
            bars,
            spec,
            market=args.market,
        )
        frames[symbol] = bars
        scans.append((symbol, buckets, samples))

    if not scans:
        print("没有可用行情")
        return 0

    path = ledger_path(args.data_dir, args.market, args.interval)
    if args.mode == "backfill":
        return _run_backfill(
            scans,
            frames,
            path,
            args.output_dir,
            args.market,
            args.interval,
            spec,
            fingerprint,
            args.min_symbol_n,
            args.min_hour_n,
        )
    return _run_daily(
        scans,
        path,
        args.output_dir,
        args.market,
        args.interval,
        spec,
        fingerprint,
        args.date,
        args.min_symbol_n,
        args.min_hour_n,
    )


def _run_backfill(
    scans: Sequence[tuple[str, list[TimeBucket], list[PatternSample]]],
    frames: dict[str, pd.DataFrame],
    path: Path,
    output_dir: Path,
    market: str,
    interval: str,
    spec: TimePatternSpec,
    fingerprint: str,
    min_symbol_n: int,
    min_hour_n: int,
) -> int:
    window = _common_window(scans)
    if window is None:
        print("没有有效时间桶")
        return 0
    common_start, common_end = window
    window_samples = [
        sample
        for _, _, samples in scans
        for sample in samples
        if common_start <= sample.candidate.bucket_date <= common_end
    ]
    existing = {sample.candidate_id for sample in load_samples(path)}
    events = [
        settled_event(market, interval, sample, spec, fingerprint)
        for sample in window_samples
        if sample.candidate_id not in existing
    ]
    append_events(path, events)

    window_buckets = [
        bucket
        for _, buckets, _ in scans
        for bucket in buckets
        if common_start <= bucket.bucket_date <= common_end
    ]
    baselines = build_baselines(window_buckets, spec)
    report = aggregate_samples(
        window_samples,
        baselines,
        spec,
        expected_symbols=len(scans),
        min_symbol_n=min_symbol_n,
        min_hour_n=min_hour_n,
    )
    coverage = [
        _coverage(
            symbol,
            len(frames[symbol]),
            buckets,
            samples,
            common_start,
            common_end,
        )
        for symbol, buckets, samples in scans
    ]
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        report,
        market=market,
        interval=interval,
        generated_at=generated_at,
        spec=spec,
        fingerprint=fingerprint,
        data_start=common_start,
        data_end=common_end,
        coverage=coverage,
    )
    payload = {
        "generated_at": generated_at,
        "spec": {
            "version": spec.version,
            "lookback_days": spec.lookback_days,
            "min_same_days": spec.min_same_days,
            "min_edge_multiple": spec.min_edge_multiple,
            "fee": spec.fee,
            "slippage": spec.slippage,
            "timezone_offset_hours": spec.timezone_offset_hours,
        },
        "spec_hash": fingerprint,
        "market": market,
        "interval": interval,
        "data_start": common_start.isoformat(),
        "data_end": common_end.isoformat(),
        "coverage": [
            {
                "symbol": item.symbol,
                "rows": item.rows,
                "first_date": item.first_date.isoformat()
                if item.first_date is not None
                else None,
                "last_date": item.last_date.isoformat()
                if item.last_date is not None
                else None,
                "buckets": item.buckets,
                "candidates": item.candidates,
                "settled": item.settled,
            }
            for item in coverage
        ],
        "report": asdict(report),
        "samples": [
            {
                "candidate_id": sample.candidate_id,
                "symbol": sample.candidate.symbol,
                "bucket_date": sample.candidate.bucket_date.isoformat(),
                "beijing_hour": sample.candidate.beijing_hour,
                "direction": sample.candidate.direction,
                "age_days": sample.candidate.age_days,
                "mean_return": sample.candidate.mean_return,
                "directional_mean": sample.candidate.directional_mean,
                "status": sample.status.value,
                "gross_return": sample.gross_return,
                "net_return": sample.net_return,
                "hit": sample.hit,
            }
            for sample in window_samples
        ],
    }
    stem = f"{market}_{interval}_REPORT"
    markdown_path = output_dir / f"{stem}.md"
    json_path = output_dir / f"{stem}.json"
    _write(markdown_path, markdown)
    _write(
        json_path,
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=_json_default,
        )
        + "\n",
    )
    print(markdown)
    print(f"短时段规律报告已写入 {markdown_path} 与 {json_path}")
    return 0


def _run_daily(
    scans: Sequence[tuple[str, list[TimeBucket], list[PatternSample]]],
    path: Path,
    output_dir: Path,
    market: str,
    interval: str,
    spec: TimePatternSpec,
    fingerprint: str,
    date_text: str | None,
    min_symbol_n: int,
    min_hour_n: int,
) -> int:
    now = datetime.now(UTC)
    now_ts = int(now.timestamp())
    board_date = (
        date.fromisoformat(date_text)
        if date_text is not None
        else next_beijing_date(now)
    )
    bucket_index = {
        symbol: {
            (bucket.bucket_date, bucket.beijing_hour): bucket
            for bucket in buckets
        }
        for symbol, buckets, _ in scans
    }
    samples = load_samples(path)
    settled_events: list[dict[str, object]] = []
    for sample in samples:
        if sample.status is not SampleStatus.PENDING:
            continue
        if sample.candidate.exit_time > now_ts:
            continue
        bucket = bucket_index.get(sample.candidate.symbol, {}).get(
            (sample.candidate.bucket_date, sample.candidate.beijing_hour)
        )
        settlement = settle_candidate(sample.candidate, bucket)
        status = (
            SampleStatus.SETTLED
            if settlement.status is SettlementStatus.SETTLED
            else SampleStatus.MISSING
        )
        updated = PatternSample(
            candidate_id=sample.candidate_id,
            candidate=sample.candidate,
            status=status,
            gross_return=settlement.gross_return,
            net_return=settlement.net_return,
            hit=settlement.hit,
        )
        settled_events.append(
            settled_event(
                market,
                interval,
                updated,
                spec,
                fingerprint,
            )
        )
    append_events(path, settled_events)
    samples = load_samples(path)

    existing_ids = {sample.candidate_id for sample in samples}
    new_candidates: list[TimePatternCandidate] = []
    candidate_events: list[dict[str, object]] = []
    for _, buckets, _ in scans:
        for candidate in generate_candidates(
            buckets,
            spec,
            start_date=board_date,
            end_date=board_date,
        ):
            candidate_id = f"{market}:{candidate.key}"
            if candidate_id in existing_ids:
                continue
            new_candidates.append(candidate)
            candidate_events.append(
                candidate_event(
                    market,
                    interval,
                    candidate,
                    spec,
                    fingerprint,
                )
            )
    append_events(path, candidate_events)
    samples = load_samples(path)

    forward_samples = [
        sample
        for sample in samples
        if sample.candidate.bucket_date >= FORWARD_START
    ]
    window = _common_window(scans)
    if window is None:
        print("没有有效时间桶")
        return 0
    common_start, common_end = window
    window_buckets = [
        bucket
        for _, buckets, _ in scans
        for bucket in buckets
        if common_start <= bucket.bucket_date <= common_end
    ]
    baselines = build_baselines(window_buckets, spec)
    report = aggregate_samples(
        forward_samples,
        baselines,
        spec,
        expected_symbols=len(scans),
        min_symbol_n=min_symbol_n,
        min_hour_n=min_hour_n,
    )
    board = render_board(
        new_candidates,
        forward_samples,
        report,
        board_date=board_date,
        market=market,
        interval=interval,
        spec=spec,
        fingerprint=fingerprint,
    )
    stem = f"{market}_{interval}_board_{board_date.isoformat()}"
    _write(output_dir / f"{stem}.md", board)
    _write(output_dir / f"{market}_{interval}_LATEST_BOARD.md", board)
    print(board)
    print(f"每日候选板已写入 {output_dir / f'{stem}.md'}")
    return 0


def _common_window(
    scans: Sequence[tuple[str, list[TimeBucket], list[PatternSample]]],
) -> tuple[date, date] | None:
    starts = [
        buckets[0].bucket_date for _, buckets, _ in scans if buckets
    ]
    ends = [
        buckets[-1].bucket_date for _, buckets, _ in scans if buckets
    ]
    if not starts or not ends:
        return None
    return max(starts), min(ends)


def _coverage(
    symbol: str,
    rows: int,
    buckets: Sequence[TimeBucket],
    samples: Sequence[PatternSample],
    common_start: date,
    common_end: date,
) -> SymbolCoverage:
    window_samples = [
        sample
        for sample in samples
        if common_start <= sample.candidate.bucket_date <= common_end
    ]
    return SymbolCoverage(
        symbol=symbol,
        rows=rows,
        first_date=buckets[0].bucket_date if buckets else None,
        last_date=buckets[-1].bucket_date if buckets else None,
        buckets=len(buckets),
        candidates=len(window_samples),
        settled=sum(
            1
            for sample in window_samples
            if sample.status is SampleStatus.SETTLED
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
