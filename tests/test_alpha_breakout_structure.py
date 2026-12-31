from __future__ import annotations

from dataclasses import asdict

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.evaluation.alpha_breakout_structure import (
    DEFAULT_STRUCTURE_SPEC,
    Features,
    Sample,
    SwingTimeline,
    extract_features,
    quintile_bins,
)


def _frame(highs: list[float], lows: list[float], closes: list[float]) -> pd.DataFrame:
    n = len(highs)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 300,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.full(n, 100.0),
        }
    )


def _range_then_breakout() -> pd.DataFrame:
    """50 根 100±1 的窄幅震荡，最后一根收在 105 的上破根。"""
    highs = [101.0] * 50 + [105.5]
    lows = [99.0] * 50 + [100.0]
    closes = [100.0] * 50 + [105.0]
    return _frame(highs, lows, closes)


def _empty_timeline() -> SwingTimeline:
    return SwingTimeline([])


def test_breakout_bar_closing_above_range_has_positive_margin() -> None:
    frame = _range_then_breakout()
    atr = np.full(len(frame), 1.0)
    features = extract_features(
        frame, atr, 50, 1, _empty_timeline(), _empty_timeline(), DEFAULT_STRUCTURE_SPEC
    )

    assert features is not None
    assert features.breakout_margin_atr == pytest.approx(4.0), "收盘 105 高出前 20 根最高 101 共 4 ATR"
    assert features.range_pos == pytest.approx(6.0 / 6.5), "区间含当根：低 99、高 105.5"
    assert features.close_loc == pytest.approx(5.0 / 5.5), "收盘在当根高低点内的位置"
    assert features.touches == 20, "前 20 根每根高点都贴着 101"


def test_reversal_inside_range_has_negative_margin() -> None:
    frame = _range_then_breakout()
    atr = np.full(len(frame), 1.0)
    # 同一根改成空头翻转：收盘 99 低于前 20 根最低 99 → 边界处，margin 为 0 附近
    frame.loc[50, ["close", "low", "high"]] = [98.0, 97.5, 100.0]
    features = extract_features(
        frame, atr, 50, -1, _empty_timeline(), _empty_timeline(), DEFAULT_STRUCTURE_SPEC
    )

    assert features is not None
    assert features.breakout_margin_atr == pytest.approx(1.0), "空头看前低 99，收盘 98 低了 1 ATR"


def test_features_do_not_use_future_bars() -> None:
    frame = _range_then_breakout()
    atr = np.full(len(frame), 1.0)
    before = extract_features(
        frame, atr, 50, 1, _empty_timeline(), _empty_timeline(), DEFAULT_STRUCTURE_SPEC
    )

    mutated = frame.copy()
    mutated.loc[51:, "close"] = 200.0
    mutated.loc[51:, "high"] = 210.0
    after = extract_features(
        mutated, atr, 50, 1, _empty_timeline(), _empty_timeline(), DEFAULT_STRUCTURE_SPEC
    )

    assert before is not None and after is not None
    for name, value in asdict(before).items():
        other = asdict(after)[name]
        assert (value == other) or (np.isnan(value) and np.isnan(other)), f"{name} 被未来数据影响"


def test_insufficient_history_returns_none() -> None:
    frame = _range_then_breakout()
    atr = np.full(len(frame), 1.0)

    assert extract_features(frame, atr, 5, 1, _empty_timeline(), _empty_timeline()) is None


def test_structure_direction_requires_both_highs_and_lows_rising() -> None:
    frame = _range_then_breakout()
    atr = np.full(len(frame), 1.0)
    highs = SwingTimeline(
        [
            Swing(index=10, confirm_index=12, kind=PivotKind.HIGH, price=101.0, amplitude_atr=1.0),
            Swing(index=20, confirm_index=22, kind=PivotKind.HIGH, price=103.0, amplitude_atr=1.0),
        ]
    )
    lows = SwingTimeline(
        [
            Swing(index=15, confirm_index=17, kind=PivotKind.LOW, price=99.0, amplitude_atr=1.0),
            Swing(index=25, confirm_index=27, kind=PivotKind.LOW, price=100.5, amplitude_atr=1.0),
        ]
    )

    features = extract_features(frame, atr, 50, 1, highs, lows, DEFAULT_STRUCTURE_SPEC)

    assert features is not None
    assert features.structure_dir == 1.0
    assert features.dist_level_atr == pytest.approx(103.0 - 105.0), "收盘已越过最后确认摆动高点"


def test_swing_timeline_ignores_unconfirmed_swings() -> None:
    timeline = SwingTimeline(
        [
            Swing(index=5, confirm_index=7, kind=PivotKind.HIGH, price=100.0, amplitude_atr=1.0),
            Swing(index=9, confirm_index=11, kind=PivotKind.HIGH, price=110.0, amplitude_atr=1.0),
        ]
    )

    assert timeline.last(6) is None, "confirm_index=7 的点在第 6 根还不可见"
    assert timeline.last(7) == (100.0, 5)
    assert timeline.last_two(11) == ((110.0, 9), (100.0, 5))


def _sample(net: float, margin: float) -> Sample:
    features = Features(
        breakout_margin_atr=margin,
        range_pos=0.5,
        range_width_atr=4.0,
        dist_level_atr=0.0,
        structure_dir=0.0,
        bars_since_extreme=3.0,
        touches=2.0,
        body_atr=1.0,
        close_loc=0.5,
        vol_ratio=1.0,
        compression=0.5,
    )
    return Sample(
        symbol="BTCUSDT",
        entry_time=0,
        direction=1,
        bars=10,
        gross=net + 0.0014,
        net=net,
        features=features,
    )


def test_quintile_bins_split_on_feature_values() -> None:
    samples = [_sample(0.01 if i < 2 else -0.01, float(i)) for i in range(10)]

    bins = quintile_bins(samples, "breakout_margin_atr")

    assert len(bins) == 5
    assert sum(item.trades for item in bins) == 10
    assert bins[0].net > 0 and bins[-1].net < 0, "特征值最小的两笔盈利，最大的两笔亏损"
