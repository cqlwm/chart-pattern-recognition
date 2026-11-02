"""订单块证据测试：成本、对照基线、时间切分、Tier 与台账幂等。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.event import EventRole
from chart_pattern_recognition.analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockExclusions,
    OrderBlockSide,
)
from chart_pattern_recognition.analysis.pools import TargetRule
from chart_pattern_recognition.evaluation.evidence import load_evidence, save_evidence
from chart_pattern_recognition.evaluation.order_block_report import (
    OrderBlockRecord,
    build_evidence,
    evaluate_frame,
    record_trials,
)


def _frame() -> pd.DataFrame:
    highs = [10, 9, 8, 9, 10, 11, 14, 12, 11, 10, 11, 10, 9, 10, 15, 13, 12, 11, 10, 9]
    lows = [9, 8, 5, 8, 9, 10, 13, 11, 10, 9, 8, 8.5, 8.6, 9, 10, 9, 8, 9, 8, 7]
    opens = [
        9.6, 8.5, 5.5, 8.5, 9.5, 10.5, 13.5, 11.5, 10.5, 9.5,
        9.4, 9.8, 8.8, 9.2, 14.0, 10.2, 10.4, 10.2, 9.8, 8.8,
    ]
    closes = [
        9.5, 8.4, 5.4, 8.4, 9.4, 10.4, 13.4, 11.4, 10.4, 9.4,
        9.8, 9.0, 9.2, 9.5, 14.5, 10.5, 10.0, 10.5, 9.6, 8.6,
    ]
    return pd.DataFrame(
        {
            "time": np.arange(len(highs), dtype=np.int64) * 3600,
            "open": opens,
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
) -> OrderBlockRecord:
    start = trigger_time // 3600
    return OrderBlockRecord(
        symbol=symbol,
        interval=interval,
        role=role,
        side=OrderBlockSide.BULLISH,
        direction=1,
        pair_id=f"{symbol}:{interval}:11:bullish",
        trigger_index=start,
        trigger_time=trigger_time,
        entry=100.0,
        stop=98.0,
        target=104.0,
        risk_atr=risk_atr,
        rr=2.0,
        cost_r=0.05,
        outcome=outcome,
        exit_index=start + 5,
        r_gross=None if outcome is BarrierKind.OPEN else r_net + 0.05,
        r_net=None if outcome is BarrierKind.OPEN else r_net,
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
) -> list[OrderBlockRecord]:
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


def _all_rules(records: list[OrderBlockRecord]) -> dict[TargetRule, list[OrderBlockRecord]]:
    return {rule: list(records) for rule in (TargetRule.POOL, TargetRule.FIXED_2R)}


def _evidence():
    return build_evidence(
        _all_rules(_records(120)),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )


def _exclusions() -> dict[TargetRule, OrderBlockExclusions]:
    return {
        rule: OrderBlockExclusions(candidates=1)
        for rule in (TargetRule.POOL, TargetRule.FIXED_2R)
    }


def test_evaluate_frame_records_trade_simulation() -> None:
    frame = _frame()
    atr = np.full(len(frame), 4.0, dtype=np.float64)

    records, counts = evaluate_frame(
        frame,
        atr,
        symbol="BTCUSDT",
        interval="1h",
        spec=replace(DEFAULT_ORDER_BLOCK_SPEC, target_rule=TargetRule.FIXED_2R),
    )

    primary = [item for item in records if item.role is EventRole.PRIMARY]
    assert len(primary) == 1
    record = primary[0]
    assert (record.entry, record.stop, record.target) == (10.5, 7.5, 16.5)
    assert record.r_net is not None
    assert record.cost_r == pytest.approx(10.5 * 0.0014 / 3.0)
    assert counts.candidates > 0


def test_build_evidence_produces_one_record_per_rule() -> None:
    evidence = _evidence()

    assert [item.hypothesis_id for item in evidence.records] == [
        "SMC2_ORDER_BLOCK_RETEST_POOL",
        "SMC2_ORDER_BLOCK_RETEST_2R",
    ]
    assert all(item.family == "smc" for item in evidence.records)


def test_baseline_comes_from_controls() -> None:
    payload = {
        rule: _records(120, r_net=0.5)
        + _records(120, role=EventRole.CONTROL, r_net=-0.5, start_hour=500)
        for rule in (TargetRule.POOL, TargetRule.FIXED_2R)
    }

    evidence = build_evidence(
        payload,
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    record = evidence.records[0]
    assert record.baseline_n == 120
    assert record.lift == pytest.approx(1.0)


def test_insufficient_below_min_samples() -> None:
    evidence = build_evidence(
        _all_rules(_records(10)),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert evidence.records[0].tier.value == "INSUFFICIENT"
    assert "n=10" in evidence.records[0].reason


def test_narrow_risk_is_downgraded() -> None:
    narrow = [_record(trigger_time=index * 3600, risk_atr=0.5) for index in range(120)]

    evidence = build_evidence(
        _all_rules(narrow),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert evidence.records[0].tier.value == "INSUFFICIENT"
    assert "风险单位" in evidence.records[0].reason


def test_train_holdout_split_is_by_time() -> None:
    times = [hour * 3600 for hour in (19, 2, 17, 5, 13, 8, 15, 0, 11, 6, 18, 3, 16, 9, 14, 1, 12, 7, 10, 4)]
    shuffled = [
        _record(trigger_time=value, r_net=0.1 if value < 14 * 3600 else 1.0)
        for value in times
    ]

    evidence = build_evidence(
        _all_rules(shuffled),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    record = evidence.records[0]
    assert record.train_mean == pytest.approx(0.1)
    assert record.holdout_mean == pytest.approx(1.0)


def test_open_records_are_excluded() -> None:
    payload = _records(120) + [
        _record(trigger_time=5000 * 3600, outcome=BarrierKind.OPEN)
    ]

    evidence = build_evidence(
        _all_rules(payload),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )

    assert evidence.records[0].n == 120


def test_evidence_roundtrip(tmp_path: Path) -> None:
    evidence = _evidence()
    path = tmp_path / "order_block.json"

    save_evidence(path, evidence)
    loaded = load_evidence(path)

    assert loaded.records[0].hypothesis_id == evidence.records[0].hypothesis_id


def test_record_trials_is_idempotent(tmp_path: Path) -> None:
    evidence = _evidence()
    ledger_path = tmp_path / "trials.jsonl"

    assert record_trials(evidence, ledger_path) == 2
    assert record_trials(evidence, ledger_path) == 0


def test_spec_hash_differs_by_rule() -> None:
    evidence = _evidence()

    assert len({item.spec_hash for item in evidence.records}) == 2


def test_spec_can_be_overridden() -> None:
    evidence = build_evidence(
        _all_rules(_records(120)),
        _exclusions(),
        generated_at="2026-11-02T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        spec=replace(DEFAULT_ORDER_BLOCK_SPEC, min_leg_atr=2.0),
    )

    spec_config = cast(dict[str, object], evidence.config["spec"])
    assert spec_config["min_leg_atr"] == 2.0
