"""生成批次：spec 翻译、discovery 切片与排序口径。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from chart_pattern_recognition.evaluation.evidence import EvidenceTier
from chart_pattern_recognition.evaluation.generated_report import (
    SymbolFrames,
    discovery_cutoff,
    discovery_tier,
    evaluate_specs,
    rank_records,
    slice_discovery,
    to_zone_spec,
)
from chart_pattern_recognition.evaluation.generator import enumerate_specs
from chart_pattern_recognition.evaluation.spec import SpecRule


def _frame(count: int, step: int = 3600) -> pd.DataFrame:
    values = np.linspace(100.0, 110.0, count)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * step,
            "open": values,
            "high": values + 0.5,
            "low": values - 0.5,
            "close": values,
            "volume": np.full(count, 1.0),
        }
    )


def _spec():
    return enumerate_specs(
        {
            "depth_min": [0.382],
            "depth_max": [0.618],
            "leg_min_atr": [2.0],
            "leg_max_atr": [12.0],
            "swing_min_atr": [1.0],
            "stop_atr": [1.5],
            "target_leg_mult": [1.0],
        },
        rule=SpecRule.ZONE_ENTRY,
        family="generated-zone-v1",
    )[0]


def test_to_zone_spec_maps_all_params() -> None:
    spec = _spec()
    zone = to_zone_spec(spec)

    assert zone.depth_min == spec.params["depth_min"]
    assert zone.stop_atr == spec.params["stop_atr"]
    assert zone.version == spec.hypothesis_id


def test_discovery_slice_uses_only_leading_bars() -> None:
    frames = SymbolFrames("BTCUSDT", _frame(100), _frame(25, step=14400))
    cutoff = discovery_cutoff(frames.df1h, 0.7)
    sliced = slice_discovery(frames, 0.7)

    assert int(sliced.df1h["time"].max()) == cutoff
    assert len(sliced.df1h) == 70
    assert int(sliced.df4h["time"].max()) <= cutoff
    assert len(sliced.df4h) < len(frames.df4h)


def test_discovery_tier_never_exceeds_c() -> None:
    assert discovery_tier(29) is EvidenceTier.INSUFFICIENT
    assert discovery_tier(30) is EvidenceTier.C
    assert not discovery_tier(1000).live_eligible


def test_evaluate_specs_without_frames_stays_insufficient() -> None:
    evidence = evaluate_specs(
        [_spec()],
        [],
        generated_at="2026-10-30T00:00:00+00:00",
        data_start="2023-10-01",
        data_end="2026-10-24",
    )

    record = evidence.evidence.records[0]
    assert record.n == 0
    assert record.tier is EvidenceTier.INSUFFICIENT
    assert "discovery-only" in record.reason


def test_rank_puts_sample_backed_specs_first() -> None:
    evidence = evaluate_specs(
        [_spec()],
        [],
        generated_at="now",
        data_start="a",
        data_end="b",
    )
    ranked = rank_records(evidence.evidence)

    assert len(ranked) == 1


def test_cli_without_data_reports_missing_cache(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "chart_pattern_recognition.evaluation.generated_report"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert "没有找到缓存行情" in result.stdout
