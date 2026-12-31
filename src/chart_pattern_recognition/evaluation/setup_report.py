"""L4.5c Setup 证据报告：样本 → 分布/lift/FDR/Tier → 统一证据 JSON。

用法：
    uv run python -m chart_pattern_recognition.evaluation.setup_report

只读 `.data/*.parquet`，不触网。P2 只产出证据，不修改 API 或前端。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.setups import SetupId
from ..core.atr import atr_series, ema_series
from ..core.instruments import Market
from ..core.zigzag import zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG, EpisodeConfig
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import TrialLedger, TrialRecord
from ..research.samples import SampleRecord, sample_from_setup, write_samples
from ..research.setup_samples import SetupDataset, SetupSample, build_setup_dataset
from ..research.stats import (
    DEFAULT_STATS_CONFIG,
    StatsConfig,
    compare,
    summarize,
)
from .corpus import spot_files
from .setup_registry import bh_adjust, classify_tier

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/setup_evidence.json")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_SAMPLES_DIR = Path("evidence/samples")
_MIN_SAMPLES = 30
# 15m 不计入 P2：1R 只有约 0.16%，往返成本超过 1R，规则再好也不可能为正期望。
_EVIDENCE_INTERVALS = frozenset({"1h", "4h"})


def build_setup_evidence(
    datasets: list[SetupDataset],
    *,
    data_start: str,
    data_end: str,
    setup_version: str = "setup-v1",
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    episode_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> tuple[EvidenceRecord, ...]:
    """聚合所有数据集的 setup 证据；不做 IO。"""
    samples_by_setup: dict[SetupId, list[SetupSample]] = {
        setup_id: [] for setup_id in SetupId
    }
    for dataset in datasets:
        for sample in dataset.samples:
            samples_by_setup[sample.setup_id].append(sample)

    raw: list[EvidenceRecord] = []
    for setup_id in SetupId:
        samples = sorted(
            samples_by_setup[setup_id],
            key=lambda sample: sample.trigger_time,
        )
        setup_r = [
            sample.episode.r_net
            for sample in samples
            if sample.episode.r_net is not None
        ]
        baseline_r = _baseline_values(samples, datasets)
        spec_hash = _spec_hash(
            setup_id, setup_version, stats_config, episode_config
        )

        if not setup_r:
            raw.append(
                _empty_evidence(
                    setup_id,
                    setup_version,
                    spec_hash=spec_hash,
                    data_start=data_start,
                    data_end=data_end,
                    baseline_n=len(baseline_r) or None,
                )
            )
            continue

        distribution = summarize(setup_r, stats_config)
        if baseline_r:
            comparison = compare(setup_r, baseline_r, stats_config)
            baseline_mean: float | None = comparison.baseline.mean
            lift: float | None = comparison.lift
            p_value: float | None = comparison.p_value
        else:
            baseline_mean = None
            lift = None
            p_value = None

        train_mean, holdout_mean = _split_means(samples)
        positive_symbols, total_symbols = _symbol_breadth(samples)
        timeframe_consistent = _timeframe_consistent(samples)
        direction_hit = _direction_hit(samples)

        raw.append(
            EvidenceRecord(
                hypothesis_id=setup_id.value,
                version=setup_version,
                family=setup_version,
                market=Market.SPOT,
                tier=EvidenceTier.C,
                reason="pending",
                spec_hash=spec_hash,
                data_start=data_start,
                data_end=data_end,
                n=distribution.n,
                mean=distribution.mean,
                median=distribution.median,
                win_rate=distribution.win_rate,
                ci_low=distribution.ci_low,
                ci_high=distribution.ci_high,
                baseline_n=len(baseline_r) or None,
                baseline_mean=baseline_mean,
                lift=lift,
                p_value=p_value,
                direction_hit=direction_hit,
                train_mean=train_mean,
                holdout_mean=holdout_mean,
                positive_symbols=positive_symbols,
                total_symbols=total_symbols,
                timeframe_consistent=timeframe_consistent,
                extras={"setup_id": setup_id.value},
            )
        )

    primary = {
        item.hypothesis_id: item.p_value
        for item in raw
        if item.n >= _MIN_SAMPLES
        and item.baseline_n is not None
        and item.baseline_n >= _MIN_SAMPLES
        and item.p_value is not None
    }
    adjusted = bh_adjust(primary)

    result: list[EvidenceRecord] = []
    for item in raw:
        p_adjusted = adjusted.get(item.hypothesis_id)
        tier, reason = classify_tier(
            n=item.n,
            baseline_n=item.baseline_n,
            mean=item.mean,
            lift=item.lift,
            p_adjusted=p_adjusted,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=item.total_symbols,
            timeframe_consistent=item.timeframe_consistent,
        )
        result.append(
            replace(
                item,
                p_adjusted=p_adjusted,
                tier=tier,
                reason=reason,
            )
        )
    return tuple(result)


def build_evidence_file(
    datasets: list[SetupDataset],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    setup_version: str = "setup-v1",
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    episode_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> EvidenceFile:
    """构造可落盘的统一证据文件。"""
    return EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config={
            "setup_version": setup_version,
            "stats": _stats_dict(stats_config),
            "episode": _episode_dict(episode_config),
        },
        records=build_setup_evidence(
            datasets,
            data_start=data_start,
            data_end=data_end,
            setup_version=setup_version,
            stats_config=stats_config,
            episode_config=episode_config,
        ),
    )


def load_setup_datasets(
    data_dir: Path = _DATA_DIR,
) -> tuple[list[SetupDataset], int, int]:
    """读取缓存行情并生成 setup 数据集；返回 (datasets, start, end)。

    只收 `_EVIDENCE_INTERVALS` 里的周期，其余缓存（如 15m）不计入 P2 语料；
    否则往 `.data` 里多放一个文件就会静默改变历史证据。
    """
    files = spot_files(data_dir=data_dir)
    if not files:
        return [], 0, 0

    datasets: list[SetupDataset] = []
    starts: list[int] = []
    ends: list[int] = []
    for path in files:
        symbol, interval = path.stem.rsplit("_", 1)
        if interval not in _EVIDENCE_INTERVALS:
            continue
        frame = pd.read_parquet(path)
        result = zigzag_indicator(frame)
        enriched = result.df
        atr = atr_series(
            enriched["high"],
            enriched["low"],
            enriched["close"],
            period=8,
        )
        ema = ema_series(enriched["close"], period=200)
        datasets.append(
            build_setup_dataset(
                enriched,
                result.pivots,
                atr,
                ema,
                symbol,
                interval,
            )
        )
        starts.append(int(enriched["time"].min()))
        ends.append(int(enriched["time"].max()))
    return datasets, min(starts), max(ends)


def main() -> None:
    datasets, start, end = load_setup_datasets()
    if not datasets:
        print(f"没有找到缓存行情：{_DATA_DIR}/*.parquet")
        return

    evidence = build_evidence_file(
        datasets,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(start),
        data_end=_iso(end),
    )
    save_evidence(_EVIDENCE_PATH, evidence)
    _record_trials(evidence, DEFAULT_EPISODE_CONFIG)
    _write_samples(datasets)
    _print_evidence(evidence, len(datasets))


def _write_samples(datasets: list[SetupDataset]) -> None:
    """逐笔样本落盘；同一假设重跑会整体覆写。"""
    grouped: dict[str, list[SampleRecord]] = {}
    for dataset in datasets:
        for sample in dataset.samples:
            grouped.setdefault(sample.setup_id.value, []).append(
                sample_from_setup(sample, dataset.times)
            )
    total = 0
    for hypothesis_id, records in grouped.items():
        write_samples(
            _SAMPLES_DIR,
            hypothesis_id,
            sorted(records, key=lambda item: item.trigger_time),
        )
        total += len(records)
    print(f"样本 {total} 行 -> {_SAMPLES_DIR}")


def _record_trials(evidence: EvidenceFile, episode_config: EpisodeConfig) -> None:
    """把本次证据写入台账；预算用尽时拒绝，不静默截断。"""
    ledger = TrialLedger(_LEDGER_PATH)
    for record in evidence.records:
        ledger.guard_new_attempt(record.spec_hash, record.family)
    params = {
        "tp_atr": episode_config.tp_atr,
        "sl_atr": episode_config.sl_atr,
    }
    written = ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=params,
                note=record.hypothesis_id,
            )
            for record in evidence.records
        ]
    )
    print(f"台账新增 {written} 行；累计尝试 {ledger.attempts()} 个 spec")


def _spec_hash(
    setup_id: SetupId,
    version: str,
    stats_config: StatsConfig,
    episode_config: EpisodeConfig,
) -> str:
    return spec_hash_of(
        {
            "rule": setup_id.value,
            "version": version,
            "episode": _episode_dict(episode_config),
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


def _episode_dict(config: EpisodeConfig) -> dict[str, object]:
    return {
        "tp_atr": config.tp_atr,
        "sl_atr": config.sl_atr,
        "fee": config.fee,
        "slippage": config.slippage,
        "vol_window": config.vol_window,
    }


def _baseline_values(
    samples: list[SetupSample],
    datasets: list[SetupDataset],
) -> list[float]:
    values: list[float] = []
    for dataset in datasets:
        relevant = [
            sample
            for sample in samples
            if sample.symbol == dataset.symbol
            and sample.interval == dataset.interval
        ]
        if not relevant:
            continue
        keys = {(sample.pivot_kind, sample.direction) for sample in relevant}
        for key in keys:
            values.extend(
                float(baseline.episode.r_net)
                for baseline in dataset.baselines.get(key, ())
                if baseline.episode.r_net is not None
            )
    return values


def _split_means(
    samples: list[SetupSample],
) -> tuple[float | None, float | None]:
    if not samples:
        return None, None
    split = 1
    if len(samples) >= 2:
        split = min(max(int(len(samples) * 0.7), 1), len(samples) - 1)
    train = [sample.episode.r_net for sample in samples[:split]]
    holdout = [sample.episode.r_net for sample in samples[split:]]
    return _mean_or_none(train), _mean_or_none(holdout)


def _mean_or_none(values: list[float | None]) -> float | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return float(np.mean(clean))


def _symbol_breadth(samples: list[SetupSample]) -> tuple[int, int]:
    groups: dict[str, list[float]] = {}
    for sample in samples:
        if sample.episode.r_net is None:
            continue
        groups.setdefault(sample.symbol, []).append(sample.episode.r_net)
    positive = sum(1 for values in groups.values() if float(np.mean(values)) > 0.0)
    return positive, len(groups)


def _timeframe_consistent(samples: list[SetupSample]) -> bool:
    groups: dict[str, list[float]] = {}
    for sample in samples:
        if sample.episode.r_net is None:
            continue
        groups.setdefault(sample.interval, []).append(sample.episode.r_net)
    means = [float(np.mean(values)) for values in groups.values()]
    if len(means) <= 1:
        return True
    return all(mean > 0.0 for mean in means) or all(mean < 0.0 for mean in means)


def _direction_hit(samples: list[SetupSample]) -> float:
    relevant = [
        sample for sample in samples if sample.episode.label_sign is not None
    ]
    if not relevant:
        return 0.0
    hits = sum(1 for sample in relevant if sample.episode.label_sign == 1)
    return hits / len(relevant)


def _empty_evidence(
    setup_id: SetupId,
    version: str,
    *,
    spec_hash: str,
    data_start: str,
    data_end: str,
    baseline_n: int | None,
) -> EvidenceRecord:
    return EvidenceRecord(
        hypothesis_id=setup_id.value,
        version=version,
        family=version,
        market=Market.SPOT,
        tier=EvidenceTier.INSUFFICIENT,
        reason="无样本",
        spec_hash=spec_hash,
        data_start=data_start,
        data_end=data_end,
        n=0,
        mean=0.0,
        median=0.0,
        win_rate=0.0,
        ci_low=0.0,
        ci_high=0.0,
        baseline_n=baseline_n,
        extras={"setup_id": setup_id.value},
    )


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


def _print_evidence(evidence: EvidenceFile, file_count: int) -> None:
    records = evidence.records
    primary = sum(
        1
        for item in records
        if item.n >= _MIN_SAMPLES
        and item.baseline_n is not None
        and item.baseline_n >= _MIN_SAMPLES
    )
    print(f"数据文件 {file_count} 个；setups={len(records)}；primary M={primary}")
    print(
        f"{'setup':<22} {'n':>5} {'base':>5} {'meanR':>8} {'lift':>8} "
        f"{'p_adj':>7} {'train':>8} {'hold':>8} {'tier':>12}"
    )
    for item in records:
        base = "—" if item.baseline_n is None else str(item.baseline_n)
        lift = "—" if item.lift is None else f"{item.lift:+.3f}"
        p_adj = "—" if item.p_adjusted is None else f"{item.p_adjusted:.3f}"
        train = "—" if item.train_mean is None else f"{item.train_mean:+.3f}"
        hold = "—" if item.holdout_mean is None else f"{item.holdout_mean:+.3f}"
        print(
            f"{item.hypothesis_id:<22} {item.n:>5} {base:>5} "
            f"{item.mean:>+8.3f} {lift:>8} {p_adj:>7} "
            f"{train:>8} {hold:>8} {item.tier.value:>12}"
        )
        print(f"  reason: {item.reason}")
    kill = [item.hypothesis_id for item in records if item.tier is EvidenceTier.REJECTED]
    print("kill list: " + (", ".join(kill) if kill else "无"))


if __name__ == "__main__":
    main()
