"""区间边界假突破 fade：事件识别、结构止损、对照与汇总。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.range_false_break import (
    DEFAULT_FALSE_BREAK_SPEC,
    FalseBreakEvent,
    FalseBreakSpec,
    Side,
    StopMode,
    render_markdown,
    scan_symbol,
    simulate,
    summarize,
)


def _flat_bars(count: int = 60) -> pd.DataFrame:
    values = np.full(count, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def _spec(**overrides: object) -> FalseBreakSpec:
    """测试用宽松区间：只看事件逻辑，宽度过滤单独测。"""
    base: dict[str, object] = {
        "lookback": 5,
        "min_width_atr": 0.0,
        "max_width_atr": 100.0,
        "max_wait": 3,
    }
    base.update(overrides)
    return FalseBreakSpec(**base)  # type: ignore[arg-type]


def _event(*, direction: int = -1) -> FalseBreakEvent:
    return FalseBreakEvent(
        symbol="BTCUSDT",
        direction=direction,
        break_index=10,
        reclaim_index=12,
        level=101.0 if direction < 0 else 99.0,
        extreme=104.0 if direction < 0 else 96.0,
        entry=99.0 if direction < 0 else 101.0,
        structural_stop=104.5 if direction < 0 else 95.5,
        atr=2.0,
        risk_atr=2.75,
        width_atr=3.0,
    )


def test_scan_upper_false_break_fades_short() -> None:
    bars = _flat_bars()
    bars.loc[30, ["open", "high", "low", "close"]] = [100.0, 104.0, 99.0, 103.0]
    bars.loc[31, ["open", "high", "low", "close"]] = [103.0, 102.0, 98.0, 99.0]

    events, opportunities = scan_symbol("BTCUSDT", bars, _spec())

    assert opportunities == 1, "一次上破只能算一个机会"
    assert len(events) == 1
    event = events[0]
    assert event.direction == -1, "上破失败应 fade 做空"
    assert event.break_index == 30
    assert event.reclaim_index == 31
    assert event.level == 101.0
    assert event.entry == 99.0
    assert event.structural_stop > 104.0, "止损应在突破极值外侧"
    assert event.risk_atr > 1.0


def test_scan_lower_false_break_fades_long() -> None:
    bars = _flat_bars()
    bars.loc[30, ["open", "high", "low", "close"]] = [100.0, 101.0, 96.0, 97.0]
    bars.loc[31, ["open", "high", "low", "close"]] = [97.0, 102.0, 98.0, 101.0]

    events, opportunities = scan_symbol("BTCUSDT", bars, _spec())

    assert opportunities == 1
    assert len(events) == 1
    event = events[0]
    assert event.direction == 1, "下破失败应 fade 做多"
    assert event.level == 99.0
    assert event.entry == 101.0
    assert event.structural_stop < 96.0


def test_scan_skips_narrow_range() -> None:
    bars = _flat_bars()
    bars.loc[30, ["open", "high", "low", "close"]] = [100.0, 104.0, 99.0, 103.0]
    bars.loc[31, ["open", "high", "low", "close"]] = [103.0, 102.0, 98.0, 99.0]

    spec = _spec(min_width_atr=1.5)
    events, opportunities = scan_symbol("BTCUSDT", bars, spec)

    assert opportunities == 0, "宽度 1 ATR 的平坦区间应被过滤"
    assert events == []


def test_scan_counts_one_opportunity_per_breakout_window() -> None:
    bars = _flat_bars()
    bars.loc[30, ["open", "high", "low", "close"]] = [100.0, 104.0, 99.0, 103.0]
    for index in range(31, 35):
        bars.loc[index, ["open", "high", "low", "close"]] = [
            103.0,
            106.0,
            102.0,
            105.0,
        ]

    events, opportunities = scan_symbol("BTCUSDT", bars, _spec())

    assert opportunities == 1, "持续走高不应重复计机遇"
    assert events == [], "超过 max_wait 未收回则放弃"


def test_structural_stop_uses_breakout_extreme() -> None:
    bars = _flat_bars()
    bars.loc[30, ["open", "high", "low", "close"]] = [100.0, 104.0, 99.0, 103.0]
    bars.loc[31, ["open", "high", "low", "close"]] = [103.0, 105.0, 98.0, 99.0]

    events, _ = scan_symbol("BTCUSDT", bars, _spec())

    assert len(events) == 1
    event = events[0]
    assert event.extreme == 105.0
    assert event.structural_stop > event.extreme
    assert event.structural_stop - event.extreme == pytest.approx(0.25 * event.atr)


def test_spec_rejects_invalid_bounds() -> None:
    with pytest.raises(ValueError, match="lookback"):
        FalseBreakSpec(lookback=1)
    with pytest.raises(ValueError, match="宽度"):
        FalseBreakSpec(min_width_atr=6.0, max_width_atr=6.0)
    with pytest.raises(ValueError, match="max_wait"):
        FalseBreakSpec(max_wait=0)


def test_simulate_same_bar_stop_wins() -> None:
    bars = _flat_bars()
    bars.loc[13, ["open", "high", "low", "close"]] = [99.0, 106.0, 98.0, 105.0]
    trade = simulate(_event(), bars, Side.FADE, StopMode.FIXED, 2.0)

    assert trade.direction == -1
    assert trade.exit_reason == "stop", "同根触及止损与目标时止损优先"
    assert trade.r_gross == pytest.approx(-1.0)


def test_simulate_target_hits_rr() -> None:
    bars = _flat_bars()
    bars.loc[13, ["open", "high", "low", "close"]] = [99.0, 100.0, 93.0, 94.0]
    trade = simulate(_event(), bars, Side.FADE, StopMode.FIXED, 2.0)

    assert trade.exit_reason == "target"
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.r_net < trade.r_gross, "净收益必须扣除成本"


def test_control_uses_inverse_direction() -> None:
    bars = _flat_bars()
    bars.loc[13, ["open", "high", "low", "close"]] = [99.0, 104.0, 98.0, 103.0]
    trade = simulate(_event(), bars, Side.CONTROL, StopMode.FIXED, 2.0)

    assert trade.direction == 1, "对照应与 fade 方向相反"
    assert trade.side is Side.CONTROL


def test_summarize_reports_fade_vs_control() -> None:
    bars = _flat_bars()
    fade = simulate(_event(), bars, Side.FADE, StopMode.FIXED, 2.0)
    control = simulate(_event(), bars, Side.CONTROL, StopMode.FIXED, 2.0)

    summaries = summarize((fade, control), opportunities=1)

    assert len(summaries) == 6, "fade 固定/结构 + control 固定，共三组 × 2R/3R 全部输出"
    selected = next(
        item
        for item in summaries
        if item.side is Side.FADE
        and item.stop_mode is StopMode.FIXED
        and item.rr == 2.0
    )
    assert selected.filled == 1
    assert selected.opportunities == 1
    assert selected.short_n == 1
    assert selected.long_n == 0
    assert selected.mean_r is not None
    assert selected.edge is not None


def test_render_contains_core_columns() -> None:
    bars = _flat_bars()
    trades = (
        simulate(_event(), bars, Side.FADE, StopMode.FIXED, 2.0),
        simulate(_event(), bars, Side.CONTROL, StopMode.FIXED, 2.0),
    )
    summaries = summarize(trades, opportunities=2)
    text = render_markdown(summaries, 2, 2, "2026-12-03 00:00 UTC")

    assert "区间边界假突破" in text
    assert "对照" in text
    assert "超额" in text
    assert DEFAULT_FALSE_BREAK_SPEC.version in text
