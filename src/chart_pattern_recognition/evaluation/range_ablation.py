"""L4.5c Range 分层探索：S2/S3 × shape × location。

输出 `evidence/range_ablation.json`，标记 `exploratory=true`、`tier_gate=false`。
它不修改 P2 Tier、kill list 或 live gate；样本不足时明确报 INSUFFICIENT。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ..analysis.range import RangeLocation, RangeShape
from ..analysis.setups import SetupId
from ..research.episodes import DEFAULT_EPISODE_CONFIG, EpisodeConfig
from ..research.setup_samples import SetupDataset, SetupSample
from ..research.stats import (
    DEFAULT_STATS_CONFIG,
    StatsConfig,
    compare,
    summarize,
)
from .setup_registry import bh_adjust
from .setup_report import load_setup_datasets

_EVIDENCE_PATH = Path("evidence/range_ablation.json")
_MIN_SAMPLES = 30
_RANGE_SETUPS = {SetupId.RANGE_REVERSAL, SetupId.RANGE_BREAKOUT}


class AblationStatus(StrEnum):
    """分层 cell 的证据状态；不参与 Tier。"""

    INSUFFICIENT = "INSUFFICIENT"
    NO_EVIDENCE = "NO_EVIDENCE"
    DESCRIPTIVE_DIFFERENCE = "DESCRIPTIVE_DIFFERENCE"


@dataclass(frozen=True, slots=True)
class AblationCell:
    """一个 setup × shape × location 的描述性 cell。"""

    setup_id: SetupId
    shape: RangeShape
    location: RangeLocation
    n: int
    baseline_n: int
    mean: float
    baseline_mean: float | None
    lift: float | None
    ci_low: float
    ci_high: float
    train_mean: float | None
    holdout_mean: float | None
    p_value: float
    p_adjusted: float
    status: AblationStatus
    reason: str


@dataclass(frozen=True, slots=True)
class RangeAblationRegistry:
    """一次 range ablation 的完整输出。"""

    generated_at: str
    data_start: str
    data_end: str
    stats_config: dict[str, object]
    episode_config: dict[str, object]
    cells: tuple[AblationCell, ...]


def classify_status(
    *,
    n: int,
    baseline_n: int,
    ci_low: float,
    ci_high: float,
    p_adjusted: float,
    min_samples: int = _MIN_SAMPLES,
) -> AblationStatus:
    """只做描述性分层，不产生 Tier。"""
    if n < min_samples or baseline_n < min_samples:
        return AblationStatus.INSUFFICIENT
    if ci_low <= 0.0 <= ci_high or p_adjusted >= 0.10:
        return AblationStatus.NO_EVIDENCE
    return AblationStatus.DESCRIPTIVE_DIFFERENCE


def describe_status(
    *,
    n: int,
    baseline_n: int,
    ci_low: float,
    ci_high: float,
    p_adjusted: float,
    status: AblationStatus,
    min_samples: int = _MIN_SAMPLES,
) -> str:
    """把状态判定依据写成可读文本；避免“INSUFFICIENT”背后没有原因。"""
    if baseline_n == 0:
        return "无独立基线（该 cell 的基线全部是 setup 自身），lift 不可识别"
    if n < min_samples:
        return f"样本 {n} < {min_samples}"
    if baseline_n < min_samples:
        return f"独立基线 {baseline_n} < {min_samples}"
    if status is AblationStatus.NO_EVIDENCE:
        if ci_low <= 0.0 <= ci_high:
            return f"CI [{ci_low:+.3f}, {ci_high:+.3f}] 跨 0"
        return f"p_adj {p_adjusted:.3f} >= 0.10"
    return f"CI [{ci_low:+.3f}, {ci_high:+.3f}] 不跨 0 且 p_adj {p_adjusted:.3f} < 0.10"


def build_range_ablation(
    datasets: list[SetupDataset],
    *,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> tuple[AblationCell, ...]:
    """按 setup × shape × location 生成 cell-matched 描述性结果。"""
    groups: dict[
        tuple[SetupId, RangeShape, RangeLocation],
        list[tuple[SetupDataset, SetupSample]],
    ] = {}
    for dataset in datasets:
        for sample in dataset.samples:
            if sample.setup_id not in _RANGE_SETUPS or sample.range is None:
                continue
            key = (sample.setup_id, sample.range.shape, sample.range.location)
            groups.setdefault(key, []).append((dataset, sample))

    raw: list[AblationCell] = []
    for (setup_id, shape, location), entries in sorted(
        groups.items(),
        key=lambda item: (
            item[0][0].value,
            item[0][1].value,
            item[0][2].value,
        ),
    ):
        setup_r = [
            float(sample.episode.r_net)
            for _, sample in entries
            if sample.episode.r_net is not None
        ]
        if not setup_r:
            continue
        baseline_r = _baseline_values(entries, datasets, shape, location)
        distribution = summarize(setup_r, stats_config)
        baseline_mean: float | None = None
        lift: float | None = None
        p_value = 1.0
        if baseline_r:
            comparison = compare(setup_r, baseline_r, stats_config)
            baseline_mean = comparison.baseline.mean
            lift = comparison.lift
            p_value = comparison.p_value
        train_mean, holdout_mean = _split_means(entries)
        raw.append(
            AblationCell(
                setup_id=setup_id,
                shape=shape,
                location=location,
                n=distribution.n,
                baseline_n=len(baseline_r),
                mean=distribution.mean,
                baseline_mean=baseline_mean,
                lift=lift,
                ci_low=distribution.ci_low,
                ci_high=distribution.ci_high,
                train_mean=train_mean,
                holdout_mean=holdout_mean,
                p_value=p_value,
                p_adjusted=1.0,
                status=AblationStatus.NO_EVIDENCE,
                reason="",
            )
        )

    primary = {
        (cell.setup_id, cell.shape, cell.location): cell.p_value
        for cell in raw
        if cell.n >= _MIN_SAMPLES and cell.baseline_n >= _MIN_SAMPLES
    }
    adjusted = bh_adjust(primary)
    result: list[AblationCell] = []
    for cell in raw:
        p_adjusted = adjusted.get(
            (cell.setup_id, cell.shape, cell.location),
            1.0,
        )
        status = classify_status(
            n=cell.n,
            baseline_n=cell.baseline_n,
            ci_low=cell.ci_low,
            ci_high=cell.ci_high,
            p_adjusted=float(p_adjusted),
        )
        result.append(
            AblationCell(
                setup_id=cell.setup_id,
                shape=cell.shape,
                location=cell.location,
                n=cell.n,
                baseline_n=cell.baseline_n,
                mean=cell.mean,
                baseline_mean=cell.baseline_mean,
                lift=cell.lift,
                ci_low=cell.ci_low,
                ci_high=cell.ci_high,
                train_mean=cell.train_mean,
                holdout_mean=cell.holdout_mean,
                p_value=cell.p_value,
                p_adjusted=float(p_adjusted),
                status=status,
                reason=describe_status(
                    n=cell.n,
                    baseline_n=cell.baseline_n,
                    ci_low=cell.ci_low,
                    ci_high=cell.ci_high,
                    p_adjusted=float(p_adjusted),
                    status=status,
                ),
            )
        )
    return tuple(result)


def build_registry(
    datasets: list[SetupDataset],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    episode_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> RangeAblationRegistry:
    return RangeAblationRegistry(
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
        cells=build_range_ablation(
            datasets,
            stats_config=stats_config,
        ),
    )


def save_registry(path: Path, registry: RangeAblationRegistry) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = registry_to_dict(registry)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def load_registry(path: Path) -> RangeAblationRegistry:
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("range ablation 顶层必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    cells_raw = mapping.get("cells")
    if not isinstance(cells_raw, list):
        raise TypeError("range ablation.cells 必须是数组")
    return RangeAblationRegistry(
        generated_at=_required_str(mapping, "generated_at"),
        data_start=_required_str(mapping, "data_start"),
        data_end=_required_str(mapping, "data_end"),
        stats_config=_required_mapping(mapping, "stats_config"),
        episode_config=_required_mapping(mapping, "episode_config"),
        cells=tuple(
            _cell_from_dict(item)
            for item in cast(list[object], cells_raw)
        ),
    )


def registry_to_dict(registry: RangeAblationRegistry) -> dict[str, object]:
    return {
        "exploratory": True,
        "tier_gate": False,
        "generated_at": registry.generated_at,
        "data_start": registry.data_start,
        "data_end": registry.data_end,
        "stats_config": dict(registry.stats_config),
        "episode_config": dict(registry.episode_config),
        "cells": [_cell_to_dict(cell) for cell in registry.cells],
    }


def main() -> None:
    datasets, start, end = load_setup_datasets()
    if not datasets:
        print("没有找到缓存行情：.data/*.parquet")
        return
    registry = build_registry(
        datasets,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(start),
        data_end=_iso(end),
    )
    save_registry(_EVIDENCE_PATH, registry)
    _print_registry(registry)


def _baseline_values(
    entries: list[tuple[SetupDataset, SetupSample]],
    datasets: list[SetupDataset],
    shape: RangeShape,
    location: RangeLocation,
) -> list[float]:
    """与 cell 同上下文的独立基线。

    必须排除 setup 自身的 episode：S3 的触发条件就是 `breakout` 位置本身，
    若把 setup 计入基线，`lift` 会被构造成 0，看起来像“无差异”，实际是不可识别。
    """
    setup_keys = {
        (
            source.symbol,
            source.interval,
            sample.episode.pivot_index,
            sample.episode.direction,
        )
        for source, sample in entries
    }
    values: list[float] = []
    for dataset in datasets:
        relevant = [
            sample
            for source, sample in entries
            if source.symbol == dataset.symbol
            and source.interval == dataset.interval
        ]
        if not relevant:
            continue
        keys = {(sample.pivot_kind, sample.direction) for sample in relevant}
        for key in keys:
            for baseline in dataset.baselines.get(key, ()):
                context = baseline.range
                if context is None:
                    continue
                episode = baseline.episode
                if episode.r_net is None:
                    continue
                if (
                    dataset.symbol,
                    dataset.interval,
                    episode.pivot_index,
                    episode.direction,
                ) in setup_keys:
                    continue
                if context.shape is shape and context.location is location:
                    values.append(float(episode.r_net))
    return values


def _split_means(
    entries: list[tuple[SetupDataset, SetupSample]],
) -> tuple[float | None, float | None]:
    ordered = sorted(entries, key=lambda item: item[1].trigger_time)
    if not ordered:
        return None, None
    split = 1
    if len(ordered) >= 2:
        split = min(max(int(len(ordered) * 0.7), 1), len(ordered) - 1)
    train = [
        float(sample.episode.r_net)
        for _, sample in ordered[:split]
        if sample.episode.r_net is not None
    ]
    holdout = [
        float(sample.episode.r_net)
        for _, sample in ordered[split:]
        if sample.episode.r_net is not None
    ]
    return _mean_or_none(train), _mean_or_none(holdout)


def _mean_or_none(values: list[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


def _print_registry(registry: RangeAblationRegistry) -> None:
    print(
        f"range ablation: cells={len(registry.cells)} "
        f"(exploratory, tier_gate=false)"
    )
    print(
        f"{'setup':<22} {'shape':<12} {'location':<14} "
        f"{'n':>5} {'base':>5} {'meanR':>8} {'lift':>8} {'status':>22}"
    )
    for cell in registry.cells:
        lift = "-" if cell.lift is None else f"{cell.lift:+.3f}"
        print(
            f"{cell.setup_id.value:<22} {cell.shape.value:<12} "
            f"{cell.location.value:<14} {cell.n:>5} {cell.baseline_n:>5} "
            f"{cell.mean:>+8.3f} {lift:>8} {cell.status.value:>22}  {cell.reason}"
        )


def _cell_to_dict(cell: AblationCell) -> dict[str, object]:
    return {
        "setup_id": cell.setup_id.value,
        "shape": cell.shape.value,
        "location": cell.location.value,
        "n": cell.n,
        "baseline_n": cell.baseline_n,
        "mean": cell.mean,
        "baseline_mean": cell.baseline_mean,
        "lift": cell.lift,
        "ci_low": cell.ci_low,
        "ci_high": cell.ci_high,
        "train_mean": cell.train_mean,
        "holdout_mean": cell.holdout_mean,
        "p_value": cell.p_value,
        "p_adjusted": cell.p_adjusted,
        "status": cell.status.value,
        "reason": cell.reason,
    }


def _cell_from_dict(payload: object) -> AblationCell:
    if not isinstance(payload, dict):
        raise TypeError("range ablation cell 必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return AblationCell(
        setup_id=SetupId(_required_str(mapping, "setup_id")),
        shape=RangeShape(_required_str(mapping, "shape")),
        location=RangeLocation(_required_str(mapping, "location")),
        n=_required_int(mapping, "n"),
        baseline_n=_required_int(mapping, "baseline_n"),
        mean=_required_float(mapping, "mean"),
        baseline_mean=_optional_float(mapping, "baseline_mean"),
        lift=_optional_float(mapping, "lift"),
        ci_low=_required_float(mapping, "ci_low"),
        ci_high=_required_float(mapping, "ci_high"),
        train_mean=_optional_float(mapping, "train_mean"),
        holdout_mean=_optional_float(mapping, "holdout_mean"),
        p_value=_required_float(mapping, "p_value"),
        p_adjusted=_required_float(mapping, "p_adjusted"),
        status=AblationStatus(_required_str(mapping, "status")),
        reason=_required_str(mapping, "reason"),
    )


def _required_str(mapping: dict[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _required_int(mapping: dict[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _required_float(mapping: dict[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _optional_float(mapping: dict[str, object], key: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字或 null")
    return float(value)


def _required_mapping(
    mapping: dict[str, object],
    key: str,
) -> dict[str, object]:
    value = mapping[key]
    if not isinstance(value, dict):
        raise TypeError(f"{key} 必须是对象")
    raw = cast(dict[object, object], value)
    return {str(item_key): item for item_key, item in raw.items()}


if __name__ == "__main__":
    main()
