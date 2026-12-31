"""USDT-M 永续 4h level BOS：成本 + 真实资金费后的方向审计。

预注册：`.memory/40-preregistration-perp-bos-funding.md`
（`perp-bos-funding-v1`，指纹 `9c01c0d40c889f22`）。

与 R-BOS-DIR-001 的区别只有市场与成本：
- 事件仍是 4h level BOS，折点参数与屏障不变；
- 行情换成 Binance USDT-M 永续；
- 成本 = 14bp 往返 + 持仓区间的真实资金费结算。

主问题：spot 上只存在于空边的正号，扣掉资金费后是否还在。
空头在正资金费环境里收取资金费，因此这是对空边最有利的检验。

产物：`.data/trade-review/PERP_BOS_FUNDING.md` / `.json`。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import zigzag_indicator
from ..research.stats import block_bootstrap_mean_draws
from .excess_r import Frame, Plan, bar_seconds, horizon_bars
from .msf_break_report import Criterion
from .smc_ob_v2 import FundingSeries, load_funding

__all__ = [
    "DirectionReport",
    "DirectionRow",
    "DirectionStats",
    "FundingState",
    "FundingVerdict",
    "Sample",
    "direction_criteria",
    "direction_stats",
    "evaluate",
    "load_samples",
    "main",
    "make_side_verdict",
    "render_markdown",
    "simulate_trade",
]

SPEC_FINGERPRINT = "9c01c0d40c889f22"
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
_START = int(pd.Timestamp("2020-01-01", tz="UTC").timestamp())
_END = int(pd.Timestamp("2026-10-31 23:59:59", tz="UTC").timestamp())
_MIN_N = 200
_MIN_SYMBOL_N = 20
_BREADTH = 5
_DROP_TOP = 5
_N_BOOT = 2000
_SEED_BOOT = 20261220
_SPLIT_YEAR = 2023
_MIN_FUNDING_COVERAGE = 0.99
_DEFAULT_PLAN = Plan(interval=_INTERVAL)
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "PERP_BOS_FUNDING"


class FundingState(StrEnum):
    """单方向在资金费后的三态。"""

    SURVIVES = "survives"
    FAILS = "fails"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Sample:
    """一笔永续 BOS 交易及其成本拆解。"""

    symbol: str
    year: int
    direction: int
    time: int
    entry_time: int
    exit_time: int
    r_gross: float
    fee_r: float
    funding_r: float
    r_net: float
    bars_held: int
    funding_pct: float
    risk_pct: float


@dataclass(frozen=True, slots=True)
class DirectionStats:
    """单方向净 R 汇总；前 10 个字段是核心口径。"""

    direction: int
    n: int
    net: float
    gross: float
    fee: float
    funding: float
    low: float
    high: float
    p_value: float
    drop_top5_net: float
    median: float = 0.0
    win_rate: float = 0.0
    mean_bars: float = 0.0
    mean_funding_pct: float = 0.0


@dataclass(frozen=True, slots=True)
class DirectionRow:
    """分品种 / 分年行。"""

    dimension: str
    bucket: str
    n_short: int
    mean_short: float
    n_long: int
    mean_long: float


@dataclass(frozen=True, slots=True)
class FundingVerdict:
    """单方向结论。"""

    state: FundingState
    note: str


@dataclass(frozen=True, slots=True)
class DirectionReport:
    """完整永续资金费审计报告。"""

    short: DirectionStats
    long: DirectionStats
    short_checks: tuple[Criterion, ...]
    long_checks: tuple[Criterion, ...]
    short_verdict: FundingVerdict
    long_verdict: FundingVerdict
    symbol_rows: tuple[DirectionRow, ...]
    year_rows: tuple[DirectionRow, ...]
    funding_coverage: float
    generated_at: str


def funding_cost_r(
    funding: FundingSeries,
    *,
    entry_time: int,
    exit_time: int,
    direction: int,
    entry: float,
    risk: float,
) -> float | None:
    """持仓区间的资金费，折算成 R；覆盖不足 99% 时返回 None。

    正数表示支出，负数表示收入。结算时点严格落在
    `(entry_time, exit_time]` 才计入。
    """
    if exit_time <= entry_time or risk <= 0.0 or entry <= 0.0:
        return None
    if funding.coverage(entry_time, exit_time) < _MIN_FUNDING_COVERAGE:
        return None
    cost = funding.cost(
        entry_time=entry_time,
        exit_time=exit_time,
        direction=direction,
        notional=entry,
    )
    return cost / risk


def simulate_trade(
    frame: Frame,
    *,
    index: int,
    direction: int,
    funding: FundingSeries,
    plan: Plan = _DEFAULT_PLAN,
) -> Sample | None:
    """从 `index` 收盘入场，按屏障出场，扣 14bp 与真实资金费。

    资金费按入场名义本金计算；入场 / 出场时间取对应 K 线收盘，
    因此盘中触发的止损/止盈可能多算一个结算点。这是保守度有限的
    bar 级近似，预注册已固定。
    """
    n = len(frame.close)
    if not 0 <= index < n - 1:
        return None
    a = float(frame.atr[index])
    if not (isfinite(a) and a > 0.0):
        return None
    entry = float(frame.close[index])
    risk = plan.stop_atr * a
    stop = entry - direction * risk
    target = entry + direction * plan.target_atr * a
    outcome = simulate_barrier_arrays(
        frame.high,
        frame.low,
        frame.close,
        trigger_index=index,
        direction=direction,
        entry=entry,
        stop=stop,
        target=target,
        spec=BarrierSpec(max_hold_bars=plan.horizon),
    )
    if outcome.kind is BarrierKind.OPEN or outcome.r_gross is None:
        return None
    entry_time = int(frame.times[index]) + bar_seconds(plan.interval)
    exit_time = int(frame.times[outcome.exit_index]) + bar_seconds(plan.interval)
    funding_r = funding_cost_r(
        funding,
        entry_time=entry_time,
        exit_time=exit_time,
        direction=direction,
        entry=entry,
        risk=risk,
    )
    if funding_r is None:
        return None
    stamp = int(frame.times[index])
    return Sample(
        symbol="",
        year=datetime.fromtimestamp(stamp, UTC).year,
        direction=direction,
        time=stamp,
        entry_time=entry_time,
        exit_time=exit_time,
        r_gross=outcome.r_gross,
        fee_r=outcome.cost_r,
        funding_r=funding_r,
        r_net=outcome.r_gross - outcome.cost_r - funding_r,
        bars_held=outcome.bars_held,
        funding_pct=funding_r * risk / entry,
        risk_pct=risk / entry,
    )


def load_samples() -> tuple[list[Sample], int]:
    """加载 8 个永续品种的 4h BOS；返回样本与候选事件数。"""
    samples: list[Sample] = []
    candidates = 0
    for symbol in _SYMBOLS:
        path = Path(f".data/klines/usdm/{symbol}_{_INTERVAL}.parquet")
        if not path.exists():
            continue
        raw = pd.read_parquet(path).reset_index(drop=True)
        raw = raw[(raw["time"] >= _START) & (raw["time"] <= _END)].reset_index(
            drop=True
        )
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
        funding = load_funding(symbol, start=_START, end=_END)
        zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
        for event in detect_structure_breaks(zigzag.pivots, close, atr):
            if event.kind is not StructureEventKind.BOS:
                continue
            candidates += 1
            sample = simulate_trade(
                frame,
                index=event.index,
                direction=event.direction,
                funding=funding,
            )
            if sample is None:
                continue
            samples.append(
                Sample(
                    symbol=symbol,
                    year=sample.year,
                    direction=sample.direction,
                    time=sample.time,
                    entry_time=sample.entry_time,
                    exit_time=sample.exit_time,
                    r_gross=sample.r_gross,
                    fee_r=sample.fee_r,
                    funding_r=sample.funding_r,
                    r_net=sample.r_net,
                    bars_held=sample.bars_held,
                    funding_pct=sample.funding_pct,
                    risk_pct=sample.risk_pct,
                )
            )
    return samples, candidates


def direction_stats(
    samples: list[Sample],
    direction: int,
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> DirectionStats:
    """按方向汇总净 R 与成本拆解。"""
    subset = [sample for sample in samples if sample.direction == direction]
    values = np.asarray([sample.r_net for sample in subset], dtype=np.float64)
    if values.size == 0:
        return DirectionStats(direction, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0)
    draws = block_bootstrap_mean_draws(
        [(sample.time, sample.r_net) for sample in subset],
        block_seconds=horizon_bars(_INTERVAL) * bar_seconds(_INTERVAL),
        n_boot=n_boot,
        seed=seed,
    )
    net = float(values.mean())
    if draws is None or draws.size == 0:
        low = high = net
        p_value = 0.5
    else:
        low, high = np.quantile(draws, [0.025, 0.975])
        hits = int(np.count_nonzero(draws <= 0.0))
        p_value = (1 + hits) / (1 + n_boot)
    ordered = np.sort(values)
    drop_top5 = (
        float(ordered[:-_DROP_TOP].mean()) if values.size > _DROP_TOP else 0.0
    )
    return DirectionStats(
        direction=direction,
        n=int(values.size),
        net=net,
        gross=float(np.mean([sample.r_gross for sample in subset])),
        fee=float(np.mean([sample.fee_r for sample in subset])),
        funding=float(np.mean([sample.funding_r for sample in subset])),
        low=float(low),
        high=float(high),
        p_value=p_value,
        drop_top5_net=drop_top5,
        median=float(np.median(values)),
        win_rate=float(np.mean(values > 0.0)),
        mean_bars=float(np.mean([sample.bars_held for sample in subset])),
        mean_funding_pct=float(
            np.mean([sample.funding_pct for sample in subset])
        ),
    )


def direction_criteria(
    samples: list[Sample],
    stats: DirectionStats,
    *,
    min_n: int = _MIN_N,
    min_symbol_n: int = _MIN_SYMBOL_N,
    breadth: int = _BREADTH,
) -> tuple[Criterion, ...]:
    """单方向的 6 条预注册判据，全部针对净 R。"""
    subset = [
        sample for sample in samples if sample.direction == stats.direction
    ]
    early = [sample.r_net for sample in subset if sample.year < _SPLIT_YEAR]
    late = [sample.r_net for sample in subset if sample.year >= _SPLIT_YEAR]
    early_mean = float(np.mean(early)) if early else 0.0
    late_mean = float(np.mean(late)) if late else 0.0
    both_halves = bool(early) and bool(late) and early_mean > 0.0 and late_mean > 0.0

    by_symbol: dict[str, list[float]] = {}
    for sample in subset:
        by_symbol.setdefault(sample.symbol, []).append(sample.r_net)
    positive_symbols = sum(
        1
        for outcomes in by_symbol.values()
        if len(outcomes) >= min_symbol_n and float(np.mean(outcomes)) > 0.0
    )

    return (
        Criterion(f"n>={min_n}", stats.n >= min_n, f"n={stats.n}"),
        Criterion("net>0", stats.net > 0.0, f"{stats.net:+.3f}"),
        Criterion("CI low>0", stats.low > 0.0, f"low={stats.low:+.3f}"),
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
            stats.drop_top5_net > 0.0,
            f"{stats.drop_top5_net:+.3f}",
        ),
    )


def make_side_verdict(
    stats: DirectionStats,
    checks: tuple[Criterion, ...],
) -> FundingVerdict:
    """单方向三态：全过、上界为负、其余。"""
    if all(check.passed for check in checks):
        return FundingVerdict(
            FundingState.SURVIVES,
            "扣掉 14bp 与真实资金费后仍通过全部判据；这是候选，不是 OOS 证明。",
        )
    if stats.high < 0.0:
        return FundingVerdict(
            FundingState.FAILS,
            f"净 R 的 95% CI 上界 {stats.high:+.3f} < 0，资金费后无可观测 edge。",
        )
    return FundingVerdict(
        FundingState.INCONCLUSIVE,
        f"net {stats.net:+.3f}R、95% CI "
        f"[{stats.low:+.3f},{stats.high:+.3f}]，未满足全部判据。",
    )


def evaluate() -> DirectionReport:
    """跑 8 个永续品种的 4h BOS 资金费审计。"""
    samples, candidates = load_samples()
    short_stats = direction_stats(samples, -1)
    long_stats = direction_stats(samples, 1)
    short_checks = direction_criteria(samples, short_stats)
    long_checks = direction_criteria(samples, long_stats)
    short_verdict = make_side_verdict(short_stats, short_checks)
    long_verdict = make_side_verdict(long_stats, long_checks)

    symbol_rows = tuple(_row("symbol", symbol, samples) for symbol in _SYMBOLS)
    year_rows = tuple(
        _row("year", str(year), samples)
        for year in sorted({sample.year for sample in samples})
    )
    return DirectionReport(
        short=short_stats,
        long=long_stats,
        short_checks=short_checks,
        long_checks=long_checks,
        short_verdict=short_verdict,
        long_verdict=long_verdict,
        symbol_rows=symbol_rows,
        year_rows=year_rows,
        funding_coverage=(len(samples) / candidates if candidates else 0.0),
        generated_at=datetime.now(UTC).isoformat(),
    )


def _row(dimension: str, bucket: str, samples: list[Sample]) -> DirectionRow:
    subset = [
        sample
        for sample in samples
        if (sample.symbol if dimension == "symbol" else str(sample.year))
        == bucket
    ]
    short_values = [sample.r_net for sample in subset if sample.direction == -1]
    long_values = [sample.r_net for sample in subset if sample.direction == 1]
    return DirectionRow(
        dimension=dimension,
        bucket=bucket,
        n_short=len(short_values),
        mean_short=float(np.mean(short_values)) if short_values else 0.0,
        n_long=len(long_values),
        mean_long=float(np.mean(long_values)) if long_values else 0.0,
    )


def render_markdown(report: DirectionReport) -> str:
    """渲染永续资金费审计。"""
    state_labels = {
        FundingState.SURVIVES: "通过（候选）",
        FundingState.FAILS: "失败",
        FundingState.INCONCLUSIVE: "不确定",
    }
    lines = [
        "# USDT-M 永续 4h BOS + 资金费审计",
        "",
        "- 预注册：`.memory/40-preregistration-perp-bos-funding.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 市场：Binance USDT-M 永续；8 个品种；4h level BOS",
        "- 区间：2020-01-01 → 2026-10-31（资金费缓存终点）",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 60 根",
        "- 成本：14bp 往返 + 持仓区间真实资金费（按入场名义本金）",
        (
            "- 资金费结算：严格落在 `(入场收盘, 出场收盘]` 的 8h 结算点；"
            "覆盖 <99% 的事件剔除"
        ),
        f"- 资金费覆盖保留率：{report.funding_coverage:.1%}",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表（净 R 已扣费与资金费）",
        "",
        "| 方向 | n | 毛 R | 手续费 | 资金费 | 净 R | 95% CI | 单侧 p | 去尾 5 笔 | 胜率 | 平均持仓 | 平均资金费% |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for stats, name in ((report.short, "空"), (report.long, "多")):
        lines.append(
            f"| {name} | {stats.n} | {stats.gross:+.3f} | {stats.fee:.3f} | "
            f"{stats.funding:+.3f} | **{stats.net:+.3f}** | "
            f"[{stats.low:+.3f},{stats.high:+.3f}] | {stats.p_value:.3f} | "
            f"{stats.drop_top5_net:+.3f} | {stats.win_rate:.1%} | "
            f"{stats.mean_bars:.1f} | {stats.mean_funding_pct:+.4%} |"
        )

    lines.extend(
        [
            "",
            "## 判定",
            "",
            f"**空头（主）：{state_labels[report.short_verdict.state]}**",
            "",
            report.short_verdict.note,
            "",
            f"**多头（对照）：{state_labels[report.long_verdict.state]}**",
            "",
            report.long_verdict.note,
            "",
            "### 空头判据",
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
            "### 多头判据（对照）",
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
            "## 分品种",
            "",
            "| 品种 | 空 n | 空净 R | 多 n | 多净 R |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.n_short} | {row.mean_short:+.3f} | "
            f"{row.n_long} | {row.mean_long:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 年 | 空 n | 空净 R | 多 n | 多净 R |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.n_short} | {row.mean_short:+.3f} | "
            f"{row.n_long} | {row.mean_long:+.3f} |"
        )

    lines.extend(
        [
            "",
            "## 诊断",
            "",
            "- 正资金费对空头是收入、对多头是支出；主表“资金费”列为正表示支出。",
            "- 资金费按入场名义本金计算；实际名义随价格变化，这是 bar 级近似。",
            "- 入场/出场取 K 线收盘，盘中触发的止损/止盈可能多算一个 8h 结算点。",
            "- 永续与 spot 是同一价格历史的不同执行市场，**不是独立 OOS**；",
            "  即便空头通过，也只是“扣费后仍为正”的候选。",
            "- 未建模保证金、强平、借币与滑点随波动放大；8 个品种仍是幸存者样本。",
            "",
            "## 判读",
            "",
            (
                "- 空头通过 → 4h BOS 空边可作为永续候选，下一步必须用未参与本轮的数据"
                "或前向 paper 验证。"
            ),
            "- 空头失败 → 4h BOS 这条线在可执行成本下关闭，不再调参救活。",
            "- 多头通过与否只作对照；spot 多头已在 R-BOS-DIR-001 中未通过。",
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
    for stats, name in ((report.short, "short"), (report.long, "long")):
        print(
            f"{name} n={stats.n} gross={stats.gross:+.3f} fee={stats.fee:.3f} "
            f"funding={stats.funding:+.3f} net={stats.net:+.3f} "
            f"CI[{stats.low:+.3f},{stats.high:+.3f}] p={stats.p_value:.3f}"
        )
    print(f"short verdict: {report.short_verdict.state.value}")
    for check in report.short_checks:
        print(
            f"  {'PASS' if check.passed else 'FAIL'} {check.name}: {check.detail}"
        )


def _report_dict(report: DirectionReport) -> dict[str, object]:
    return {
        "preregistration": ".memory/40-preregistration-perp-bos-funding.md",
        "spec_fingerprint": SPEC_FINGERPRINT,
        "generated_at": report.generated_at,
        "funding_coverage": report.funding_coverage,
        "short": _stats_dict(report.short),
        "long": _stats_dict(report.long),
        "short_verdict": {
            "state": report.short_verdict.state.value,
            "note": report.short_verdict.note,
        },
        "long_verdict": {
            "state": report.long_verdict.state.value,
            "note": report.long_verdict.note,
        },
        "short_checks": [
            {"name": check.name, "passed": check.passed, "detail": check.detail}
            for check in report.short_checks
        ],
        "long_checks": [
            {"name": check.name, "passed": check.passed, "detail": check.detail}
            for check in report.long_checks
        ],
        "symbol_rows": [_row_dict(row) for row in report.symbol_rows],
        "year_rows": [_row_dict(row) for row in report.year_rows],
    }


def _stats_dict(stats: DirectionStats) -> dict[str, float | int]:
    return {
        "n": stats.n,
        "gross": stats.gross,
        "fee": stats.fee,
        "funding": stats.funding,
        "net": stats.net,
        "low": stats.low,
        "high": stats.high,
        "p_value": stats.p_value,
        "drop_top5_net": stats.drop_top5_net,
        "median": stats.median,
        "win_rate": stats.win_rate,
        "mean_bars": stats.mean_bars,
        "mean_funding_pct": stats.mean_funding_pct,
    }


def _row_dict(row: DirectionRow) -> dict[str, object]:
    return {
        "dimension": row.dimension,
        "bucket": row.bucket,
        "n_short": row.n_short,
        "mean_short": row.mean_short,
        "n_long": row.n_long,
        "mean_long": row.mean_long,
    }


if __name__ == "__main__":
    main()
