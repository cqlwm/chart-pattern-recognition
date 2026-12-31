"""假设生成器：枚举、先验闸门与批次计划。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.generator import (
    Candidate,
    PriorConfig,
    SkipReason,
    apply_priors,
    enumerate_specs,
    estimated_samples,
    parameter_sanity,
    plan_batch,
)
from chart_pattern_recognition.evaluation.spec import HypothesisSpec, SpecRule
from chart_pattern_recognition.research.evidence import EvidenceTier
from chart_pattern_recognition.research.ledger import TrialLedger, TrialRecord

_GRID = {
    "depth_min": [0.382, 0.5],
    "depth_max": [0.5, 0.618],
    "leg_min_atr": [2.0],
    "leg_max_atr": [12.0],
    "swing_min_atr": [1.0],
    "stop_atr": [1.0, 1.5],
    "target_leg_mult": [1.0],
}


def _spec(**overrides: float) -> HypothesisSpec:
    params: dict[str, float] = {
        "depth_min": 0.382,
        "depth_max": 0.618,
        "leg_min_atr": 2.0,
        "leg_max_atr": 12.0,
        "swing_min_atr": 1.0,
        "stop_atr": 1.5,
        "target_leg_mult": 1.0,
    }
    params.update(overrides)
    return HypothesisSpec(
        rule=SpecRule.ZONE_ENTRY,
        family="generated-zone-v1",
        version="generated-v1",
        params=params,
    )


def test_enumeration_skips_impossible_combinations() -> None:
    specs = enumerate_specs(_GRID)

    # depth_min < depth_max 只有 3 种组合，stop_atr 2 档
    assert len(specs) == 6
    assert all(
        spec.params["depth_min"] < spec.params["depth_max"] for spec in specs
    )


def test_enumeration_is_deterministic_and_deduplicated() -> None:
    first = enumerate_specs(_GRID)
    second = enumerate_specs(_GRID)
    hashes = {spec.spec_hash for spec in first}

    assert [spec.spec_hash for spec in first] == [
        spec.spec_hash for spec in second
    ]
    assert len(hashes) == len(first)


def test_spec_hash_changes_when_parameter_changes() -> None:
    assert _spec().spec_hash != _spec(stop_atr=1.0).spec_hash
    assert _spec().spec_hash == _spec().spec_hash
    assert _spec().hypothesis_id.startswith("generated-zone-v1:zone_entry:")


def test_parameter_sanity_rejects_empty_range() -> None:
    assert not parameter_sanity(
        {**_spec().params, "depth_min": 0.618, "depth_max": 0.5}
    )


def test_cost_prior_rejects_tight_stop() -> None:
    config = PriorConfig()
    tight = _spec(stop_atr=0.3)
    wide = _spec(stop_atr=1.5)

    candidates = {c.spec.spec_hash: c for c in apply_priors([tight, wide], config=config)}

    assert candidates[tight.spec_hash].accepted is False
    assert SkipReason.COST_TOO_HIGH.value in candidates[tight.spec_hash].reason
    assert candidates[wide.spec_hash].accepted is True


def test_plan_skips_specs_already_in_ledger(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    spec = _spec()
    ledger.append(
        [
            TrialRecord(
                trial_id=TrialRecord.trial_id_for(spec.spec_hash, "2026-10-24"),
                spec_hash=spec.spec_hash,
                hypothesis_id=spec.hypothesis_id,
                family=spec.family,
                version=spec.version,
                market=Market.SPOT,
                tier=EvidenceTier.INSUFFICIENT,
                n=10,
                mean=0.0,
                ci_low=-0.1,
                ci_high=0.1,
                p_adjusted=None,
                data_start="2023-10-01",
                data_end="2026-10-24",
                recorded_at="2026-10-30T00:00:00+00:00",
            )
        ]
    )

    plan = plan_batch(apply_priors([spec]), ledger)

    assert plan.accepted == ()
    assert SkipReason.ALREADY_TRIED.value in plan.skipped[0].reason


def test_plan_skips_near_duplicates(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    tried = _spec(stop_atr=1.5)
    ledger.append(
        [
            TrialRecord(
                trial_id=TrialRecord.trial_id_for(tried.spec_hash, "2026-10-24"),
                spec_hash=tried.spec_hash,
                hypothesis_id=tried.hypothesis_id,
                family=tried.family,
                version=tried.version,
                market=Market.SPOT,
                tier=EvidenceTier.INSUFFICIENT,
                n=10,
                mean=0.0,
                ci_low=-0.1,
                ci_high=0.1,
                p_adjusted=None,
                data_start="2023-10-01",
                data_end="2026-10-24",
                recorded_at="2026-10-30T00:00:00+00:00",
                params=dict(tried.params),
            )
        ]
    )
    drifted = _spec(stop_atr=1.52)

    plan = plan_batch(apply_priors([drifted]), ledger)

    assert plan.accepted == ()
    assert SkipReason.NEAR_DUPLICATE.value in plan.skipped[0].reason


def test_plan_respects_batch_size(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    candidates = apply_priors(enumerate_specs(_GRID))

    plan = plan_batch(candidates, ledger, batch_size=2)

    assert len(plan.accepted) == 2
    assert sum(
        1 for item in plan.skipped if SkipReason.BATCH_FULL.value in item.reason
    ) == len(candidates) - 2


def test_plan_keeps_prior_rejections_visible(tmp_path: Path) -> None:
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    candidates = apply_priors([_spec(stop_atr=0.2), _spec(stop_atr=1.5)])

    plan = plan_batch(candidates, ledger)

    assert len(plan.accepted) == 1
    assert plan.skipped[0].reason.startswith(SkipReason.COST_TOO_HIGH.value)


def test_estimated_samples() -> None:
    assert estimated_samples(10_000, 0.01) == 100
    assert estimated_samples(0, 0.01) == 0
    assert estimated_samples(10_000, 0.0) == 0


def test_candidate_requires_reason() -> None:
    candidate = Candidate(_spec(), True, "ok")
    assert candidate.accepted
    with pytest.raises(TypeError):
        Candidate(_spec(), True)  # type: ignore[call-arg]


def test_include_tried_still_respects_batch_size(tmp_path: Path) -> None:
    """重建产物时也不能一次跑完整个网格。"""
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    candidates = apply_priors(enumerate_specs(_GRID))

    plan = plan_batch(candidates, ledger, batch_size=2, include_tried=True)

    assert len(plan.accepted) == 2
    assert any(
        SkipReason.BATCH_FULL.value in item.reason for item in plan.skipped
    )
