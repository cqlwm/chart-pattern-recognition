"""L4.5c 证据测试：Tier 边界、BH-FDR、统一 schema 往返与无基线语义。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.setups import SetupId
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.setup_registry import (
    bh_adjust,
    classify_tier,
)
from chart_pattern_recognition.evaluation.setup_report import (
    build_setup_evidence,
)
from chart_pattern_recognition.research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    EvidenceTier,
    load_evidence,
    save_evidence,
)
from chart_pattern_recognition.research.setup_samples import (
    SetupDataset,
    build_setup_dataset,
)


def _tier(
    *,
    n: int = 40,
    baseline_n: int | None = 40,
    mean: float = 0.1,
    lift: float | None = 0.02,
    p_adjusted: float | None = 0.04,
    train_mean: float | None = 0.1,
    holdout_mean: float | None = 0.1,
    positive_symbols: int | None = 6,
    total_symbols: int | None = 8,
    timeframe_consistent: bool | None = True,
) -> tuple[EvidenceTier, str]:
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
    assert _tier(n=29)[0] is EvidenceTier.INSUFFICIENT
    assert _tier(baseline_n=29)[0] is EvidenceTier.INSUFFICIENT
    assert _tier(mean=-0.01)[0] is EvidenceTier.REJECTED
    assert _tier(lift=-0.01)[0] is EvidenceTier.REJECTED


def test_missing_baseline_is_insufficient_not_rejected() -> None:
    """不可识别的基线不能伪装成 lift=0 的拒绝。"""
    tier, reason = _tier(baseline_n=None, lift=None, p_adjusted=None)
    assert tier is EvidenceTier.INSUFFICIENT
    assert "baseline" in reason


def test_tier_c_when_holdout_or_pvalue_fails() -> None:
    assert _tier(holdout_mean=-0.1)[0] is EvidenceTier.C
    assert _tier(p_adjusted=0.2)[0] is EvidenceTier.C


def test_tier_a_and_b_boundaries() -> None:
    assert _tier()[0] is EvidenceTier.A
    assert _tier(p_adjusted=0.08)[0] is EvidenceTier.B
    assert _tier(positive_symbols=3, total_symbols=8)[0] is EvidenceTier.B
    assert _tier(timeframe_consistent=False)[0] is EvidenceTier.B


def test_bh_adjust_is_monotonic() -> None:
    ids = list(SetupId)
    adjusted = bh_adjust({ids[0]: 0.01, ids[1]: 0.04, ids[2]: 0.03})

    assert adjusted[ids[0]] == 0.03
    assert adjusted[ids[1]] == 0.04
    assert adjusted[ids[2]] == 0.04
    assert adjusted[ids[0]] <= adjusted[ids[2]] <= adjusted[ids[1]]


def test_bh_adjust_uses_cumulative_attempts() -> None:
    ids = list(SetupId)
    pvalues = {ids[0]: 0.01, ids[1]: 0.04, ids[2]: 0.03}

    batch = bh_adjust(pvalues)
    cumulative = bh_adjust(pvalues, m=6)

    assert cumulative[ids[0]] == pytest.approx(0.06), "rank 1：0.01 × 6 / 1"
    assert cumulative[ids[0]] > batch[ids[0]], "累计尝试次数更多时校正必须更保守"
    assert cumulative[ids[1]] == pytest.approx(0.08), "rank 3：0.04 × 6 / 3"
    assert bh_adjust(pvalues, m=1) == batch, "m 小于条数时按条数处理，不得低估"


def _record() -> EvidenceRecord:
    return EvidenceRecord(
        hypothesis_id=SetupId.TREND_PULLBACK.value,
        version="setup-v1",
        family="setup-v1",
        market=Market.SPOT,
        tier=EvidenceTier.A,
        reason="test",
        spec_hash="0123456789abcdef",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        n=40,
        mean=0.1,
        median=0.05,
        win_rate=0.55,
        ci_low=0.01,
        ci_high=0.19,
        baseline_n=50,
        baseline_mean=0.08,
        lift=0.02,
        p_value=0.01,
        p_adjusted=0.03,
        train_mean=0.12,
        holdout_mean=0.06,
        positive_symbols=6,
        total_symbols=8,
        timeframe_consistent=True,
    )


def test_evidence_file_round_trip(tmp_path: Path) -> None:
    evidence = EvidenceFile(
        generated_at="2026-10-28T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        config={"setup_version": "setup-v1"},
        records=(_record(),),
    )
    path = tmp_path / "evidence" / "setup_evidence.json"

    save_evidence(path, evidence)
    loaded = load_evidence(path)

    assert loaded == evidence
    assert loaded.records[0].tier is EvidenceTier.A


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
    evidence = build_setup_evidence(
        [_dataset()],
        data_start="1970-01-01T00:00:00+00:00",
        data_end="1970-01-01T11:00:00+00:00",
        setup_version="setup-v1",
    )
    rows = {item.hypothesis_id: item for item in evidence}

    row = rows[SetupId.TREND_PULLBACK.value]
    assert row.n == 1
    assert row.baseline_n is not None and row.baseline_n > 0
    assert row.tier is EvidenceTier.INSUFFICIENT
    assert row.reason.startswith("setup n=")


def test_build_evidence_never_fabricates_zero_lift() -> None:
    """没有基线样本时，lift / baseline_mean / p 必须是 None。"""
    evidence = build_setup_evidence(
        [_dataset()],
        data_start="1970-01-01T00:00:00+00:00",
        data_end="1970-01-01T11:00:00+00:00",
        setup_version="setup-v1",
    )
    rows = {item.hypothesis_id: item for item in evidence}

    empty = rows[SetupId.RANGE_BREAKOUT.value]
    assert empty.baseline_n is None
    assert empty.baseline_mean is None
    assert empty.lift is None
    assert empty.p_value is None
    assert empty.p_adjusted is None


def test_load_setup_datasets_skips_intraday_files(tmp_path: Path) -> None:
    """往 .data 里多放 15m 不能静默改写 P2 语料。"""
    from chart_pattern_recognition.evaluation.setup_report import (
        load_setup_datasets,
    )

    close = np.linspace(100.0, 110.0, 200)
    frame = pd.DataFrame(
        {
            "time": np.arange(close.size, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(close.size, 1.0),
        }
    )
    spot_dir = tmp_path / "klines" / "spot"
    spot_dir.mkdir(parents=True)
    frame.to_parquet(spot_dir / "BTCUSDT_1h.parquet")
    frame.to_parquet(spot_dir / "BTCUSDT_15m.parquet")

    datasets, start, end = load_setup_datasets(tmp_path)

    assert len(datasets) == 1
    assert datasets[0].interval == "1h"
    assert start < end
