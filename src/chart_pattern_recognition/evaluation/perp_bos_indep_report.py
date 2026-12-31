"""USDT-M 永续 4h BOS 空头的独立品种样本复核（perp-bos-indep-symbols-v1）。

预注册：`.memory/88-preregistration-perp-bos-independent-symbols.md`。

把 `.memory/40-preregistration-perp-bos-funding.md` 的冻结规则原样搬到
19 个未参与选择的 USDT-M 永续（AAVE/APT/ARB/AVAX/BCH/DOT/FIL/HOT/INJ/LTC/
QNT/RUNE/SUI/TIA/TRX/UNI/WLD/XLM/XMR），窗口 2023-11-01 → 2026-10-31，
问“扣掉 14bp 与真实资金费后，4h BOS 空边的正号是否只在原 8 品种上成立”。

这是跨品种样本外复核，**不是时间独立的 OOS**：窗口与原样本 2020–2026 重叠。

只读 `.data/klines/usdm/` 与 `.data/funding/`；写 `.data/trade-review/PERP_BOS_INDEP.md/.json`、
`evidence/perp_bos_indep_symbols.json`，追加 `evidence/trials.jsonl`（幂等）。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Market
from ..core.zigzag import zigzag_indicator
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import DEFAULT_FAMILY_BUDGET, TrialLedger, TrialRecord
from ..research.stats import block_bootstrap_mean_draws
from .excess_r import Frame, Plan, bar_seconds, horizon_bars
from .msf_break_report import Criterion
from .perp_bos_funding_report import DirectionRow, Sample, simulate_trade
from .setup_registry import bh_adjust
from .smc_ob_v2 import FundingSeries

__all__ = [
    "END_TS",
    "EVIDENCE_DIR",
    "FAMILY",
    "FUNDING_DIR",
    "HYPOTHESIS_ID",
    "KLINE_DIR",
    "OUTPUT_DIR",
    "SCHEMA",
    "SPEC_VERSION",
    "SPLIT_TS",
    "START_TS",
    "SYMBOLS",
    "TRIALS_PATH",
    "IndepReport",
    "IndepSpec",
    "IndepState",
    "SampleSet",
    "SideStats",
    "SideVerdict",
    "append_trial",
    "build_evidence",
    "build_report",
    "evaluate",
    "fingerprint",
    "load_samples",
    "main",
    "render_markdown",
    "side_criteria",
    "side_stats",
    "side_verdict",
    "spec_payload",
    "tier_for_state",
    "trial_params",
    "write_report",
]

SCHEMA = "perp-bos-indep-symbols-v1"
SPEC_VERSION = "perp-bos-indep-symbols-v1"
FAMILY = "perp-bos-indep-symbols"
HYPOTHESIS_ID = "R-PERP-BOS-INDEP-001"
FAMILY_BUDGET = DEFAULT_FAMILY_BUDGET

START_TS = 1_698_796_800  # 2023-11-01T00:00:00Z
END_TS = 1_793_491_199  # 2026-10-31T23:59:59Z
SPLIT_TS = 1_746_057_600  # 2025-05-01T00:00:00Z

SYMBOLS: tuple[str, ...] = (
    "AAVEUSDT",
    "APTUSDT",
    "ARBUSDT",
    "AVAXUSDT",
    "BCHUSDT",
    "DOTUSDT",
    "FILUSDT",
    "HOTUSDT",
    "INJUSDT",
    "LTCUSDT",
    "QNTUSDT",
    "RUNEUSDT",
    "SUIUSDT",
    "TIAUSDT",
    "TRXUSDT",
    "UNIUSDT",
    "WLDUSDT",
    "XLMUSDT",
    "XMRUSDT",
)

KLINE_DIR = Path(".data/klines/usdm")
FUNDING_DIR = Path(".data/funding")
OUTPUT_DIR = Path(".data/trade-review")
EVIDENCE_DIR = Path("evidence")
TRIALS_PATH = EVIDENCE_DIR / "trials.jsonl"
OUTPUT_STEM = "PERP_BOS_INDEP"
EVIDENCE_STEM = "perp_bos_indep_symbols"

_FROZEN_COST = 0.0014
_FROZEN_FUNDING_COVERAGE = 0.99
_MIN_BARS = 500
_SUPPORTED_INTERVALS = ("15m", "1h", "4h")


class IndepState(StrEnum):
    """跨品种复核三态（与 40 号 doc 的通过/失败/不确定一一对应）。"""

    SURVIVES = "survives"
    FAILS = "fails"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class IndepSpec:
    """冻结的独立品种复核规则；改任一字段即新版本。"""

    symbols: tuple[str, ...] = SYMBOLS
    interval: str = "4h"
    start: int = START_TS
    end: int = END_TS
    zigzag_period: int = 8
    atr_multiple: float = 1.0
    stop_atr: float = 1.0
    target_atr: float = 2.0
    horizon_bars: int = 60
    cost_round_trip: float = _FROZEN_COST
    min_funding_coverage: float = _FROZEN_FUNDING_COVERAGE
    split_ts: int = SPLIT_TS
    min_n: int = 200
    min_symbol_n: int = 10
    breadth: int = 10
    drop_top: int = 5
    n_boot: int = 2000
    seed: int = 20261220

    def __post_init__(self) -> None:
        if not self.symbols:
            raise ValueError("symbols 不能为空")
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols 不得重复")
        if self.interval not in _SUPPORTED_INTERVALS:
            raise ValueError(f"interval 不支持：{self.interval}")
        if self.start >= self.end:
            raise ValueError("start 必须小于 end")
        if not self.start < self.split_ts < self.end:
            raise ValueError("split_ts 必须严格落在 (start, end) 之间")
        if self.zigzag_period < 1:
            raise ValueError("zigzag_period 必须 >= 1")
        if self.atr_multiple <= 0.0:
            raise ValueError("atr_multiple 必须 > 0")
        if self.stop_atr <= 0.0 or self.target_atr <= 0.0:
            raise ValueError("stop_atr / target_atr 必须 > 0")
        if self.horizon_bars != horizon_bars(self.interval):
            raise ValueError(
                f"horizon_bars 必须等于 {self.interval} 的冻结屏障 "
                f"{horizon_bars(self.interval)}"
            )
        if abs(self.cost_round_trip - _FROZEN_COST) > 1e-12:
            raise ValueError("cost_round_trip 冻结为 14bp，不得修改")
        if abs(self.min_funding_coverage - _FROZEN_FUNDING_COVERAGE) > 1e-12:
            raise ValueError("min_funding_coverage 冻结为 0.99，不得修改")
        if self.min_n < 1 or self.min_symbol_n < 1:
            raise ValueError("min_n / min_symbol_n 必须 >= 1")
        if self.breadth < 1:
            raise ValueError("breadth 必须 >= 1")
        if self.breadth > len(SYMBOLS):
            raise ValueError("breadth 不得大于候选品种总数")
        if self.drop_top < 0:
            raise ValueError("drop_top 不得为负")
        if self.n_boot < 1:
            raise ValueError("n_boot 必须 >= 1")


@dataclass(frozen=True, slots=True)
class SideStats:
    """单方向净 R 汇总（字段同 40 号报告的主表）。"""

    direction: int
    n: int
    net: float
    gross: float
    fee: float
    funding: float
    low: float
    high: float
    p_value: float
    drop_top_net: float
    median: float = 0.0
    win_rate: float = 0.0
    mean_bars: float = 0.0
    mean_funding_pct: float = 0.0


@dataclass(frozen=True, slots=True)
class SideVerdict:
    """单方向三态结论与理由。"""

    state: IndepState
    note: str


@dataclass(frozen=True, slots=True)
class SampleSet:
    """`load_samples` 的产物：样本、BOS 候选数、用到的品种与缺失品种。"""

    samples: tuple[Sample, ...]
    candidates: int
    symbols_used: tuple[str, ...]
    symbols_missing: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IndepReport:
    """独立品种复核的完整产物。"""

    spec: IndepSpec
    symbols_used: tuple[str, ...]
    symbols_missing: tuple[str, ...]
    short: SideStats
    long: SideStats
    short_checks: tuple[Criterion, ...]
    long_checks: tuple[Criterion, ...]
    short_verdict: SideVerdict
    long_verdict: SideVerdict
    symbol_rows: tuple[DirectionRow, ...]
    half_rows: tuple[DirectionRow, ...]
    year_rows: tuple[DirectionRow, ...]
    funding_coverage: float
    n_candidates: int
    data_start: str
    data_end: str
    generated_at: str


def spec_payload(spec: IndepSpec) -> dict[str, object]:
    """规范化载荷；与 `.memory/88-...` 冻结的指纹一一对应。"""
    return {
        "version": SPEC_VERSION,
        "family": FAMILY,
        "market": "usdm",
        "interval": spec.interval,
        "symbols": list(spec.symbols),
        "start": spec.start,
        "end": spec.end,
        "zigzag_period": spec.zigzag_period,
        "atr_multiple": spec.atr_multiple,
        "stop_atr": spec.stop_atr,
        "target_atr": spec.target_atr,
        "horizon_bars": spec.horizon_bars,
        "cost_round_trip": spec.cost_round_trip,
        "funding_coverage_min": spec.min_funding_coverage,
        "split_ts": spec.split_ts,
        "min_n": spec.min_n,
        "min_symbol_n": spec.min_symbol_n,
        "breadth": spec.breadth,
        "drop_top": spec.drop_top,
        "n_boot": spec.n_boot,
        "seed": spec.seed,
    }


def fingerprint(spec: IndepSpec | None = None) -> str:
    """规则指纹：`spec_hash_of` 的 16 位哈希。"""
    return spec_hash_of(spec_payload(spec or IndepSpec()))


def tier_for_state(state: IndepState) -> EvidenceTier:
    """三态 → 证据 Tier；通过最多是线索 C，绝不是 A/B。"""
    if state is IndepState.SURVIVES:
        return EvidenceTier.C
    if state is IndepState.FAILS:
        return EvidenceTier.REJECTED
    return EvidenceTier.INSUFFICIENT


def side_stats(
    samples: Sequence[Sample],
    direction: int,
    spec: IndepSpec | None = None,
) -> SideStats:
    """按方向汇总净 R、成本拆解与时间块 bootstrap。"""
    rule = spec or IndepSpec()
    subset = [item for item in samples if item.direction == direction]
    values = np.asarray([item.r_net for item in subset], dtype=np.float64)
    if values.size == 0:
        return SideStats(
            direction=direction,
            n=0,
            net=0.0,
            gross=0.0,
            fee=0.0,
            funding=0.0,
            low=0.0,
            high=0.0,
            p_value=0.5,
            drop_top_net=0.0,
        )
    block_seconds = horizon_bars(rule.interval) * bar_seconds(rule.interval)
    draws = block_bootstrap_mean_draws(
        [(item.time, item.r_net) for item in subset],
        block_seconds=block_seconds,
        n_boot=rule.n_boot,
        seed=rule.seed,
    )
    net = float(values.mean())
    if draws is None or draws.size == 0:
        low = high = net
        p_value = 0.5
    else:
        quantiles = np.quantile(draws, [0.025, 0.975])
        low = float(quantiles[0])
        high = float(quantiles[1])
        hits = int(np.count_nonzero(draws <= 0.0))
        p_value = (1 + hits) / (1 + rule.n_boot)
    ordered = np.sort(values)
    if rule.drop_top == 0:
        drop_top_net = net
    elif values.size > rule.drop_top:
        drop_top_net = float(ordered[: -rule.drop_top].mean())
    else:
        drop_top_net = 0.0
    return SideStats(
        direction=direction,
        n=int(values.size),
        net=net,
        gross=float(np.mean([item.r_gross for item in subset])),
        fee=float(np.mean([item.fee_r for item in subset])),
        funding=float(np.mean([item.funding_r for item in subset])),
        low=low,
        high=high,
        p_value=p_value,
        drop_top_net=drop_top_net,
        median=float(np.median(values)),
        win_rate=float(np.mean(values > 0.0)),
        mean_bars=float(np.mean([item.bars_held for item in subset])),
        mean_funding_pct=float(np.mean([item.funding_pct for item in subset])),
    )


def side_criteria(
    samples: Sequence[Sample],
    stats: SideStats,
    spec: IndepSpec | None = None,
) -> tuple[Criterion, ...]:
    """单方向 6 条预注册判据（全部针对净 R）。"""
    rule = spec or IndepSpec()
    subset = [item for item in samples if item.direction == stats.direction]
    early = [item.r_net for item in subset if item.time < rule.split_ts]
    late = [item.r_net for item in subset if item.time >= rule.split_ts]
    early_mean = float(np.mean(early)) if early else 0.0
    late_mean = float(np.mean(late)) if late else 0.0
    both_halves = bool(early) and bool(late) and early_mean > 0.0 and late_mean > 0.0
    by_symbol: dict[str, list[float]] = {}
    for item in subset:
        by_symbol.setdefault(item.symbol, []).append(item.r_net)
    positive_symbols = sum(
        1
        for outcomes in by_symbol.values()
        if len(outcomes) >= rule.min_symbol_n and float(np.mean(outcomes)) > 0.0
    )
    return (
        Criterion(f"n>={rule.min_n}", stats.n >= rule.min_n, f"n={stats.n}"),
        Criterion("net>0", stats.net > 0.0, f"{stats.net:+.3f}"),
        Criterion("CI low>0", stats.low > 0.0, f"low={stats.low:+.3f}"),
        Criterion(
            "both halves>0",
            both_halves,
            f"{early_mean:+.3f}/{late_mean:+.3f}",
        ),
        Criterion(
            f"breadth>={rule.breadth}",
            positive_symbols >= rule.breadth,
            f"{positive_symbols}/{len(rule.symbols)}",
        ),
        Criterion(
            f"drop top{rule.drop_top}>0",
            stats.drop_top_net > 0.0,
            f"{stats.drop_top_net:+.3f}",
        ),
    )


def side_verdict(
    stats: SideStats,
    checks: Sequence[Criterion],
) -> SideVerdict:
    """单方向三态：全过、CI 上界为负、其余。"""
    if all(check.passed for check in checks):
        return SideVerdict(
            IndepState.SURVIVES,
            "独立品种样本通过全部判据；这是跨品种复核的候选，"
            "不是时间独立 OOS，也不是 edge 证明。",
        )
    if stats.high < 0.0:
        return SideVerdict(
            IndepState.FAILS,
            f"净 R 的 95% CI 上界 {stats.high:+.3f} < 0，跨品种复核后空边关闭。",
        )
    return SideVerdict(
        IndepState.INCONCLUSIVE,
        f"net {stats.net:+.3f}R、95% CI [{stats.low:+.3f},{stats.high:+.3f}]，"
        "未满足全部判据。",
    )


def load_samples(
    spec: IndepSpec | None = None,
    *,
    kline_dir: Path = KLINE_DIR,
    funding_dir: Path = FUNDING_DIR,
) -> SampleSet:
    """逐品种加载 4h K 线 + 资金费缓存，产出 BOS 交易样本。"""
    rule = spec or IndepSpec()
    plan = Plan(
        stop_atr=rule.stop_atr,
        target_atr=rule.target_atr,
        interval=rule.interval,
    )
    samples: list[Sample] = []
    candidates = 0
    used: list[str] = []
    missing: list[str] = []
    for symbol in rule.symbols:
        kline_path = kline_dir / f"{symbol}_{rule.interval}.parquet"
        funding_path = funding_dir / f"{symbol}.parquet"
        if not kline_path.exists() or not funding_path.exists():
            missing.append(symbol)
            continue
        raw = pd.read_parquet(kline_path).reset_index(drop=True)
        raw = raw[(raw["time"] >= rule.start) & (raw["time"] <= rule.end)].reset_index(
            drop=True
        )
        if len(raw) < _MIN_BARS:
            missing.append(symbol)
            continue
        high = raw["high"].to_numpy(dtype=np.float64)
        low = raw["low"].to_numpy(dtype=np.float64)
        close = raw["close"].to_numpy(dtype=np.float64)
        times = raw["time"].to_numpy(dtype=np.int64)
        atr = atr_series(high, low, close, period=rule.zigzag_period)
        frame = Frame(times=times, high=high, low=low, close=close, atr=atr)
        funding = _load_funding_cache(funding_path, symbol, rule.start, rule.end)
        zigzag = zigzag_indicator(
            raw, atr_multiple=rule.atr_multiple, period=rule.zigzag_period
        )
        used.append(symbol)
        for event in detect_structure_breaks(zigzag.pivots, close, atr):
            if event.kind is not StructureEventKind.BOS:
                continue
            candidates += 1
            sample = simulate_trade(
                frame,
                index=event.index,
                direction=event.direction,
                funding=funding,
                plan=plan,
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
    return SampleSet(
        samples=tuple(samples),
        candidates=candidates,
        symbols_used=tuple(used),
        symbols_missing=tuple(missing),
    )


def build_report(
    sample_set: SampleSet,
    spec: IndepSpec | None = None,
    *,
    generated_at: str | None = None,
) -> IndepReport:
    """把样本集汇总为完整报告（纯函数，不读盘）。"""
    rule = spec or IndepSpec()
    samples = list(sample_set.samples)
    short = side_stats(samples, -1, rule)
    long = side_stats(samples, 1, rule)
    short_checks = side_criteria(samples, short, rule)
    long_checks = side_criteria(samples, long, rule)
    short_verdict = side_verdict(short, short_checks)
    long_verdict = side_verdict(long, long_checks)
    symbol_rows = tuple(_symbol_row(symbol, samples) for symbol in rule.symbols)
    half_rows = (
        _bucket_row(
            "half",
            "H1",
            [item for item in samples if item.time < rule.split_ts],
        ),
        _bucket_row(
            "half",
            "H2",
            [item for item in samples if item.time >= rule.split_ts],
        ),
    )
    year_rows = tuple(
        _bucket_row(
            "year",
            str(year),
            [item for item in samples if item.year == year],
        )
        for year in sorted({item.year for item in samples})
    )
    coverage = len(samples) / sample_set.candidates if sample_set.candidates else 0.0
    return IndepReport(
        spec=rule,
        symbols_used=sample_set.symbols_used,
        symbols_missing=sample_set.symbols_missing,
        short=short,
        long=long,
        short_checks=short_checks,
        long_checks=long_checks,
        short_verdict=short_verdict,
        long_verdict=long_verdict,
        symbol_rows=symbol_rows,
        half_rows=half_rows,
        year_rows=year_rows,
        funding_coverage=coverage,
        n_candidates=sample_set.candidates,
        data_start=_iso(rule.start),
        data_end=_iso(rule.end),
        generated_at=generated_at or datetime.now(UTC).isoformat(),
    )


def evaluate(
    spec: IndepSpec | None = None,
    *,
    kline_dir: Path = KLINE_DIR,
    funding_dir: Path = FUNDING_DIR,
) -> IndepReport:
    """读缓存 → 加载样本 → 生成报告。"""
    rule = spec or IndepSpec()
    sample_set = load_samples(rule, kline_dir=kline_dir, funding_dir=funding_dir)
    return build_report(sample_set, rule)


def trial_params(spec: IndepSpec) -> dict[str, float]:
    """台账 `params` 只放可比较的数值参数。"""
    return {
        "zigzag_period": float(spec.zigzag_period),
        "atr_multiple": spec.atr_multiple,
        "stop_atr": spec.stop_atr,
        "target_atr": spec.target_atr,
        "horizon_bars": float(spec.horizon_bars),
        "cost_round_trip": spec.cost_round_trip,
        "min_funding_coverage": spec.min_funding_coverage,
        "split_ts": float(spec.split_ts),
        "min_n": float(spec.min_n),
        "min_symbol_n": float(spec.min_symbol_n),
        "breadth": float(spec.breadth),
        "drop_top": float(spec.drop_top),
        "n_boot": float(spec.n_boot),
        "seed": float(spec.seed),
    }


def build_evidence(report: IndepReport, *, m: int = 1) -> EvidenceFile:
    """把报告转成证据文件；BH 的 M 默认为 1（本族首个 spec）。"""
    rule = report.spec
    short = report.short
    early_mean = report.half_rows[0].mean_short
    late_mean = report.half_rows[1].mean_short
    positive_symbols = sum(
        1
        for row in report.symbol_rows
        if row.n_short >= rule.min_symbol_n and row.mean_short > 0.0
    )
    adjusted_map = bh_adjust({FAMILY: short.p_value}, m=m)
    p_adjusted = float(adjusted_map[FAMILY])
    record = EvidenceRecord(
        hypothesis_id=HYPOTHESIS_ID,
        version=SPEC_VERSION,
        family=FAMILY,
        market=Market.USDM,
        tier=tier_for_state(report.short_verdict.state),
        reason=(
            f"{report.short_verdict.state.value}: {report.short_verdict.note}; "
            f"n={short.n}; net={short.net:+.3f}; "
            f"CI=[{short.low:+.3f},{short.high:+.3f}]; "
            f"p={short.p_value:.3f}; halves={early_mean:+.3f}/{late_mean:+.3f}; "
            f"pos={positive_symbols}/{len(rule.symbols)}; "
            f"drop_top={short.drop_top_net:+.3f}"
        ),
        spec_hash=fingerprint(rule),
        data_start=report.data_start,
        data_end=report.data_end,
        n=short.n,
        mean=short.net,
        median=short.median,
        win_rate=short.win_rate,
        ci_low=short.low,
        ci_high=short.high,
        baseline_n=short.n,
        baseline_mean=0.0,
        lift=short.net,
        p_value=short.p_value,
        p_adjusted=p_adjusted,
        train_mean=early_mean,
        holdout_mean=late_mean,
        positive_symbols=positive_symbols,
        total_symbols=len(rule.symbols),
        timeframe_consistent=None,
        extras={
            "verdict": report.short_verdict.state.value,
            "n_candidates": report.n_candidates,
            "funding_coverage": report.funding_coverage,
            "short_checks": [
                {
                    "name": check.name,
                    "passed": check.passed,
                    "detail": check.detail,
                }
                for check in report.short_checks
            ],
            "long": _stats_dict(report.long),
            "symbols_used": list(report.symbols_used),
            "symbols_missing": list(report.symbols_missing),
        },
    )
    return EvidenceFile(
        generated_at=report.generated_at,
        data_start=report.data_start,
        data_end=report.data_end,
        config={
            "spec": spec_payload(rule),
            "spec_hash": fingerprint(rule),
            "verdict": report.short_verdict.state.value,
            "verdict_note": report.short_verdict.note,
            "m": m,
        },
        records=(record,),
    )


def append_trial(
    evidence: EvidenceFile,
    ledger_path: Path = TRIALS_PATH,
    *,
    params: Mapping[str, float] | None = None,
    budget: int = FAMILY_BUDGET,
) -> int:
    """把证据写入台账；同一 spec 重跑不追加。"""
    ledger = TrialLedger(ledger_path)
    fresh: list[EvidenceRecord] = []
    for record in evidence.records:
        if ledger.has_spec(record.spec_hash):
            continue
        ledger.guard_new_attempt(record.spec_hash, record.family, budget=budget)
        fresh.append(record)
    if not fresh:
        return 0
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=params,
                note=f"{HYPOTHESIS_ID} preregistered; {SPEC_VERSION}",
            )
            for record in fresh
        ]
    )


_STATE_LABELS = {
    IndepState.SURVIVES: "通过（候选跨品种复核存活）",
    IndepState.FAILS: "失败（空边关闭）",
    IndepState.INCONCLUSIVE: "不确定",
}


def render_markdown(report: IndepReport) -> str:
    """渲染独立品种复核报告。"""
    rule = report.spec
    lines = [
        "# USDT-M 永续 4h BOS 空头 · 独立品种样本复核（perp-bos-indep-symbols-v1）",
        "",
        (
            f"- 预注册：`.memory/88-preregistration-perp-bos-independent-symbols.md`"
            f"（`{SCHEMA}`）"
        ),
        (
            f"- 研究编号：`{HYPOTHESIS_ID}`；规则指纹：`{fingerprint(rule)}`；"
            f"生成于 {report.generated_at}"
        ),
        "- 样本："
        + str(len(rule.symbols))
        + " 个非原样本 USDT-M 永续（"
        + "、".join(rule.symbols)
        + "）",
        f"- 区间：{report.data_start} → {report.data_end}；周期 4h",
        (
            "- 规则：与 `perp-bos-funding-v1` 完全一致（Zigzag 8/1.0、BOS、"
            "1 ATR 止损 / 2 ATR 目标 / 60 根、14bp 往返、真实资金费）"
        ),
        (
            "- **定位**：这是跨品种样本外复核，**不是时间独立的 OOS**；"
            "窗口 2023-11 → 2026-10 与原样本 2020–2026 重叠，"
            "只是把 8 个主流品种换成 19 个未参与选择的品种。"
        ),
        (
            f"- 样本量：BOS 候选 {report.n_candidates} 笔，"
            f"进入统计 {report.short.n + report.long.n} 笔"
            f"（覆盖率 {report.funding_coverage:.1%}）；空头主判，多头仅对照。"
        ),
        "",
        "## 主表（净 R 已扣 14bp 与真实资金费）",
        "",
        (
            "| 方向 | n | 毛 R | 手续费 | 资金费 | 净 R | 95% CI | 单侧 p |"
            f" 去尾 {rule.drop_top} 笔 | 胜率 | 平均持仓 | 平均资金费% |"
        ),
        (
            "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |"
            " ---: | ---: | ---: |"
        ),
    ]
    for stats, name in ((report.short, "空（主）"), (report.long, "多（对照）")):
        lines.append(
            f"| {name} | {stats.n} | {stats.gross:+.3f} | {stats.fee:.3f} | "
            f"{stats.funding:+.3f} | **{stats.net:+.3f}** | "
            f"[{stats.low:+.3f},{stats.high:+.3f}] | {stats.p_value:.3f} | "
            f"{stats.drop_top_net:+.3f} | {stats.win_rate:.1%} | "
            f"{stats.mean_bars:.1f} | {stats.mean_funding_pct:+.4%} |"
        )
    lines += [
        "",
        "## 判定",
        "",
        (
            f"**空头（主）：{_STATE_LABELS[report.short_verdict.state]} · "
            f"{report.short_verdict.state.name}**"
            f"（`{report.short_verdict.state.value}`）"
        ),
        "",
        report.short_verdict.note,
        "",
        (
            f"**多头（对照）：{_STATE_LABELS[report.long_verdict.state]} · "
            f"{report.long_verdict.state.name}**"
            f"（`{report.long_verdict.state.value}`）"
        ),
        "",
        report.long_verdict.note,
        "",
        "## 空头判据",
        "",
        "| 检查 | 结果 | 数值 |",
        "| --- | --- | --- |",
    ]
    for check in report.short_checks:
        lines.append(
            f"| {check.name} | {'PASS' if check.passed else 'FAIL'} | {check.detail} |"
        )
    lines += [
        "",
        "## 多头判据（对照）",
        "",
        "| 检查 | 结果 | 数值 |",
        "| --- | --- | --- |",
    ]
    for check in report.long_checks:
        lines.append(
            f"| {check.name} | {'PASS' if check.passed else 'FAIL'} | {check.detail} |"
        )
    lines += [
        "",
        "## 分品种",
        "",
        "| 品种 | 空 n | 空净 R | 多 n | 多净 R |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.n_short} | {row.mean_short:+.3f} | "
            f"{row.n_long} | {row.mean_long:+.3f} |"
        )
    lines += [
        "",
        "## 分半",
        "",
        "| 段 | 空 n | 空净 R | 多 n | 多净 R |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in report.half_rows:
        lines.append(
            f"| {row.bucket} | {row.n_short} | {row.mean_short:+.3f} | "
            f"{row.n_long} | {row.mean_long:+.3f} |"
        )
    lines += [
        "",
        "## 分年",
        "",
        "| 年 | 空 n | 空净 R | 多 n | 多净 R |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.n_short} | {row.mean_short:+.3f} | "
            f"{row.n_long} | {row.mean_long:+.3f} |"
        )
    lines += [
        "",
        "## 诊断与边界",
        "",
        "- 正资金费对空头是收入、对多头是支出；主表“资金费”列为正表示支出。",
        (
            "- 资金费按入场名义本金、bar 级收盘时间近似；"
            "未建模保证金、强平、借币、冲击。"
        ),
        "- **不是时间独立的 OOS**：与原样本共享 2023-11 → 2026-10；只换品种。",
        (
            "- **同规则、同一选择历史**：BOS 空边来自原 8 品种；"
            "跨品种外推仍受选择偏差影响。"
        ),
        (
            "- 样本池由资金费缓存可得性决定（100 个非原样本品种中只有 19 个有"
            "完整缓存），非全市场，存在可用性/幸存者偏差。"
        ),
        "- 只覆盖 2023-11 → 2026-10（含 2026）；原样本的 2020–2022 不在此窗口。",
        "",
        "## 判读",
        "",
        (
            "- 空头 6 条全过 → 候选“跨品种复核通过”，"
            "下一步仍需前向 paper（41）或真正的时间外样本；不是 edge。"
        ),
        "- 空头失败（CI 上界 < 0）→ 4h BOS 空边关闭，不再换品种/加过滤救活。",
        "- 不确定 → 不升级、不加仓；按预注册只能原样记录。",
        "- 不得在看过结果后改分半、广度阈值、去尾笔数、区间或成本。",
    ]
    return "\n".join(lines) + "\n"


def write_report(
    report: IndepReport,
    directory: Path = OUTPUT_DIR,
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            _report_dict(report),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="USDT-M 永续 4h BOS 空头独立品种复核")
    parser.add_argument("--kline-dir", type=Path, default=KLINE_DIR)
    parser.add_argument("--funding-dir", type=Path, default=FUNDING_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE_DIR)
    parser.add_argument("--trials-path", type=Path, default=TRIALS_PATH)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    report = evaluate(kline_dir=args.kline_dir, funding_dir=args.funding_dir)

    ledger = TrialLedger(args.trials_path)
    spec_hash = fingerprint(report.spec)
    fresh = 0 if ledger.has_spec(spec_hash) else 1
    m = max(1, ledger.attempts(FAMILY) + fresh)
    evidence = build_evidence(report, m=m)

    path = write_report(report, args.output_dir)
    save_evidence(args.evidence_dir / f"{EVIDENCE_STEM}.json", evidence)
    written = (
        0
        if args.no_ledger
        else append_trial(
            evidence,
            args.trials_path,
            params=trial_params(report.spec),
        )
    )
    print(f"written: {path}")
    for stats, name in ((report.short, "short"), (report.long, "long")):
        print(
            f"{name} n={stats.n} gross={stats.gross:+.3f} "
            f"fee={stats.fee:.3f} funding={stats.funding:+.3f} "
            f"net={stats.net:+.3f} CI[{stats.low:+.3f},{stats.high:+.3f}] "
            f"p={stats.p_value:.3f}"
        )
    print(f"short verdict: {report.short_verdict.state.value}")
    for check in report.short_checks:
        print(f"  {'PASS' if check.passed else 'FAIL'} {check.name}: {check.detail}")
    print(f"trials +{written}")
    return 0


def _load_funding_cache(
    path: Path,
    symbol: str,
    start: int,
    end: int,
) -> FundingSeries:
    frame = pd.read_parquet(path)
    mask = (frame["time"] >= start) & (frame["time"] <= end)
    return FundingSeries(
        symbol=symbol,
        times=frame.loc[mask, "time"].to_numpy(dtype=np.int64),
        rates=frame.loc[mask, "rate"].to_numpy(dtype=np.float64),
    )


def _row_values(subset: Sequence[Sample]) -> tuple[int, float, int, float]:
    short_values = [item.r_net for item in subset if item.direction == -1]
    long_values = [item.r_net for item in subset if item.direction == 1]
    return (
        len(short_values),
        float(np.mean(short_values)) if short_values else 0.0,
        len(long_values),
        float(np.mean(long_values)) if long_values else 0.0,
    )


def _symbol_row(symbol: str, samples: Sequence[Sample]) -> DirectionRow:
    subset = [item for item in samples if item.symbol == symbol]
    n_short, mean_short, n_long, mean_long = _row_values(subset)
    return DirectionRow("symbol", symbol, n_short, mean_short, n_long, mean_long)


def _bucket_row(
    dimension: str,
    bucket: str,
    subset: Sequence[Sample],
) -> DirectionRow:
    n_short, mean_short, n_long, mean_long = _row_values(subset)
    return DirectionRow(dimension, bucket, n_short, mean_short, n_long, mean_long)


def _stats_dict(stats: SideStats) -> dict[str, object]:
    return {
        "direction": stats.direction,
        "n": stats.n,
        "net": stats.net,
        "gross": stats.gross,
        "fee": stats.fee,
        "funding": stats.funding,
        "low": stats.low,
        "high": stats.high,
        "p_value": stats.p_value,
        "drop_top_net": stats.drop_top_net,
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


def _report_dict(report: IndepReport) -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "version": SPEC_VERSION,
        "hypothesis_id": HYPOTHESIS_ID,
        "spec_hash": fingerprint(report.spec),
        "generated_at": report.generated_at,
        "data_start": report.data_start,
        "data_end": report.data_end,
        "spec": spec_payload(report.spec),
        "symbols_used": list(report.symbols_used),
        "symbols_missing": list(report.symbols_missing),
        "n_candidates": report.n_candidates,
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
        "half_rows": [_row_dict(row) for row in report.half_rows],
        "year_rows": [_row_dict(row) for row in report.year_rows],
    }


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
