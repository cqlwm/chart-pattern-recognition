"""撮合引擎的结构追踪止损与退出冷却语义。

结构追踪（`Barriers.trail_stop`）：第 i 根收盘可知的结构止损，只从第 i+1 根起
生效；只收紧、不放松。这与 `TrailingStop` 的 R 追踪可以叠加。

退出冷却（`SignalFrame.cooldown_bars`）：某方向平仓后 N 根内忽略该方向的新入场；
按方向独立计数。冷却必须发生在反向平仓之前，否则被挡住的入场仍会平掉旧仓。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
    TrailingStop,
)
from chart_pattern_recognition.strategy.engine import run_backtest

_NO_COST = CostModel(fee=0.0, slippage=0.0)
_SPOT = Instrument(Market.SPOT, "BTCUSDT")


def _frame(closes: list[float], highs: list[float], lows: list[float]) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.full(n, 10.0),
        }
    )


def _signals(
    length: int,
    *,
    entry_long: list[int] | None = None,
    entry_short: list[int] | None = None,
    stops: dict[int, float] | None = None,
    trail_stop: list[float] | None = None,
    cooldown_bars: int = 0,
    position: PositionPolicy = PositionPolicy.INDEPENDENT,
    frame_end: FrameEnd = FrameEnd.DROP,
    trail: TrailingStop | None = None,
) -> SignalFrame:
    zeros = np.zeros(length, dtype=np.bool_)
    long_in = zeros.copy()
    short_in = zeros.copy()
    for index in entry_long or []:
        long_in[index] = True
    for index in entry_short or []:
        short_in[index] = True

    empty = Barriers.empty(length)
    stop = empty.stop.copy()
    for index, value in (stops or {}).items():
        stop[index] = value
    trail_array = np.full(length, np.nan, dtype=np.float64)
    if trail_stop is not None:
        trail_array = np.asarray(trail_stop, dtype=np.float64)
    return SignalFrame(
        entry_long=long_in,
        entry_short=short_in,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        barriers=Barriers(
            stop=stop,
            target=empty.target,
            deadline=empty.deadline,
            trail=trail,
            trail_stop=trail_array if trail_stop is not None else None,
        ),
        position=position,
        frame_end=frame_end,
        cooldown_bars=cooldown_bars,
    )


# ---------------------------------------------------------------------------
# 结构追踪
# ---------------------------------------------------------------------------


def test_structural_trail_lifts_stop_from_next_bar() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 103.0, 101.0, 101.0],
        highs=[100.0, 100.0, 104.0, 102.0, 101.0],
        lows=[100.0, 100.0, 99.0, 100.5, 100.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 95.0},
        trail_stop=[np.nan, 95.0, 101.0, np.nan, np.nan],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_index == 3, "第 2 根收盘抬到 101，第 3 根 low 100.5 触发"
    assert trade.exit_price == pytest.approx(101.0)
    assert trade.r_gross == pytest.approx(0.2)


def test_structural_trail_is_not_used_on_its_own_bar() -> None:
    """第 3 根收盘才可知的 102，必须从第 4 根起生效。"""
    frame = _frame(
        closes=[100.0, 100.0, 103.0, 103.0, 100.0],
        highs=[100.0, 100.0, 104.0, 104.0, 101.0],
        lows=[100.0, 100.0, 99.0, 100.5, 100.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 95.0},
        trail_stop=[np.nan, 95.0, np.nan, 102.0, np.nan],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1
    assert trades[0].exit_index == 4, "第 3 根不能用自己的结构止损"
    assert trades[0].exit_price == pytest.approx(102.0)


def test_structural_trail_only_tightens() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 100.0, 100.0, 100.0],
        highs=[100.0, 100.0, 101.0, 101.0, 101.0],
        lows=[100.0, 100.0, 99.0, 96.0, 94.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 95.0},
        trail_stop=[np.nan, 95.0, 90.0, np.nan, np.nan],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1
    assert trades[0].exit_price == pytest.approx(95.0), "结构止损低于原止损时不能放松"


def test_structural_trail_short_mirror() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 97.0, 99.0, 99.0],
        highs=[100.0, 100.0, 101.0, 100.0, 99.0],
        lows=[100.0, 100.0, 96.0, 98.0, 98.0],
    )
    signals = _signals(
        len(frame),
        entry_short=[1],
        stops={1: 105.0},
        trail_stop=[np.nan, 105.0, 99.0, np.nan, np.nan],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1
    assert trades[0].exit_index == 3
    assert trades[0].exit_price == pytest.approx(99.0)
    assert trades[0].r_gross == pytest.approx(0.2)


def test_structural_trail_can_stack_with_r_trailing() -> None:
    """结构止损与 R 追踪同时存在时，两者都只能收紧。"""
    frame = _frame(
        closes=[100.0, 100.0, 105.0, 106.0, 104.0],
        highs=[100.0, 100.0, 112.0, 110.0, 105.0],
        lows=[100.0, 100.0, 101.0, 104.0, 103.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 95.0},
        trail_stop=[np.nan, 95.0, 102.0, np.nan, np.nan],
        trail=TrailingStop(breakeven_r=1.0, trail_r=1.0),
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1
    assert trades[0].exit_price == pytest.approx(107.0), "R 追踪 112−5 高于结构 102"


def test_trail_stop_length_must_match() -> None:
    with pytest.raises(ValueError, match="trail_stop"):
        Barriers(
            stop=np.zeros(3, dtype=np.float64),
            target=np.zeros(3, dtype=np.float64),
            deadline=np.full(3, -1, dtype=np.int64),
            trail_stop=np.zeros(2, dtype=np.float64),
        )


# ---------------------------------------------------------------------------
# 退出冷却
# ---------------------------------------------------------------------------


def _cooldown_frame() -> pd.DataFrame:
    closes = [100.0, 100.0, 94.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    highs = [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    lows = [100.0, 100.0, 94.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    return _frame(closes, highs, lows)


def test_cooldown_blocks_reentry_until_window_expires() -> None:
    frame = _cooldown_frame()
    signals = _signals(
        len(frame),
        entry_long=[1, 5, 6],
        stops={1: 95.0, 5: 95.0, 6: 95.0},
        cooldown_bars=4,
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 2, "第 5 根仍在冷却内，第 6 根才允许"
    assert trades[0].exit_index == 2
    assert trades[1].entry_index == 6


def test_zero_cooldown_allows_immediate_reentry() -> None:
    frame = _cooldown_frame()
    signals = _signals(
        len(frame),
        entry_long=[1, 3],
        stops={1: 95.0, 3: 95.0},
        cooldown_bars=0,
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 2
    assert trades[1].entry_index == 3


def test_cooldown_is_counted_per_direction() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 94.0, 100.0, 100.0, 100.0],
        highs=[100.0, 100.0, 100.0, 101.0, 101.0, 101.0],
        lows=[100.0, 100.0, 94.0, 99.0, 99.0, 99.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        entry_short=[3],
        stops={1: 95.0, 3: 105.0},
        cooldown_bars=4,
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 2, "多单冷却不应挡住空单"
    assert trades[1].direction == -1
    assert trades[1].entry_index == 3


def test_cooldown_applies_after_signal_exit() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 100.0, 100.0, 100.0],
        highs=[100.0, 100.0, 100.0, 100.0, 100.0],
        lows=[100.0, 100.0, 100.0, 100.0, 100.0],
    )
    zeros = np.zeros(len(frame), dtype=np.bool_)
    stop = np.full(len(frame), np.nan, dtype=np.float64)
    stop[[1, 4]] = 95.0
    entry = zeros.copy()
    entry[[1, 4]] = True
    exit_long = zeros.copy()
    exit_long[2] = True
    signals = SignalFrame(
        entry_long=entry,
        entry_short=zeros.copy(),
        exit_long=exit_long,
        exit_short=zeros.copy(),
        barriers=Barriers(
            stop=stop,
            target=np.full(len(frame), np.nan, dtype=np.float64),
            deadline=np.full(len(frame), -1, dtype=np.int64),
        ),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
        cooldown_bars=4,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades

    assert len(trades) == 1, "信号平仓后第 2+4=6 根前不能重入，第 4 根应被挡"
    assert trades[0].exit_kind is ExitKind.SIGNAL


@pytest.mark.parametrize("cooldown", [-1, -5])
def test_negative_cooldown_is_rejected(cooldown: int) -> None:
    with pytest.raises(ValueError, match="cooldown_bars"):
        _signals(3, cooldown_bars=cooldown)
