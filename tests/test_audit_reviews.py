"""L4.8 人工审计记录：append-only、绑定 manifest、过期与校验规则。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.evaluation.reviews import (
    AuditFinding,
    AuditReview,
    FindingSeverity,
    ReviewScope,
    ReviewVerdict,
    append_review,
    load_reviews,
    review_expired,
)

_MANIFEST = "ffff000000000000"
_CREATED = "2026-01-01T00:00:00+00:00"


def _finding(
    severity: FindingSeverity = FindingSeverity.MAJOR,
    *,
    where: str = "sample-1",
    note: str = "止损落在区间内",
) -> AuditFinding:
    return AuditFinding(severity=severity, where=where, note=note)


def _review(
    *,
    manifest_hash: str = _MANIFEST,
    verdict: ReviewVerdict = ReviewVerdict.PASS,
    scope: ReviewScope = ReviewScope.MANIFEST,
    sample_ids: tuple[str, ...] = (),
    findings: tuple[AuditFinding, ...] = (),
) -> AuditReview:
    return AuditReview.create(
        case_id="case-1",
        manifest_hash=manifest_hash,
        reviewer="human",
        scope=scope,
        verdict=verdict,
        checklist={"git_clean": True, "spec_match": True},
        sample_ids=sample_ids,
        findings=findings,
        created_at=_CREATED,
    )


def test_review_id_is_stable_for_same_payload() -> None:
    first = _review()
    second = _review()

    assert first.review_id == second.review_id
    assert first.review_id == AuditReview.review_id_for(
        case_id="case-1",
        manifest_hash=_MANIFEST,
        reviewer="human",
        created_at=_CREATED,
    )


def test_review_id_changes_with_manifest_hash() -> None:
    first = _review(manifest_hash="aaaa000000000000")
    second = _review(manifest_hash="bbbb000000000000")

    assert first.review_id != second.review_id


def test_non_pass_verdict_requires_finding() -> None:
    with pytest.raises(ValueError, match="必须至少给出一条 finding"):
        _review(verdict=ReviewVerdict.CONCERN)


def test_pass_rejects_blocker_finding() -> None:
    with pytest.raises(ValueError, match="blocker"):
        _review(findings=(_finding(FindingSeverity.BLOCKER),))


def test_samples_scope_requires_sample_ids() -> None:
    with pytest.raises(ValueError, match="sample_ids"):
        _review(scope=ReviewScope.SAMPLES)


def test_append_review_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "audits.jsonl"
    review = _review()

    assert append_review(path, review) is True
    assert append_review(path, review) is False
    assert load_reviews(path) == (review,)


def test_load_reviews_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "audits.jsonl"
    review = _review(
        verdict=ReviewVerdict.CONCERN,
        scope=ReviewScope.SAMPLES,
        sample_ids=("BTCUSDT:2026-01-01T00:00:00+00:00",),
        findings=(_finding(),),
    )
    append_review(path, review)

    loaded = load_reviews(path)

    assert loaded[0].verdict is ReviewVerdict.CONCERN
    assert loaded[0].findings[0].severity is FindingSeverity.MAJOR
    assert loaded[0].sample_ids == ("BTCUSDT:2026-01-01T00:00:00+00:00",)
    assert loaded[0] == review


def test_review_expires_when_manifest_changes() -> None:
    review = _review(manifest_hash="aaaa000000000000")

    assert review_expired(review, "aaaa000000000000") is False
    assert review_expired(review, "bbbb000000000000") is True


def test_unknown_schema_version_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "audits.jsonl"
    append_review(path, _review())
    lines = path.read_text(encoding="utf-8").splitlines()
    payload = lines[0].replace('"schema_version": 1', '"schema_version": 2')
    path.write_text(payload + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="schema_version"):
        load_reviews(path)
