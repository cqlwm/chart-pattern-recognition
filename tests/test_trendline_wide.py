"""趋势线宽括号消融测试：10 ATR 止损、20/30/50 ATR 目标。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.trendline import (
    TrendEvent,
    TrendEventKind,
    TrendLineRole,
)
from chart_pattern_recognition.evaluation.trendline_wide import (
    BASELINE,
    WIDE,
    evaluate_events,
    render_markdown,
    spec_hash,
    summarize,
)


def _frame(n: int = 2600) -> pd.DataFrame:
    time = np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000
    close = np.linspace(100.0, 200.0, n)
    return pd.DataFrame(
        {
            "time": time,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


def _event(index: int = 10) -> TrendEvent:
    frame = _frame()
    return TrendEvent(
        kind=TrendEventKind.BREAK,
        role=TrendLineRole.SUPPORT,
        direction=-1,
        index=index,
        price=float(frame["close"].iloc[index]),
        line_price=float(frame["close"].iloc[index]) + 0.2,
        slope_pct=0.01,
        atr=1.0,
        first_index=0,
        second_index=5,
    )


def test_wide_bracket_uses_10_atr_stop_and_20_30_50_atr_targets() -> None:
    assert WIDE.stop_atr == 10.0
    assert WIDE.targets == (2.0, 3.0, 5.0)
    assert [multiple * WIDE.stop_atr for multiple in WIDE.targets] == [20.0, 30.0, 50.0]
    assert WIDE.max_hold_bars > BASELINE.max_hold_bars


def test_spec_hash_is_stable_and_sensitive() -> None:
    assert spec_hash() == spec_hash()
    assert spec_hash() != spec_hash(WIDE.__class__(
        label="wide-10atr", stop_atr=8.0, targets=(2.0, 3.0, 5.0), max_hold_bars=2000
    ))


def test_evaluate_events_produces_wide_targets_and_lower_cost_r() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)

    baseline = evaluate_events(
        frame,
        atr,
        [_event()],
        bracket=BASELINE,
        symbol="TESTUSDT",
        interval="1h",
        rng=np.random.default_rng(0),
    )
    wide = evaluate_events(
        frame,
        atr,
        [_event()],
        bracket=WIDE,
        symbol="TESTUSDT",
        interval="1h",
        rng=np.random.default_rng(0),
    )

    assert [item.rr for item in wide] == [2.0, 3.0, 5.0]
    assert all(item.cost_r < baseline[0].cost_r for item in wide)
    assert all(item.control_r is not None for item in wide)


def test_summarize_groups_by_bracket() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    rows = evaluate_events(
        frame,
        atr,
        [_event()],
        bracket=WIDE,
        symbol="TESTUSDT",
        interval="1h",
        rng=np.random.default_rng(0),
    )

    summaries = summarize(rows)

    assert set(summaries) == {
        ("wide-10atr", "TL_BREAK", 2.0),
        ("wide-10atr", "TL_BREAK", 3.0),
        ("wide-10atr", "TL_BREAK", 5.0),
    }
    assert all(item.verdict == "EXPLORATORY" for item in summaries.values())


def test_render_markdown_compares_baseline_and_wide() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)
    rows = evaluate_events(
        frame,
        atr,
        [_event()],
        bracket=WIDE,
        symbol="TESTUSDT",
        interval="1h",
        rng=np.random.default_rng(0),
    )
    summaries = summarize(rows)

    markdown = render_markdown(
        summaries,
        [],
        generated_at="2026-11-10 00:00 UTC",
        fingerprint="wide123",
    )

    assert "趋势线宽括号消融" in markdown
    assert "wide123" in markdown
    assert "10 ATR" in markdown
    assert "EXPLORATORY" in markdown


def test_evaluate_events_rejects_non_positive_atr() -> None:
    frame = _frame()
    atr = np.zeros(len(frame), dtype=np.float64)
    with pytest.raises(ValueError, match="ATR"):
        evaluate_events(
            frame,
            atr,
            [_event()],
            bracket=WIDE,
            symbol="TESTUSDT",
            interval="1h",
            rng=np.random.default_rng(0),
        )
