"""SMC2 订单块回踩证据报告。

读 8 品种 × 1h/4h 缓存，按 `smc-ob-v1` 触发，pool / 2R 两档目标各跑一遍，
用同腿同色 K 线区间做对照，写 `evidence/order_block.json` 与逐笔样本。

规则与判定口径见 `.memory/04-evaluation.md` 第二十六节。状态由文件决定，不允许人工填。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.barriers import (
    BarrierKind,
    BarrierOutcome,
    BarrierSpec,
    simulate_barrier,
)
from ..analysis.event import EventRole
from ..analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockExclusions,
    OrderBlockSetup,
    OrderBlockSide,
    OrderBlockSpec,
    detect_order_block_events,
)
from ..analysis.pools import TargetRule
from ..core.atr import atr_series
from ..core.instruments import Market
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import TrialLedger, TrialRecord
from ..research.samples import SampleOutcome, SampleRecord, sample_id_for, write_samples
from ..research.stats import DEFAULT_STATS_CONFIG, StatsConfig
from .corpus import spot_path
from .rule_stats import RuleStats, classify_rule, summarize_rule
from .setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/order_block.json")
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
_HYPOTHESIS_ID = "SMC2_ORDER_BLOCK_RETEST"
_MIN_SAMPLES = 100
_TRAIN_SHARE = 0.7
_MIN_RISK_ATR = 1.0
_SAMPLE_CAP = 2000

_RULES: tuple[TargetRule, ...] = (TargetRule.POOL, TargetRule.FIXED_2R)
_RULE_SUFFIX: dict[TargetRule, str] = {
    TargetRule.POOL: "POOL",
    TargetRule.FIXED_2R: "2R",
}


@dataclass(frozen=True, slots=True)
class OrderBlockRecord:
    """一笔已判定交易；既用于统计，也用于导出逐笔样本。"""

    symbol: str
    interval: str
    role: EventRole
    side: OrderBlockSide
    direction: int
    pair_id: str
    trigger_index: int
    trigger_time: int
    entry: float
    stop: float
    target: float
    risk_atr: float
    rr: float
    cost_r: float
    outcome: BarrierKind
    exit_index: int
    r_gross: float | None
    r_net: float | None
    bars_held: int


def evaluate_frame(
    df: pd.DataFrame,
    atr: np.ndarray,
    *,
    symbol: str,
    interval: str,
    spec: OrderBlockSpec = DEFAULT_ORDER_BLOCK_SPEC,
) -> tuple[list[OrderBlockRecord], OrderBlockExclusions]:
    """跑一个数据集：检测订单块 → 模拟屏障 → 逐笔记录（含对照）。"""
    events, counts = detect_order_block_events(
        df, atr, symbol=symbol, interval=interval, spec=spec
    )
    records: list[OrderBlockRecord] = []
    barrier = spec.barrier
    for event in events:
        records.append(_to_record(event.block, _simulate(df, event.block, barrier)))
        if event.control is not None:
            records.append(_to_record(event.control, _simulate(df, event.control, barrier)))
    return records, counts


def _simulate(
    df: pd.DataFrame,
    setup: OrderBlockSetup,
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


def build_evidence(
    records: Mapping[TargetRule, Sequence[OrderBlockRecord]],
    exclusions: Mapping[TargetRule, OrderBlockExclusions],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    spec: OrderBlockSpec = DEFAULT_ORDER_BLOCK_SPEC,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    m: int | None = None,
) -> EvidenceFile:
    """把各档目标的逐笔记录聚合成统一证据文件。"""
    prepared: dict[TargetRule, tuple[OrderBlockSpec, RuleStats]] = {}
    pvalues: dict[TargetRule, float] = {}
    for rule in _RULES:
        rule_spec = replace(spec, target_rule=rule)
        rule_stats = summarize_rule(
            records.get(rule, ()),
            intervals=_INTERVALS,
            train_share=_TRAIN_SHARE,
            stats_config=stats_config,
        )
        prepared[rule] = (rule_spec, rule_stats)
        if rule_stats.p_value is not None:
            pvalues[rule] = rule_stats.p_value

    total_m = max(len(_RULES), m if m is not None else len(_RULES))
    adjusted = bh_adjust(pvalues, m=total_m) if pvalues else {}

    evidence_records: list[EvidenceRecord] = []
    for rule in _RULES:
        rule_spec, rule_stats = prepared[rule]
        tier, reason = classify_rule(
            rule_stats,
            adjusted.get(rule),
            min_samples=_MIN_SAMPLES,
            min_risk_atr=_MIN_RISK_ATR,
        )
        evidence_records.append(
            EvidenceRecord(
                hypothesis_id=_hypothesis_id(rule),
                version=rule_spec.version,
                family=_FAMILY,
                market=Market.SPOT,
                tier=tier,
                reason=reason,
                spec_hash=_spec_hash(rule_spec, stats_config),
                data_start=data_start,
                data_end=data_end,
                n=rule_stats.distribution.n,
                mean=rule_stats.distribution.mean,
                median=rule_stats.distribution.median,
                win_rate=rule_stats.distribution.win_rate,
                ci_low=rule_stats.distribution.ci_low,
                ci_high=rule_stats.distribution.ci_high,
                baseline_n=None if rule_stats.baseline is None else rule_stats.baseline.n,
                baseline_mean=None if rule_stats.baseline is None else rule_stats.baseline.mean,
                lift=rule_stats.lift,
                p_value=rule_stats.p_value,
                p_adjusted=adjusted.get(rule),
                train_mean=rule_stats.train_mean,
                holdout_mean=rule_stats.holdout_mean,
                positive_symbols=rule_stats.positive_symbols,
                total_symbols=rule_stats.total_symbols,
                timeframe_consistent=rule_stats.timeframe_consistent,
                extras={
                    "target_rule": rule.value,
                    "median_risk_atr": rule_stats.median_risk_atr,
                    "mean_cost_r": rule_stats.mean_cost_r,
                    "overlap_share": rule_stats.overlap_share,
                    "exclusions": _exclusions_dict(exclusions.get(rule, OrderBlockExclusions())),
                    "by_symbol": list(rule_stats.by_symbol),
                    "paper_only": True,
                },
            )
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
        records=tuple(evidence_records),
    )


def record_trials(
    evidence: EvidenceFile,
    ledger_path: Path = _LEDGER_PATH,
    *,
    spec: OrderBlockSpec = DEFAULT_ORDER_BLOCK_SPEC,
) -> int:
    """把本批证据写入台账；同一 spec 重跑不追加。"""
    ledger = TrialLedger(ledger_path)
    fresh = [item for item in evidence.records if not ledger.has_spec(item.spec_hash)]
    if not fresh:
        return 0
    by_hypothesis = {
        _hypothesis_id(rule): replace(spec, target_rule=rule) for rule in _RULES
    }
    for record in fresh:
        ledger.guard_new_attempt(record.spec_hash, record.family)
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=_params(by_hypothesis[record.hypothesis_id]),
                note=record.hypothesis_id,
            )
            for record in fresh
        ]
    )


def main() -> None:
    """读缓存行情，生成 `evidence/order_block.json` 并写入台账。"""
    starts: list[int] = []
    ends: list[int] = []
    used: list[str] = []
    records: dict[TargetRule, list[OrderBlockRecord]] = {rule: [] for rule in _RULES}
    exclusions: dict[TargetRule, OrderBlockExclusions] = {
        rule: OrderBlockExclusions() for rule in _RULES
    }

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
                period=8,
            )
            for rule in _RULES:
                rule_spec = replace(DEFAULT_ORDER_BLOCK_SPEC, target_rule=rule)
                batch, counts = evaluate_frame(
                    frame, atr, symbol=symbol, interval=interval, spec=rule_spec
                )
                records[rule].extend(batch)
                exclusions[rule] = _plus(exclusions[rule], counts)
            starts.append(int(frame["time"].min()))
            ends.append(int(frame["time"].max()))
            used.append(f"{symbol}_{interval}")

    if not any(records.values()):
        print("没有触发，未写入证据")
        return

    ledger = TrialLedger(_LEDGER_PATH)
    spec_hashes = {
        _spec_hash(replace(DEFAULT_ORDER_BLOCK_SPEC, target_rule=rule), DEFAULT_STATS_CONFIG)
        for rule in _RULES
    }
    new_attempts = len({item for item in spec_hashes if not ledger.has_spec(item)})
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
    for rule in _RULES:
        _write_samples(records[rule], _hypothesis_id(rule), DEFAULT_ORDER_BLOCK_SPEC.version)
    _print_evidence(evidence, used)


def _load_frame(symbol: str, interval: str) -> pd.DataFrame | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    frame = pd.read_parquet(path).reset_index(drop=True)
    start = int(pd.Timestamp(_START, tz="UTC").timestamp())
    return frame[frame["time"] >= start].reset_index(drop=True)


def _to_record(
    setup: OrderBlockSetup,
    outcome: BarrierOutcome,
) -> OrderBlockRecord:
    return OrderBlockRecord(
        symbol=setup.symbol,
        interval=setup.interval,
        role=setup.role,
        side=setup.side,
        direction=setup.direction,
        pair_id=setup.pair_id,
        trigger_index=setup.trigger_index,
        trigger_time=setup.trigger_time,
        entry=setup.entry_price,
        stop=setup.stop_price,
        target=setup.target_price,
        risk_atr=setup.risk_atr,
        rr=setup.rr,
        cost_r=outcome.cost_r,
        outcome=outcome.kind,
        exit_index=outcome.exit_index,
        r_gross=outcome.r_gross,
        r_net=outcome.r_net,
        bars_held=outcome.bars_held,
    )


def _write_samples(
    records: Sequence[OrderBlockRecord],
    hypothesis_id: str,
    version: str,
) -> None:
    """导出逐笔样本；超过上限时按固定步长抽样，只用于人工翻看。"""
    payload = sorted(
        (_sample(item, hypothesis_id, version) for item in records),
        key=lambda item: (item.symbol, item.interval, item.trigger_time),
    )
    if not payload:
        return
    total = len(payload)
    stride = -(-total // _SAMPLE_CAP) if total > _SAMPLE_CAP else 1
    if stride > 1:
        payload = payload[::stride]
    write_samples(_SAMPLES_DIR, hypothesis_id, payload)
    suffix = "" if stride == 1 else f"（原始 {total} 行，步长 {stride} 抽样）"
    print(f"样本 {len(payload)} 行{suffix} -> {_SAMPLES_DIR}")


def _sample(record: OrderBlockRecord, hypothesis_id: str, version: str) -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id_for(
            f"{hypothesis_id}:{record.role.value}:{record.pair_id}",
            record.symbol,
            record.interval,
            record.trigger_time,
        ),
        hypothesis_id=hypothesis_id,
        version=version,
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
            "side": record.side.value,
            "pair_id": record.pair_id,
            "risk_atr": record.risk_atr,
            "rr": record.rr,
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


def _hypothesis_id(rule: TargetRule) -> str:
    return f"{_HYPOTHESIS_ID}_{_RULE_SUFFIX[rule]}"


def _spec_dict(spec: OrderBlockSpec) -> dict[str, object]:
    return {
        "version": spec.version,
        "swing": {
            "version": spec.swing.version,
            "left_bars": spec.swing.left_bars,
            "right_bars": spec.swing.right_bars,
            "min_amplitude_atr": spec.swing.min_amplitude_atr,
        },
        "min_leg_atr": spec.min_leg_atr,
        "stop_buffer_atr": spec.stop_buffer_atr,
        "max_retest_bars": spec.max_retest_bars,
        "min_risk_atr": spec.min_risk_atr,
        "max_risk_atr": spec.max_risk_atr,
        "min_rr": spec.min_rr,
        "max_hold_bars": spec.max_hold_bars,
        "target_rule": spec.target_rule.value,
        "fee": spec.fee,
        "slippage": spec.slippage,
    }


def _params(spec: OrderBlockSpec) -> dict[str, float]:
    return {
        "left_bars": float(spec.swing.left_bars),
        "right_bars": float(spec.swing.right_bars),
        "min_amplitude_atr": spec.swing.min_amplitude_atr,
        "min_leg_atr": spec.min_leg_atr,
        "stop_buffer_atr": spec.stop_buffer_atr,
        "max_retest_bars": float(spec.max_retest_bars),
        "min_risk_atr": spec.min_risk_atr,
        "max_risk_atr": spec.max_risk_atr,
        "min_rr": spec.min_rr,
        "max_hold_bars": float(spec.max_hold_bars),
        "target_rule": float(_RULES.index(spec.target_rule)),
        "fee": spec.fee,
        "slippage": spec.slippage,
    }


def _spec_hash(spec: OrderBlockSpec, stats_config: StatsConfig) -> str:
    return spec_hash_of(
        {
            "rule": "order_block",
            "spec": _spec_dict(spec),
            "stats": _stats_dict(stats_config),
        }
    )


def _stats_dict(config: StatsConfig) -> dict[str, object]:
    return {
        "block_size": config.block_size,
        "n_boot": config.n_boot,
        "n_perm": config.n_perm,
        "seed": config.seed,
        "min_samples": config.min_samples,
    }


def _plus(left: OrderBlockExclusions, right: OrderBlockExclusions) -> OrderBlockExclusions:
    return OrderBlockExclusions(
        candidates=left.candidates + right.candidates,
        no_prior_swing=left.no_prior_swing + right.no_prior_swing,
        short_leg=left.short_leg + right.short_leg,
        no_break=left.no_break + right.no_break,
        no_ob=left.no_ob + right.no_ob,
        invalidated=left.invalidated + right.invalidated,
        expired=left.expired + right.expired,
        duplicate=left.duplicate + right.duplicate,
        min_risk=left.min_risk + right.min_risk,
        risk_cap=left.risk_cap + right.risk_cap,
        no_target_pool=left.no_target_pool + right.no_target_pool,
        rr_below_min=left.rr_below_min + right.rr_below_min,
        no_control=left.no_control + right.no_control,
    )


def _exclusions_dict(counts: OrderBlockExclusions) -> dict[str, int]:
    return {
        "candidates": counts.candidates,
        "no_prior_swing": counts.no_prior_swing,
        "short_leg": counts.short_leg,
        "no_break": counts.no_break,
        "no_ob": counts.no_ob,
        "invalidated": counts.invalidated,
        "expired": counts.expired,
        "duplicate": counts.duplicate,
        "min_risk": counts.min_risk,
        "risk_cap": counts.risk_cap,
        "no_target_pool": counts.no_target_pool,
        "rr_below_min": counts.rr_below_min,
        "no_control": counts.no_control,
    }


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


if __name__ == "__main__":
    main()
