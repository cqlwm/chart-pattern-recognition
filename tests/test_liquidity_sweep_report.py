"""扫单证据测试：成本、对照组基线、时间切分、Tier 降级与台账幂等。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.event import EventRole
from chart_pattern_recognition.analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    ExclusionCounts,
    LiquiditySweepSpec,
)
from chart_pattern_recognition.analysis.pools import TargetRule
from chart_pattern_recognition.evaluation.evidence import load_evidence, save_evidence
from chart_pattern_recognition.evaluation.liquidity_sweep_report import (
    SweepRecord,
    build_evidence,
    evaluate_frame,
    record_trials,
)


def _frame() -> pd.DataFrame:
    highs = [95, 94, 93, 94, 95, 99, 110, 105, 100, 98, 97, 96, 97, 98, 100, 112, 114]
    lows = [92, 91, 90, 91, 92, 96, 105, 99, 95, 93, 92, 93, 94, 95, 88, 105, 106]
    closes = [93, 92, 91, 92, 93, 97, 108, 101, 97, 95, 93, 94, 95, 96, 95, 111, 113]
    return pd.DataFrame(
        {
            "time": np.arange(len(highs), dtype=np.int64) * 3600,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.ones(len(highs), dtype=np.float64),
        }
    )


def _record(
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    role: EventRole = EventRole.PRIMARY,
    trigger_time: int,
    r_net: float = 0.5,
    risk_atr: float = 2.0,
    outcome: BarrierKind = BarrierKind.TARGET,
    exit_index: int | None = None,
) -> SweepRecord:
    start = trigger_time // 3600
    return SweepRecord(
        symbol=symbol,
        interval=interval,
        role=role,
        direction=1,
        trigger_index=start,
        trigger_time=trigger_time,
        pair_id=f"{symbol}:{interval}:{start}",
        entry=100.0,
        stop=98.0,
        target=104.0,
        risk_atr=risk_atr,
        cost_r=0.05,
        outcome=outcome,
        exit_index=exit_index if exit_index is not None else start + 5,
        r_gross=r_net + 0.05,
        r_net=r_net if outcome is not BarrierKind.OPEN else None,
        bars_held=5,
    )


def _records(
    n: int,
    *,
    role: EventRole = EventRole.PRIMARY,
    r_net: float = 0.5,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    start_hour: int = 0,
) -> list[SweepRecord]:
    return [
        _record(
            symbol=symbol,
            interval=interval,
            role=role,
            trigger_time=(start_hour + index) * 3600,
            r_net=r_net,
        )
        for index in range(n)
    ]


def _all_rules(
    records: list[SweepRecord],
) -> dict[TargetRule, list[SweepRecord]]:
    return {rule: list(records) for rule in TargetRule}


def _no_exclusions() -> dict[TargetRule, ExclusionCounts]:
    return {rule: ExclusionCounts(candidates=1) for rule in TargetRule}


def _evidence():
    return build_evidence(
        _all_rules(_records(120)),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )


def test_evaluate_frame_uses_trade_simulation() -> None:
    frame = _frame()
    atr = np.full(len(frame), 4.0, dtype=np.float64)

    records, counts = evaluate_frame(
        frame, atr, symbol="BTCUSDT", interval="1h", spec=DEFAULT_LIQUIDITY_SWEEP_SPEC
    )

    sweeps = [item for item in records if item.role is EventRole.PRIMARY]
    assert len(sweeps) == 1
    sweep = sweeps[0]
    assert (sweep.entry, sweep.stop, sweep.target) == (95.0, 87.0, 110.0)
    assert sweep.r_net == pytest.approx(1.875 - 95 * 0.0014 / 8)
    assert sweep.risk_atr == pytest.approx(2.0)
    assert counts.candidates == 3


def test_evaluate_frame_keeps_control_rows() -> None:
    frame = _frame()
    atr = np.full(len(frame), 8.0, dtype=np.float64)

    records, _ = evaluate_frame(
        frame, atr, symbol="BTCUSDT", interval="1h", spec=DEFAULT_LIQUIDITY_SWEEP_SPEC
    )

    controls = [item for item in records if item.role is EventRole.CONTROL]
    assert len(controls) == 1
    assert controls[0].pair_id == records[0].pair_id
    assert controls[0].entry == 96.0


def test_build_evidence_produces_one_record_per_rule() -> None:
    evidence = _evidence()

    assert [item.hypothesis_id for item in evidence.records] == [
        "SMC1_LIQUIDITY_SWEEP_POOL",
        "SMC1_LIQUIDITY_SWEEP_2R",
        "SMC1_LIQUIDITY_SWEEP_3R",
    ]
    assert all(item.family == "smc" for item in evidence.records)
    assert all(item.n == 120 for item in evidence.records)


def test_baseline_comes_from_control_rows() -> None:
    sweeps = _records(120, r_net=0.5)
    controls = _records(120, role=EventRole.CONTROL, r_net=-0.5, start_hour=500)
    payload = {rule: sweeps + controls for rule in TargetRule}

    evidence = build_evidence(
        payload,
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    record = evidence.records[0]
    assert record.baseline_n == 120
    assert record.baseline_mean == pytest.approx(-0.5)
    assert record.lift == pytest.approx(1.0)


def test_insufficient_below_min_samples() -> None:
    evidence = build_evidence(
        _all_rules(_records(10)),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert all(item.tier.value == "INSUFFICIENT" for item in evidence.records)
    assert "n=10" in evidence.records[0].reason


def test_narrow_risk_is_downgraded() -> None:
    narrow = [_record(trigger_time=index * 3600, risk_atr=0.5) for index in range(120)]

    evidence = build_evidence(
        _all_rules(narrow),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert all(item.tier.value == "INSUFFICIENT" for item in evidence.records)
    assert "风险单位" in evidence.records[0].reason


def test_train_holdout_split_is_by_time_not_input_order() -> None:
    times = [hour * 3600 for hour in (19, 2, 17, 5, 13, 8, 15, 0, 11, 6, 18, 3, 16, 9, 14, 1, 12, 7, 10, 4)]
    shuffled = [
        _record(trigger_time=value, r_net=0.1 if value < 14 * 3600 else 1.0)
        for value in times
    ]

    evidence = build_evidence(
        _all_rules(shuffled),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    record = evidence.records[0]
    assert record.train_mean == pytest.approx(0.1), "最早的 70% 应全部是 r=0.1 的样本"
    assert record.holdout_mean == pytest.approx(1.0)


def test_timeframe_consistency_requires_both_periods() -> None:
    mixed = _records(60, interval="1h", r_net=0.5) + _records(
        60, interval="4h", r_net=-0.5, start_hour=1000
    )

    evidence = build_evidence(
        _all_rules(mixed),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert evidence.records[0].timeframe_consistent is False


def test_evidence_roundtrip(tmp_path: Path) -> None:
    evidence = _evidence()
    path = tmp_path / "liquidity_sweep.json"

    save_evidence(path, evidence)
    loaded = load_evidence(path)

    assert loaded.records[0].hypothesis_id == evidence.records[0].hypothesis_id
    assert loaded.records[0].n == evidence.records[0].n


def test_record_trials_is_idempotent(tmp_path: Path) -> None:
    evidence = _evidence()
    ledger_path = tmp_path / "trials.jsonl"

    first = record_trials(evidence, ledger_path)
    second = record_trials(evidence, ledger_path)

    assert first == 3, "三档目标各追加一行"
    assert second == 0, "同一 spec 重跑不追加"


def test_spec_hashes_differ_by_target_rule() -> None:
    evidence = _evidence()

    assert len({item.spec_hash for item in evidence.records}) == 3


def test_report_spec_can_be_overridden() -> None:
    spec: LiquiditySweepSpec = replace(DEFAULT_LIQUIDITY_SWEEP_SPEC, min_rr=2.0)
    evidence = build_evidence(
        _all_rules(_records(120)),
        _no_exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        spec=spec,
    )

    spec_config = cast(dict[str, object], evidence.config["spec"])
    assert spec_config["min_rr"] == 2.0
