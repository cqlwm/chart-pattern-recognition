"""研究面只读 API：证据装载、M 统计与空目录行为。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
)
from chart_pattern_recognition.research.ledger import TrialLedger, TrialRecord
from chart_pattern_recognition.server import research
from chart_pattern_recognition.server.app import app


def _record(
    *,
    hypothesis_id: str = "S1_TREND_PULLBACK",
    family: str = "setup-v1",
    tier: EvidenceTier = EvidenceTier.REJECTED,
    spec_hash: str = "aaaa000000000000",
    data_end: str = "2026-10-24T00:00:00+00:00",
) -> EvidenceRecord:
    return EvidenceRecord(
        hypothesis_id=hypothesis_id,
        version=family,
        family=family,
        market=Market.SPOT,
        tier=tier,
        reason="test",
        spec_hash=spec_hash,
        data_start="2023-10-01T00:00:00+00:00",
        data_end=data_end,
        n=40,
        mean=-0.1,
        median=-1.0,
        win_rate=0.35,
        ci_low=-0.2,
        ci_high=-0.01,
    )


def _write_evidence(
    directory: Path,
    records: tuple[EvidenceRecord, ...],
    *,
    name: str = "setup_evidence.json",
) -> None:
    save_evidence(
        directory / name,
        EvidenceFile(
            generated_at="2026-10-30T00:00:00+00:00",
            data_start="2023-10-01T00:00:00+00:00",
            data_end="2026-10-24T00:00:00+00:00",
            config={},
            records=records,
        ),
    )


def _point_at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TrialLedger:
    evidence = tmp_path / "evidence"
    ledger_path = evidence / "trials.jsonl"
    monkeypatch.setattr(research, "_EVIDENCE_DIR", evidence)
    monkeypatch.setattr(research, "_LEDGER_PATH", ledger_path)
    return TrialLedger(ledger_path)


def test_overview_counts_tiers_and_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _point_at(tmp_path, monkeypatch)
    _write_evidence(
        tmp_path / "evidence",
        (_record(), _record(hypothesis_id="S2_RANGE_REVERSAL", spec_hash="bbbb000000000000")),
    )
    ledger.append(
        [
            TrialRecord.from_evidence(
                _record(), recorded_at="2026-10-30T00:00:00+00:00"
            ),
            TrialRecord.from_evidence(
                _record(hypothesis_id="S2_RANGE_REVERSAL", spec_hash="bbbb000000000000"),
                recorded_at="2026-10-30T00:00:00+00:00",
            ),
        ]
    )

    payload = TestClient(app).get("/api/research/overview").json()

    assert payload["attempts"] == 2
    assert payload["counts"]["REJECTED"] == 2
    assert payload["live_eligible"] == 0
    assert payload["families"][0]["family"] == "setup-v1"
    assert payload["families"][0]["budget"] == research.DEFAULT_FAMILY_BUDGET


def test_trials_endpoint_reports_m_and_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _point_at(tmp_path, monkeypatch)
    ledger.append(
        [
            TrialRecord.from_evidence(
                _record(), recorded_at="2026-10-30T00:00:00+00:00"
            )
        ]
    )

    payload = TestClient(app).get("/api/research/trials").json()

    assert payload["m_global"] == 1
    assert payload["budget"] == research.DEFAULT_FAMILY_BUDGET
    assert payload["records"][0]["spec_hash"] == "aaaa000000000000"


def test_empty_evidence_dir_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(tmp_path, monkeypatch)
    client = TestClient(app)

    overview = client.get("/api/research/overview")
    trials = client.get("/api/research/trials")

    assert overview.status_code == 200
    assert overview.json()["attempts"] == 0
    assert trials.json()["m_global"] == 1


def test_non_evidence_json_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(tmp_path, monkeypatch)
    (tmp_path / "evidence").mkdir(parents=True, exist_ok=True)
    (tmp_path / "evidence" / "mystery.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="统一证据"):
        research.load_snapshot()


def test_strategy_desk_lists_all_registered_strategies() -> None:
    client = TestClient(app)

    response = client.get("/api/research/strategies")

    assert response.status_code == 200
    payload = response.json()
    ids = [row["id"] for row in payload["strategies"]]
    assert "alpha_breakout_flip" in ids
    assert "s1_trend_pullback" in ids
    assert "smc2_order_block" in ids
    for row in payload["strategies"]:
        assert row["status"] in {"draft", "pending", "failed", "passed", "retired"}
        assert row["status_reason"]
