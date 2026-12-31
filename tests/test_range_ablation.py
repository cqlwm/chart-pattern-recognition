"""Range 分层探索测试：状态、BH、聚合与 JSON。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.range import RangeLocation, RangeShape
from chart_pattern_recognition.analysis.setups import SetupId
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.range_ablation import (
    AblationCell,
    AblationStatus,
    RangeAblationRegistry,
    build_range_ablation,
    classify_status,
    load_registry,
    registry_to_dict,
    save_registry,
)
from chart_pattern_recognition.research.setup_samples import (
    SetupDataset,
    build_setup_dataset,
)


def test_status_boundaries() -> None:
    assert (
        classify_status(
            n=29,
            baseline_n=40,
            ci_low=0.01,
            ci_high=0.2,
            p_adjusted=0.04,
        )
        is AblationStatus.INSUFFICIENT
    )
    assert (
        classify_status(
            n=40,
            baseline_n=40,
            ci_low=-0.1,
            ci_high=0.2,
            p_adjusted=0.04,
        )
        is AblationStatus.NO_EVIDENCE
    )
    assert (
        classify_status(
            n=40,
            baseline_n=40,
            ci_low=0.01,
            ci_high=0.2,
            p_adjusted=0.04,
        )
        is AblationStatus.DESCRIPTIVE_DIFFERENCE
    )


def _dataset() -> SetupDataset:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 92, 93, 94]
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
        ZigzagPivot(5, None, 90.0, PivotKind.LOW, True, 6),
        ZigzagPivot(7, None, 110.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(8, None, 90.0, PivotKind.LOW, True, 9),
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


def test_ablation_reports_no_independent_baseline() -> None:
    """小样本 fixture 里同 cell 的基线只有 setup 自身，排除后必须为 0。"""
    cells = build_range_ablation([_dataset()])

    assert len(cells) == 1
    cell = cells[0]
    assert cell.setup_id is SetupId.RANGE_REVERSAL
    assert cell.n == 1
    assert cell.baseline_n == 0, "setup 自身不得计入基线"
    assert cell.lift is None, "没有独立基线时 lift 不可识别"
    assert cell.status is AblationStatus.INSUFFICIENT
    assert "独立基线" in cell.reason


def test_breakout_baseline_excludes_the_setup_itself() -> None:
    """S3 的触发条件就是 breakout 位置本身：基线若含 setup 自身，lift 不可识别。"""
    cells = [
        cell
        for cell in build_range_ablation([_breakout_dataset()])
        if cell.setup_id is SetupId.RANGE_BREAKOUT
    ]

    assert len(cells) == 1
    cell = cells[0]
    assert cell.n == 1
    assert cell.baseline_n == 0, "独立基线必须排除 setup 自身"
    assert cell.lift is None, "没有独立基线时不得报 0 斜率"
    assert "独立基线" in cell.reason


def _breakout_dataset() -> SetupDataset:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 92, 93, 120, 118]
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
        ZigzagPivot(8, None, 90.0, PivotKind.LOW, True, 9),
        ZigzagPivot(10, None, 112.0, PivotKind.HIGH, True, 11),
        ZigzagPivot(11, None, 115.0, PivotKind.LOW, True, 12),
    ]
    return build_setup_dataset(
        frame,
        pivots,
        np.full(values.size, 2.0, dtype=np.float64),
        np.full(values.size, 100.0, dtype=np.float64),
        "BTCUSDT",
        "1h",
    )


def _cell() -> AblationCell:
    return AblationCell(
        setup_id=SetupId.RANGE_REVERSAL,
        shape=RangeShape.MIXED,
        location=RangeLocation.INSIDE,
        n=40,
        baseline_n=50,
        mean=0.1,
        baseline_mean=0.02,
        lift=0.08,
        ci_low=0.01,
        ci_high=0.2,
        train_mean=0.12,
        holdout_mean=0.06,
        p_value=0.01,
        p_adjusted=0.03,
        status=AblationStatus.DESCRIPTIVE_DIFFERENCE,
        reason="CI 不跨 0 且 p_adj < 0.10",
    )


def test_registry_json_round_trip(tmp_path: Path) -> None:
    registry = RangeAblationRegistry(
        generated_at="2026-10-28T00:00:00+00:00",
        data_start="2023-10-01T00:00:00+00:00",
        data_end="2026-10-24T00:00:00+00:00",
        stats_config={"seed": 0},
        episode_config={"tp_atr": 2.0, "sl_atr": 1.0},
        cells=(_cell(),),
    )
    path = tmp_path / "range_ablation.json"

    save_registry(path, registry)
    loaded = load_registry(path)

    assert loaded == registry
    payload = registry_to_dict(registry)
    assert payload["exploratory"] is True
    assert payload["tier_gate"] is False


def test_module_entrypoint_runs_main(tmp_path: Path) -> None:
    """`python -m ...` 必须进入 main；空 .data 时明确提示，不静默成功。"""
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "chart_pattern_recognition.evaluation.range_ablation"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert "没有找到缓存行情" in result.stdout
