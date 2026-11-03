from __future__ import annotations

import pandas as pd
import pytest

pytest.importorskip("plotext")

from chart_pattern_recognition.cli.plotext_chart import render_plotext


def _frame(bars: int = 60) -> pd.DataFrame:
    index = pd.RangeIndex(bars)
    base = 100.0 + index.to_numpy(dtype=float) * 0.1
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.to_numpy(dtype="int64") * 300,
            "open": base,
            "high": base + 1.0,
            "low": base - 1.0,
            "close": base + 0.3,
            "volume": 100.0 + index.to_numpy(dtype=float),
        }
    )


def test_render_plotext_is_colorless_and_has_axes() -> None:
    output = render_plotext(
        _frame(),
        symbol="ETHUSDT",
        interval="5m",
        levels=[(100.0, "support")],
        guides=[(5, 30, 106.0, 102.0, "upper")],
        as_of_index=40,
        width=80,
        height=16,
        colorless=True,
    )
    assert "\x1b" not in output
    assert "ETHUSDT 5m" in output
    assert "┌" in output
    assert len(output.splitlines()) >= 10
