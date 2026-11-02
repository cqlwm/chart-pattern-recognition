"""流动性扫单测试：时机、消费规则、目标池、对照组与成交模拟。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.event import EventRole
from chart_pattern_recognition.analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    ExclusionCounts,
    LiquiditySweepSpec,
    SweepEvent,
    detect_sweep_events,
)
from chart_pattern_recognition.analysis.pools import TargetRule

# 结构：LOW@2 → HIGH@6(110) → LOW@10(92) → 扫针@14(low 88, close 95)
_HIGHS: list[float] = [95, 94, 93, 94, 95, 99, 110, 105, 100, 98, 97, 96, 97, 98, 100, 102, 101, 99]
_LOWS: list[float] = [92, 91, 90, 91, 92, 96, 105, 99, 95, 93, 92, 93, 94, 95, 88, 99, 98, 96]
_CLOSES: list[float] = [93, 92, 91, 92, 93, 97, 108, 101, 97, 95, 93, 94, 95, 96, 95, 101, 100, 97]


def _frame(
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    closes: Sequence[float] | None = None,
) -> pd.DataFrame:
    high = highs if highs is not None else _HIGHS
    low = lows if lows is not None else _LOWS
    close = closes if closes is not None else _CLOSES
    return pd.DataFrame(
        {
            "time": np.arange(len(high), dtype=np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.ones(len(high), dtype=np.float64),
        }
    )


def _atr(n: int = 18, value: float = 4.0) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


def _events(
    frame: pd.DataFrame,
    atr: np.ndarray,
    spec: LiquiditySweepSpec = DEFAULT_LIQUIDITY_SWEEP_SPEC,
) -> tuple[tuple[SweepEvent, ...], ExclusionCounts]:
    return detect_sweep_events(
        frame, atr, symbol="BTCUSDT", interval="1h", spec=spec
    )


def test_detects_bullish_sweep_with_pool_target() -> None:
    events, counts = _events(_frame(), _atr())

    assert len(events) == 1, f"应只有一笔扫单，实际 {len(events)}"
    sweep = events[0].sweep
    assert sweep.direction == 1
    assert sweep.role is EventRole.PRIMARY
    assert (sweep.trigger_index, sweep.swing_index, sweep.swing_price) == (14, 10, 92.0)
    assert sweep.sweep_extreme == 88.0
    assert sweep.entry_price == 95.0
    assert sweep.stop_price == pytest.approx(87.0), "止损在扫针外侧 0.25 ATR"
    assert sweep.risk == pytest.approx(8.0)
    assert sweep.risk_atr == pytest.approx(2.0)
    assert (sweep.target_price, sweep.target_swing_index) == (110.0, 6)
    assert sweep.rr == pytest.approx(1.875)
    assert counts.candidates == 4, "LOW@2 无反向参照被丢弃，其余 4 个摆动点进入判定"
    assert counts.close_through == 0


def test_close_through_consumes_the_swing() -> None:
    closes = list(_CLOSES)
    closes[14] = 91.0
    closes[15] = 96.0
    lows = list(_LOWS)
    lows[15] = 87.0

    events, counts = _events(_frame(lows=lows, closes=closes), _atr())

    assert events == (), "首次刺破未收回，摆动点已被消费，后续跌破不再触发"
    assert counts.close_through >= 1


def test_same_bar_piercing_both_sides_is_ambiguous() -> None:
    highs = list(_HIGHS)
    lows = list(_LOWS)
    highs[14] = 112.0
    lows[14] = 88.0

    events, counts = _events(_frame(highs=highs, lows=lows), _atr())

    assert events == ()
    assert counts.ambiguous == 2, "同一根同时首次刺破多空两个池，两个都丢弃"


def test_target_pool_is_ignored_when_already_broken() -> None:
    highs = list(_HIGHS)
    highs[13] = 115.0

    events, counts = _events(_frame(highs=highs), _atr())

    assert events == ()
    assert counts.no_target_pool == 1, "110 的池在触发前已被突破，不能再当目标"


def test_risk_cap_rejects_wide_wick() -> None:
    lows = list(_LOWS)
    lows[14] = 80.0

    events, counts = _events(_frame(lows=lows), _atr(value=1.0))

    assert events == ()
    assert counts.risk_cap == 1, "risk = 15 ATR 超过 5 ATR 上限"


def test_min_reward_risk_rejects_event() -> None:
    lows = list(_LOWS)
    lows[14] = 85.0

    events, counts = _events(_frame(lows=lows), _atr(value=2.5))

    assert events == ()
    assert counts.rr_below_min == 1, "风险扩大后 rr < 1.5，不得进入事件"


def test_control_pairs_the_same_swing() -> None:
    events, counts = _events(_frame(), _atr(value=8.0))

    assert len(events) == 1
    event = events[0]
    assert event.control is not None, "ATR=8 时 index=13 的浅回踩应成为对照"
    control = event.control
    assert control.role is EventRole.CONTROL
    assert control.pair_id == event.sweep.pair_id == "BTCUSDT:1h:10"
    assert control.trigger_index == 13
    assert control.entry_price == 96.0
    assert control.stop_price == pytest.approx(93.0), "对照用同一止损公式"
    assert control.direction == event.sweep.direction
    assert counts.no_control == 0


def test_missing_control_is_counted() -> None:
    _, counts = _events(_frame(), _atr(value=4.0))

    assert counts.no_control == 1, "ATR=4 时回踩超出 touch 带，不配对"


def test_fixed_target_rules() -> None:
    for rule, multiple in ((TargetRule.FIXED_2R, 2.0), (TargetRule.FIXED_3R, 3.0)):
        events, _ = _events(
            _frame(), _atr(), replace(DEFAULT_LIQUIDITY_SWEEP_SPEC, target_rule=rule)
        )

        assert len(events) == 1
        sweep = events[0].sweep
        assert sweep.target_swing_index is None
        assert sweep.target_price == pytest.approx(95.0 + multiple * 8.0)
        assert sweep.rr == pytest.approx(multiple)


def test_future_bars_do_not_change_earlier_events() -> None:
    base, _ = _events(_frame(), _atr())

    highs = _HIGHS + [130, 120, 110]
    lows = _LOWS + [70, 80, 90]
    closes = _CLOSES + [100, 100, 100]
    extended, _ = _events(_frame(highs=highs, lows=lows, closes=closes), _atr(21))

    settled = tuple(event for event in extended if event.sweep.trigger_index <= 14)
    assert settled == base, "追加未来 K 线不得改变已触发的事件"


def test_atr_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="atr"):
        _events(_frame(), _atr(10))


def test_empty_frame_returns_empty() -> None:
    events, counts = detect_sweep_events(
        _frame([], [], []), np.array([], dtype=np.float64),
        symbol="BTCUSDT", interval="1h",
    )

    assert events == ()
    assert counts.candidates == 0


def test_spec_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="version"):
        LiquiditySweepSpec(version="")
    with pytest.raises(ValueError, match="stop_buffer_atr"):
        LiquiditySweepSpec(stop_buffer_atr=-0.1)
    with pytest.raises(ValueError, match="max_risk_atr"):
        LiquiditySweepSpec(min_risk_atr=2.0, max_risk_atr=1.0)
    with pytest.raises(ValueError, match="min_rr"):
        LiquiditySweepSpec(min_rr=0.0)
    with pytest.raises(ValueError, match="max_hold_bars"):
        LiquiditySweepSpec(max_hold_bars=0)
