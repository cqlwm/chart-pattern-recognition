"""SMC LTH 尺度检验证据报告。

规则见 `.memory/09-preregistration-smc-lth.md`。读 8 品种 × 1h/4h 永续缓存，
用价格-only ATR ZigZag（k=3.5）产出 LTH 折点，只在折点被插针突破且收盘收回时入场，
目标固定 2R；对照组为同折点的首次回踩未破。写 `evidence/smc_lth.json` 与抽样样本。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.barriers import (
    BarrierKind,
    BarrierOutcome,
    BarrierSpec,
    simulate_barrier,
)
from ..analysis.event import EventRole
from ..analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    ExclusionCounts,
    LiquiditySweepSpec,
    SweepSetup,
    detect_sweep_events,
)
from ..analysis.pools import TargetRule
from ..analysis.price_zigzag import (
    DEFAULT_PRICE_ZIGZAG_SPEC,
    PriceZigzagSpec,
    detect_price_zigzag,
)
from ..core.atr import atr_series
from ..core.instruments import Market
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import TrialLedger, TrialRecord
from ..research.samples import SampleOutcome, SampleRecord, sample_id_for, write_samples
from ..research.stats import DEFAULT_STATS_CONFIG, StatsConfig
from .corpus import usdm_path
from .rule_stats import RuleStats, classify_rule, summarize_rule
from .setup_registry import bh_adjust

_EVIDENCE_PATH = Path("evidence/smc_lth.json")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_SAMPLES_DIR = Path("evidence/samples")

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
_START = "2018-01-01"
_FAMILY = "smc"
_HYPOTHESIS_ID = "SMC1_LTH_SWEEP_2R"
_VERSION = "smc-lth-v1"
_MIN_SAMPLES = 200
_TRAIN_SHARE = 0.7
_MIN_RISK_ATR = 1.0
_MIN_POSITIVE_SYMBOLS = 5
_SAMPLE_CAP = 2000
_ATR_PERIOD = 8

_LTH_SWEEP_SPEC = replace(
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    version=_VERSION,
    target_rule=TargetRule.FIXED_2R,
)


@dataclass(frozen=True, slots=True)
class SmcLthSpec:
    """LTH 尺度检验的完整 spec；`smc-lth-v1` 之后不得原地调参。"""

    version: str = _VERSION
    zigzag: PriceZigzagSpec = DEFAULT_PRICE_ZIGZAG_SPEC
    sweep: LiquiditySweepSpec = _LTH_SWEEP_SPEC
    atr_period: int = _ATR_PERIOD

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.sweep.target_rule is not TargetRule.FIXED_2R:
            raise ValueError("smc-lth-v1 只测 fixed_2r")
        if self.atr_period < 1:
            raise ValueError("atr_period 必须 >= 1")


DEFAULT_SMC_LTH_SPEC = SmcLthSpec()


@dataclass(frozen=True, slots=True)
class SmcLthRecord:
    """一笔已判定交易；既用于统计，也用于导出逐笔样本。"""

    symbol: str
    interval: str
    role: EventRole
    direction: int
    trigger_index: int
    trigger_time: int
    pair_id: str
    entry: float
    stop: float
    target: float
    risk_atr: float
    cost_r: float
    outcome: BarrierKind
    exit_index: int
    r_gross: float | None
    r_net: float | None
    bars_held: int


def evaluate_frame(
    df: pd.DataFrame,
    atr: NDArray[np.float64],
    *,
    symbol: str,
    interval: str,
    spec: SmcLthSpec = DEFAULT_SMC_LTH_SPEC,
) -> tuple[list[SmcLthRecord], ExclusionCounts]:
    """跑一个数据集：价格 ZigZag → 扫单事件 → 屏障模拟 → 逐笔记录。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    swings = detect_price_zigzag(high, low, close, atr, spec=spec.zigzag)
    events, counts = detect_sweep_events(
        df,
        atr,
        symbol=symbol,
        interval=interval,
        spec=spec.sweep,
        swings=swings,
    )
    records: list[SmcLthRecord] = []
    barrier = spec.sweep.barrier
    for event in events:
        records.append(_to_record(event.sweep, _simulate(df, event.sweep, barrier)))
        if event.control is not None:
            records.append(_to_record(event.control, _simulate(df, event.control, barrier)))
    return records, counts


