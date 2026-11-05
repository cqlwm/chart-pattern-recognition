"""L4.8 审计 API：案件列表、冻结、校验与 append-only 审计记录。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.evaluation.manifest import (
    EnvironmentState,
    GitState,
)
from chart_pattern_recognition.server import audit
from chart_pattern_recognition.server.app import app

_BASE = 1_577_836_800  # 2020-01-01T00:00:00+00:00
_SPEC_HASH = "aaaa000000000000"


def _write_case_registry(root: Path) -> None:
    evidence = root / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    cases = {
        "cases": [
            {
                "case_id": "case-1",
                "hypothesis_id": "H1",
                "version": "v1",
                "spec_path": "rules.py",
                "command": ["uv", "run", "python", "-m", "rules"],
                "data": {
                    "market": "spot",
                    "path_template": "data/{symbol}_{interval}.parquet",
                    "window": {
                        "start": "2020-01-01T00:00:00+00:00",
                        "end": "2020-01-01T02:00:00+00:00",
                    },
                    "series": [
                        {"symbols": ["BTCUSDT"], "interval": "1h", "step_seconds": 3600}
                    ],
                },
                "outputs": [{"path": "out.json", "kind": "json"}],
                "blocked_reason": None,
            },
            {
                "case_id": "case-blocked",
                "hypothesis_id": "H2",
                "version": "v1",
                "spec_path": "rules.py",
                "command": ["uv", "run", "python", "-m", "rules"],
                "data": None,
                "outputs": [{"path": "out.json", "kind": "json"}],
                "blocked_reason": "原始数据已不可得",
            },
        ]
    }
    (evidence / "cases.json").write_text(
        json.dumps(cases, ensure_ascii=False), encoding="utf-8"
    )


def _write_inputs(root: Path) -> None:
    (root / "rules.py").write_text("STOP_ATR = 4.0\n", encoding="utf-8")
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    times = [_BASE, _BASE + 3600, _BASE + 7200]
    frame = pd.DataFrame(
        {
            "time": times,
            "open": [100.0, 101.0, 102.0],
            "high": [101.0, 102.0, 103.0],
            "low": [99.0, 100.0, 101.0],
            "close": [100.0, 101.0, 102.0],
            "volume": [1.0, 1.0, 1.0],
        }
    )
    frame.to_parquet(data / "BTCUSDT_1h.parquet", index=False)
    (root / "out.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-01-01T00:00:00+00:00",
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.1}],
            }
        ),
        encoding="utf-8",
    )


def _clean_git(_: Path) -> GitState:
    return GitState(commit="abc123", dirty=False)


def _environment(_: Path) -> EnvironmentState:
    return EnvironmentState(python_version="3.13.0", uv_lock_sha256="lock")


def _dirty_git(_: Path) -> GitState:
    return GitState(commit="abc123", dirty=True, dirty_files=("rules.py",))


@pytest.fixture()
def audit_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write_case_registry(tmp_path)
    _write_inputs(tmp_path)
    monkeypatch.setattr(audit, "_ROOT", tmp_path)
    monkeypatch.setattr(audit, "read_git_state", _clean_git)
    monkeypatch.setattr(audit, "read_environment", _environment)
    return tmp_path


def _freeze(client: TestClient, case_id: str = "case-1") -> dict[str, object]:
    response = client.post(f"/api/audit/cases/{case_id}/freeze")
    assert response.status_code == 200, response.text
    payload = cast(dict[str, object], response.json())
    return payload


def test_cases_endpoint_lists_registry_without_manifest(audit_root: Path) -> None:
    payload = TestClient(app).get("/api/audit/cases").json()

    assert [item["case_id"] for item in payload["cases"]] == ["case-1", "case-blocked"]
    assert payload["cases"][0]["manifest_status"] == "no_manifest"
    assert payload["cases"][1]["manifest_status"] == "blocked"
    assert payload["cases"][1]["blocked_reason"] == "原始数据已不可得"


def test_freeze_creates_manifest_and_is_idempotent(audit_root: Path) -> None:
    client = TestClient(app)

    first = _freeze(client)
    assert first["written"] is True
    second = _freeze(client)
    assert second["written"] is False
    assert second["manifest_hash"] == first["manifest_hash"]

    detail = client.get("/api/audit/cases/case-1").json()
    assert detail["manifest"]["manifest_hash"] == first["manifest_hash"]
    assert detail["manifest"]["data"]["window_end"] == "2020-01-01T02:00:00+00:00"
    assert detail["declaration"]["command"][-1] == "rules"


def test_verify_reports_ok_then_output_changed(audit_root: Path) -> None:
    client = TestClient(app)
    _freeze(client)

    report = client.post("/api/audit/cases/case-1/verify").json()
    assert report["status"] == "OK"

    (audit_root / "out.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-02-01T00:00:00+00:00",
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.2}],
            }
        ),
        encoding="utf-8",
    )
    report = client.post("/api/audit/cases/case-1/verify").json()
    assert report["status"] == "OUTPUT_CHANGED"


def test_verify_reports_dirty_worktree(
    audit_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    _freeze(client)
    monkeypatch.setattr(audit, "read_git_state", _dirty_git)

    report = client.post("/api/audit/cases/case-1/verify").json()

    assert report["status"] == "DIRTY_WORKTREE"


def test_review_requires_frozen_manifest(audit_root: Path) -> None:
    response = TestClient(app).post(
        "/api/audit/cases/case-1/reviews",
        json={"verdict": "pass", "scope": "manifest"},
    )

    assert response.status_code == 409


def test_review_append_and_expire_on_new_manifest(audit_root: Path) -> None:
    client = TestClient(app)
    frozen = _freeze(client)

    response = client.post(
        "/api/audit/cases/case-1/reviews",
        json={
            "verdict": "pass",
            "scope": "manifest",
            "checklist": {"git_clean": True, "outputs_match": True},
            "manifest_hash": frozen["manifest_hash"],
        },
    )
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["status"] == "valid"

    cases = client.get("/api/audit/cases").json()
    assert cases["cases"][0]["manifest_status"] == "valid"

    (audit_root / "out.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-02-01T00:00:00+00:00",
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.2}],
            }
        ),
        encoding="utf-8",
    )
    _freeze(client)

    detail = client.get("/api/audit/cases/case-1").json()
    assert detail["case"]["manifest_status"] == "expired"
    assert detail["reviews"][0]["status"] == "expired"


def test_review_with_stale_manifest_hash_is_rejected(audit_root: Path) -> None:
    client = TestClient(app)
    _freeze(client)

    response = client.post(
        "/api/audit/cases/case-1/reviews",
        json={
            "verdict": "pass",
            "scope": "manifest",
            "manifest_hash": "deadbeefdeadbeef",
        },
    )

    assert response.status_code == 409
    assert "manifest_hash" in response.json()["detail"]


def test_non_pass_review_without_finding_is_rejected(audit_root: Path) -> None:
    client = TestClient(app)
    frozen = _freeze(client)

    response = client.post(
        "/api/audit/cases/case-1/reviews",
        json={
            "verdict": "concern",
            "scope": "manifest",
            "manifest_hash": frozen["manifest_hash"],
        },
    )

    assert response.status_code == 422


def test_blocked_case_cannot_be_frozen(audit_root: Path) -> None:
    response = TestClient(app).post("/api/audit/cases/case-blocked/freeze")

    assert response.status_code == 409
    assert "原始数据已不可得" in response.json()["detail"]


def test_unknown_case_returns_404(audit_root: Path) -> None:
    response = TestClient(app).get("/api/audit/cases/nope")

    assert response.status_code == 404
