"""生成批次执行器：只在前 70% 窗口跑候选并排序。

这不是证据：生成的 spec 从未进入 holdout，因此不产生 A/B，也不进入 P3。
它只回答一个问题——在同一个 discovery 窗口里，下一批候选谁值得占用一次正式评估。
结果写入 `evidence/generated_batch.json` 并记台账，M 随之增加。

用法：
    uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 6
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.zone_entry import ZoneEntrySpec
from ..core.instruments import Market
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
)
from ..research.ledger import DEFAULT_FAMILY_BUDGET, TrialLedger, TrialRecord
from ..research.samples import SampleRecord, write_samples
from ..research.stats import DEFAULT_STATS_CONFIG, StatsConfig, summarize
from .corpus import spot_files, spot_path
from .generator import apply_priors, enumerate_specs, plan_batch
from .spec import HypothesisSpec
from .zone_entry_report import evaluate_symbol, sample_from_zone

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/generated_batch.json")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_SAMPLES_DIR = Path("evidence/samples")
_FAMILY = "generated-zone-v1"
_VERSION = "generated-v1"
_DISCOVERY_SHARE = 0.7
_MIN_SAMPLES = 30

DEFAULT_GRID: dict[str, list[float]] = {
    "depth_min": [0.382, 0.5],
    "depth_max": [0.5, 0.618],
    "leg_min_atr": [2.0],
    "leg_max_atr": [12.0],
    "swing_min_atr": [1.0],
    "stop_atr": [1.0, 1.5],
    "target_leg_mult": [1.0, 2.0],
}


@dataclass(frozen=True, slots=True)
class BatchResult:
    """一批候选的证据与逐笔样本。"""

    evidence: EvidenceFile
    samples: Mapping[str, tuple[SampleRecord, ...]]


@dataclass(frozen=True, slots=True)
class SymbolFrames:
    """一个品种的 1h / 4h 行情。"""

    symbol: str
    df1h: pd.DataFrame
    df4h: pd.DataFrame


def to_zone_spec(spec: HypothesisSpec) -> ZoneEntrySpec:
    """把声明式 spec 翻译成 H3 的执行参数；版本号保持独立。"""
    return ZoneEntrySpec(
        version=spec.hypothesis_id,
        depth_min=spec.params["depth_min"],
        depth_max=spec.params["depth_max"],
        leg_min_atr=spec.params["leg_min_atr"],
        leg_max_atr=spec.params["leg_max_atr"],
        swing_min_atr=spec.params["swing_min_atr"],
        stop_atr=spec.params["stop_atr"],
        target_leg_mult=spec.params["target_leg_mult"],
    )


def discovery_cutoff(df1h: pd.DataFrame, share: float = _DISCOVERY_SHARE) -> int:
    """discovery 窗口的右端时间戳（含）。"""
    if df1h.empty:
        return 0
    index = min(max(int(len(df1h) * share), 1), len(df1h)) - 1
    return int(df1h["time"].iloc[index])


def slice_discovery(
    frames: SymbolFrames, share: float = _DISCOVERY_SHARE
) -> SymbolFrames:
    """只保留前段行情；4h 按时间对齐，绝不使用窗口之后的 K 线。"""
    cutoff = discovery_cutoff(frames.df1h, share)
    return SymbolFrames(
        symbol=frames.symbol,
        df1h=frames.df1h[frames.df1h["time"] <= cutoff].reset_index(drop=True),
        df4h=frames.df4h[frames.df4h["time"] <= cutoff].reset_index(drop=True),
    )


def discovery_tier(n: int) -> EvidenceTier:
    """生成批次永远不给 A/B：没有消费过 holdout。"""
    return EvidenceTier.INSUFFICIENT if n < _MIN_SAMPLES else EvidenceTier.C


def evaluate_specs(
    specs: list[HypothesisSpec],
    frames: list[SymbolFrames],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    share: float = _DISCOVERY_SHARE,
) -> BatchResult:
    """在 discovery 窗口逐个 spec 跑触发，返回可落盘的排序结果与样本。"""
    records: list[EvidenceRecord] = []
    samples: dict[str, list[SampleRecord]] = {}
    for spec in specs:
        zone_spec = to_zone_spec(spec)
        values: list[float] = []
        by_symbol: list[dict[str, object]] = []
        for frame in frames:
            sliced = slice_discovery(frame, share)
            result = evaluate_symbol(
                frame.symbol,
                sliced.df1h,
                sliced.df4h,
                spec=zone_spec,
            )
            if not result:
                continue
            symbol_r = [item.r_net for item in result]
            values.extend(symbol_r)
            samples.setdefault(spec.hypothesis_id, []).extend(
                sample_from_zone(item, spec.hypothesis_id, spec.version)
                for item in result
            )
            by_symbol.append(
                {
                    "symbol": frame.symbol,
                    "n": len(symbol_r),
                    "mean": float(np.mean(symbol_r)),
                    "win_rate": float(np.mean([value > 0.0 for value in symbol_r])),
                }
            )

        if values:
            distribution = summarize(values, stats_config)
            n, mean, median = distribution.n, distribution.mean, distribution.median
            win_rate, ci_low, ci_high = (
                distribution.win_rate,
                distribution.ci_low,
                distribution.ci_high,
            )
        else:
            n, mean, median = 0, 0.0, 0.0
            win_rate, ci_low, ci_high = 0.0, 0.0, 0.0

        tier = discovery_tier(n)
        records.append(
            EvidenceRecord(
                hypothesis_id=spec.hypothesis_id,
                version=spec.version,
                family=spec.family,
                market=Market.SPOT,
                tier=tier,
                reason=(
                    "discovery-only：只在前 70% 窗口排序，未进入 holdout，"
                    "不得视为证据"
                ),
                spec_hash=spec.spec_hash,
                data_start=data_start,
                data_end=data_end,
                n=n,
                mean=mean,
                median=median,
                win_rate=win_rate,
                ci_low=ci_low,
                ci_high=ci_high,
                extras={
                    "params": dict(spec.params),
                    "by_symbol": by_symbol,
                    "discovery_share": share,
                },
            )
        )

    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config={
            "family": _FAMILY,
            "version": _VERSION,
            "discovery_share": share,
            "stats": {
                "block_size": stats_config.block_size,
                "n_boot": stats_config.n_boot,
                "n_perm": stats_config.n_perm,
                "seed": stats_config.seed,
                "min_samples": stats_config.min_samples,
            },
        },
        records=tuple(records),
    )
    return BatchResult(
        evidence=evidence,
        samples={key: tuple(value) for key, value in samples.items()},
    )


def rank_records(evidence: EvidenceFile) -> list[EvidenceRecord]:
    """只按 discovery 均值排序；n 不足的沉底。"""
    return sorted(
        evidence.records,
        key=lambda item: (item.n >= _MIN_SAMPLES, item.mean),
        reverse=True,
    )


def load_frames(data_dir: Path = _DATA_DIR) -> list[SymbolFrames]:
    """读取 1h + 4h 缓存；缺 4h 的品种跳过。"""
    frames: list[SymbolFrames] = []
    for path in spot_files("1h", data_dir=data_dir):
        symbol = path.stem.rsplit("_", 1)[0]
        high_path = spot_path(symbol, "4h", data_dir=data_dir)
        if not high_path.exists():
            continue
        frames.append(
            SymbolFrames(
                symbol=symbol,
                df1h=pd.read_parquet(path).reset_index(drop=True),
                df4h=pd.read_parquet(high_path).reset_index(drop=True),
            )
        )
    return frames


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="跑一批生成 spec（discovery 窗口）")
    parser.add_argument("--batch", type=int, default=6, help="本批最多跑几个 spec")
    parser.add_argument(
        "--family", default=_FAMILY, help="统计族；预算按族统计"
    )
    parser.add_argument(
        "--include-tried",
        action="store_true",
        help="重建产物：允许重跑台账里已记录的 spec（不增加 M）",
    )
    args = parser.parse_args(argv)

    frames = load_frames()
    if not frames:
        print(f"没有找到缓存行情：{_DATA_DIR}/*_1h.parquet（且需要 4h）")
        return

    ledger = TrialLedger(_LEDGER_PATH)
    specs = list(
        enumerate_specs(DEFAULT_GRID, family=args.family, version=_VERSION)
    )
    plan = plan_batch(
        apply_priors(specs),
        ledger,
        batch_size=max(0, args.batch),
        include_tried=bool(args.include_tried),
    )
    batch = [item.spec for item in plan.accepted]
    print(
        f"候选 {len(specs)} 个；本批 {len(batch)} 个；"
        f"跳过 {len(plan.skipped)} 个（family 预算 {DEFAULT_FAMILY_BUDGET}）"
    )
    for item in plan.skipped:
        print(f"  skip {item.spec.hypothesis_id}: {item.reason}")
    if not batch:
        print("没有可跑的 spec；台账已覆盖当前网格或预算用尽")
        return

    for spec in batch:
        ledger.guard_new_attempt(spec.spec_hash, spec.family)

    starts = [int(frame.df1h["time"].min()) for frame in frames]
    ends = [int(frame.df1h["time"].max()) for frame in frames]
    result = evaluate_specs(
        batch,
        frames,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(min(starts)),
        data_end=_iso(max(ends)),
    )
    evidence = result.evidence
    save_evidence(_EVIDENCE_PATH, evidence)
    for hypothesis_id, sample_records in result.samples.items():
        write_samples(
            _SAMPLES_DIR,
            hypothesis_id,
            sorted(sample_records, key=lambda item: item.trigger_time),
        )
    ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=dict(batch[index].params),
                note="discovery",
            )
            for index, record in enumerate(evidence.records)
        ]
    )
    _print_ranking(evidence)


def _print_ranking(evidence: EvidenceFile) -> None:
    print(f"{'spec':<34} {'n':>4} {'meanR':>8} {'win':>6} {'tier':>12}")
    for record in rank_records(evidence):
        print(
            f"{record.hypothesis_id:<34} {record.n:>4} {record.mean:>+8.3f} "
            f"{record.win_rate:>6.3f} {record.tier.value:>12}"
        )
    best = rank_records(evidence)[0]
    if best.n >= _MIN_SAMPLES:
        print(
            f"最高：{best.hypothesis_id} mean={best.mean:+.3f}R；"
            "要成为证据，必须作为新 spec 走一次完整证据流程（含 holdout）"
        )
    print(f"written: {_EVIDENCE_PATH}")


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


if __name__ == "__main__":
    main()
