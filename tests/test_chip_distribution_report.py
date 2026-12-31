"""筹码分布探针报告：口径换算、快照探测与文本渲染。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.chip_distribution import ChipSpec
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.chip_distribution_report import (
    ascii_histogram,
    build_spec,
    probe_symbol,
    render_text,
)


def _frame(bars: int = 240) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, bars)))
    high = close * 1.01
    low = close * 0.99
    volume = rng.uniform(1.0, 5.0, bars)
    return pd.DataFrame(
        {
            "time": np.arange(bars, dtype=np.int64) * 14_400,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def test_build_spec_converts_days_to_bars() -> None:
    spec = build_spec("4h", half_life_days=90, lookback_days=360, n_bins=80)

    assert spec.half_life_bars == 540
    assert spec.lookback_bars == 2160
    assert spec.n_bins == 80


def test_probe_symbol_returns_none_for_empty_frame() -> None:
    spec = ChipSpec()
    assert probe_symbol("TESTUSDT", _frame(0), spec, compare_bars=30) is None


def test_probe_symbol_and_render_text() -> None:
    spec = ChipSpec(lookback_bars=200, half_life_bars=50, n_bins=40)
    probe = probe_symbol("TESTUSDT", _frame(), spec, compare_bars=30)

    assert probe is not None
    assert probe.rows == 240
    assert probe.earlier is not None
    text = render_text([probe], spec, market=Market.USDM, interval="4h")
    assert "TESTUSDT" in text
    assert "POC" in text
    assert "获利盘" in text
    assert "对照" in text

    lines = ascii_histogram(probe.snapshot).splitlines()
    assert len(lines) <= 28
    assert any("←" in line for line in lines)