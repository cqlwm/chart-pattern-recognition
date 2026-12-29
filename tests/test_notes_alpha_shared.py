"""5m AlphaTrend 共享趋势段工具测试。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.evaluation.notes_alpha_shared import (
    TrendSegment,
    build_segments,
    sign_array,
)


def test_sign_array_handles_zero() -> None:
    out = sign_array(np.asarray([0, 2, -3, 1, -1], dtype=np.int64))
    assert out.tolist() == [0, 1, -1, 1, -1]


def test_build_segments_runs_of_same_sign() -> None:
    trend = np.asarray([0, 1, 2, 0, -1, -2, -3, 0, 1], dtype=np.int64)
    segments = build_segments(trend)
    assert segments == [
        TrendSegment(direction=1, start_idx=1, end_idx=2),
        TrendSegment(direction=-1, start_idx=4, end_idx=6),
        TrendSegment(direction=1, start_idx=8, end_idx=8),
    ]


def test_build_segments_all_zero_or_empty() -> None:
    assert build_segments(np.zeros(5, dtype=np.int64)) == []
    assert build_segments(np.asarray([], dtype=np.int64)) == []
