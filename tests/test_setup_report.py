"""L4.5c 证据登记测试：Tier、BH-FDR、JSON 往返与聚合。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.setups import SetupId
from chart_pattern_recognition.evaluation.setup_registry import (
    SetupEvidence,
    SetupRegistry,
    SetupTier,
    bh_adjust,
    classify_tier,
    load_registry,
    save_registry,
)
from chart_pattern_recognition.evaluation.setup_report import (
    build_setup_evidence,
)
from chart_pattern_recognition.evaluation.setup_samples import (
    SetupDataset,
    build_setup_dataset,
)
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot


def _tier(
    *,
    n: int = 40,
    baseline_n: int = 40,
    mean: float = 0.1,
    lift: float = 0.02,
    p_adjusted: float = 0.04,
    train_mean: float | None = 0.1,
    holdout_mean: float | None = 0.1,
    positive_symbols: int = 6,
    total_symbols: int = 8,
    timeframe_consistent: bool = True,
) -> tuple[SetupTier, str]:
    return classify_tier(
        n=n,
        baseline_n=baseline_n,
        mean=mean,
        lift=lift,
        p_adjusted=p_adjusted,
        train_mean=train_mean,
        holdout_mean=holdout_mean,
        positive_symbols=positive_symbols,
        total_symbols=total_symbols,
        timeframe_consistent=timeframe_consistent,
    )


def test_tier_insufficient_and_rejected() -> None:
    assert _tier(n=29)[0] is SetupTier.INSUFFICIENT
    assert _tier(baseline_n=29)[0] is SetupTier.INSUFFICIENT
    assert _tier(mean=-0.01)[0] is SetupTier.REJECTED
    assert _tier(lift=-0.01)[0] is SetupTier.REJECTED


def test_tier_c_when_holdout_or_pvalue_fails() -> None:
    assert _tier(holdout_mean=-0.1)[0] is SetupTier.C
    assert _tier(p_adjusted=0.2)[0] is SetupTier.C


def test_tier_a_and_b_boundaries() -> None:
    assert _tier()[0] is SetupTier.A
    assert _tier(p_adjusted=0.08)[0] is SetupTier.B
    assert (
        _tier(positive_symbols=3, total_symbols=8)[0] is SetupTier.B
    )
    assert _tier(timeframe_consistent=False)[0] is SetupTier.B


def test_bh_adjust_is_monotonic() -> None:
    ids = list(SetupId)
    adjusted = bh_adjust(
        {ids[0]: 0.01, ids[1]: 0.04, ids[2]: 0.03}
    )

    assert adjusted[ids[0]] == pytest.approx(0.03)
    assert adjusted[ids[1]] == pytest.approx(0.04)
    assert adjusted[ids[2]] == pytest.approx(0.04)
    assert adjusted[ids[0]] <= adjusted[ids[2]] <= adjusted[ids[1]]


def _evidence(tier: SetupTier = SetupTier.A) -> SetupEvidence:
    return SetupEvidence(
        setup_id=SetupId.TREND_PULLBACK,
        version="setup-v1",
        n=40,
        baseline_n=50,
        mean=0.1,
        median=0.05,
        win_rate=0.55,
        direction_hit=0.52,
        ci_low=0.01,
        ci_high=0.19,
        baseline_mean=0.08,
        lift=0.02,
        p_value=0.01,
        p_adjusted=0.03,
        train_mean=0.12,
        holdout_mean=0.06,
        positive_symbols=6,
        total_symbols=8,
        timeframe_consistent=True,
        tier=tier,
        reason="test",
    )


def test_registry_json_round_trip(tmp_path: Path) -> None:
    registry = SetupRegistry(
        generated_at="2026-10-28T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        stats_config={"seed": 0, "n_boot": 2000},
        episode_config={"tp_atr": 2.0, "sl_atr": 1.0},
        evidence=(_evidence(),),
    )
    path = tmp_path / "evidence" / "setup_evidence.json"

    save_registry(path, registry)
    loaded = load_registry(path)

    assert loaded == registry
    assert loaded.tier_for(SetupId.TREND_PULLBACK) is SetupTier.A
    assert loaded.kill_list == ()


def _dataset() -> SetupDataset:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108, 109, 111]
    values = np.asarray(close, dtype=np.float64)
    frame = pd.DataFrame(
        {
            "time": np.arange(values.size, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(values.size, 10.0),
        }
    )
    pivots = [
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 2),
        ZigzagPivot(3, None, 100.0, PivotKind.HIGH, True, 4),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 6),
        ZigzagPivot(7, None, 110.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(8, None, 100.0, PivotKind.LOW, True, 9),
        ZigzagPivot(10, None, 112.0, PivotKind.HIGH, True, 11),
    ]
    return build_setup_dataset(
        frame,
        pivots,
        np.full(values.size, 2.0, dtype=np.float64),
        np.full(values.size, 100.0, dtype=np.float64),
        "BTCUSDT",
        "1h",
    )


def test_build_evidence_marks_small_sample_insufficient() -> None:
    dataset = _dataset()
    evidence = build_setup_evidence([dataset], setup_version="setup-v1")
    rows = {item.setup_id: item for item in evidence}

    assert rows[SetupId.TREND_PULLBACK].n == 1
    assert rows[SetupId.TREND_PULLBACK].baseline_n > 0
    assert rows[SetupId.TREND_PULLBACK].tier is SetupTier.INSUFFICIENT
    assert rows[SetupId.TREND_PULLBACK].reason.startswith("setup n=")
