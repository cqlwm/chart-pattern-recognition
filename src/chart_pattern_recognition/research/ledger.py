"""L4.5c 试验台账：append-only，记录每一次尝试。

台账回答三个问题：试过哪些 spec、每个族试了多少次、某个 spec 是否已经消费过 holdout。
M（多重检验次数）由台账按 distinct ``spec_hash`` 统计，而不是由单次报告自行申报。

只做 IO 与计数，不计算统计量。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from ..core.instruments import Market
from .evidence import EvidenceRecord, EvidenceTier

DEFAULT_FAMILY_BUDGET = 50
_NEAR_DUPLICATE_TOLERANCE = 0.05


class LedgerBudgetExceeded(RuntimeError):
    """某个 family 的尝试预算已用尽，拒绝新的 spec。"""


@dataclass(frozen=True, slots=True)
class TrialRecord:
    """一次尝试的摘要；详情在 `evidence/*.json`。"""

    trial_id: str
    spec_hash: str
    hypothesis_id: str
    family: str
    version: str
    market: Market
    tier: EvidenceTier
    n: int
    mean: float
    ci_low: float
    ci_high: float
    p_adjusted: float | None
    data_start: str
    data_end: str
    recorded_at: str
    params: Mapping[str, float] = field(default_factory=dict[str, float])
    note: str | None = None

    @staticmethod
    def trial_id_for(spec_hash: str, data_end: str) -> str:
        """同一 spec 同一数据窗口的 ID 稳定，用于幂等写入。"""
        raw = f"{spec_hash}:{data_end}".encode()
        return hashlib.sha256(raw).hexdigest()[:16]

    @classmethod
    def from_evidence(
        cls,
        record: EvidenceRecord,
        *,
        recorded_at: str,
        params: Mapping[str, float] | None = None,
        note: str | None = None,
    ) -> TrialRecord:
        """从证据行生成台账行；params 由调用方给出（证据行只存哈希）。"""
        return cls(
            trial_id=cls.trial_id_for(record.spec_hash, record.data_end),
            spec_hash=record.spec_hash,
            hypothesis_id=record.hypothesis_id,
            family=record.family,
            version=record.version,
            market=record.market,
            tier=record.tier,
            n=record.n,
            mean=record.mean,
            ci_low=record.ci_low,
            ci_high=record.ci_high,
            p_adjusted=record.p_adjusted,
            data_start=record.data_start,
            data_end=record.data_end,
            recorded_at=recorded_at,
            params=dict(params or {}),
            note=note,
        )


class TrialLedger:
    """`evidence/trials.jsonl` 的读写与计数。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: list[TrialRecord] = _load(path)

    @property
    def records(self) -> tuple[TrialRecord, ...]:
        return tuple(self._records)

    def append(self, records: Sequence[TrialRecord]) -> int:
        """追加台账行；重复 `trial_id` 跳过，返回实际写入条数。"""
        seen = {item.trial_id for item in self._records}
        fresh: list[TrialRecord] = []
        for item in records:
            if item.trial_id in seen:
                continue
            seen.add(item.trial_id)
            fresh.append(item)
        if not fresh:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for item in fresh:
                handle.write(
                    json.dumps(
                        _trial_to_dict(item),
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    + "\n"
                )
        self._records.extend(fresh)
        return len(fresh)

    def attempts(self, family: str | None = None) -> int:
        """M：distinct `spec_hash` 数；同一 spec 重跑不增加。"""
        return len(
            {
                item.spec_hash
                for item in self._records
                if family is None or item.family == family
            }
        )

    def has_spec(self, spec_hash: str) -> bool:
        return any(item.spec_hash == spec_hash for item in self._records)

    def holdout_consumed(self, spec_hash: str) -> bool:
        """该 spec 是否已经在历史上跑过一次（holdout 已被消费）。"""
        return self.has_spec(spec_hash)

    def guard_new_attempt(
        self,
        spec_hash: str,
        family: str,
        *,
        budget: int = DEFAULT_FAMILY_BUDGET,
    ) -> None:
        """新 spec 进入评估前调用；预算用尽时拒绝。

        Raises
        ------
        LedgerBudgetExceeded
            该 family 已用尽尝试预算，且 spec 历史上没出现过。
        """
        if self.has_spec(spec_hash):
            return
        used = self.attempts(family)
        if used >= budget:
            raise LedgerBudgetExceeded(
                f"family={family} 预算 {budget} 已用尽（已尝试 {used} 个 spec）；"
                "请换 family、扩大语料或人工停止，而不是继续枚举"
            )

    def near_duplicates(
        self,
        params: Mapping[str, float],
        family: str,
        *,
        tolerance: float = _NEAR_DUPLICATE_TOLERANCE,
    ) -> tuple[TrialRecord, ...]:
        """找出只改了数值参数的近邻尝试；只做提示，不改变 M。"""
        result: list[TrialRecord] = []
        for item in self._records:
            if item.family != family or not item.params:
                continue
            if _relative_distance(item.params, params) <= tolerance:
                result.append(item)
        return tuple(result)

    def m_for_fdr(self, family: str | None = None) -> int:
        """FDR 校正应使用的 M；至少为 1。"""
        return max(1, self.attempts(family))


def _load(path: Path) -> list[TrialRecord]:
    if not path.exists():
        return []
    records: list[TrialRecord] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            payload: object = json.loads(line)
            records.append(_trial_from_dict(payload))
    return records


def _trial_to_dict(record: TrialRecord) -> dict[str, object]:
    return {
        "trial_id": record.trial_id,
        "spec_hash": record.spec_hash,
        "hypothesis_id": record.hypothesis_id,
        "family": record.family,
        "version": record.version,
        "market": record.market.value,
        "tier": record.tier.value,
        "n": record.n,
        "mean": record.mean,
        "ci_low": record.ci_low,
        "ci_high": record.ci_high,
        "p_adjusted": record.p_adjusted,
        "data_start": record.data_start,
        "data_end": record.data_end,
        "recorded_at": record.recorded_at,
        "params": dict(record.params),
        "note": record.note,
    }


def _trial_from_dict(payload: object) -> TrialRecord:
    if not isinstance(payload, dict):
        raise TypeError("台账行必须是 JSON 对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return TrialRecord(
        trial_id=_required_str(mapping, "trial_id"),
        spec_hash=_required_str(mapping, "spec_hash"),
        hypothesis_id=_required_str(mapping, "hypothesis_id"),
        family=_required_str(mapping, "family"),
        version=_required_str(mapping, "version"),
        market=Market(_required_str(mapping, "market")),
        tier=EvidenceTier(_required_str(mapping, "tier")),
        n=_required_int(mapping, "n"),
        mean=_required_float(mapping, "mean"),
        ci_low=_required_float(mapping, "ci_low"),
        ci_high=_required_float(mapping, "ci_high"),
        p_adjusted=_optional_float(mapping, "p_adjusted"),
        data_start=_required_str(mapping, "data_start"),
        data_end=_required_str(mapping, "data_end"),
        recorded_at=_required_str(mapping, "recorded_at"),
        params=_numeric_mapping(mapping.get("params")),
        note=_optional_str(mapping, "note"),
    )


def _relative_distance(
    left: Mapping[str, float], right: Mapping[str, float]
) -> float:
    """数值参数的最大相对差；键集合不同视为不可比（返回无穷大）。"""
    if set(left) != set(right):
        return float("inf")
    distance = 0.0
    for key, value in left.items():
        other = right[key]
        scale = max(abs(value), abs(other), 1e-12)
        distance = max(distance, abs(value - other) / scale)
    return distance


def _numeric_mapping(value: object) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("params 必须是对象")
    raw = cast(dict[object, object], value)
    result: dict[str, float] = {}
    for key, item in raw.items():
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise TypeError(f"params.{key} 必须是数字")
        result[str(key)] = float(item)
    return result


def _required_str(mapping: Mapping[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _optional_str(mapping: Mapping[str, object], key: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串或 null")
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


def _optional_float(mapping: Mapping[str, object], key: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字或 null")
    return float(value)
