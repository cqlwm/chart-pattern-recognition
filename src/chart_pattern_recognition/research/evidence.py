"""L4.5c 统一证据行。

所有假设家族（setup、zone entry、生成器枚举的 spec）只产出同一种 ``EvidenceRecord``；
家族差异只能进 ``extras``。结论词表只有 ``EvidenceTier``。

不 import 行情、指标或 server；本模块只做数据契约与文件读写。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Market

SCHEMA_VERSION = 3

__all__ = [
    "SCHEMA_VERSION",
    "EvidenceFile",
    "EvidenceRecord",
    "EvidenceTier",
    "evidence_from_dict",
    "evidence_to_dict",
    "load_evidence",
    "record_from_dict",
    "record_to_dict",
    "save_evidence",
    "spec_hash_of",
]


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """一行证据；跨家族共用。

    Attributes
    ----------
    hypothesis_id : str
        假设标识，手写假设用固定 ID，生成的 spec 用 `family:hash`。
    family : str
        统计族；M 与预算按族统计。
    tier : EvidenceTier
        唯一结论词表。
    spec_hash : str
        规则与参数的稳定哈希，台账主键。
    baseline_n / baseline_mean / lift
        无匹配基线时为 None；不得写 0。
    extras : Mapping[str, object]
        家族特有指标（如 `by_symbol`、`mean_risk_pct`），不承载判定逻辑。
    """

    hypothesis_id: str
    version: str
    family: str
    market: Market
    tier: EvidenceTier
    reason: str
    spec_hash: str
    data_start: str
    data_end: str
    n: int
    mean: float
    median: float
    win_rate: float
    ci_low: float
    ci_high: float
    baseline_n: int | None = None
    baseline_mean: float | None = None
    lift: float | None = None
    p_value: float | None = None
    p_adjusted: float | None = None
    direction_hit: float | None = None
    train_mean: float | None = None
    holdout_mean: float | None = None
    positive_symbols: int | None = None
    total_symbols: int | None = None
    timeframe_consistent: bool | None = None
    extras: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True, slots=True)
class EvidenceFile:
    """一次评估运行的完整落盘内容。"""

    generated_at: str
    data_start: str
    data_end: str
    config: Mapping[str, object]
    records: tuple[EvidenceRecord, ...]
    schema_version: int = SCHEMA_VERSION


def spec_hash_of(payload: Mapping[str, object]) -> str:
    """对规范化 JSON 取 SHA-256 前 16 位；同输入必须同哈希。"""
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def record_to_dict(record: EvidenceRecord) -> dict[str, object]:
    """把证据行转成 JSON 可写字典；None 原样保留。"""
    return {
        "hypothesis_id": record.hypothesis_id,
        "version": record.version,
        "family": record.family,
        "market": record.market.value,
        "tier": record.tier.value,
        "reason": record.reason,
        "spec_hash": record.spec_hash,
        "data_start": record.data_start,
        "data_end": record.data_end,
        "n": record.n,
        "mean": record.mean,
        "median": record.median,
        "win_rate": record.win_rate,
        "ci_low": record.ci_low,
        "ci_high": record.ci_high,
        "baseline_n": record.baseline_n,
        "baseline_mean": record.baseline_mean,
        "lift": record.lift,
        "p_value": record.p_value,
        "p_adjusted": record.p_adjusted,
        "direction_hit": record.direction_hit,
        "train_mean": record.train_mean,
        "holdout_mean": record.holdout_mean,
        "positive_symbols": record.positive_symbols,
        "total_symbols": record.total_symbols,
        "timeframe_consistent": record.timeframe_consistent,
        "extras": dict(record.extras),
    }


def record_from_dict(payload: Mapping[str, object]) -> EvidenceRecord:
    """读取并校验一行证据；坏数据直接报错，不静默跳过。"""
    return EvidenceRecord(
        hypothesis_id=_required_str(payload, "hypothesis_id"),
        version=_required_str(payload, "version"),
        family=_required_str(payload, "family"),
        market=Market(_required_str(payload, "market")),
        tier=EvidenceTier(_required_str(payload, "tier")),
        reason=_required_str(payload, "reason"),
        spec_hash=_required_str(payload, "spec_hash"),
        data_start=_required_str(payload, "data_start"),
        data_end=_required_str(payload, "data_end"),
        n=_required_int(payload, "n"),
        mean=_required_float(payload, "mean"),
        median=_required_float(payload, "median"),
        win_rate=_required_float(payload, "win_rate"),
        ci_low=_required_float(payload, "ci_low"),
        ci_high=_required_float(payload, "ci_high"),
        baseline_n=_optional_int(payload, "baseline_n"),
        baseline_mean=_optional_float(payload, "baseline_mean"),
        lift=_optional_float(payload, "lift"),
        p_value=_optional_float(payload, "p_value"),
        p_adjusted=_optional_float(payload, "p_adjusted"),
        direction_hit=_optional_float(payload, "direction_hit"),
        train_mean=_optional_float(payload, "train_mean"),
        holdout_mean=_optional_float(payload, "holdout_mean"),
        positive_symbols=_optional_int(payload, "positive_symbols"),
        total_symbols=_optional_int(payload, "total_symbols"),
        timeframe_consistent=_optional_bool(payload, "timeframe_consistent"),
        extras=_optional_mapping(payload, "extras"),
    )


def evidence_to_dict(evidence: EvidenceFile) -> dict[str, object]:
    """把证据文件转成 JSON 可写字典。"""
    return {
        "schema_version": evidence.schema_version,
        "generated_at": evidence.generated_at,
        "data_start": evidence.data_start,
        "data_end": evidence.data_end,
        "config": dict(evidence.config),
        "records": [record_to_dict(item) for item in evidence.records],
    }


def evidence_from_dict(payload: Mapping[str, object]) -> EvidenceFile:
    """读取证据文件；版本不符直接报错。"""
    version = _required_int(payload, "schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(
            f"schema_version 必须是 {SCHEMA_VERSION}，实际 {version}；"
            "不支持旧格式，请重新生成证据"
        )
    raw_records = payload["records"]
    if not isinstance(raw_records, list):
        raise TypeError("records 必须是数组")
    records = tuple(
        record_from_dict(_as_mapping(item)) for item in cast(list[object], raw_records)
    )
    return EvidenceFile(
        generated_at=_required_str(payload, "generated_at"),
        data_start=_required_str(payload, "data_start"),
        data_end=_required_str(payload, "data_end"),
        config=_optional_mapping(payload, "config"),
        records=records,
        schema_version=version,
    )


def save_evidence(path: Path, evidence: EvidenceFile) -> None:
    """原子写入证据 JSON；目录不存在时自动创建。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = evidence_to_dict(evidence)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def load_evidence(path: Path) -> EvidenceFile:
    """读取证据 JSON。"""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    return evidence_from_dict(_as_mapping(payload))


def _as_mapping(payload: object) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise TypeError("证据必须是 JSON 对象")
    raw = cast(dict[object, object], payload)
    return {str(key): value for key, value in raw.items()}


def _required_str(mapping: Mapping[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _required_int(mapping: Mapping[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _required_float(mapping: Mapping[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _optional_int(mapping: Mapping[str, object], key: str) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数或 null")
    return value


def _optional_float(mapping: Mapping[str, object], key: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字或 null")
    return float(value)


def _optional_bool(mapping: Mapping[str, object], key: str) -> bool | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError(f"{key} 必须是布尔值或 null")
    return value


def _optional_mapping(
    mapping: Mapping[str, object], key: str
) -> dict[str, object]:
    value = mapping.get(key)
    if value is None:
        return {}
    return _as_mapping(value)
