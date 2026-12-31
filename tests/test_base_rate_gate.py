"""基率池唯一出口：候选 → 冻结预注册 → registry / 台账守卫。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.base_rate_gate import (
    BASE_RATE_PREREG_VERSION,
    DEFAULT_MIN_FORWARD_N,
    CandidateRequiredError,
    DuplicatePreregistrationError,
    GateError,
    Preregistration,
    UncheckedCandidateError,
    build_preregistration,
    declare_preregistration,
    invalidate_preregistration,
    load_registry,
    registry_payload,
)
from chart_pattern_recognition.research.base_rates import (
    DEFAULT_BASE_RATE_SPEC,
    BaseRateCell,
    BaseRateFamily,
    BaseRatePool,
)
from chart_pattern_recognition.research.ledger import (
    LedgerBudgetExceeded,
    TrialLedger,
    TrialRecord,
)


def _cell(
    *,
    n: int = 400,
    successes: int = 240,
    baseline_n: int = 1000,
    baseline_rate: float = 0.5,
    breadth: float | None = 0.75,
    leave_one_out_lift: float | None = None,
    discovery_lift: float | None = 0.08,
    holdout_lift: float | None = 0.04,
) -> BaseRateCell:
    return BaseRateCell(
        family=BaseRateFamily.CONVERGENCE_BREAKOUT,
        market="usdm",
        interval="4h",
        condition="收敛边界突破·6点（首发）·向下",
        outcome="方向化收益为正",
        window="突破后20根",
        n=n,
        successes=successes,
        baseline_n=baseline_n,
        baseline_rate=baseline_rate,
        breadth=breadth,
        leave_one_out_lift=leave_one_out_lift,
        discovery_lift=discovery_lift,
        holdout_lift=holdout_lift,
        source="CONVERGENCE_BREAKOUT_usdm.json",
    )


def _pool(cell: BaseRateCell | None = None) -> BaseRatePool:
    return BaseRatePool(
        spec=DEFAULT_BASE_RATE_SPEC, cells=(cell if cell is not None else _cell(),)
    )


def test_build_preregistration_freezes_candidate_definition() -> None:
    cell = _cell()
    pool = _pool(cell)
    prereg = build_preregistration(
        pool,
        cell.cell_id,
        hypothesis_id="BR-TEST-001",
        frozen_at="2026-12-30",
    )
    assert prereg.hypothesis_id == "BR-TEST-001"
    assert prereg.cell.cell_id == cell.cell_id
    assert prereg.frozen_at == "2026-12-30"
    assert prereg.min_forward_n == DEFAULT_MIN_FORWARD_N
    assert prereg.spec_hash == build_preregistration(
        pool, cell.cell_id, hypothesis_id="BR-TEST-001", frozen_at="2026-12-30"
    ).spec_hash, "同输入必须同指纹"
    changed = build_preregistration(
        pool,
        cell.cell_id,
        hypothesis_id="BR-TEST-001",
        frozen_at="2026-12-30",
        min_forward_n=200,
    )
    assert changed.spec_hash != prereg.spec_hash, "改判据即新 spec"
    assert prereg.spec["protocol"] == BASE_RATE_PREREG_VERSION
    assert prereg.cell_id == cell.cell_id
    assert prereg.to_dict()["cell_id"] == cell.cell_id


def test_build_preregistration_rejects_unknown_cell() -> None:
    with pytest.raises(GateError, match="池中没有"):
        build_preregistration(
            _pool(), "deadbeefdeadbeef", hypothesis_id="H", frozen_at="2026-12-30"
        )


def test_build_preregistration_requires_candidate() -> None:
    weak = _cell(successes=210)
    with pytest.raises(CandidateRequiredError, match="不是候选"):
        build_preregistration(
            _pool(weak), weak.cell_id, hypothesis_id="H", frozen_at="2026-12-30"
        )


def test_build_preregistration_requires_sample_threshold() -> None:
    small = _cell(n=20, successes=18, baseline_n=1000, baseline_rate=0.5)
    with pytest.raises(CandidateRequiredError, match="样本不足"):
        build_preregistration(
            _pool(small), small.cell_id, hypothesis_id="H", frozen_at="2026-12-30"
        )


def test_build_preregistration_rejects_unchecked_candidate() -> None:
    no_breadth = _cell(breadth=None)
    with pytest.raises(UncheckedCandidateError, match="广度"):
        build_preregistration(
            _pool(no_breadth),
            no_breadth.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
        )
    no_split = _cell(discovery_lift=None)
    with pytest.raises(UncheckedCandidateError, match="分段"):
        build_preregistration(
            _pool(no_split),
            no_split.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
        )


def test_build_preregistration_sparse_leave_one_out_fallback() -> None:
    sparse = _cell(breadth=None, leave_one_out_lift=0.05)
    prereg = build_preregistration(
        _pool(sparse),
        sparse.cell_id,
        hypothesis_id="BR-SPARSE-001",
        frozen_at="2026-12-30",
    )
    assert prereg.cell_id == sparse.cell_id, "广度不可测但留一品种 lift > 0 可进预注册"

    negative = _cell(breadth=None, leave_one_out_lift=-0.02)
    with pytest.raises(CandidateRequiredError, match="留一品种 lift"):
        build_preregistration(
            _pool(negative),
            negative.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
        )

    breadth_wins = _cell(breadth=0.4, leave_one_out_lift=0.1)
    with pytest.raises(CandidateRequiredError, match="品种广度"):
        build_preregistration(
            _pool(breadth_wins),
            breadth_wins.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
        )


def test_build_preregistration_validates_protocol_inputs() -> None:
    cell = _cell()
    pool = _pool(cell)
    with pytest.raises(GateError, match="hypothesis_id"):
        build_preregistration(
            pool, cell.cell_id, hypothesis_id="  ", frozen_at="2026-12-30"
        )
    for bad_date in ("2026/12/30", "2026-12-30T00:00:00Z", "20261230"):
        with pytest.raises(GateError, match="frozen_at"):
            build_preregistration(
                pool, cell.cell_id, hypothesis_id="H", frozen_at=bad_date
            )
    with pytest.raises(GateError, match="min_forward_n"):
        build_preregistration(
            pool,
            cell.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
            min_forward_n=0,
        )
    with pytest.raises(GateError, match="min_breadth"):
        build_preregistration(
            pool,
            cell.cell_id,
            hypothesis_id="H",
            frozen_at="2026-12-30",
            min_breadth=1.2,
        )


def test_declare_preregistration_appends_and_guards_duplicates(
    tmp_path: Path,
) -> None:
    cell = _cell()
    registry = tmp_path / "BASE_RATES_PREREGS.json"
    ledger = tmp_path / "trials.jsonl"
    prereg = declare_preregistration(
        _pool(cell),
        cell.cell_id,
        hypothesis_id="BR-TEST-001",
        frozen_at="2026-12-30",
        registry_path=registry,
        ledger_path=ledger,
    )
    assert load_registry(registry) == (prereg,)
    payload = json.loads(registry.read_text(encoding="utf-8"))
    assert payload["version"] == BASE_RATE_PREREG_VERSION
    assert len(payload["preregistrations"]) == 1

    with pytest.raises(DuplicatePreregistrationError, match="已预注册"):
        declare_preregistration(
            _pool(cell),
            cell.cell_id,
            hypothesis_id="BR-TEST-001-B",
            frozen_at="2026-12-30",
            registry_path=registry,
            ledger_path=ledger,
        )
    assert len(load_registry(registry)) == 1, "重复声明不得改写 registry"


def test_declare_preregistration_rejects_spec_already_in_ledger(
    tmp_path: Path,
) -> None:
    cell = _cell()
    registry = tmp_path / "BASE_RATES_PREREGS.json"
    ledger = tmp_path / "trials.jsonl"
    prereg = build_preregistration(
        _pool(cell), cell.cell_id, hypothesis_id="BR-TEST-001", frozen_at="2026-12-30"
    )
    record = TrialRecord(
        trial_id="t1",
        spec_hash=prereg.spec_hash,
        hypothesis_id="BR-TEST-001",
        family=cell.family.value,
        version=BASE_RATE_PREREG_VERSION,
        market=Market.USDM,
        tier=EvidenceTier.REGISTERED,
        n=0,
        mean=0.0,
        ci_low=0.0,
        ci_high=0.0,
        p_adjusted=None,
        data_start="2026-01-01T00:00:00+00:00",
        data_end="2026-12-30T00:00:00+00:00",
        recorded_at="2026-12-30T00:00:00+00:00",
    )
    TrialLedger(ledger).append([record])
    with pytest.raises(DuplicatePreregistrationError, match="台账"):
        declare_preregistration(
            _pool(cell),
            cell.cell_id,
            hypothesis_id="BR-TEST-001",
            frozen_at="2026-12-30",
            registry_path=registry,
            ledger_path=ledger,
        )
    assert load_registry(registry) == ()


def test_declare_preregistration_respects_family_budget(tmp_path: Path) -> None:
    cell = _cell()
    registry = tmp_path / "BASE_RATES_PREREGS.json"
    ledger = tmp_path / "trials.jsonl"
    rows: list[TrialRecord] = []
    for index in range(3):
        rows.append(
            TrialRecord(
                trial_id=f"t{index}",
                spec_hash=f"old-spec-{index}",
                hypothesis_id=f"OLD-{index}",
                family=cell.family.value,
                version="old",
                market=Market.USDM,
                tier=EvidenceTier.REGISTERED,
                n=0,
                mean=0.0,
                ci_low=0.0,
                ci_high=0.0,
                p_adjusted=None,
                data_start="2026-01-01T00:00:00+00:00",
                data_end="2026-12-30T00:00:00+00:00",
                recorded_at="2026-12-30T00:00:00+00:00",
            )
        )
    TrialLedger(ledger).append(rows)
    with pytest.raises(LedgerBudgetExceeded):
        declare_preregistration(
            _pool(cell),
            cell.cell_id,
            hypothesis_id="BR-TEST-001",
            frozen_at="2026-12-30",
            registry_path=registry,
            ledger_path=ledger,
            budget=3,
        )
    assert load_registry(registry) == ()


def test_invalidate_preregistration_marks_void_and_preserves_spec(
    tmp_path: Path,
) -> None:
    cell = _cell()
    registry = tmp_path / "BASE_RATES_PREREGS.json"
    ledger = tmp_path / "trials.jsonl"
    prereg = declare_preregistration(
        _pool(cell),
        cell.cell_id,
        hypothesis_id="BR-TEST-001",
        frozen_at="2026-12-30",
        registry_path=registry,
        ledger_path=ledger,
    )

    voided = invalidate_preregistration(
        registry,
        prereg.hypothesis_id,
        reason="旧口径作废",
        superseded_by="BR-TEST-002",
        now=datetime(2026, 12, 30, 12, tzinfo=UTC),
    )

    assert not voided.is_active
    assert voided.invalidated_at == "2026-12-30T12:00:00+00:00"
    assert voided.invalidation_reason == "旧口径作废"
    assert voided.superseded_by == "BR-TEST-002"
    assert voided.spec_hash == prereg.spec_hash, "作废只改生命周期，不改冻结定义指纹"
    assert load_registry(registry) == (voided,)
    with pytest.raises(GateError, match="已作废"):
        invalidate_preregistration(
            registry, prereg.hypothesis_id, reason="重复作废"
        )


def test_invalidation_requires_timestamp_and_reason_together() -> None:
    cell = _cell()
    prereg = build_preregistration(
        _pool(cell), cell.cell_id, hypothesis_id="BR-TEST-001", frozen_at="2026-12-30"
    )
    with pytest.raises(GateError, match="作废"):
        Preregistration(
            hypothesis_id=prereg.hypothesis_id,
            cell=prereg.cell,
            frozen_at=prereg.frozen_at,
            invalidated_at="2026-12-30T12:00:00+00:00",
        )


def test_declare_preregistration_allows_new_id_after_void(tmp_path: Path) -> None:
    cell = _cell()
    registry = tmp_path / "BASE_RATES_PREREGS.json"
    ledger = tmp_path / "trials.jsonl"
    first = declare_preregistration(
        _pool(cell),
        cell.cell_id,
        hypothesis_id="BR-TEST-001",
        frozen_at="2026-12-30",
        registry_path=registry,
        ledger_path=ledger,
    )
    with pytest.raises(DuplicatePreregistrationError, match="已预注册"):
        declare_preregistration(
            _pool(cell),
            cell.cell_id,
            hypothesis_id="BR-TEST-002",
            frozen_at="2026-12-30",
            registry_path=registry,
            ledger_path=ledger,
        )

    invalidate_preregistration(registry, first.hypothesis_id, reason="旧口径作废")
    second = declare_preregistration(
        _pool(cell),
        cell.cell_id,
        hypothesis_id="BR-TEST-002",
        frozen_at="2026-12-30",
        registry_path=registry,
        ledger_path=ledger,
    )

    assert second.is_active
    assert second.spec_hash != first.spec_hash
    assert [item.hypothesis_id for item in load_registry(registry)] == [
        "BR-TEST-001",
        "BR-TEST-002",
    ]
    with pytest.raises(DuplicatePreregistrationError, match="hypothesis_id"):
        declare_preregistration(
            _pool(cell),
            cell.cell_id,
            hypothesis_id="BR-TEST-001",
            frozen_at="2026-12-30",
            registry_path=registry,
            ledger_path=ledger,
        )


def test_registry_round_trip_and_integrity(tmp_path: Path) -> None:
    cell = _cell()
    prereg = build_preregistration(
        _pool(cell), cell.cell_id, hypothesis_id="BR-TEST-001", frozen_at="2026-12-30"
    )
    payload = registry_payload(
        [prereg], generated_at="2026-12-30T00:00:00+00:00"
    )
    path = tmp_path / "BASE_RATES_PREREGS.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert load_registry(path) == (prereg,)

    raw_records = cast(list[dict[str, object]], payload["preregistrations"])
    records = [dict(item) for item in raw_records]
    records[0]["spec_hash"] = "0000000000000000"
    tampered = {**payload, "preregistrations": records}
    path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(GateError, match="指纹"):
        load_registry(path)


def test_load_registry_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_registry(tmp_path / "nope.json") == ()
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": "other", "preregistrations": []}), encoding="utf-8")
    with pytest.raises(GateError, match="版本"):
        load_registry(path)