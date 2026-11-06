"""折点标签口径测试。"""

from __future__ import annotations

from math import nan
from typing import Literal

import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel, pivot_label


@pytest.mark.parametrize(
    ("price", "previous", "kind", "expected"),
    [
        (105.0, 100.0, "high", PivotLabel.HH),
        (95.0, 100.0, "high", PivotLabel.LH),
        (105.0, 100.0, "low", PivotLabel.HL),
        (95.0, 100.0, "low", PivotLabel.LL),
        (100.5, 100.0, "high", PivotLabel.EQH),
        (99.5, 100.0, "low", PivotLabel.EQL),
        (101.0, 100.0, "high", PivotLabel.EQH),
        (100.0, 100.0, "low", PivotLabel.EQL),
    ],
)
def test_pivot_label_classifies_relative_position(
    price: float,
    previous: float,
    kind: Literal["high", "low"],
    expected: PivotLabel,
) -> None:
    label = pivot_label(price, previous, 10.0, kind, 0.1)
    assert label is expected, f"{kind} {price} vs {previous} 应得 {expected}"


def test_pivot_label_returns_na_when_atr_invalid() -> None:
    assert pivot_label(105.0, 100.0, 0.0, "high", 0.1) is PivotLabel.NA
    assert pivot_label(105.0, 100.0, nan, "high", 0.1) is PivotLabel.NA
