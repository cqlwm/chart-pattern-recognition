"""研究面只读 API：证据装载、M 统计与空目录行为。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.evaluation.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    save_evidence,
)
from chart_pattern_recognition.evaluation.ledger import TrialLedger, TrialRecord
from chart_pattern_recognition.evaluation.samples import (
    SampleOutcome,
    SampleRecord,
    sample_id_for,
    write_samples,
)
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


def test_hypotheses_merges_latest_and_marks_holdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _point_at(tmp_path, monkeypatch)
    evidence = tmp_path / "evidence"
    _write_evidence(
        evidence,
        (_record(tier=EvidenceTier.INSUFFICIENT, data_end="2026-10-01T00:00:00+00:00"),),
        name="old.json",
    )
    _write_evidence(
        evidence,
        (_record(tier=EvidenceTier.REJECTED, data_end="2026-10-24T00:00:00+00:00"),),
        name="new.json",
    )
    ledger.append(
        [
            TrialRecord.from_evidence(
                _record(), recorded_at="2026-10-30T00:00:00+00:00"
            )
        ]
    )

    rows = TestClient(app).get("/api/research/hypotheses").json()["records"]

    assert len(rows) == 1
    assert rows[0]["tier"] == "REJECTED"
    assert rows[0]["holdout_consumed"] is True
    assert rows[0]["live_eligible"] is False
    assert rows[0]["family_attempts"] == 1
    doc = rows[0]["doc"]
    assert doc["title"]
    assert doc["entry"] and doc["exit"]
    assert doc["source"] != "未注册"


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
    hypotheses = client.get("/api/research/hypotheses")
    trials = client.get("/api/research/trials")

    assert overview.status_code == 200
    assert overview.json()["attempts"] == 0
    assert hypotheses.json()["records"] == []
    assert trials.json()["m_global"] == 1


def test_non_evidence_json_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(tmp_path, monkeypatch)
    (tmp_path / "evidence").mkdir(parents=True, exist_ok=True)
    (tmp_path / "evidence" / "mystery.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="统一证据"):
        research.load_snapshot()


def _sample_record(trigger_time: int = 100 * 3600) -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id_for("S1_TREND_PULLBACK", "BTCUSDT", "1h", trigger_time),
        hypothesis_id="S1_TREND_PULLBACK",
        version="setup-v1",
        symbol="BTCUSDT",
        interval="1h",
        direction=1,
        trigger_index=100,
        trigger_time=trigger_time,
        entry=100.0,
        stop=98.0,
        target=104.0,
        outcome=SampleOutcome.STOP,
        exit_index=110,
        exit_time=trigger_time + 10 * 3600,
        exit_price=98.0,
        r_net=-1.0,
        r_gross=-1.0,
        mfe_atr=0.5,
        mae_atr=1.0,
        label_atr=0.8,
        label_sign=1,
        bars_held=10,
        regime="vol_low/above",
        state="uptrend",
    )


def test_samples_endpoint_returns_views(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    samples_dir = tmp_path / "samples"
    monkeypatch.setattr(research, "_SAMPLES_DIR", samples_dir)
    write_samples(samples_dir, "S1_TREND_PULLBACK", [_sample_record()])

    payload = (
        TestClient(app)
        .get("/api/research/hypotheses/S1_TREND_PULLBACK/samples")
        .json()
    )

    assert payload["total"] == 1
    assert payload["views"]["direction_right_loss"] == 1
    assert payload["samples"][0]["outcome"] == "stop"


def test_samples_endpoint_without_file_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(research, "_SAMPLES_DIR", tmp_path / "missing")

    payload = (
        TestClient(app)
        .get("/api/research/hypotheses/NOPE/samples")
        .json()
    )

    assert payload["total"] == 0
    assert payload["samples"] == []


def test_sample_chart_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np
    import pandas as pd

    data_dir = tmp_path / "data"
    samples_dir = tmp_path / "samples"
    data_dir.mkdir()
    monkeypatch.setattr(research, "_DATA_DIR", data_dir)
    monkeypatch.setattr(research, "_SAMPLES_DIR", samples_dir)

    count = 200
    wave = 100.0 + np.sin(np.arange(count) / 4.0) * 2.0
    frame = pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 3600,
            "open": wave,
            "high": wave + 0.5,
            "low": wave - 0.5,
            "close": wave,
            "volume": np.full(count, 1.0),
        }
    )
    frame.to_parquet(data_dir / "BTCUSDT_1h.parquet")
    record = _sample_record(trigger_time=100 * 3600)
    write_samples(samples_dir, record.hypothesis_id, [record])

    response = TestClient(app).get(
        "/api/research/sample-chart",
        params={"sample_id": record.sample_id, "before": 20, "after": 10},
    )

    assert response.status_code == 200
    payload = response.json()
    chart = payload["chart"]
    assert len(chart["bars"]) == 31
    assert chart["start_time"] == 80 * 3600
    assert chart["end_time"] == 110 * 3600
    assert len(chart["alpha"]) > 0
    assert payload["sample"]["entry"] == 100.0


def test_sample_chart_unknown_id_is_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(research, "_SAMPLES_DIR", tmp_path / "missing")

    response = TestClient(app).get(
        "/api/research/sample-chart", params={"sample_id": "no-such-sample"}
    )

    assert response.status_code == 404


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
