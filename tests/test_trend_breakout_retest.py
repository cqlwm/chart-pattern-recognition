"""趋势突破回抽：回抽确认、固定/结构止损与聚合。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.trend_breakout_retest import (
    DEFAULT_BREAKOUT_SPEC,
    BreakoutEvent,
    RetestTrade,
    StopMode,
    find_retest,
    load_trend_bars,
    render_markdown,
    scan_timeframes,
    simulate,
    summarize,
)


def _bars() -> pd.DataFrame:
    values = np.full(30, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(30, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(30, 10.0),
        }
    )


def _event(*, direction: int = 1) -> BreakoutEvent:
    return BreakoutEvent(
        symbol="BTCUSDT",
        direction=direction,
        breakout_index=10,
        retest_index=12,
        level=100.0,
        entry=101.0,
        structural_stop=99.5 if direction > 0 else 102.5,
        atr=2.0,
        risk_atr=0.75,
    )


def test_find_retest_long_holds_level() -> None:
    high = np.full(30, 101.0)
    low = np.full(30, 99.0)
    close = np.full(30, 100.0)
    atr = np.full(30, 2.0)
    high[10] = 103.0
    low[10] = 100.0
    close[10] = 102.0
    low[12] = 100.2
    close[12] = 101.0
    found = find_retest(10, 100.0, 1, high, low, close, atr, DEFAULT_BREAKOUT_SPEC)

    assert found is not None
    index, entry, stop, atr_at = found
    assert index == 12
    assert entry == 101.0
    assert stop == 99.5
    assert atr_at == 2.0


def test_simulate_fixed_target_and_same_bar_stop() -> None:
    bars = _bars()
    bars.loc[13, ["open", "high", "low", "close"]] = [101.0, 106.0, 100.5, 105.0]
    target = simulate(_event(), bars, StopMode.FIXED, 2.0)
    assert target.exit_reason == "target"
    assert target.r_gross == 2.0

    bars.loc[13, ["open", "high", "low", "close"]] = [101.0, 106.0, 98.0, 105.0]
    stopped = simulate(_event(), bars, StopMode.FIXED, 2.0)
    assert stopped.exit_reason == "stop"
    assert stopped.r_gross == -1.0


def test_simulate_structural_stop_uses_event_stop() -> None:
    bars = _bars()
    bars.loc[13, ["open", "high", "low", "close"]] = [101.0, 105.5, 100.0, 105.0]
    trade = simulate(_event(), bars, StopMode.STRUCT, 2.0)
    assert trade.exit_reason == "target"
    assert trade.stop == 99.5


def test_summarize_reports_edge_and_fill() -> None:
    trades = [
        RetestTrade(
            symbol="BTCUSDT",
            direction=1,
            entry_time=index,
            stop_mode=StopMode.FIXED,
            rr=2.0,
            entry=100.0,
            stop=99.0,
            atr=1.0,
            risk_atr=1.0,
            cost_r=0.1,
            exit_reason="target",
            bars_held=5,
            r_gross=2.0,
            r_net=1.9,
        )
        for index in range(3)
    ]
    summaries = summarize(tuple(trades), opportunities=4)

    assert len(summaries) == 4
    selected = next(
        item
        for item in summaries
        if item.stop_mode is StopMode.FIXED and item.rr == 2.0
    )
    assert selected.filled == 3
    assert selected.mean_r is not None and selected.mean_r > 1.8
    assert selected.edge is not None and selected.edge > 0.0


def test_render_contains_core_columns() -> None:
    summaries = summarize((), opportunities=0)
    text = render_markdown(summaries, 0, 0, "2026-10-31 00:00 UTC")
    assert "趋势突破回抽" in text
    assert "毛均值" in text
    assert "超额" in text


def test_load_trend_bars_resamples_daily(tmp_path: Path) -> None:
    bars = _bars()
    for index in range(1, len(bars)):
        bars.loc[index, ["open", "high", "low", "close"]] = [
            100.0 + index,
            101.0 + index,
            99.0 + index,
            100.5 + index,
        ]
    spot_dir = tmp_path / "klines" / "spot"
    spot_dir.mkdir(parents=True)
    bars.to_parquet(spot_dir / "BTCUSDT_1h.parquet", index=False)

    daily = load_trend_bars(tmp_path, "BTCUSDT", "1d")

    assert len(daily) >= 1
    assert {"time", "open", "high", "low", "close", "volume"} <= set(daily.columns)
    if len(daily) > 1:
        assert (daily["time"].diff().dropna() == 86400).all()


def test_scan_timeframes_rejects_unknown_interval() -> None:
    with pytest.raises(ValueError, match="entry_interval"):
        scan_timeframes(
            "BTCUSDT",
            _bars(),
            _bars(),
            entry_interval="5m",
            trend_interval="1d",
        )
