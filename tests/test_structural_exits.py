"""结构出场对照：同事件换出场、目标位与非法止损跳过。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.evaluation.structural_exits import (
    EntryPoint,
    ExitKind,
    render_markdown,
    run_study,
)
from chart_pattern_recognition.evaluation.trend_breakout_retest import BreakoutEvent


def _bars() -> pd.DataFrame:
    values = np.full(60, 100.0)
    frame = pd.DataFrame(
        {
            "time": np.arange(60, dtype=np.int64) * 14400,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(60, 10.0),
        }
    )
    frame.loc[20, ["high", "low", "close"]] = [103.0, 99.0, 100.0]
    frame.loc[22, ["high", "low", "close"]] = [102.0, 100.2, 101.0]
    frame.loc[23:, "low"] = 100.5
    frame.loc[24, "high"] = 108.0
    return frame


def _event(*, entry: float = 101.0, stop: float = 99.5) -> BreakoutEvent:
    return BreakoutEvent(
        symbol="BTCUSDT",
        direction=1,
        breakout_index=20,
        retest_index=22,
        level=100.0,
        entry=entry,
        structural_stop=stop,
        atr=2.0,
        risk_atr=0.75,
        width_atr=2.0,
    )


def test_run_study_covers_every_entry_exit_pair() -> None:
    study = run_study([_event()], {"BTCUSDT": _bars()})

    assert len(study.summaries) == len(EntryPoint) * len(ExitKind)
    assert study.events == 1
    fixed = next(
        item
        for item in study.summaries
        if item.entry_point is EntryPoint.RETEST
        and item.exit_kind is ExitKind.FIXED_3R
    )
    assert fixed.n == 1
    assert fixed.win_rate == 1.0


def test_run_study_uses_measured_move_width() -> None:
    study = run_study([_event()], {"BTCUSDT": _bars()})

    measured = next(
        trade
        for trade in study.trades
        if trade.entry_point is EntryPoint.BREAKOUT
        and trade.exit_kind is ExitKind.MEASURED
    )
    assert measured.target == 104.0


def test_run_study_skips_retest_when_stop_is_above_entry() -> None:
    study = run_study([_event(stop=101.5)], {"BTCUSDT": _bars()})

    retest = [
        item for item in study.summaries if item.entry_point is EntryPoint.RETEST
    ]
    assert all(item.n == 0 for item in retest)
    assert not [
        trade for trade in study.trades if trade.entry_point is EntryPoint.RETEST
    ]


def test_mfe_capture_is_never_negative() -> None:
    bars = _bars()
    bars.loc[24, "high"] = 100.5
    study = run_study([_event()], {"BTCUSDT": bars})

    assert all(
        item.mfe_capture is None or item.mfe_capture >= 0.0
        for item in study.summaries
    )


def test_render_markdown_lists_exit_kinds() -> None:
    study = run_study([_event()], {"BTCUSDT": _bars()})

    text = render_markdown(study, "2026-10-31 00:00 UTC")

    assert "结构出场对照" in text
    assert "MFE 捕获" in text
    for kind in ExitKind:
        assert f"`{kind.value}`" in text
