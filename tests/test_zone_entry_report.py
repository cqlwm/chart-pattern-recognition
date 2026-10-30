"""H3 证据报告：状态判定、统一 schema 往返与模块入口。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import cast

from chart_pattern_recognition.evaluation.evidence import (
    EvidenceTier,
    load_evidence,
    save_evidence,
)
from chart_pattern_recognition.evaluation.zone_entry_report import (
    ZoneRecord,
    build_evidence,
    classify_zone_status,
)


def _status(**overrides: object) -> tuple[EvidenceTier, str]:
    values: dict[str, object] = {
        "n": 156,
        "mean": 0.17,
        "ci_low": 0.05,
        "ci_high": 0.30,
        "positive_symbols": 6,
        "total_symbols": 8,
        "train_mean": 0.20,
        "holdout_mean": 0.10,
    }
    values.update(overrides)
    return classify_zone_status(**values)  # type: ignore[arg-type]


def test_validated_when_all_gates_pass() -> None:
    status, _ = _status()

    assert status is EvidenceTier.A


def test_insufficient_when_sample_too_small() -> None:
    status, reason = _status(n=99)

    assert status is EvidenceTier.INSUFFICIENT
    assert "样本" in reason


def test_insufficient_when_ci_crosses_zero() -> None:
    status, reason = _status(ci_low=-0.02)

    assert status is EvidenceTier.INSUFFICIENT
    assert "CI" in reason


def test_insufficient_when_breadth_too_low() -> None:
    status, reason = _status(positive_symbols=3)

    assert status is EvidenceTier.INSUFFICIENT
    assert "品种" in reason


def test_insufficient_when_holdout_flips_sign() -> None:
    status, reason = _status(holdout_mean=-0.01)

    assert status is EvidenceTier.INSUFFICIENT
    assert "holdout" in reason


def test_rejected_when_mean_not_positive() -> None:
    status, reason = _status(mean=-0.05, ci_low=-0.2, ci_high=0.1)

    assert status is EvidenceTier.REJECTED
    assert "均值" in reason


def test_rejected_when_ci_upper_below_zero() -> None:
    status, _ = _status(mean=-0.05, ci_low=-0.2, ci_high=-0.01)

    assert status is EvidenceTier.REJECTED


def _records() -> list[ZoneRecord]:
    return [
        ZoneRecord(
            symbol="ADAUSDT",
            trigger_time=index * 3600,
            r_net=value,
            risk_pct=0.02,
            r_multiple=2.5,
            trigger_index=index,
            direction=1,
            entry=100.0,
            stop=98.0,
            target=104.0,
            outcome="target" if value > 0 else "stop",
            exit_index=index + 5,
            exit_time=(index + 5) * 3600,
            exit_price=104.0 if value > 0 else 98.0,
            r_gross=value,
            bars_held=5,
            leg_high=105.0,
            leg_low=95.0,
            leg_atr=5.0,
            depth=0.5,
        )
        for index, value in enumerate([1.2, 1.2, 1.2, -1.0, -1.0, -1.0] * 30)
    ]


def test_evidence_round_trip_keeps_extra_fields(tmp_path: Path) -> None:
    evidence = build_evidence(
        _records(),
        generated_at="2026-10-29T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
    )
    path = tmp_path / "zone_entry.json"

    save_evidence(path, evidence)
    loaded = load_evidence(path)

    assert loaded == evidence
    record = loaded.records[0]
    assert record.hypothesis_id == "H3_ZONE_ENTRY"
    assert record.baseline_n is None
    assert record.lift is None
    assert record.p_adjusted is None
    by_symbol = record.extras["by_symbol"]
    assert isinstance(by_symbol, list)
    assert len(cast("list[object]", by_symbol)) == 1


def test_module_entrypoint_runs_main(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "chart_pattern_recognition.evaluation.zone_entry_report"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert "没有找到缓存行情" in result.stdout