def build_evidence(
    records: Sequence[SmcLthRecord],
    exclusions: ExclusionCounts,
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    spec: SmcLthSpec = DEFAULT_SMC_LTH_SPEC,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    m: int | None = None,
) -> EvidenceFile:
    """把逐笔记录聚合成单档 `fixed_2r` 证据文件。"""
    stats = summarize_rule(
        records,
        intervals=_INTERVALS,
        train_share=_TRAIN_SHARE,
        stats_config=stats_config,
    )
    total_m = max(1, m if m is not None else 1)
    pvalues = (
        {TargetRule.FIXED_2R: stats.p_value}
        if stats.p_value is not None
        else {}
    )
    adjusted = bh_adjust(pvalues, m=total_m) if pvalues else {}
    p_adjusted = adjusted.get(TargetRule.FIXED_2R)
    tier, reason = _classify(stats, p_adjusted)

    record = EvidenceRecord(
        hypothesis_id=_HYPOTHESIS_ID,
        version=spec.version,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=reason,
        spec_hash=spec_hash(spec, stats_config),
        data_start=data_start,
        data_end=data_end,
        n=stats.distribution.n,
        mean=stats.distribution.mean,
        median=stats.distribution.median,
        win_rate=stats.distribution.win_rate,
        ci_low=stats.distribution.ci_low,
        ci_high=stats.distribution.ci_high,
        baseline_n=None if stats.baseline is None else stats.baseline.n,
        baseline_mean=None if stats.baseline is None else stats.baseline.mean,
        lift=stats.lift,
        p_value=stats.p_value,
        p_adjusted=p_adjusted,
        train_mean=stats.train_mean,
        holdout_mean=stats.holdout_mean,
        positive_symbols=stats.positive_symbols,
        total_symbols=stats.total_symbols,
        timeframe_consistent=stats.timeframe_consistent,
        extras={
            "target_rule": spec.sweep.target_rule.value,
            "zigzag_k": spec.zigzag.k,
            "atr_period": spec.atr_period,
            "median_risk_atr": stats.median_risk_atr,
            "mean_cost_r": stats.mean_cost_r,
            "overlap_share": stats.overlap_share,
            "exclusions": _exclusions_dict(exclusions),
            "by_symbol": list(stats.by_symbol),
            "paper_only": True,
        },
    )
    return EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config={
            "spec": _spec_dict(spec),
            "stats": _stats_dict(stats_config),
            "m": total_m,
            "exploratory": False,
        },
        records=(record,),
    )


def record_trials(
    evidence: EvidenceFile,
    ledger_path: Path = _LEDGER_PATH,
    *,
    spec: SmcLthSpec = DEFAULT_SMC_LTH_SPEC,
) -> int:
    """把本批证据写入台账；同一 spec 重跑不追加。"""
    ledger = TrialLedger(ledger_path)
    fresh = [item for item in evidence.records if not ledger.has_spec(item.spec_hash)]
    if not fresh:
        return 0
    for record in fresh:
        ledger.guard_new_attempt(record.spec_hash, record.family)
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=_params(spec),
                note=record.hypothesis_id,
            )
            for record in fresh
        ]
    )


