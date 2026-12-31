"""L4.5c 试验台账：幂等追加、M 计数、预算闸门与近邻识别。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.evidence import EvidenceTier
from chart_pattern_recognition.research.ledger import (
    DEFAULT_FAMILY_BUDGET,
    LedgerBudgetExceeded,
    TrialLedger,
    TrialRecord,
)


def _trial(
    *,
    spec_hash: str = "aaaa000000000000",
    family: str = "setup-v1",
    data_end: str = "2026-10-24T00:00:00+00:00",
    params: dict[str, float] | None = None,
    tier: EvidenceTier = EvidenceTier.INSUFFICIENT,
) -> TrialRecord:
    return TrialRecord(
        trial_id=TrialRecord.trial_id_for(spec_hash, data_end),
        spec_hash=spec_hash,
        hypothesis_id="S1_TREND_PULLBACK",
        family=family,
        version="setup-v1",
        market=Market.SPOT,
        tier=tier,
        n=40,
        mean=0.1,
        ci_low=-0.1,
        ci_high=0.3,
        p_adjusted=0.4,
        data_start="2023-10-01T00:00:00+00:00",
        data_end=data_end,
        recorded_at="2026-10-30T00:00:00+00:00",
        params=params or {},
        note=None,
    )


def test_missing_file_loads_empty(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    assert ledger.records == ()
    assert ledger.attempts() == 0


def test_append_then_reload(tmp_path: Path) -> None:
    path = tmp_path / "trials.jsonl"
    ledger = TrialLedger(path)
    written = ledger.append([_trial()])
    assert written == 1
    reloaded = TrialLedger(path)
    assert reloaded.records == ledger.records
    assert reloaded.attempts() == 1


def test_append_same_trial_twice_is_idempotent(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    assert ledger.append([_trial()]) == 1
    assert ledger.append([_trial()]) == 0
    assert len(ledger.records) == 1


def test_attempts_counts_distinct_specs_not_rows(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append(
        [
            _trial(spec_hash="aaaa000000000000"),
            _trial(
                spec_hash="aaaa000000000000",
                data_end="2026-10-25T00:00:00+00:00",
            ),
            _trial(spec_hash="bbbb000000000000"),
        ]
    )
    assert len(ledger.records) == 3
    assert ledger.attempts() == 2


def test_family_attempts_are_scoped(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append(
        [
            _trial(spec_hash="aaaa000000000000", family="setup-v1"),
            _trial(spec_hash="bbbb000000000000", family="zone-entry-v1"),
        ]
    )
    assert ledger.attempts() == 2
    assert ledger.attempts("setup-v1") == 1
    assert ledger.attempts("missing") == 0


def test_guard_blocks_new_spec_when_budget_spent(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append(
        [_trial(spec_hash=f"spec{i:012d}") for i in range(DEFAULT_FAMILY_BUDGET)]
    )
    with pytest.raises(LedgerBudgetExceeded, match="预算"):
        ledger.guard_new_attempt("ffff000000000000", "setup-v1")
    ledger.guard_new_attempt("spec000000000000", "setup-v1")


def test_guard_allows_other_family(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append(
        [_trial(spec_hash=f"spec{i:012d}") for i in range(DEFAULT_FAMILY_BUDGET)]
    )
    ledger.guard_new_attempt("ffff000000000000", "generated-v1")


def test_near_duplicates_detect_small_param_drift(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append(
        [
            _trial(
                spec_hash="aaaa000000000000",
                params={"depth_min": 0.382, "stop_atr": 1.5},
            )
        ]
    )
    near = ledger.near_duplicates(
        {"depth_min": 0.39, "stop_atr": 1.5}, "setup-v1"
    )
    assert len(near) == 1
    assert (
        ledger.near_duplicates({"depth_min": 0.6, "stop_atr": 3.0}, "setup-v1")
        == ()
    )


def test_near_duplicates_ignore_other_families(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append([_trial(params={"depth_min": 0.382})])
    assert ledger.near_duplicates({"depth_min": 0.382}, "generated-v1") == ()


def test_holdout_consumed_reports_recorded_specs(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    ledger.append([_trial(spec_hash="aaaa000000000000")])
    assert ledger.holdout_consumed("aaaa000000000000")
    assert not ledger.holdout_consumed("bbbb000000000000")


def test_bad_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "trials.jsonl"
    path.write_text('{"trial_id": "x"}\n', encoding="utf-8")
    with pytest.raises(KeyError):
        TrialLedger(path)


def test_trial_id_is_stable_and_window_sensitive() -> None:
    first = TrialRecord.trial_id_for("aaaa000000000000", "2026-10-24")
    second = TrialRecord.trial_id_for("aaaa000000000000", "2026-10-24")
    other = TrialRecord.trial_id_for("aaaa000000000000", "2026-10-25")
    assert first == second
    assert first != other
    assert len(first) == 16
