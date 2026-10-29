"""L4.5c Setup 证据登记：Tier 判定、BH-FDR 与 JSON 读写。

证据是唯一允许把 setup 从“观察”提升到 P3 的依据；本模块只处理已算好的
``SetupEvidence``，不做统计、不读行情。
"""

from __future__ import annotations

import json
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from ..analysis.setups import SetupId

_MIN_SAMPLES = 30


class SetupTier(StrEnum):
    """setup 证据等级。"""

    A = "A"
    B = "B"
    C = "C"
    REJECTED = "REJECTED"
    INSUFFICIENT = "INSUFFICIENT"


@dataclass(frozen=True, slots=True)
class SetupEvidence:
    """一个 setup 的证据行。"""

    setup_id: SetupId
    version: str
    n: int
    baseline_n: int
    mean: float
    median: float
    win_rate: float
    direction_hit: float
    ci_low: float
    ci_high: float
    baseline_mean: float
    lift: float
    p_value: float
    p_adjusted: float
    train_mean: float | None
    holdout_mean: float | None
    positive_symbols: int
    total_symbols: int
    timeframe_consistent: bool
    tier: SetupTier
    reason: str


@dataclass(frozen=True, slots=True)
class SetupRegistry:
    """一次 P2 运行的完整证据。"""

    generated_at: str
    data_start: str
    data_end: str
    stats_config: dict[str, object]
    episode_config: dict[str, object]
    evidence: tuple[SetupEvidence, ...]

    @property
    def kill_list(self) -> tuple[SetupEvidence, ...]:
        return tuple(
            item for item in self.evidence if item.tier is SetupTier.REJECTED
        )

    def tier_for(self, setup_id: SetupId) -> SetupTier:
        for item in self.evidence:
            if item.setup_id is setup_id:
                return item.tier
        return SetupTier.INSUFFICIENT


def classify_tier(
    *,
    n: int,
    baseline_n: int,
    mean: float,
    lift: float,
    p_adjusted: float,
    train_mean: float | None,
    holdout_mean: float | None,
    positive_symbols: int,
    total_symbols: int,
    timeframe_consistent: bool,
    min_samples: int = _MIN_SAMPLES,
) -> tuple[SetupTier, str]:
    """按 `.memory/04-evaluation.md` 的 Tier 规则判定。"""
    if n < min_samples:
        return SetupTier.INSUFFICIENT, f"setup n={n} < {min_samples}"
    if baseline_n < min_samples:
        return (
            SetupTier.INSUFFICIENT,
            f"baseline n={baseline_n} < {min_samples}",
        )
    if mean <= 0.0:
        return SetupTier.REJECTED, f"mean={mean:+.3f} <= 0"
    if lift <= 0.0:
        return SetupTier.REJECTED, f"lift={lift:+.3f} <= 0"
    if (
        train_mean is None
        or holdout_mean is None
        or train_mean <= 0.0
        or holdout_mean <= 0.0
    ):
        return SetupTier.C, "train/holdout 不同时为正"
    if p_adjusted >= 0.10:
        return SetupTier.C, f"p_adj={p_adjusted:.3f} >= 0.10"

    breadth_ok = (
        total_symbols > 0
        and positive_symbols / total_symbols >= 0.5
    )
    if (
        p_adjusted < 0.05
        and breadth_ok
        and timeframe_consistent
    ):
        return SetupTier.A, "通过 A 级门槛"
    return SetupTier.B, "显著但广度/周期一致性不足"


def bh_adjust[K: Hashable](
    pvalues: Mapping[K, float],
) -> dict[K, float]:
    """Benjamini-Hochberg FDR 校正；空输入返回空字典。"""
    ordered = sorted(pvalues.items(), key=lambda item: item[1])
    m = len(ordered)
    if m == 0:
        return {}
    adjusted: list[tuple[K, float]] = []
    for rank, (setup_id, p_value) in enumerate(ordered, start=1):
        adjusted.append((setup_id, min(1.0, p_value * m / rank)))
    for index in range(m - 2, -1, -1):
        setup_id, value = adjusted[index]
        next_value = adjusted[index + 1][1]
        if value > next_value:
            adjusted[index] = (setup_id, next_value)
    return dict(adjusted)


