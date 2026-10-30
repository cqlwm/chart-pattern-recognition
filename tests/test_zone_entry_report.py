"""H3 证据报告：状态判定、JSON 往返与模块入口。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from chart_pattern_recognition.analysis.hypotheses import HypothesisStatus
from chart_pattern_recognition.evaluation.zone_entry_report import (
    SymbolStat,
    ZoneEvidence,
    ZoneRegistry,
    classify_zone_status,
    load_registry,
    registry_to_dict,
    save_registry,
)


def _status(**overrides: object) -> tuple[HypothesisStatus, str]:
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

    assert status is HypothesisStatus.VALIDATED


def test_insufficient_when_sample_too_small() -> None:
    status, reason = _status(n=99)

    assert status is HypothesisStatus.INSUFFICIENT
    assert "样本" in reason


def test_insufficient_when_ci_crosses_zero() -> None:
    status, reason = _status(ci_low=-0.02)

    assert status is HypothesisStatus.INSUFFICIENT
    assert "CI" in reason


def test_insufficient_when_breadth_too_low() -> None:
    status, reason = _status(positive_symbols=3)

    assert status is HypothesisStatus.INSUFFICIENT
    assert "品种" in reason


def test_insufficient_when_holdout_flips_sign() -> None:
    status, reason = _status(holdout_mean=-0.01)

    assert status is HypothesisStatus.INSUFFICIENT
    assert "holdout" in reason


def test_rejected_when_mean_not_positive() -> None:
    status, reason = _status(mean=-0.05, ci_low=-0.2, ci_high=0.1)

    assert status is HypothesisStatus.REJECTED
    assert "均值" in reason


def test_rejected_when_ci_upper_below_zero() -> None:
    status, _ = _status(mean=-0.05, ci_low=-0.2, ci_high=-0.01)

    assert status is HypothesisStatus.REJECTED


def _evidence() -> ZoneEvidence:
    return ZoneEvidence(
        hypothesis_id="H3_ZONE_ENTRY",
        version="zone-entry-v1",
        n=156,
        win_rate=0.333,
        mean=0.171,
        median=-1.042,
        ci_low=-0.116,
        ci_high=0.459,
        mean_risk_pct=0.019,
        mean_r_multiple=2.58,
        train_mean=0.228,
        holdout_mean=0.037,
        positive_symbols=6,
        total_symbols=8,
        status=HypothesisStatus.INSUFFICIENT,
        reason="CI 跨 0",
    )


def _registry() -> ZoneRegistry:
    return ZoneRegistry(
        generated_at="2026-10-29T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        spec={"version": "zone-entry-v1", "stop_atr": 1.5},
        stats_config={"seed": 0, "n_boot": 2000},
        evidence=_evidence(),
        by_symbol=(
            SymbolStat(symbol="ADAUSDT", n=21, mean=1.037, win_rate=0.476),
            SymbolStat(symbol="SOLUSDT", n=23, mean=-0.609, win_rate=0.261),
        ),
    )


def test_registry_json_round_trip(tmp_path: Path) -> None:
    registry = _registry()
    path = tmp_path / "zone_entry.json"

    save_registry(path, registry)
    loaded = load_registry(path)

    assert loaded == registry
    payload = registry_to_dict(registry)
    assert payload["exploratory"] is False
    assert payload["hypothesis_id"] == "H3_ZONE_ENTRY"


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
