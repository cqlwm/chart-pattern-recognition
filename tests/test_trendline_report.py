"""趋势线报告测试：规格指纹、聚合门槛、事件评估与 Markdown 输出。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.trendline import (
    TrendEvent,
    TrendEventKind,
    TrendLineRole,
    TrendLineSpec,
)
from chart_pattern_recognition.evaluation.trendline_report import (
    Coverage,
    EventResult,
    evaluate_events,
    render_markdown,
    spec_hash,
    summarize,
)


def _frame(n: int = 260) -> pd.DataFrame:
    time = np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000
    close = np.linspace(100.0, 110.0, n)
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
        kind=TrendEventKind.RETEST,
        role=TrendLineRole.SUPPORT,
        direction=1,
        index=index,
        price=float(frame["close"].iloc[index]),
        line_price=float(frame["close"].iloc[index]) - 0.2,
        slope_pct=0.01,
        atr=1.0,
        first_index=0,
        second_index=5,
    )


def _result(
    *,
    symbol: str,
    rr: float = 2.0,
    r_net: float | None = 0.5,
    control_r: float | None = 0.0,
    entry_time: int = 1_700_000_000,
) -> EventResult:
    return EventResult(
        hypothesis="TL_RETEST",
        symbol=symbol,
        interval="1h",
        direction=1,
        role="support",
        entry_time=entry_time,
        rr=rr,
        exit_reason="target" if r_net is not None else "open",
        bars_held=10,
        r_net=r_net,
        cost_r=0.1,
        atr_pct=0.01,
        control_r=control_r,
        excess=None if r_net is None or control_r is None else r_net - control_r,
    )


def test_spec_hash_is_stable_and_sensitive() -> None:
    assert spec_hash() == spec_hash()
    assert spec_hash() != spec_hash(TrendLineSpec(touch_atr=0.3))


def test_evaluate_events_produces_two_r_multiples_and_controls() -> None:
    frame = _frame()
    atr = np.ones(len(frame), dtype=np.float64)

    results = evaluate_events(
        frame,
        atr,
        [_event()],
        symbol="TESTUSDT",
        interval="1h",
        rng=np.random.default_rng(0),
    )

    assert [item.rr for item in results] == [2.0, 3.0]
    assert all(item.control_r is not None for item in results)
    assert all(item.excess is not None for item in results)


def test_summarize_passes_with_enough_broad_positive_samples() -> None:
    symbols = tuple(
        f"S{index}USDT" for index in range(8)
    )
    results = [
        _result(
            symbol=symbol,
            entry_time=1_700_000_000 + index * 7 * 86400,
        )
        for symbol in symbols
        for index in range(30)
    ]

    summary = summarize(results)[("TL_RETEST", 2.0)]

    assert summary.n == 240
    assert summary.mean == pytest.approx(0.5)
    assert summary.edge is not None and summary.edge > 0.0
    assert summary.excess == pytest.approx(0.5)
    assert summary.breadth_positive == 8
    assert summary.verdict == "PASS"


def test_summarize_marks_insufficient_below_200() -> None:
    results = [
        _result(symbol="BTCUSDT", entry_time=1_700_000_000 + index * 86400)
        for index in range(199)
    ]

    summary = summarize(results)[("TL_RETEST", 2.0)]

    assert summary.n == 199
    assert summary.verdict == "INSUFFICIENT"


def test_summarize_keeps_open_trades_out_of_statistics() -> None:
    results = [
        _result(symbol="BTCUSDT", r_net=None, control_r=None, entry_time=1_700_000_000)
    ]

    summary = summarize(results)[("TL_RETEST", 2.0)]

    assert summary.n == 0
    assert summary.n_open == 1
    assert summary.verdict == "INSUFFICIENT"


def test_render_markdown_contains_coverage_and_verdict() -> None:
    result = _result(symbol="BTCUSDT")
    summary = summarize([result])[("TL_RETEST", 2.0)]
    coverage = [
        Coverage("BTCUSDT", "1h", 1000, 1_700_000_000, 1_710_000_000, 3, 2)
    ]

    markdown = render_markdown(
        {("TL_RETEST", 2.0): summary},
        coverage,
        generated_at="2026-11-10 00:00 UTC",
        fingerprint="abc123",
    )

    assert "趋势线回踩 / 突破诊断" in markdown
    assert "abc123" in markdown
    assert "BTCUSDT" in markdown
    assert "TL_RETEST" in markdown
    assert "INSUFFICIENT" in markdown
