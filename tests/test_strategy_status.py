from __future__ import annotations

from dataclasses import replace

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.evidence import EvidenceRecord
from chart_pattern_recognition.research.ledger import TrialRecord
from chart_pattern_recognition.strategy.builtins.alpha_flip import AlphaBreakoutFlip
from chart_pattern_recognition.strategy.contracts import Lifecycle
from chart_pattern_recognition.strategy.registry import get_strategy
from chart_pattern_recognition.strategy.status import DeskStatus, derive_status

_STRATEGY = get_strategy("alpha_breakout_flip")


def _record(
    *,
    tier: EvidenceTier = EvidenceTier.REJECTED,
    mean: float = -0.2,
    reason: str = "mean<=0",
    data_end: str = "2026-11-01",
) -> EvidenceRecord:
    return EvidenceRecord(
        hypothesis_id=_STRATEGY.hypothesis_id,
        version=_STRATEGY.version,
        family=_STRATEGY.family,
        market=Market.SPOT,
        tier=tier,
        reason=reason,
        spec_hash="deadbeefdeadbeef",
        data_start="2024-11-01",
        data_end=data_end,
        n=400,
        mean=mean,
        median=mean,
        win_rate=0.3,
        ci_low=mean - 0.1,
        ci_high=mean + 0.1,
    )


def _trial(
    *,
    mean: float = -0.2,
    n: int = 400,
    ci_low: float = -0.3,
    note: str = "holdout/BTCUSDT/1h",
    recorded_at: str = "2026-11-02T00:00:00+00:00",
) -> TrialRecord:
    return TrialRecord(
        trial_id=recorded_at[:8],
        spec_hash="deadbeefdeadbeef",
        hypothesis_id=_STRATEGY.hypothesis_id,
        family=_STRATEGY.family,
        version=_STRATEGY.version,
        market=Market.SPOT,
        tier=EvidenceTier.C,
        n=n,
        mean=mean,
        ci_low=ci_low,
        ci_high=ci_low + 0.4,
        p_adjusted=None,
        data_start="2024-11-01",
        data_end="2026-11-01",
        recorded_at=recorded_at,
        note=note,
    )


def test_no_evidence_is_draft() -> None:
    status = derive_status(_STRATEGY, records=[], trials=[])

    assert status.status is DeskStatus.DRAFT
    assert "尚未运行" in status.reason


def test_rejected_evidence_is_failed() -> None:
    status = derive_status(_STRATEGY, records=[_record()], trials=[])

    assert status.status is DeskStatus.FAILED
    assert status.evidence is not None


def test_negative_holdout_beats_pending_evidence() -> None:
    pending = _record(tier=EvidenceTier.C, mean=0.01, reason="样本不足")

    status = derive_status(_STRATEGY, records=[pending], trials=[_trial(mean=-0.1)])

    assert status.status is DeskStatus.FAILED
    assert "holdout" in status.reason


def test_positive_holdout_with_significant_ci_passes() -> None:
    status = derive_status(_STRATEGY, records=[], trials=[_trial(mean=0.2, ci_low=0.05)])

    assert status.status is DeskStatus.PASSED
    assert status.holdout is not None


def test_positive_holdout_without_ci_lower_bound_stays_pending() -> None:
    status = derive_status(_STRATEGY, records=[], trials=[_trial(mean=0.2, ci_low=-0.05)])

    assert status.status is DeskStatus.PENDING


def test_small_holdout_sample_stays_pending() -> None:
    status = derive_status(_STRATEGY, records=[], trials=[_trial(mean=0.5, n=10, ci_low=0.1)])

    assert status.status is DeskStatus.PENDING


def test_b_tier_evidence_passes() -> None:
    status = derive_status(
        _STRATEGY,
        records=[_record(tier=EvidenceTier.B, mean=0.08, reason="显著但广度不足")],
        trials=[],
    )

    assert status.status is DeskStatus.PASSED
    assert "Tier B" in status.reason


def test_prefixed_hypothesis_ids_belong_to_the_same_strategy() -> None:
    record = _record()
    prefixed = replace(record, hypothesis_id=f"{_STRATEGY.hypothesis_id}_2R")

    status = derive_status(_STRATEGY, records=[prefixed], trials=[])

    assert status.evidence is prefixed


def test_c_tier_evidence_is_pending_not_passed() -> None:
    status = derive_status(
        _STRATEGY,
        records=[_record(tier=EvidenceTier.C, mean=0.05, reason="缺少对照")],
        trials=[],
    )

    assert status.status is DeskStatus.PENDING
    assert "Tier C" in status.reason


class _RetiredFlip(AlphaBreakoutFlip):
    lifecycle: Lifecycle = Lifecycle.RETIRED


def test_retired_lifecycle_wins() -> None:
    status = derive_status(_RetiredFlip(), records=[_record()], trials=[_trial()])

    assert status.status is DeskStatus.RETIRED


def test_trials_without_evidence_are_pending() -> None:
    status = derive_status(_STRATEGY, records=[], trials=[_trial(note="rerun")])

    assert status.status is DeskStatus.PENDING
    assert status.attempts == 1
