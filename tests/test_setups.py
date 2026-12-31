"""L4.5b setup 触发规则测试：S1 趋势回撤 / S2 区间反转 / S3 区间突破。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.setups import (
    SetupId,
    detect_setups,
)
from chart_pattern_recognition.analysis.snapshot import (
    StructureState,
    pivot_facts_at,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _frame(close: Sequence[float]) -> pd.DataFrame:
    values = np.asarray(close, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(values.size, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
        }
    )


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(index, None, price, kind, True, confirm)


def _detect(
    close: Sequence[float],
    pivots: list[ZigzagPivot],
    *,
    as_of: int,
    atr: float | None = 2.0,
    ema: float | None = 100.0,
):
    n = len(close)
    atr_values = (
        np.full(n, np.nan, dtype=np.float64)
        if atr is None
        else np.full(n, atr, dtype=np.float64)
    )
    ema_values = (
        np.full(n, np.nan, dtype=np.float64)
        if ema is None
        else np.full(n, ema, dtype=np.float64)
    )
    return detect_setups(
        _frame(close),
        pivots,
        atr_values,
        ema_values,
        as_of_index=as_of,
    )


def test_trend_pullback_long() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 100.0, PivotKind.LOW, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert [trigger.setup_id for trigger in triggers] == [
        SetupId.TREND_PULLBACK
    ]
    trigger = triggers[0]
    assert trigger.direction == 1
    assert trigger.trigger_index == 9
    assert trigger.trigger_price == 108.0
    assert trigger.state is StructureState.UPTREND


def test_trend_pullback_short() -> None:
    close = [100, 110, 100, 100, 105, 100, 100, 90, 100, 92]
    pivots = [
        _pivot(1, 110.0, PivotKind.HIGH, 2),
        _pivot(3, 100.0, PivotKind.LOW, 4),
        _pivot(5, 105.0, PivotKind.HIGH, 6),
        _pivot(7, 90.0, PivotKind.LOW, 7),
        _pivot(8, 100.0, PivotKind.HIGH, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert [trigger.setup_id for trigger in triggers] == [
        SetupId.TREND_PULLBACK
    ]
    assert triggers[0].direction == -1
    assert triggers[0].state is StructureState.DOWNTREND


def test_range_reversal_long_at_support() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 92]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 90.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 90.0, PivotKind.LOW, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert [trigger.setup_id for trigger in triggers] == [
        SetupId.RANGE_REVERSAL
    ]
    trigger = triggers[0]
    assert trigger.direction == 1
    assert trigger.state is StructureState.RANGE
    assert trigger.range is not None
    assert trigger.range.low == 90.0
    assert trigger.range.high == 110.0


def test_range_reversal_long_rejected_when_confirmed_low_breaks_prior_low() -> None:
    """最新折点 LL 说明支撑已被跌破，不能把它当成新的区间下沿做多。"""
    close = [100, 90, 100, 100, 95, 100, 100, 112, 100, 87]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 110.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 112.0, PivotKind.HIGH, 7),
        _pivot(8, 85.0, PivotKind.LOW, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert SetupId.RANGE_REVERSAL not in {
        trigger.setup_id for trigger in triggers
    }, "最新低点已跌破前低（LL），不应触发区间反转做多"


def test_range_reversal_short_rejected_when_confirmed_high_breaks_prior_high() -> None:
    """最新折点 HH 说明阻力已被涨破，不能把它当成新的区间上沿做空。"""
    close = [100, 110, 100, 100, 105, 100, 100, 88, 100, 113]
    pivots = [
        _pivot(1, 110.0, PivotKind.HIGH, 2),
        _pivot(3, 90.0, PivotKind.LOW, 4),
        _pivot(5, 105.0, PivotKind.HIGH, 6),
        _pivot(7, 88.0, PivotKind.LOW, 7),
        _pivot(8, 115.0, PivotKind.HIGH, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert SetupId.RANGE_REVERSAL not in {
        trigger.setup_id for trigger in triggers
    }, "最新高点已涨破前高（HH），不应触发区间反转做空"


def test_range_reversal_long_allows_higher_low_at_support() -> None:
    """前低未被跌破（HL）且仍贴近下沿时，区间反转做多保持有效。"""
    close = [100, 110, 100, 100, 105, 100, 100, 90, 92]
    pivots = [
        _pivot(1, 110.0, PivotKind.HIGH, 2),
        _pivot(3, 90.0, PivotKind.LOW, 4),
        _pivot(5, 108.0, PivotKind.HIGH, 6),
        _pivot(7, 91.0, PivotKind.LOW, 8),
    ]

    triggers = _detect(close, pivots, as_of=8, atr=4.0)

    assert [trigger.setup_id for trigger in triggers] == [
        SetupId.RANGE_REVERSAL
    ]
    trigger = triggers[0]
    assert trigger.direction == 1
    assert trigger.state is StructureState.RANGE
    assert trigger.range is not None
    assert trigger.range.low == 90.0


def test_range_breakout_long_above_resistance() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 112]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 90.0, PivotKind.LOW, 9),
    ]

    triggers = _detect(close, pivots, as_of=9)

    assert [trigger.setup_id for trigger in triggers] == [
        SetupId.RANGE_BREAKOUT
    ]
    assert triggers[0].direction == 1
    assert triggers[0].range is not None
    assert triggers[0].range.high == 110.0


def test_s2_and_s3_are_mutually_exclusive() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 92]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 90.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 90.0, PivotKind.LOW, 9),
    ]

    inside = _detect(close, pivots, as_of=9)
    outside = _detect([*close[:-1], 112], pivots, as_of=9)

    assert SetupId.RANGE_REVERSAL in {trigger.setup_id for trigger in inside}
    assert SetupId.RANGE_BREAKOUT not in {trigger.setup_id for trigger in inside}
    assert SetupId.RANGE_BREAKOUT in {trigger.setup_id for trigger in outside}
    assert SetupId.RANGE_REVERSAL not in {trigger.setup_id for trigger in outside}


def test_missing_atr_or_ema_does_not_trigger() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 100.0, PivotKind.LOW, 9),
    ]

    assert _detect(close, pivots, as_of=9, atr=None) == []
    assert _detect(close, pivots, as_of=9, ema=None) == []


def test_future_pivots_are_not_visible() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 7),
        _pivot(8, 100.0, PivotKind.LOW, 9),
    ]

    assert _detect(close, pivots, as_of=8) == []


def test_supplied_facts_match_recomputed_facts() -> None:
    close = [100, 90, 100, 100, 95, 100, 100, 110, 100, 108, 111, 112]
    pivots = [
        _pivot(1, 90.0, PivotKind.LOW, 2),
        _pivot(3, 100.0, PivotKind.HIGH, 4),
        _pivot(5, 95.0, PivotKind.LOW, 6),
        _pivot(7, 110.0, PivotKind.HIGH, 8),
        _pivot(9, 100.0, PivotKind.LOW, 10),
    ]
    frame = _frame(close)
    atr = np.full(len(close), 2.0, dtype=np.float64)
    ema = np.full(len(close), 100.0, dtype=np.float64)
    facts = pivot_facts_at(
        pivots,
        frame,
        atr,
        as_of_index=10,
        epsilon_atr=0.1,
    )

    default = detect_setups(
        frame, pivots, atr, ema, as_of_index=10
    )
    supplied = detect_setups(
        frame, pivots, atr, ema, as_of_index=10, facts=facts
    )

    assert supplied == default

