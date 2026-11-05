"""L4.8 人工审计记录：append-only、绑定 manifest、过期由读取时推导。

本模块只记录“人检查了什么、结论是什么”，不重算统计、不改变 Tier。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

SCHEMA_VERSION = 1

__all__ = [
    "SCHEMA_VERSION",
    "AuditFinding",
    "AuditReview",
    "FindingSeverity",
    "ReviewScope",
    "ReviewVerdict",
    "append_review",
    "load_reviews",
    "review_expired",
]


class ReviewScope(StrEnum):
    """审计范围；强度 `manifest < samples < claim`。"""

    MANIFEST = "manifest"
    SAMPLES = "samples"
    CLAIM = "claim"

    @property
    def rank(self) -> int:
        return {
            ReviewScope.MANIFEST: 1,
            ReviewScope.SAMPLES: 2,
            ReviewScope.CLAIM: 3,
        }[self]


class ReviewVerdict(StrEnum):
    """审计结论。"""

    PASS = "pass"
    CONCERN = "concern"
    FAIL = "fail"


class FindingSeverity(StrEnum):
    """发现严重程度。"""

    BLOCKER = "blocker"
    MAJOR = "major"
    MINOR = "minor"


@dataclass(frozen=True, slots=True)
class AuditFinding:
    """一条审计发现。"""

    severity: FindingSeverity
    where: str
    note: str


@dataclass(frozen=True, slots=True)
class AuditReview:
    """一次人工审计；`manifest_hash` 是绑定键。"""

    review_id: str
    case_id: str
    manifest_hash: str
    reviewer: str
    scope: ReviewScope
    verdict: ReviewVerdict
    checklist: Mapping[str, bool]
    sample_ids: tuple[str, ...]
    findings: tuple[AuditFinding, ...]
    created_at: str

    @staticmethod
    def review_id_for(
        *,
        case_id: str,
        manifest_hash: str,
        reviewer: str,
        created_at: str,
    ) -> str:
        raw = f"{case_id}|{manifest_hash}|{created_at}|{reviewer}".encode()
        return hashlib.sha256(raw).hexdigest()[:16]

    @classmethod
    def create(
        cls,
        *,
        case_id: str,
        manifest_hash: str,
        reviewer: str,
        scope: ReviewScope,
        verdict: ReviewVerdict,
        checklist: Mapping[str, bool],
        sample_ids: Sequence[str],
        findings: Sequence[AuditFinding],
        created_at: str,
    ) -> AuditReview:
        """构造并校验；不写文件。"""
        if not case_id.strip():
            raise ValueError("case_id 不能为空")
        if not manifest_hash.strip():
            raise ValueError("manifest_hash 不能为空")
        if not reviewer.strip():
            raise ValueError("reviewer 不能为空")
        if not created_at.strip():
            raise ValueError("created_at 不能为空")
        if verdict is not ReviewVerdict.PASS and not findings:
            raise ValueError("verdict 不是 pass 时必须至少给出一条 finding")
        if verdict is ReviewVerdict.PASS and any(
            item.severity is FindingSeverity.BLOCKER for item in findings
        ):
            raise ValueError("verdict=pass 不得包含 blocker 级 finding")
        if scope is ReviewScope.SAMPLES and not sample_ids:
            raise ValueError("scope=samples 时 sample_ids 不能为空")

        return cls(
            review_id=cls.review_id_for(
                case_id=case_id,
                manifest_hash=manifest_hash,
                reviewer=reviewer,
                created_at=created_at,
            ),
            case_id=case_id,
            manifest_hash=manifest_hash,
            reviewer=reviewer,
            scope=scope,
            verdict=verdict,
            checklist=dict(checklist),
            sample_ids=tuple(sample_ids),
            findings=tuple(findings),
            created_at=created_at,
        )

    def to_json(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "review_id": self.review_id,
            "case_id": self.case_id,
            "manifest_hash": self.manifest_hash,
            "reviewer": self.reviewer,
            "scope": self.scope.value,
            "verdict": self.verdict.value,
            "checklist": dict(self.checklist),
            "sample_ids": list(self.sample_ids),
            "findings": [
                {
                    "severity": item.severity.value,
                    "where": item.where,
                    "note": item.note,
                }
                for item in self.findings
            ],
            "created_at": self.created_at,
        }

    @classmethod
    def from_json(cls, payload: Mapping[str, object]) -> AuditReview:
        raw = _as_mapping(payload)
        version = _required_int(raw, "schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(
                f"审计记录 schema_version 必须是 {SCHEMA_VERSION}，实际 {version}"
            )
        findings_raw = raw.get("findings")
        if not isinstance(findings_raw, list):
            raise TypeError("findings 必须是数组")
        return cls(
            review_id=_required_str(raw, "review_id"),
            case_id=_required_str(raw, "case_id"),
            manifest_hash=_required_str(raw, "manifest_hash"),
            reviewer=_required_str(raw, "reviewer"),
            scope=ReviewScope(_required_str(raw, "scope")),
            verdict=ReviewVerdict(_required_str(raw, "verdict")),
            checklist=_bool_mapping(raw.get("checklist")),
            sample_ids=_str_tuple(raw.get("sample_ids")),
            findings=tuple(
                _finding_from_dict(_as_mapping(item))
                for item in cast(list[object], findings_raw)
            ),
            created_at=_required_str(raw, "created_at"),
        )


def append_review(path: Path, review: AuditReview) -> bool:
    """追加写入；同一 `review_id` 重复写入跳过，返回是否写入。"""
    existing = load_reviews(path)
    if any(item.review_id == review.review_id for item in existing):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(review.to_json(), ensure_ascii=False, sort_keys=True) + "\n"
        )
    return True


def load_reviews(path: Path) -> tuple[AuditReview, ...]:
    """读取 append-only 审计记录；坏行直接报错。"""
    if not path.exists():
        return ()
    reviews: list[AuditReview] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        reviews.append(AuditReview.from_json(_as_mapping(json.loads(line))))
    return tuple(reviews)


def review_expired(review: AuditReview, current_manifest_hash: str) -> bool:
    """审计是否已因产物变更失效；过期不写回记录。"""
    return review.manifest_hash != current_manifest_hash


def _finding_from_dict(payload: Mapping[str, object]) -> AuditFinding:
    raw = _as_mapping(payload)
    return AuditFinding(
        severity=FindingSeverity(_required_str(raw, "severity")),
        where=_required_str(raw, "where"),
        note=_required_str(raw, "note"),
    )


def _as_mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("期望 JSON 对象")
    raw = cast(dict[object, object], value)
    return {str(key): item for key, item in raw.items()}


def _bool_mapping(value: object) -> dict[str, bool]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("checklist 必须是对象")
    raw = cast(dict[object, object], value)
    result: dict[str, bool] = {}
    for key, item in raw.items():
        if not isinstance(item, bool):
            raise TypeError(f"checklist.{key} 必须是布尔值")
        result[str(key)] = item
    return result


def _str_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise TypeError("期望字符串数组")
    items = cast(Sequence[object], value)
    result: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise TypeError("数组元素必须是字符串")
        result.append(item)
    return tuple(result)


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