def save_registry(path: Path, registry: SetupRegistry) -> None:
    """原子写入证据 JSON；目录不存在时自动创建。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = registry_to_dict(registry)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def load_registry(path: Path) -> SetupRegistry:
    """读取并校验证据 JSON。"""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("setup evidence 顶层必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    evidence_raw = mapping.get("evidence")
    if not isinstance(evidence_raw, list):
        raise TypeError("setup evidence.evidence 必须是数组")
    evidence = tuple(
        _evidence_from_dict(item)
        for item in cast(list[object], evidence_raw)
    )
    return SetupRegistry(
        generated_at=_required_str(mapping, "generated_at"),
        data_start=_required_str(mapping, "data_start"),
        data_end=_required_str(mapping, "data_end"),
        stats_config=_required_mapping(mapping, "stats_config"),
        episode_config=_required_mapping(mapping, "episode_config"),
        evidence=evidence,
    )


def registry_to_dict(registry: SetupRegistry) -> dict[str, object]:
    """把证据转成 JSON 可写的普通字典。"""
    return {
        "generated_at": registry.generated_at,
        "data_start": registry.data_start,
        "data_end": registry.data_end,
        "stats_config": dict(registry.stats_config),
        "episode_config": dict(registry.episode_config),
        "evidence": [_evidence_to_dict(item) for item in registry.evidence],
    }


def _evidence_to_dict(item: SetupEvidence) -> dict[str, object]:
    return {
        "setup_id": item.setup_id.value,
        "version": item.version,
        "n": item.n,
        "baseline_n": item.baseline_n,
        "mean": item.mean,
        "median": item.median,
        "win_rate": item.win_rate,
        "direction_hit": item.direction_hit,
        "ci_low": item.ci_low,
        "ci_high": item.ci_high,
        "baseline_mean": item.baseline_mean,
        "lift": item.lift,
        "p_value": item.p_value,
        "p_adjusted": item.p_adjusted,
        "train_mean": item.train_mean,
        "holdout_mean": item.holdout_mean,
        "positive_symbols": item.positive_symbols,
        "total_symbols": item.total_symbols,
        "timeframe_consistent": item.timeframe_consistent,
        "tier": item.tier.value,
        "reason": item.reason,
    }


def _evidence_from_dict(payload: object) -> SetupEvidence:
    if not isinstance(payload, dict):
        raise TypeError("setup evidence 行必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return SetupEvidence(
        setup_id=SetupId(_required_str(mapping, "setup_id")),
        version=_required_str(mapping, "version"),
        n=_required_int(mapping, "n"),
        baseline_n=_required_int(mapping, "baseline_n"),
        mean=_required_float(mapping, "mean"),
        median=_required_float(mapping, "median"),
        win_rate=_required_float(mapping, "win_rate"),
        direction_hit=_required_float(mapping, "direction_hit"),
        ci_low=_required_float(mapping, "ci_low"),
        ci_high=_required_float(mapping, "ci_high"),
        baseline_mean=_required_float(mapping, "baseline_mean"),
        lift=_required_float(mapping, "lift"),
        p_value=_required_float(mapping, "p_value"),
        p_adjusted=_required_float(mapping, "p_adjusted"),
        train_mean=_optional_float(mapping, "train_mean"),
        holdout_mean=_optional_float(mapping, "holdout_mean"),
        positive_symbols=_required_int(mapping, "positive_symbols"),
        total_symbols=_required_int(mapping, "total_symbols"),
        timeframe_consistent=_required_bool(mapping, "timeframe_consistent"),
        tier=SetupTier(_required_str(mapping, "tier")),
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


def _required_bool(mapping: dict[str, object], key: str) -> bool:
    value = mapping[key]
    if not isinstance(value, bool):
        raise TypeError(f"{key} 必须是布尔值")
    return value


def _required_mapping(
    mapping: dict[str, object],
    key: str,
) -> dict[str, object]:
    value = mapping[key]
    if not isinstance(value, dict):
        raise TypeError(f"{key} 必须是对象")
    raw = cast(dict[object, object], value)
    return {str(item_key): item for item_key, item in raw.items()}
