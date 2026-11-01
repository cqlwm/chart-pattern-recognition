"""FVG 限价入场：缺口识别、限价成交、成本口径与聚合。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.fvg_entry import (
    DEFAULT_FVG_SPEC,
    CostModel,
    EntryMode,
    FvgTrade,
    detect_gap,
    find_fill,
    limit_price,
    run_study,
    simulate,
    summarize,
)
from chart_pattern_recognition.evaluation.trend_breakout_retest import BreakoutEvent


def _bars(count: int = 40) -> pd.DataFrame:
    values = np.full(count, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 14400,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def test_detect_gap_returns_bullish_bounds() -> None:
    bars = _bars()
    bars.loc[8, "high"] = 100.0
    bars.loc[10, "low"] = 103.0

    gap = detect_gap(
        bars["high"].to_numpy(dtype=np.float64),
        bars["low"].to_numpy(dtype=np.float64),
        10,
    )

    assert gap == (100.0, 103.0)


def test_detect_gap_rejects_overlapping_bars() -> None:
    bars = _bars()
    bars.loc[8, "high"] = 100.0
    bars.loc[10, "low"] = 99.5

    gap = detect_gap(
        bars["high"].to_numpy(dtype=np.float64),
        bars["low"].to_numpy(dtype=np.float64),
        10,
    )

    assert gap is None


def test_limit_price_orders_shallow_to_deep() -> None:
    assert limit_price(EntryMode.FVG_EDGE, 1, 100.0, 103.0) == 103.0
    assert limit_price(EntryMode.FVG_CE, 1, 100.0, 103.0) == 101.5
    assert limit_price(EntryMode.FVG_FULL, 1, 100.0, 103.0) == 100.0
    assert limit_price(EntryMode.FVG_EDGE, -1, 100.0, 103.0) == 100.0
    assert limit_price(EntryMode.FVG_FULL, -1, 100.0, 103.0) == 103.0


def test_limit_price_rejects_market_mode() -> None:
    with pytest.raises(ValueError, match="不是 FVG 入场"):
        limit_price(EntryMode.MARKET_RETEST, 1, 100.0, 103.0)


def test_find_fill_requires_touch() -> None:
    bars = _bars()
    assert find_fill(bars, 10, 1, 98.5) is None


def test_find_fill_returns_limit_on_touch() -> None:
    bars = _bars()
    bars.loc[11, "low"] = 100.0
    bars.loc[12, "low"] = 99.0

    found = find_fill(bars, 10, 1, 99.5)

    assert found == (12, 99.5)


def test_find_fill_stops_waiting_after_max_wait() -> None:
    bars = _bars()
    bars.loc[10 + DEFAULT_FVG_SPEC.max_wait + 1, "low"] = 90.0

    assert find_fill(bars, 10, 1, 95.0) is None


def test_simulate_stops_on_fill_bar() -> None:
    bars = _bars()
    bars.loc[5, ["high", "low", "close"]] = [100.5, 97.0, 98.0]
    atr = np.full(len(bars), 2.0)

    trade = simulate(
        bars,
        atr,
        "BTCUSDT",
        1,
        EntryMode.FVG_EDGE,
        CostModel.MAKER,
        5,
        100.0,
        98.0,
        check_entry_bar=True,
    )

    assert trade.exit_reason == "stop"
    assert trade.r_gross == -1.0
    assert trade.bars_held == 0


def test_simulate_skips_entry_bar_for_market_entry() -> None:
    bars = _bars()
    bars.loc[5, ["high", "low", "close"]] = [100.5, 97.0, 98.0]
    atr = np.full(len(bars), 2.0)

    trade = simulate(
        bars,
        atr,
        "BTCUSDT",
        1,
        EntryMode.MARKET_RETEST,
        CostModel.TAKER,
        5,
        100.0,
        98.0,
    )

    assert trade.exit_reason == "timeout"


def test_simulate_hits_three_r_target() -> None:
    bars = _bars()
    bars.loc[6, "high"] = 106.0
    atr = np.full(len(bars), 2.0)

    trade = simulate(
        bars,
        atr,
        "BTCUSDT",
        1,
        EntryMode.FVG_EDGE,
        CostModel.TAKER,
        5,
        100.0,
        98.0,
    )

    assert trade.exit_reason == "target"
    assert trade.r_gross == 3.0
    assert trade.target == 106.0


def test_maker_cost_is_lower_than_taker() -> None:
    bars = _bars()
    atr = np.full(len(bars), 2.0)
    taker = simulate(
        bars, atr, "BTCUSDT", 1, EntryMode.FVG_EDGE, CostModel.TAKER, 5, 100.0, 98.0
    )
    maker = simulate(
        bars, atr, "BTCUSDT", 1, EntryMode.FVG_EDGE, CostModel.MAKER, 5, 100.0, 98.0
    )

    assert taker.cost_r == pytest.approx(0.07)
    assert maker.cost_r == pytest.approx(0.045)
    assert maker.r_net > taker.r_net
    assert taker.r_gross == maker.r_gross


def test_summarize_reports_fill_rate_and_split() -> None:
    trades = tuple(
        FvgTrade(
            symbol="BTCUSDT",
            event_key=f"BTCUSDT:{index}:1",
            direction=1,
            mode=EntryMode.FVG_EDGE,
            cost_model=CostModel.MAKER,
            entry_time=index,
            entry=100.0,
            stop=99.0,
            target=103.0,
            risk_atr=1.0,
            cost_r=0.05,
            exit_reason="target",
            bars_held=3,
            r_gross=3.0,
            r_net=2.95,
        )
        for index in range(4)
    )

    cell = summarize(EntryMode.FVG_EDGE, CostModel.MAKER, trades, opportunities=10)

    assert cell.filled == 4
    assert cell.fill_rate == pytest.approx(0.4)
    assert cell.mean_gross == pytest.approx(3.0)
    assert cell.win_rate == pytest.approx(1.0)
    assert cell.train_mean is not None and cell.holdout_mean is not None


def test_summarize_has_no_fill_rate_when_no_opportunities() -> None:
    cell = summarize(EntryMode.FVG_CE, CostModel.TAKER, (), opportunities=0)

    assert cell.filled == 0
    assert cell.fill_rate is None
    assert cell.mean_r is None


def _event() -> BreakoutEvent:
    return BreakoutEvent(
        symbol="BTCUSDT",
        direction=1,
        breakout_index=10,
        retest_index=12,
        level=102.0,
        entry=103.5,
        structural_stop=101.0,
        atr=2.0,
        risk_atr=1.25,
        width_atr=2.0,
    )


def _gap_bars() -> pd.DataFrame:
    bars = _bars()
    bars.loc[0:7, ["high", "low", "close"]] = [100.5, 99.5, 100.0]
    bars.loc[8, ["high", "low", "close"]] = [100.0, 99.0, 99.5]
    bars.loc[9, ["high", "low", "close"]] = [101.0, 99.0, 100.5]
    bars.loc[10, ["high", "low", "close"]] = [105.0, 103.0, 104.5]
    bars.loc[11, ["high", "low", "close"]] = [104.0, 102.5, 103.8]
    bars.loc[12, ["high", "low", "close"]] = [104.0, 102.5, 103.5]
    bars.loc[13:, ["high", "low", "close"]] = [104.0, 102.5, 103.6]
    return bars


def test_run_study_fills_shallow_limit_only() -> None:
    bars = _gap_bars()
    study = run_study([_event()], {"BTCUSDT": bars})

    cells = {
        (item.mode, item.cost_model): item for item in study.summaries
    }
    assert len(cells) == 10
    assert cells[(EntryMode.MARKET_RETEST, CostModel.TAKER)].filled == 1
    assert cells[(EntryMode.MARKET_BREAKOUT, CostModel.TAKER)].filled == 1
    assert cells[(EntryMode.FVG_EDGE, CostModel.MAKER)].filled == 1
    assert cells[(EntryMode.FVG_EDGE, CostModel.TAKER)].filled == 1
    assert cells[(EntryMode.FVG_CE, CostModel.MAKER)].filled == 0
    assert cells[(EntryMode.FVG_FULL, CostModel.MAKER)].filled == 0
    assert study.gap_events == 1
    assert len(study.matched) == 3
    assert study.matched[0].filled == 1
    assert study.matched[1].filled == 0


def test_fill_bar_cannot_hit_target() -> None:
    bars = _bars()
    bars.loc[5, ["high", "low", "close"]] = [107.0, 99.5, 100.0]
    atr = np.full(len(bars), 2.0)

    trade = simulate(
        bars,
        atr,
        "BTCUSDT",
        1,
        EntryMode.FVG_EDGE,
        CostModel.MAKER,
        5,
        100.0,
        98.0,
        check_entry_bar=True,
    )

    assert trade.exit_reason == "timeout"
    assert trade.bars_held > 0
    assert trade.r_gross == pytest.approx(0.0)
