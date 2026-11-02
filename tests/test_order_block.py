"""订单块测试：位移腿、最后反向 K 线、回踩、作废与对照。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockSide,
    OrderBlockSpec,
    detect_order_block_events,
)
from chart_pattern_recognition.analysis.pools import TargetRule

_HIGHS: list[float] = [10, 9, 8, 9, 10, 11, 14, 12, 11, 10, 11, 10, 9, 10, 15, 13, 12, 11, 10, 9]
_LOWS: list[float] = [9, 8, 5, 8, 9, 10, 13, 11, 10, 9, 8, 8.5, 8.6, 9, 10, 9, 8, 9, 8, 7]
_OPENS: list[float] = [
    9.6, 8.5, 5.5, 8.5, 9.5, 10.5, 13.5, 11.5, 10.5, 9.5, 9.4, 9.8, 8.8, 9.2, 14.0, 10.2, 10.4, 10.2, 9.8, 8.8,
]
_CLOSES: list[float] = [
    9.5, 8.4, 5.4, 8.4, 9.4, 10.4, 13.4, 11.4, 10.4, 9.4, 9.8, 9.0, 9.2, 9.5, 14.5, 10.5, 10.0, 10.5, 9.6, 8.6,
]


def _frame(
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    opens: Sequence[float] | None = None,
    closes: Sequence[float] | None = None,
) -> pd.DataFrame:
    high = list(highs if highs is not None else _HIGHS)
    low = list(lows if lows is not None else _LOWS)
    open_ = list(opens if opens is not None else _OPENS)
    close = list(closes if closes is not None else _CLOSES)
    return pd.DataFrame(
        {
            "time": np.arange(len(high), dtype=np.int64) * 3600,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.ones(len(high), dtype=np.float64),
        }
    )


def _atr(n: int = 20, value: float = 4.0) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


def _events(
    frame: pd.DataFrame,
    atr: np.ndarray,
    spec: OrderBlockSpec = DEFAULT_ORDER_BLOCK_SPEC,
):
    return detect_order_block_events(
        frame, atr, symbol="BTCUSDT", interval="1h", spec=spec
    )


def _fixed() -> OrderBlockSpec:
    return replace(DEFAULT_ORDER_BLOCK_SPEC, target_rule=TargetRule.FIXED_2R)


def test_finds_bullish_order_block_retest() -> None:
    events, counts = _events(_frame(), _atr(), _fixed())

    assert len(events) == 1, f"应只有一笔订单块回踩，实际 {len(events)}"
    block = events[0].block
    assert block.side is OrderBlockSide.BULLISH
    assert block.direction == 1
    assert (block.swing_index, block.prior_swing_index) == (10, 6)
    assert block.break_index == 14
    assert block.ob_index == 11, "取 [10,14) 内最后一根阴线"
    assert (block.zone_low, block.zone_high) == (8.5, 10.0)
    assert block.trigger_index == 15
    assert block.entry_price == pytest.approx(10.5)
    assert block.stop_price == pytest.approx(7.5), "止损在区间下沿外侧 0.25 ATR"
    assert block.risk == pytest.approx(3.0)
    assert block.risk_atr == pytest.approx(0.75)
    assert block.target_price == pytest.approx(16.5), "固定 2R"
    assert counts.candidates > 0


def test_control_uses_last_same_colour_candle() -> None:
    events, counts = _events(_frame(), _atr(), _fixed())

    control = events[0].control
    assert control is not None, "同腿存在阳线，应该配对"
    assert control.role.value == "control"
    assert control.pair_id == events[0].block.pair_id
    assert control.ob_index == 13, "最后一根阳线"
    assert (control.zone_low, control.zone_high) == (9.0, 10.0)
    assert control.stop_price == pytest.approx(8.0)
    assert counts.no_control == 0


def test_close_below_zone_invalidates_before_retest() -> None:
    closes = list(_CLOSES)
    closes[15] = 8.0
    lows = list(_LOWS)
    lows[15] = 7.6

    events, counts = _events(_frame(lows=lows, closes=closes), _atr(), _fixed())

    assert events == ()
    assert counts.invalidated == 1


def test_expires_when_no_retest_within_window() -> None:
    lows = list(_LOWS)
    for index in range(15, 20):
        lows[index] = 11.0
    closes = list(_CLOSES)
    for index in range(15, 20):
        closes[index] = 12.0

    events, counts = _events(_frame(lows=lows, closes=closes), _atr(), _fixed())

    assert events == ()
    assert counts.expired == 1


def test_no_opposite_candle_means_no_block() -> None:
    opens = list(_OPENS)
    closes = list(_CLOSES)
    for index in range(10, 14):
        opens[index], closes[index] = 8.5, 9.0

    events, counts = _events(_frame(opens=opens, closes=closes), _atr(), _fixed())

    assert events == ()
    assert counts.no_ob >= 1


def test_short_leg_is_rejected() -> None:
    spec = replace(_fixed(), min_leg_atr=5.0)

    events, counts = _events(_frame(), _atr(), spec)

    assert events == ()
    assert counts.short_leg >= 1


def test_no_structure_break_means_no_block() -> None:
    closes = list(_CLOSES)
    closes[14] = 13.5

    events, counts = _events(_frame(closes=closes), _atr(), _fixed())

    assert events == ()
    assert counts.no_break >= 1


def test_future_bars_do_not_change_earlier_event() -> None:
    base, _ = _events(_frame(), _atr(), _fixed())

    highs = _HIGHS + [20, 21, 22]
    lows = _LOWS + [5, 5, 5]
    opens = _OPENS + [10, 10, 10]
    closes = _CLOSES + [15, 16, 17]
    extended, _ = _events(_frame(highs, lows, opens, closes), _atr(23), _fixed())

    settled = tuple(event for event in extended if event.block.trigger_index <= 15)
    assert settled == base, "追加未来 K 线不得改变已触发的事件"


def test_bearish_mirror() -> None:
    frame = _frame(
        [100 - value for value in _LOWS],
        [100 - value for value in _HIGHS],
        [100 - value for value in _OPENS],
        [100 - value for value in _CLOSES],
    )

    events, _ = _events(frame, _atr(), _fixed())

    assert len(events) == 1
    block = events[0].block
    assert block.side is OrderBlockSide.BEARISH
    assert block.direction == -1
    assert (block.zone_low, block.zone_high) == (90.0, 91.5)
    assert block.entry_price == pytest.approx(89.5)
    assert block.stop_price == pytest.approx(92.5), "空头止损在区间上沿外侧"
    assert block.target_price == pytest.approx(83.5)


def test_empty_and_mismatched_input() -> None:
    events, counts = detect_order_block_events(
        _frame([], [], [], []),
        np.array([], dtype=np.float64),
        symbol="BTCUSDT",
        interval="1h",
    )

    assert events == ()
    assert counts.candidates == 0

    with pytest.raises(ValueError, match="atr"):
        _events(_frame(), _atr(10))


def test_spec_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="version"):
        OrderBlockSpec(version="")
    with pytest.raises(ValueError, match="min_leg_atr"):
        OrderBlockSpec(min_leg_atr=0.0)
    with pytest.raises(ValueError, match="max_retest_bars"):
        OrderBlockSpec(max_retest_bars=0)
    with pytest.raises(ValueError, match="max_risk_atr"):
        OrderBlockSpec(min_risk_atr=2.0, max_risk_atr=1.0)


def test_detection_is_deterministic() -> None:
    first, _ = _events(_frame(), _atr(), _fixed())
    second, _ = _events(_frame(), _atr(), _fixed())

    assert first == second
