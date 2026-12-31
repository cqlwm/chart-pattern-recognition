"""撮合引擎的移动止损（`TrailingStop`）语义。

规则：浮盈达到 `breakeven_r` 倍 R 时把止损移到入场价；`trail_r` 非空时再按
「最有利价 − trail_r × R」追踪。R 始终以**入场时的止损**为基准，不随移动后的止损变化。
移动用上一根的最高/最低判定，当根生效——与屏障检查同根不引入未来信息。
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


def _frame(
    closes: list[float], highs: list[float], lows: list[float]
) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 300,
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
    return SignalFrame(
        entry_long=long_in,
        entry_short=short_in,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        barriers=Barriers(stop=stop, target=empty.target, deadline=empty.deadline, trail=trail),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
    )


# ---------------------------------------------------------------------------
# 保本移动
# ---------------------------------------------------------------------------


def test_breakeven_moves_stop_to_entry_after_one_r() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 102.0, 101.0, 99.0],
        highs=[100.5, 100.5, 106.5, 102.0, 99.5],
        lows=[99.5, 99.5, 101.5, 100.0, 98.5],
    )
    signals = _signals(
        len(frame), entry_long=[1], stops={1: 95.0}, trail=TrailingStop(breakeven_r=1.0)
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_index == 3, "高点到 1.3R 后，下一根回落到入场价即止损"
    assert trade.exit_price == pytest.approx(100.0), "止损已被移到入场价"
    assert trade.r_gross == pytest.approx(0.0)


def test_activation_at_exact_one_r_boundary() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 105.0, 101.0, 100.0],
        highs=[100.5, 100.5, 105.0, 102.0, 100.5],
        lows=[99.5, 99.5, 101.5, 100.0, 99.5],
    )
    signals = _signals(
        len(frame), entry_long=[1], stops={1: 95.0}, trail=TrailingStop(breakeven_r=1.0)
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_price == pytest.approx(100.0), "恰好 1.0R 也要触发保本"


def test_stop_is_not_moved_before_one_r() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 103.0, 103.0, 94.0],
        highs=[100.5, 100.5, 104.0, 104.0, 104.0],
        lows=[99.5, 99.5, 101.5, 101.5, 94.0],
    )
    signals = _signals(
        len(frame), entry_long=[1], stops={1: 95.0}, trail=TrailingStop(breakeven_r=1.0)
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_price == pytest.approx(95.0), "0.8R 未激活，止损仍在原始位置"
    assert trade.r_gross == pytest.approx(-1.0)


def test_trailing_follows_best_price_after_activation() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 105.0, 109.0, 107.0],
        highs=[100.5, 100.5, 112.0, 110.0, 108.0],
        lows=[99.5, 99.5, 101.0, 108.0, 106.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 95.0},
        trail=TrailingStop(breakeven_r=1.0, trail_r=1.0),
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(107.0), "止损 = 最高价 112 − 1R（5）"
    assert trade.r_gross == pytest.approx(1.4)


def test_short_breakeven_mirror() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 95.0, 100.0, 101.0],
        highs=[100.5, 100.5, 101.0, 101.0, 102.0],
        lows=[99.5, 99.5, 93.0, 99.5, 98.0],
    )
    signals = _signals(
        len(frame), entry_short=[1], stops={1: 105.0}, trail=TrailingStop(breakeven_r=1.0)
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_index == 3
    assert trade.exit_price == pytest.approx(100.0), "空头止损被移到入场价"
    assert trade.r_gross == pytest.approx(0.0)


def test_without_trail_stop_stays_at_initial_level() -> None:
    frame = _frame(
        closes=[100.0, 100.0, 102.0, 101.0, 99.0, 95.0],
        highs=[100.5, 100.5, 106.5, 102.0, 99.5, 99.0],
        lows=[99.5, 99.5, 101.5, 100.0, 98.5, 94.0],
    )
    signals = _signals(len(frame), entry_long=[1], stops={1: 95.0}, trail=None)

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.exit_price == pytest.approx(95.0), "没有 trail 时止损不动"
    assert trade.r_gross == pytest.approx(-1.0)


def test_r_multiple_is_measured_against_entry_stop() -> None:
    """止损移动后 R 的分母仍是入场止损，否则保本出场会把风险算成 0。"""
    frame = _frame(
        closes=[100.0, 100.0, 105.0, 115.0, 112.0],
        highs=[100.5, 100.5, 106.0, 121.0, 113.0],
        lows=[99.5, 99.5, 101.5, 113.0, 110.0],
    )
    signals = _signals(
        len(frame),
        entry_long=[1],
        stops={1: 90.0},
        trail=TrailingStop(breakeven_r=1.0, trail_r=1.0),
    )

    trade = run_backtest(frame, signals, _SPOT, cost=_NO_COST).trades[0]

    assert trade.risk == pytest.approx(10.0), "R 分母固定为 100 − 90"
    assert trade.exit_price == pytest.approx(111.0), "止损 = 最高价 121 − 1R（10）"
    assert trade.r_gross == pytest.approx(1.1)


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("breakeven_r", [0.0, -1.0])
def test_non_positive_breakeven_r_is_rejected(breakeven_r: float) -> None:
    with pytest.raises(ValueError, match="breakeven_r"):
        TrailingStop(breakeven_r=breakeven_r)


@pytest.mark.parametrize("trail_r", [0.0, -0.5])
def test_non_positive_trail_r_is_rejected(trail_r: float) -> None:
    with pytest.raises(ValueError, match="trail_r"):
        TrailingStop(breakeven_r=1.0, trail_r=trail_r)
