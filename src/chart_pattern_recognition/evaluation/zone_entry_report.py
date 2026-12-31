"""H3_ZONE_ENTRY 证据报告。

读 `.data/klines/spot/{symbol}_1h.parquet` 与 `{symbol}_4h.parquet`，按 `zone-entry-v1` 触发、
模拟屏障、做 70/30 时间切分，写 `evidence/zone_entry.json`（统一证据 schema）。

状态由文件决定，不允许人工填；规则与判定口径见 `.memory/04-evaluation.md` 第二十节。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.snapshot import StructureState, structure_state_series
from ..analysis.zone_entry import (
    DEFAULT_ZONE_ENTRY_SPEC,
    ZoneEntrySpec,
    ZoneOutcome,
    ZoneSetup,
    align_htf,
    detect_zone_setups,
    htf_trend_mask,
    simulate_zone_trade,
)
from ..core.atr import atr_series
from ..core.instruments import Market
from ..core.zigzag import zigzag_indicator
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import TrialLedger, TrialRecord
from ..research.samples import (
    SampleOutcome,
    SampleRecord,
    sample_id_for,
    write_samples,
)
from ..research.stats import DEFAULT_STATS_CONFIG, StatsConfig, summarize
from .corpus import spot_files, spot_path

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/zone_entry.json")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_SAMPLES_DIR = Path("evidence/samples")
_HYPOTHESIS_ID = "H3_ZONE_ENTRY"
_MIN_SAMPLES = 100
_MIN_SYMBOL_SHARE = 0.6
_TRAIN_SHARE = 0.7


@dataclass(frozen=True, slots=True)
class ZoneRecord:
    """一笔已判定交易；既用于统计，也用于导出逐笔样本。"""

    symbol: str
    trigger_time: int
    r_net: float
    risk_pct: float
    r_multiple: float
    trigger_index: int
    direction: int
    entry: float
    stop: float
    target: float
    outcome: str
    exit_index: int
    exit_time: int | None
    exit_price: float
    r_gross: float
    bars_held: int
    leg_high: float
    leg_low: float
    leg_atr: float
    depth: float


@dataclass(frozen=True, slots=True)
class SymbolStat:
    """单个品种的汇总。"""

    symbol: str
    n: int
    mean: float
    win_rate: float


def classify_zone_status(
    *,
    n: int,
    mean: float,
    ci_low: float,
    ci_high: float,
    positive_symbols: int,
    total_symbols: int,
    train_mean: float,
    holdout_mean: float,
    min_samples: int = _MIN_SAMPLES,
) -> tuple[EvidenceTier, str]:
    """按预注册口径判定；先判 REJECTED，再判 INSUFFICIENT。"""
    if mean <= 0.0:
        return EvidenceTier.REJECTED, f"均值 {mean:+.3f}R <= 0"
    if ci_high < 0.0:
        return EvidenceTier.REJECTED, f"CI 上界 {ci_high:+.3f} < 0"

    if n < min_samples:
        return EvidenceTier.INSUFFICIENT, f"样本 {n} < {min_samples}"
    if ci_low <= 0.0:
        return (
            EvidenceTier.INSUFFICIENT,
            f"CI [{ci_low:+.3f}, {ci_high:+.3f}] 跨 0",
        )
    share = positive_symbols / max(total_symbols, 1)
    if share < _MIN_SYMBOL_SHARE:
        return (
            EvidenceTier.INSUFFICIENT,
            (
                f"品种为正 {positive_symbols}/{total_symbols} < "
                f"{_MIN_SYMBOL_SHARE:.0%}"
            ),
        )
    if train_mean <= 0.0 or holdout_mean <= 0.0:
        return (
            EvidenceTier.INSUFFICIENT,
            f"train/holdout 不同号：{train_mean:+.3f} / {holdout_mean:+.3f}",
        )
    return (
        EvidenceTier.A,
        f"n={n}、CI [{ci_low:+.3f}, {ci_high:+.3f}]、train/holdout 同号",
    )


def build_evidence(
    records: list[ZoneRecord],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> EvidenceFile:
    """把逐笔记录聚合成统一证据文件。"""
    if not records:
        raise ValueError("没有样本，不能生成证据")

    ordered = sorted(records, key=lambda item: item.trigger_time)
    values = [item.r_net for item in ordered]
    distribution = summarize(values, stats_config)

    by_symbol: list[SymbolStat] = []
    for symbol in sorted({item.symbol for item in ordered}):
        subset = [item for item in ordered if item.symbol == symbol]
        by_symbol.append(
            SymbolStat(
                symbol=symbol,
                n=len(subset),
                mean=float(np.mean([item.r_net for item in subset])),
                win_rate=float(np.mean([item.r_net > 0.0 for item in subset])),
            )
        )
    positive_symbols = sum(1 for item in by_symbol if item.mean > 0.0)

    split = min(max(int(len(ordered) * _TRAIN_SHARE), 1), len(ordered))
    train = [item.r_net for item in ordered[:split]]
    holdout = [item.r_net for item in ordered[split:]] or train
    train_mean = float(np.mean(train))
    holdout_mean = float(np.mean(holdout))

    tier, reason = classify_zone_status(
        n=distribution.n,
        mean=distribution.mean,
        ci_low=distribution.ci_low,
        ci_high=distribution.ci_high,
        positive_symbols=positive_symbols,
        total_symbols=len(by_symbol),
        train_mean=train_mean,
        holdout_mean=holdout_mean,
        min_samples=max(stats_config.min_samples, _MIN_SAMPLES),
    )

    record = EvidenceRecord(
        hypothesis_id=_HYPOTHESIS_ID,
        version=spec.version,
        family=spec.version,
        market=Market.SPOT,
        tier=tier,
        reason=reason,
        spec_hash=_spec_hash(spec, stats_config),
        data_start=data_start,
        data_end=data_end,
        n=distribution.n,
        mean=distribution.mean,
        median=distribution.median,
        win_rate=distribution.win_rate,
        ci_low=distribution.ci_low,
        ci_high=distribution.ci_high,
        train_mean=train_mean,
        holdout_mean=holdout_mean,
        positive_symbols=positive_symbols,
        total_symbols=len(by_symbol),
        extras={
            "mean_risk_pct": float(np.mean([item.risk_pct for item in ordered])),
            "mean_r_multiple": float(
                np.mean([item.r_multiple for item in ordered])
            ),
            "by_symbol": [
                {
                    "symbol": item.symbol,
                    "n": item.n,
                    "mean": item.mean,
                    "win_rate": item.win_rate,
                }
                for item in by_symbol
            ],
        },
    )
    return EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config={
            "spec": _spec_dict(spec),
            "stats": _stats_dict(stats_config),
            "exploratory": False,
        },
        records=(record,),
    )


def evaluate_symbol(
    symbol: str,
    df1h: pd.DataFrame,
    df4h: pd.DataFrame,
    *,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
) -> list[ZoneRecord]:
    """跑一个品种：4h 掩码 → 1h 触发 → 屏障。"""
    atr1h = atr_series(
        df1h["high"].to_numpy(dtype=np.float64),
        df1h["low"].to_numpy(dtype=np.float64),
        df1h["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    mask4 = htf_trend_mask(df4h)
    mask1 = align_htf(df1h, df4h, mask4)
    states = structure_state_series(df1h, zigzag_indicator(df1h).pivots, atr1h)
    trend = np.array([state is StructureState.UPTREND for state in states])
    setups = detect_zone_setups(
        df1h,
        atr1h,
        mask1,
        trend,
        symbol=symbol,
        interval="1h",
        spec=spec,
    )

    times = df1h["time"].to_numpy(dtype=np.int64)
    records: list[ZoneRecord] = []
    for setup in setups:
        outcome = simulate_zone_trade(df1h, setup)
        records.append(_record(setup, outcome, times))
    return records


def _record(
    setup: ZoneSetup, outcome: ZoneOutcome, times: NDArray[np.int64]
) -> ZoneRecord:
    exit_time = (
        int(times[outcome.exit_index])
        if 0 <= outcome.exit_index < times.size
        else None
    )
    return ZoneRecord(
        symbol=setup.symbol,
        trigger_time=setup.trigger_time,
        r_net=outcome.r_net,
        risk_pct=setup.risk / setup.entry_price,
        r_multiple=setup.r_multiple,
        trigger_index=setup.trigger_index,
        direction=1,
        entry=setup.entry_price,
        stop=setup.stop_price,
        target=setup.target_price,
        outcome=outcome.outcome.value,
        exit_index=outcome.exit_index,
        exit_time=exit_time,
        exit_price=outcome.exit_price,
        r_gross=outcome.r_gross,
        bars_held=outcome.bars_held,
        leg_high=setup.leg_high,
        leg_low=setup.leg_low,
        leg_atr=setup.leg_atr,
        depth=setup.depth,
    )


def main() -> None:
    """读缓存行情，生成 `evidence/zone_entry.json` 并写入台账。"""
    files = spot_files("1h")
    if not files:
        print(f"没有找到缓存行情：{_DATA_DIR}/klines/spot/*_1h.parquet")
        return

    records: list[ZoneRecord] = []
    starts: list[int] = []
    ends: list[int] = []
    used: list[str] = []
    for path in files:
        symbol = path.stem.rsplit("_", 1)[0]
        high_path = spot_path(symbol, "4h")
        if not high_path.exists():
            print(f"跳过 {symbol}：缺少 4h 缓存")
            continue
        df1h = pd.read_parquet(path).reset_index(drop=True)
        df4h = pd.read_parquet(high_path).reset_index(drop=True)
        records.extend(evaluate_symbol(symbol, df1h, df4h))
        starts.append(int(df1h["time"].min()))
        ends.append(int(df1h["time"].max()))
        used.append(symbol)

    if not records:
        print("没有触发，未写入证据")
        return

    evidence = build_evidence(
        records,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(min(starts)),
        data_end=_iso(max(ends)),
    )
    save_evidence(_EVIDENCE_PATH, evidence)
    _record_trial(evidence, DEFAULT_ZONE_ENTRY_SPEC)
    _write_samples(records, evidence.records[0].hypothesis_id)
    _print_evidence(evidence, used)


def _write_samples(records: list[ZoneRecord], hypothesis_id: str) -> None:
    """H3 的逐笔样本；同一假设重跑整体覆写。"""
    payload = [
        sample_from_zone(record, hypothesis_id, DEFAULT_ZONE_ENTRY_SPEC.version)
        for record in records
    ]
    write_samples(
        _SAMPLES_DIR,
        hypothesis_id,
        sorted(payload, key=lambda item: item.trigger_time),
    )
    print(f"样本 {len(payload)} 行 -> {_SAMPLES_DIR}")


def sample_from_zone(
    record: ZoneRecord, hypothesis_id: str, version: str
) -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id_for(
            hypothesis_id, record.symbol, "1h", record.trigger_time
        ),
        hypothesis_id=hypothesis_id,
        version=version,
        symbol=record.symbol,
        interval="1h",
        direction=record.direction,
        trigger_index=record.trigger_index,
        trigger_time=record.trigger_time,
        entry=record.entry,
        stop=record.stop,
        target=record.target,
        outcome=SampleOutcome(record.outcome),
        exit_index=record.exit_index,
        exit_time=record.exit_time,
        exit_price=record.exit_price,
        r_net=record.r_net,
        r_gross=record.r_gross,
        mfe_atr=None,
        mae_atr=None,
        label_atr=None,
        label_sign=None,
        bars_held=record.bars_held,
        regime="",
        state=None,
        range_shape=None,
        range_location=None,
        width_atr=None,
        distance_to_boundary_atr=None,
        pivot_kind=None,
        extras={
            "leg_high": record.leg_high,
            "leg_low": record.leg_low,
            "leg_atr": record.leg_atr,
            "depth": record.depth,
        },
    )


def _record_trial(evidence: EvidenceFile, spec: ZoneEntrySpec) -> None:
    ledger = TrialLedger(_LEDGER_PATH)
    record = evidence.records[0]
    ledger.guard_new_attempt(record.spec_hash, record.family)
    written = ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=_params(spec),
                note=record.hypothesis_id,
            )
        ]
    )
    print(f"台账新增 {written} 行；累计尝试 {ledger.attempts()} 个 spec")


def _print_evidence(evidence: EvidenceFile, used: list[str]) -> None:
    record = evidence.records[0]
    print(
        f"{record.hypothesis_id} · {record.version} · symbols={len(used)} · "
        f"n={record.n}"
    )
    print(
        f"win={record.win_rate:.3f} mean={record.mean:+.3f}R "
        f"median={record.median:+.3f} CI [{record.ci_low:+.3f}, "
        f"{record.ci_high:+.3f}]"
    )
    train = record.train_mean if record.train_mean is not None else float("nan")
    hold = record.holdout_mean if record.holdout_mean is not None else float("nan")
    print(
        f"train={train:+.3f} holdout={hold:+.3f} "
        f"symbols+={record.positive_symbols}/{record.total_symbols}"
    )
    print(f"status={record.tier.value} · {record.reason}")
    print(f"written: {_EVIDENCE_PATH}")


def _spec_dict(spec: ZoneEntrySpec) -> dict[str, object]:
    return {
        "version": spec.version,
        "depth_min": spec.depth_min,
        "depth_max": spec.depth_max,
        "leg_min_atr": spec.leg_min_atr,
        "leg_max_atr": spec.leg_max_atr,
        "swing_min_atr": spec.swing_min_atr,
        "stop_atr": spec.stop_atr,
        "target_leg_mult": spec.target_leg_mult,
    }


def _params(spec: ZoneEntrySpec) -> dict[str, float]:
    return {
        "depth_min": spec.depth_min,
        "depth_max": spec.depth_max,
        "leg_min_atr": spec.leg_min_atr,
        "leg_max_atr": spec.leg_max_atr,
        "swing_min_atr": spec.swing_min_atr,
        "stop_atr": spec.stop_atr,
        "target_leg_mult": spec.target_leg_mult,
    }


def _spec_hash(spec: ZoneEntrySpec, stats_config: StatsConfig) -> str:
    return spec_hash_of(
        {
            "rule": "zone_entry",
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


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


if __name__ == "__main__":
    main()
