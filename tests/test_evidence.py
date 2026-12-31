"""L4.5c 统一证据行：唯一 Tier 词表、可选字段语义与稳定读写。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    load_evidence,
    record_from_dict,
    record_to_dict,
    save_evidence,
    spec_hash_of,
)


def _record(**overrides: object) -> EvidenceRecord:
    base: dict[str, object] = {
        "hypothesis_id": "S1_TREND_PULLBACK",
        "version": "setup-v1",
        "family": "setup-v1",
        "market": Market.SPOT,
        "tier": EvidenceTier.REJECTED,
        "reason": "mean=-0.127 <= 0",
        "spec_hash": "0123456789abcdef",
        "data_start": "2023-10-01T00:00:00+00:00",
        "data_end": "2026-10-24T00:00:00+00:00",
        "n": 1372,
        "mean": -0.1269,
        "median": -1.0985,
        "win_rate": 0.3455,
        "ci_low": -0.2038,
        "ci_high": -0.0482,
    }
    base.update(overrides)
    return EvidenceRecord(**base)  # type: ignore[arg-type]


def test_live_eligible_only_for_a_and_b() -> None:
    assert EvidenceTier.A.live_eligible
    assert EvidenceTier.B.live_eligible
    for tier in (
        EvidenceTier.REGISTERED,
        EvidenceTier.C,
        EvidenceTier.REJECTED,
        EvidenceTier.INSUFFICIENT,
    ):
        assert not tier.live_eligible, f"{tier} 不应允许 live"


def test_registered_is_the_only_unconcluded_tier() -> None:
    assert not EvidenceTier.REGISTERED.concluded
    assert all(tier.concluded for tier in EvidenceTier if tier is not EvidenceTier.REGISTERED)


def test_optional_fields_default_to_none_not_zero() -> None:
    record = _record()
    assert record.baseline_n is None
    assert record.baseline_mean is None
    assert record.lift is None
    assert record.p_adjusted is None
    assert record.timeframe_consistent is None


def test_record_roundtrip_keeps_none_and_extras() -> None:
    record = _record(
        baseline_n=5032,
        baseline_mean=-0.1337,
        lift=0.0067,
        p_value=0.86,
        p_adjusted=0.86,
        train_mean=-0.1127,
        holdout_mean=-0.16,
        positive_symbols=0,
        total_symbols=8,
        timeframe_consistent=False,
        extras={"by_symbol": [{"symbol": "BTCUSDT", "n": 100}]},
    )
    restored = record_from_dict(record_to_dict(record))
    assert restored == record


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "evidence.json"
    evidence = EvidenceFile(
        generated_at="2026-10-30T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        config={"stats": {"block_size": 1}},
        records=(_record(), _record(hypothesis_id="S2_RANGE_REVERSAL")),
    )
    save_evidence(path, evidence)
    loaded = load_evidence(path)
    assert loaded == evidence
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["records"][0]["baseline_n"] is None


def test_load_rejects_unknown_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION + 1,
                "generated_at": "now",
                "data_start": "a",
                "data_end": "b",
                "config": {},
                "records": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="schema_version"):
        load_evidence(path)


def test_record_from_dict_rejects_missing_required_field() -> None:
    payload = record_to_dict(_record())
    payload.pop("n")
    with pytest.raises(KeyError):
        record_from_dict(payload)


def test_record_from_dict_rejects_bool_as_int() -> None:
    payload = record_to_dict(_record())
    payload["n"] = True
    with pytest.raises(TypeError):
        record_from_dict(payload)


def test_spec_hash_is_stable_and_order_insensitive() -> None:
    first = spec_hash_of({"b": 2, "a": {"y": 1, "x": 0}})
    second = spec_hash_of({"a": {"x": 0, "y": 1}, "b": 2})
    assert first == second
    assert len(first) == 16


def test_spec_hash_changes_with_parameter_value() -> None:
    base = {"depth_min": 0.382, "depth_max": 0.618}
    changed = {"depth_min": 0.4, "depth_max": 0.618}
    assert spec_hash_of(base) != spec_hash_of(changed)
