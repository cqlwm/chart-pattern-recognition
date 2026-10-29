"""L4.5c Setup 证据报告：样本 → 分布/lift/FDR/Tier → JSON。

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
from ..atr import atr_series, ema_series
from ..zigzag import zigzag_indicator
from .episodes import DEFAULT_EPISODE_CONFIG, EpisodeConfig
from .setup_registry import (
    SetupEvidence,
    SetupRegistry,
    SetupTier,
    bh_adjust,
    classify_tier,
    save_registry,
)
from .setup_samples import SetupDataset, SetupSample, build_setup_dataset
from .stats import (
    DEFAULT_STATS_CONFIG,
    StatsConfig,
    compare,
    summarize,
)

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/setup_evidence.json")
_MIN_SAMPLES = 30


def build_setup_evidence(
    datasets: list[SetupDataset],
    *,
    setup_version: str = "setup-v1",
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> tuple[SetupEvidence, ...]:
    """聚合所有数据集的 setup 证据；不做 IO。"""
    samples_by_setup: dict[SetupId, list[SetupSample]] = {
        setup_id: [] for setup_id in SetupId
    }
    for dataset in datasets:
        for sample in dataset.samples:
            samples_by_setup[sample.setup_id].append(sample)

    raw: list[SetupEvidence] = []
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

        if not setup_r:
            raw.append(
                _empty_evidence(
                    setup_id,
                    setup_version,
                    baseline_n=len(baseline_r),
                )
            )
            continue

        distribution = summarize(setup_r, stats_config)
        if baseline_r:
            comparison = compare(setup_r, baseline_r, stats_config)
            baseline_mean = comparison.baseline.mean
            lift = comparison.lift
            p_value = comparison.p_value
        else:
            baseline_mean = 0.0
            lift = 0.0
            p_value = 1.0

        train_mean, holdout_mean = _split_means(samples)
        positive_symbols, total_symbols = _symbol_breadth(samples)
        timeframe_consistent = _timeframe_consistent(samples)
        direction_hit = _direction_hit(samples)

        raw.append(
            SetupEvidence(
                setup_id=setup_id,
                version=setup_version,
                n=distribution.n,
                baseline_n=len(baseline_r),
                mean=distribution.mean,
                median=distribution.median,
                win_rate=distribution.win_rate,
                direction_hit=direction_hit,
                ci_low=distribution.ci_low,
                ci_high=distribution.ci_high,
                baseline_mean=baseline_mean,
                lift=lift,
                p_value=p_value,
                p_adjusted=1.0,
                train_mean=train_mean,
                holdout_mean=holdout_mean,
                positive_symbols=positive_symbols,
                total_symbols=total_symbols,
                timeframe_consistent=timeframe_consistent,
                tier=SetupTier.C,
                reason="pending",
            )
        )

    primary = {
        item.setup_id: item.p_value
        for item in raw
        if item.n >= _MIN_SAMPLES and item.baseline_n >= _MIN_SAMPLES
    }
    adjusted = bh_adjust(primary)

    result: list[SetupEvidence] = []
    for item in raw:
        p_adjusted = adjusted.get(item.setup_id, 1.0)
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


def build_registry(
    datasets: list[SetupDataset],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    setup_version: str = "setup-v1",
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    episode_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> SetupRegistry:
    """构造可落盘的证据登记。"""
    return SetupRegistry(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        stats_config={
            "block_size": stats_config.block_size,
            "n_boot": stats_config.n_boot,
            "n_perm": stats_config.n_perm,
            "seed": stats_config.seed,
            "min_samples": stats_config.min_samples,
        },
        episode_config={
            "tp_atr": episode_config.tp_atr,
            "sl_atr": episode_config.sl_atr,
            "fee": episode_config.fee,
            "slippage": episode_config.slippage,
            "vol_window": episode_config.vol_window,
        },
        evidence=build_setup_evidence(
            datasets,
            setup_version=setup_version,
            stats_config=stats_config,
        ),
    )


def load_setup_datasets(
    data_dir: Path = _DATA_DIR,
) -> tuple[list[SetupDataset], int, int]:
    """读取缓存行情并生成 setup 数据集；返回 (datasets, start, end)。"""
    files = sorted(data_dir.glob("*.parquet"))
    if not files:
        return [], 0, 0

    datasets: list[SetupDataset] = []
    starts: list[int] = []
    ends: list[int] = []
    for path in files:
        symbol, interval = path.stem.rsplit("_", 1)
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

    registry = build_registry(
        datasets,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(start),
        data_end=_iso(end),
    )
    save_registry(_EVIDENCE_PATH, registry)
    _print_registry(registry, len(datasets))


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
    baseline_n: int,
) -> SetupEvidence:
    return SetupEvidence(
        setup_id=setup_id,
        version=version,
        n=0,
        baseline_n=baseline_n,
        mean=0.0,
        median=0.0,
        win_rate=0.0,
        direction_hit=0.0,
        ci_low=0.0,
        ci_high=0.0,
        baseline_mean=0.0,
        lift=0.0,
        p_value=1.0,
        p_adjusted=1.0,
        train_mean=None,
        holdout_mean=None,
        positive_symbols=0,
        total_symbols=0,
        timeframe_consistent=True,
        tier=SetupTier.INSUFFICIENT,
        reason="无样本",
    )


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


def _print_registry(registry: SetupRegistry, file_count: int) -> None:
    primary = sum(
        1
        for item in registry.evidence
        if item.n >= _MIN_SAMPLES and item.baseline_n >= _MIN_SAMPLES
    )
    print(
        f"数据文件 {file_count} 个；setups={len(registry.evidence)}；"
        f"primary M={primary}"
    )
    print(
        f"{'setup':<22} {'n':>5} {'base':>5} {'meanR':>8} {'lift':>8} "
        f"{'p_adj':>7} {'train':>8} {'hold':>8} {'tier':>12}"
    )
    for item in registry.evidence:
        train = "—" if item.train_mean is None else f"{item.train_mean:+.3f}"
        hold = "—" if item.holdout_mean is None else f"{item.holdout_mean:+.3f}"
        print(
            f"{item.setup_id.value:<22} {item.n:>5} {item.baseline_n:>5} "
            f"{item.mean:>+8.3f} {item.lift:>+8.3f} {item.p_adjusted:>7.3f} "
            f"{train:>8} {hold:>8} {item.tier.value:>12}"
        )
        print(f"  reason: {item.reason}")
    kill = registry.kill_list
    print(
        "kill list: "
        + (", ".join(item.setup_id.value for item in kill) if kill else "无")
    )


if __name__ == "__main__":
    main()
