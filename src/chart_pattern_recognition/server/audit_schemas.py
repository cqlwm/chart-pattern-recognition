"""API 层数据传输对象：审计案件与校验（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AuditFindingDTO(BaseModel):
    """一条审计发现。"""

    severity: Literal["blocker", "major", "minor"]
    where: str
    note: str


class AuditReviewDTO(BaseModel):
    """一次人工审计记录；`status` 由当前 manifest 推导。"""

    review_id: str
    case_id: str
    manifest_hash: str
    reviewer: str
    scope: Literal["manifest", "samples", "claim"]
    verdict: Literal["pass", "concern", "fail"]
    checklist: dict[str, bool]
    sample_ids: list[str]
    findings: list[AuditFindingDTO]
    created_at: str
    status: Literal["valid", "expired"]


class AuditCaseSummaryDTO(BaseModel):
    """审计案件列表的一行。"""

    case_id: str
    hypothesis_id: str
    version: str
    spec_path: str
    command: list[str]
    blocked_reason: str | None
    manifest_hash: str | None
    manifest_created_at: str | None
    manifest_status: Literal[
        "blocked", "no_manifest", "no_review", "valid", "expired"
    ]
    review_count: int
    last_review: AuditReviewDTO | None


class AuditCasesResponse(BaseModel):
    as_of: str
    cases: list[AuditCaseSummaryDTO]


class AuditCaseResponse(BaseModel):
    case: AuditCaseSummaryDTO
    declaration: dict[str, object]
    manifest: dict[str, object] | None
    reviews: list[AuditReviewDTO]


class AuditFreezeResponse(BaseModel):
    case_id: str
    manifest_hash: str
    written: bool
    manifest: dict[str, object]


class AuditCheckDTO(BaseModel):
    name: str
    ok: bool
    detail: str


class AuditVerifyResponse(BaseModel):
    case_id: str
    manifest_hash: str
    status: Literal[
        "OK",
        "CODE_CHANGED",
        "DIRTY_WORKTREE",
        "SPEC_CHANGED",
        "DATA_CHANGED",
        "OUTPUT_CHANGED",
    ]
    checks: list[AuditCheckDTO]
    verified_at: str


class AuditReviewRequest(BaseModel):
    """追加一条人工审计；`manifest_hash` 缺省取当前最新。"""

    reviewer: str = "human"
    scope: Literal["manifest", "samples", "claim"] = "manifest"
    verdict: Literal["pass", "concern", "fail"]
    checklist: dict[str, bool] = Field(default_factory=dict[str, bool])
    sample_ids: list[str] = Field(default_factory=list[str])
    findings: list[AuditFindingDTO] = Field(default_factory=list[AuditFindingDTO])
    manifest_hash: str | None = None
    created_at: str | None = None
