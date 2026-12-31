"""撮合引擎的同方向并发持仓上限（`SignalFrame.max_per_direction`）。

规则：`0` 表示不限；仅作用于 `INDEPENDENT`。`max_concurrent` 限制总持仓笔数，
`max_per_direction` 限制同一方向（多/空分别计数）的同时持仓笔数，两者可同时生效；
`INDEPENDENT` 允许持有一个多单和一个空单同时在场。屏障先于入场处理，当根释放的
名额可在同一根收盘被新入场使用。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    FrameEnd,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_NO_COST = CostModel(fee=0.0, slippage=0.0)


def _frame(
    closes: list[float],
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> pd.DataFrame:
    close = np.array(closes, dtype=np.float64)
    high = np.array(highs if highs is not None else close + 1.0, dtype=np.float64)
    low = np.array(lows if lows is not None else close - 1.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(len(close), dtype=np.int64) * 300,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


def _signals(
    n: int,
    *,
    entry_long: list[int] | None = None,
    entry_short: list[int] | None = None,
    stops: dict[int, float] | None = None,
    max_concurrent: int = 0,
    max_per_direction: int = 0,
) -> SignalFrame:
    zeros = np.zeros(n, dtype=np.bool_)
    long_in = zeros.copy()
    short_in = zeros.copy()
    for index in entry_long or []:
        long_in[index] = True
    for index in entry_short or []:
        short_in[index] = True

    empty = Barriers.empty(n)
    stop = empty.stop.copy()
    for index, value in (stops or {}).items():
        stop[index] = value
    return SignalFrame(
        entry_long=long_in,
        entry_short=short_in,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        barriers=Barriers(
            stop=stop,
            target=empty.target,
            deadline=empty.deadline,
        ),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
        max_concurrent=max_concurrent,
        max_per_direction=max_per_direction,
    )


def test_max_per_direction_caps_same_direction_positions() -> None:
    frame = _frame([100.0] * 7)
    signals = _signals(
        len(frame),
        entry_long=[1, 2, 3],
        stops={1: 90.0, 2: 90.0, 3: 90.0},
        max_concurrent=2,
        max_per_direction=1,
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert [position.entry_index for position in outcome.open_positions] == [1], (
        "同方向最多 1 笔：第 2、3 个多头信号应被忽略"
    )
    assert outcome.trades == ()


def test_long_and_short_can_coexist() -> None:
    frame = _frame([100.0] * 6)
    signals = _signals(
        len(frame),
        entry_long=[1],
        entry_short=[2],
        stops={1: 90.0, 2: 110.0},
        max_concurrent=2,
        max_per_direction=1,
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert [
        (position.entry_index, position.direction)
        for position in outcome.open_positions
    ] == [(1, 1), (2, -1)], "应允许同时持有 1 个多单和 1 个空单"


def test_per_direction_slot_reopens_after_stop_exit() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 100.0, 95.0, 95.0],
        highs=[101.0, 101.0, 101.0, 96.0, 96.0],
        lows=[99.0, 99.0, 99.0, 94.0, 94.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1, 2, 4],
        stops={1: 95.0, 2: 95.0, 4: 90.0},
        max_concurrent=2,
        max_per_direction=1,
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    assert outcome.trades[0].entry_index == 1
    assert outcome.trades[0].exit_kind.value == "stop"
    assert [position.entry_index for position in outcome.open_positions] == [4], (
        "止损释放同方向名额后，下一根收盘应允许新入场"
    )


def test_total_cap_still_applies_with_per_direction_cap() -> None:
    frame = _frame([100.0] * 7)
    signals = _signals(
        len(frame),
        entry_long=[1, 3],
        entry_short=[2, 4],
        stops={1: 90.0, 2: 110.0, 3: 90.0, 4: 110.0},
        max_concurrent=2,
        max_per_direction=1,
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert [
        (position.entry_index, position.direction)
        for position in outcome.open_positions
    ] == [(1, 1), (2, -1)], "第 3 根多头被同向上限拒绝，第 4 根空头被同向上限拒绝"


def test_zero_max_per_direction_means_unlimited() -> None:
    frame = _frame([100.0] * 6)
    signals = _signals(
        len(frame),
        entry_long=[1, 2, 3, 4],
        stops={1: 90.0, 2: 90.0, 3: 90.0, 4: 90.0},
        max_concurrent=0,
        max_per_direction=0,
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.open_positions) == 4


def test_negative_max_per_direction_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_per_direction"):
        _signals(3, max_per_direction=-1)


def test_pyramid_rejects_max_per_direction() -> None:
    with pytest.raises(ValueError, match="max_per_direction"):
        SignalFrame(
            entry_long=np.zeros(3, dtype=np.bool_),
            entry_short=np.zeros(3, dtype=np.bool_),
            exit_long=np.zeros(3, dtype=np.bool_),
            exit_short=np.zeros(3, dtype=np.bool_),
            position=PositionPolicy.INDEPENDENT,
            pyramid=PyramidPlan(first_notional=10.0, add_notional=10.0, max_layers=1),
            max_per_direction=1,
        )