def spec_hash(
    spec: SmcLthSpec,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> str:
    """规则指纹；k、ATR 周期、止损/目标与统计配置任一变化都会改变指纹。"""
    return spec_hash_of(
        {
            "rule": "smc_lth_sweep",
            "spec": _spec_dict(spec),
            "stats": _stats_dict(stats_config),
        }
    )


def main() -> None:
    """读缓存行情，生成 `evidence/smc_lth.json` 并写入台账。"""
    starts: list[int] = []
    ends: list[int] = []
    used: list[str] = []
    records: list[SmcLthRecord] = []
    exclusions = ExclusionCounts()

    for symbol in _SYMBOLS:
        for interval in _INTERVALS:
            frame = _load_frame(symbol, interval)
            if frame is None:
                print(f"跳过 {symbol} {interval}：缺少缓存")
                continue
            atr = atr_series(
                frame["high"].to_numpy(dtype=np.float64),
                frame["low"].to_numpy(dtype=np.float64),
                frame["close"].to_numpy(dtype=np.float64),
                period=_ATR_PERIOD,
            )
            batch, counts = evaluate_frame(
                frame, atr, symbol=symbol, interval=interval
            )
            records.extend(batch)
            exclusions = _plus(exclusions, counts)
            starts.append(int(frame["time"].min()))
            ends.append(int(frame["time"].max()))
            used.append(f"{symbol}_{interval}")

    if not records:
        print("没有触发，未写入证据")
        return

    ledger = TrialLedger(_LEDGER_PATH)
    new_attempts = 0 if ledger.has_spec(spec_hash(DEFAULT_SMC_LTH_SPEC)) else 1
    total_m = ledger.attempts(_FAMILY) + new_attempts

    evidence = build_evidence(
        records,
        exclusions,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(min(starts)),
        data_end=_iso(max(ends)),
        m=total_m,
    )
    save_evidence(_EVIDENCE_PATH, evidence)
    written = record_trials(evidence, _LEDGER_PATH)
    attempts = TrialLedger(_LEDGER_PATH).attempts(_FAMILY)
    print(f"台账新增 {written} 行；family={_FAMILY} 累计尝试 {attempts} 个 spec")
    _write_samples(records)
    _print_evidence(evidence, used)


def _classify(
    stats: RuleStats,
    p_adjusted: float | None,
) -> tuple[EvidenceTier, str]:
    """复用统一 Tier 判定，并补上预注册的 CI 下界与 5/8 广度门槛。"""
    tier, reason = classify_rule(
        stats,
        p_adjusted,
        min_samples=_MIN_SAMPLES,
        min_risk_atr=_MIN_RISK_ATR,
    )
    if tier is EvidenceTier.A:
        if stats.distribution.ci_low <= 0.0:
            return EvidenceTier.C, "CI 下界 <= 0"
        if stats.positive_symbols < _MIN_POSITIVE_SYMBOLS:
            return (
                EvidenceTier.B,
                f"正品种 {stats.positive_symbols} < {_MIN_POSITIVE_SYMBOLS}/8",
            )
    return tier, reason


def _simulate(
    df: pd.DataFrame,
    setup: SweepSetup,
    spec: BarrierSpec,
) -> BarrierOutcome:
    return simulate_barrier(
        df,
        trigger_index=setup.trigger_index,
        direction=setup.direction,
        entry=setup.entry_price,
        stop=setup.stop_price,
        target=setup.target_price,
        spec=spec,
    )


def _to_record(setup: SweepSetup, outcome: BarrierOutcome) -> SmcLthRecord:
    return SmcLthRecord(
        symbol=setup.symbol,
        interval=setup.interval,
        role=setup.role,
        direction=setup.direction,
        trigger_index=setup.trigger_index,
        trigger_time=setup.trigger_time,
        pair_id=setup.pair_id,
        entry=setup.entry_price,
        stop=setup.stop_price,
        target=setup.target_price,
        risk_atr=setup.risk_atr,
        cost_r=outcome.cost_r,
        outcome=outcome.kind,
        exit_index=outcome.exit_index,
        r_gross=outcome.r_gross,
        r_net=outcome.r_net,
        bars_held=outcome.bars_held,
    )


def _load_frame(symbol: str, interval: str) -> pd.DataFrame | None:
    path = usdm_path(symbol, interval)
    if not path.exists():
        return None
    frame = pd.read_parquet(path).reset_index(drop=True)
    start = int(pd.Timestamp(_START, tz="UTC").timestamp())
    filtered = frame[frame["time"] >= start].reset_index(drop=True)
    return None if filtered.empty else filtered


def _plus(left: ExclusionCounts, right: ExclusionCounts) -> ExclusionCounts:
    return ExclusionCounts(
        candidates=left.candidates + right.candidates,
        close_through=left.close_through + right.close_through,
        ambiguous=left.ambiguous + right.ambiguous,
        min_risk=left.min_risk + right.min_risk,
        risk_cap=left.risk_cap + right.risk_cap,
        no_target_pool=left.no_target_pool + right.no_target_pool,
        rr_below_min=left.rr_below_min + right.rr_below_min,
        no_control=left.no_control + right.no_control,
    )


def _exclusions_dict(counts: ExclusionCounts) -> dict[str, int]:
    return {
        "candidates": counts.candidates,
        "close_through": counts.close_through,
        "ambiguous": counts.ambiguous,
        "min_risk": counts.min_risk,
        "risk_cap": counts.risk_cap,
        "no_target_pool": counts.no_target_pool,
        "rr_below_min": counts.rr_below_min,
        "no_control": counts.no_control,
    }


def _write_samples(records: Sequence[SmcLthRecord]) -> None:
    """导出逐笔样本；超过上限时按固定步长抽样，只用于人工翻看。"""
    payload = sorted(
        (_sample(item) for item in records),
        key=lambda item: (item.symbol, item.interval, item.trigger_time),
    )
    if not payload:
        return
    total = len(payload)
    stride = -(-total // _SAMPLE_CAP) if total > _SAMPLE_CAP else 1
    if stride > 1:
        payload = payload[::stride]
    write_samples(_SAMPLES_DIR, _HYPOTHESIS_ID, payload)
    suffix = "" if stride == 1 else f"（原始 {total} 行，步长 {stride} 抽样）"
    print(f"样本 {len(payload)} 行{suffix} -> {_SAMPLES_DIR}")


def _sample(record: SmcLthRecord) -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id_for(
            f"{_HYPOTHESIS_ID}:{record.role.value}:{record.pair_id}",
            record.symbol,
            record.interval,
            record.trigger_time,
        ),
        hypothesis_id=_HYPOTHESIS_ID,
        version=_VERSION,
        symbol=record.symbol,
        interval=record.interval,
        direction=record.direction,
        trigger_index=record.trigger_index,
        trigger_time=record.trigger_time,
        entry=record.entry,
        stop=record.stop,
        target=record.target,
        outcome=SampleOutcome(record.outcome.value),
        exit_index=record.exit_index,
        exit_time=None,
        exit_price=None,
        r_net=record.r_net,
        r_gross=record.r_gross,
        mfe_atr=None,
        mae_atr=None,
        label_atr=None,
        label_sign=None,
        bars_held=record.bars_held,
        regime="",
        extras={
            "role": record.role.value,
            "pair_id": record.pair_id,
            "risk_atr": record.risk_atr,
            "cost_r": record.cost_r,
        },
    )


def _print_evidence(evidence: EvidenceFile, used: Sequence[str]) -> None:
    print(f"datasets={len(used)} · m={evidence.config['m']}")
    for record in evidence.records:
        print(
            f"{record.hypothesis_id} · n={record.n} "
            f"base={record.baseline_n} lift={_num(record.lift)} "
            f"mean={record.mean:+.3f}R median={record.median:+.3f} "
            f"CI [{record.ci_low:+.3f}, {record.ci_high:+.3f}] "
            f"train={_num(record.train_mean)} holdout={_num(record.holdout_mean)}"
        )
        print(f"  tier={record.tier.value} · {record.reason}")
    print(f"written: {_EVIDENCE_PATH}")


def _num(value: float | None) -> str:
    return "null" if value is None else f"{value:+.3f}"


def _spec_dict(spec: SmcLthSpec) -> dict[str, object]:
    return {
        "version": spec.version,
        "zigzag": {
            "version": spec.zigzag.version,
            "k": spec.zigzag.k,
        },
        "atr_period": spec.atr_period,
        "sweep": {
            "version": spec.sweep.version,
            "stop_buffer_atr": spec.sweep.stop_buffer_atr,
            "control_touch_atr": spec.sweep.control_touch_atr,
            "min_risk_atr": spec.sweep.min_risk_atr,
            "max_risk_atr": spec.sweep.max_risk_atr,
            "min_rr": spec.sweep.min_rr,
            "max_hold_bars": spec.sweep.max_hold_bars,
            "target_rule": spec.sweep.target_rule.value,
            "fee": spec.sweep.fee,
            "slippage": spec.sweep.slippage,
        },
    }


def _params(spec: SmcLthSpec) -> dict[str, float]:
    return {
        "k": spec.zigzag.k,
        "atr_period": float(spec.atr_period),
        "stop_buffer_atr": spec.sweep.stop_buffer_atr,
        "control_touch_atr": spec.sweep.control_touch_atr,
        "min_risk_atr": spec.sweep.min_risk_atr,
        "max_risk_atr": spec.sweep.max_risk_atr,
        "min_rr": spec.sweep.min_rr,
        "max_hold_bars": float(spec.sweep.max_hold_bars),
        "target_rule": float(list(TargetRule).index(spec.sweep.target_rule)),
        "fee": spec.sweep.fee,
        "slippage": spec.sweep.slippage,
    }


def _stats_dict(config: StatsConfig) -> dict[str, object]:
    return {
        "block_size": config.block_size,
        "n_boot": config.n_boot,
        "n_perm": config.n_perm,
        "seed": config.seed,
        "min_samples": config.min_samples,
    }


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


if __name__ == "__main__":
    main()
