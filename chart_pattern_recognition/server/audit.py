"""L4.8 审计 API：案件、产物指纹、hash-only 校验与人工审计记录。

只读 `evidence/cases.json`、`evidence/manifests/*.jsonl` 与 `evidence/audits.jsonl`；
冻结与审计记录是 append-only 写入。不执行研究命令、不计算统计。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException

from ..evaluation.manifest import (
    ArtifactManifest,
    BlockedCaseError,
    CaseSpec,
    ManifestError,
    build_manifest,
    latest_manifest,
    load_cases,
    manifest_to_dict,
    read_environment,
    read_git_state,
    save_manifest,
    verify_manifest,
)
from ..evaluation.reviews import (
    AuditFinding,
    AuditReview,
    FindingSeverity,
    ReviewScope,
    ReviewVerdict,
    append_review,
    load_reviews,
    review_expired,
)
from .audit_schemas import (
    AuditCaseResponse,
    AuditCasesResponse,
    AuditCaseSummaryDTO,
    AuditFreezeResponse,
    AuditReviewDTO,
    AuditReviewRequest,
    AuditVerifyResponse,
)

ManifestStatus = Literal["blocked", "no_manifest", "no_review", "valid", "expired"]

_ROOT = Path(".")
_REVIEWS_PATH = Path("evidence/audits.jsonl")
_MANIFESTS_DIR = Path("evidence/manifests")

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/cases", response_model=AuditCasesResponse)
def list_audit_cases() -> AuditCasesResponse:
    """案件列表：指纹、最近审计与是否过期。"""
    cases = load_cases(_root() / "evidence/cases.json")
    reviews = load_reviews(_root() / _REVIEWS_PATH)
    summaries: list[AuditCaseSummaryDTO] = []
    as_of = ""
    for case in cases:
        manifest = latest_manifest(_manifest_path(case.case_id))
        if manifest is not None:
            as_of = max(as_of, manifest.created_at)
        summaries.append(_summary(case, manifest, reviews))
    return AuditCasesResponse(as_of=as_of, cases=summaries)


@router.get("/cases/{case_id}", response_model=AuditCaseResponse)
def get_audit_case(case_id: str) -> AuditCaseResponse:
    """单个案件：注册声明、当前 manifest 与审计历史。"""
    case = _load_case(case_id)
    manifest = latest_manifest(_manifest_path(case_id))
    current = manifest.manifest_hash if manifest is not None else ""
    reviews = tuple(
        item for item in load_reviews(_root() / _REVIEWS_PATH) if item.case_id == case_id
    )
    return AuditCaseResponse(
        case=_summary(case, manifest, reviews),
        declaration=_case_declaration(case),
        manifest=None if manifest is None else manifest_to_dict(manifest),
        reviews=[_review_dto(item, current) for item in reviews],
    )


@router.post("/cases/{case_id}/freeze", response_model=AuditFreezeResponse)
def freeze_case(case_id: str) -> AuditFreezeResponse:
    """冻结当前代码、数据窗口与产物；相同指纹重复冻结不追加。"""
    case = _load_case(case_id)
    if case.blocked_reason is not None:
        raise HTTPException(status_code=409, detail=case.blocked_reason)
    try:
        manifest = build_manifest(
            case,
            root=_root(),
            git=read_git_state(_root()),
            environment=read_environment(_root()),
            created_at=_now(),
        )
    except BlockedCaseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (FileNotFoundError, ValueError, TypeError, ManifestError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    written = save_manifest(_manifest_path(case_id), manifest)
    return AuditFreezeResponse(
        case_id=case_id,
        manifest_hash=manifest.manifest_hash,
        written=written,
        manifest=manifest_to_dict(manifest),
    )


@router.post("/cases/{case_id}/verify", response_model=AuditVerifyResponse)
def verify_case(case_id: str) -> AuditVerifyResponse:
    """只重算哈希，不执行研究命令；工作区不干净直接标 DIRTY_WORKTREE。"""
    _load_case(case_id)
    manifest = latest_manifest(_manifest_path(case_id))
    if manifest is None:
        raise HTTPException(
            status_code=409,
            detail="尚未冻结当前产物；请先调用 freeze",
        )
    try:
        report = verify_manifest(manifest, root=_root(), git=read_git_state(_root()))
    except (ManifestError, OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return AuditVerifyResponse.model_validate(
        {
            "case_id": case_id,
            "manifest_hash": manifest.manifest_hash,
            "status": report.status.value,
            "checks": [
                {"name": check.name, "ok": check.ok, "detail": check.detail}
                for check in report.checks
            ],
            "verified_at": _now(),
        }
    )


@router.post("/cases/{case_id}/reviews", response_model=AuditReviewDTO)
def create_audit_review(case_id: str, request: AuditReviewRequest) -> AuditReviewDTO:
    """追加一次人工审计；只允许绑定当前 manifest。"""
    _load_case(case_id)
    manifest = latest_manifest(_manifest_path(case_id))
    if manifest is None:
        raise HTTPException(status_code=409, detail="尚未冻结当前产物，无法审计")
    target_hash = (
        request.manifest_hash
        if request.manifest_hash is not None
        else manifest.manifest_hash
    )
    if target_hash != manifest.manifest_hash:
        raise HTTPException(
            status_code=409,
            detail=(
                f"manifest_hash 已过期：请求 {target_hash}，"
                f"当前 {manifest.manifest_hash}；请重新冻结或只审当前对象"
            ),
        )
    try:
        review = AuditReview.create(
            case_id=case_id,
            manifest_hash=target_hash,
            reviewer=request.reviewer,
            scope=ReviewScope(request.scope),
            verdict=ReviewVerdict(request.verdict),
            checklist=request.checklist,
            sample_ids=request.sample_ids,
            findings=tuple(
                AuditFinding(
                    severity=FindingSeverity(item.severity),
                    where=item.where,
                    note=item.note,
                )
                for item in request.findings
            ),
            created_at=request.created_at or _now(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    append_review(_root() / _REVIEWS_PATH, review)
    return _review_dto(review, manifest.manifest_hash)


def _load_case(case_id: str) -> CaseSpec:
    for case in load_cases(_root() / "evidence/cases.json"):
        if case.case_id == case_id:
            return case
    raise HTTPException(status_code=404, detail=f"未知审计案件：{case_id}")


def _summary(
    case: CaseSpec,
    manifest: ArtifactManifest | None,
    reviews: tuple[AuditReview, ...],
) -> AuditCaseSummaryDTO:
    relevant = tuple(item for item in reviews if item.case_id == case.case_id)
    last = relevant[-1] if relevant else None
    current = manifest.manifest_hash if manifest is not None else ""
    if case.blocked_reason is not None:
        status: ManifestStatus = "blocked"
    elif manifest is None:
        status = "no_manifest"
    elif last is None:
        status = "no_review"
    elif review_expired(last, current):
        status = "expired"
    else:
        status = "valid"
    return AuditCaseSummaryDTO.model_validate(
        {
            "case_id": case.case_id,
            "hypothesis_id": case.hypothesis_id,
            "version": case.version,
            "spec_path": case.spec_path,
            "command": list(case.command),
            "blocked_reason": case.blocked_reason,
            "manifest_hash": None if manifest is None else manifest.manifest_hash,
            "manifest_created_at": None if manifest is None else manifest.created_at,
            "manifest_status": status,
            "review_count": len(relevant),
            "last_review": None if last is None else _review_dto(last, current),
        }
    )


def _review_dto(review: AuditReview, current_manifest_hash: str) -> AuditReviewDTO:
    return AuditReviewDTO.model_validate(
        {
            "review_id": review.review_id,
            "case_id": review.case_id,
            "manifest_hash": review.manifest_hash,
            "reviewer": review.reviewer,
            "scope": review.scope.value,
            "verdict": review.verdict.value,
            "checklist": dict(review.checklist),
            "sample_ids": list(review.sample_ids),
            "findings": [
                {
                    "severity": item.severity.value,
                    "where": item.where,
                    "note": item.note,
                }
                for item in review.findings
            ],
            "created_at": review.created_at,
            "status": "expired" if review_expired(review, current_manifest_hash) else "valid",
        }
    )


def _case_declaration(case: CaseSpec) -> dict[str, object]:
    data: dict[str, object] | None = None
    if case.data is not None:
        data = {
            "market": case.data.market,
            "path_template": case.data.path_template,
            "window": {
                "start": case.data.window_start,
                "end": case.data.window_end,
            },
            "series": [
                {
                    "symbols": list(series.symbols),
                    "interval": series.interval,
                    "step_seconds": series.step_seconds,
                }
                for series in case.data.series
            ],
        }
    return {
        "case_id": case.case_id,
        "hypothesis_id": case.hypothesis_id,
        "version": case.version,
        "spec_path": case.spec_path,
        "spec_hashes": list(case.spec_hashes),
        "command": list(case.command),
        "blocked_reason": case.blocked_reason,
        "data": data,
        "outputs": [
            {
                "path": item.path,
                "kind": item.kind.value,
                "append_only": item.append_only,
            }
            for item in case.outputs
        ],
    }


def _root() -> Path:
    return _ROOT


def _manifest_path(case_id: str) -> Path:
    return _root() / _MANIFESTS_DIR / f"{case_id}.jsonl"


def _now() -> str:
    return datetime.now(UTC).isoformat()
