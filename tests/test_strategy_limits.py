from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    ExitKind,
    LimitFills,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest

_SPOT = Instrument(Market.SPOT, "BTCUSDT")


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


def _limits(
    *,
    long: list[bool] | None = None,
    short: list[bool] | None = None,
    long_price: list[float] | None = None,
    short_price: list[float] | None = None,
) -> LimitFills:
    n = len(long or short or long_price or short_price or [])
    nan = [float("nan")] * n
    return LimitFills(
        long=np.array(long or [False] * n, dtype=np.bool_),
        short=np.array(short or [False] * n, dtype=np.bool_),
        long_price=np.array(long_price if long_price is not None else nan, dtype=np.float64),
        short_price=np.array(short_price if short_price is not None else nan, dtype=np.float64),
    )


def _signals(
    *,
    n: int,
    entry_long: list[bool] | None = None,
    entry_short: list[bool] | None = None,
    exit_long: list[bool] | None = None,
    exit_short: list[bool] | None = None,
    limits: LimitFills | None = None,
    barriers: Barriers | None = None,
) -> SignalFrame:
    def mask(values: list[bool] | None) -> np.ndarray:
        return np.array(values if values is not None else [False] * n, dtype=np.bool_)

    return SignalFrame(
        entry_long=mask(entry_long),
        entry_short=mask(entry_short),
        exit_long=mask(exit_long),
        exit_short=mask(exit_short),
        limits=limits,
        barriers=barriers,
    )


def test_long_limit_fills_at_limit_on_touch_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0, 100.0, 100.0], lows=[99.0, 99.0, 94.0, 99.0, 99.0])
    signals = _signals(
        n=5,
        exit_long=[False, False, False, False, True],
        limits=_limits(long=[False, False, True, False, False], long_price=[0, 0, 95.0, 0, 0]),
    )

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert len(trades) == 1
    trade = trades[0]
    assert (trade.direction, trade.entry_index, trade.exit_index) == (1, 2, 4)
    assert trade.entry_price == pytest.approx(95.0), "限价成交必须用限价，不是收盘价"
    assert trade.exit_price == pytest.approx(100.0)


def test_short_limit_fills_at_limit_on_touch_bar() -> None:
    frame = _frame([100.0, 100.0, 100.0, 95.0], highs=[101.0, 101.0, 106.0, 101.0])
    signals = _signals(
        n=4,
        exit_short=[False, False, False, True],
        limits=_limits(short=[False, False, True, False], short_price=[0, 0, 105.0, 0]),
    )

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert len(trades) == 1
    assert (trades[0].direction, trades[0].entry_index) == (-1, 2)
    assert trades[0].entry_price == pytest.approx(105.0)


def test_target_is_not_checked_on_the_fill_bar() -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 98.0],
        highs=[101.0, 101.0, 100.0, 97.0],
        lows=[99.0, 99.0, 94.0, 94.0],
    )
    target = np.array([np.nan, np.nan, 96.0, np.nan], dtype=np.float64)
    barriers = Barriers(
        stop=np.full(4, np.nan),
        target=target,
        deadline=np.full(4, -1, dtype=np.int64),
    )
    signals = _signals(
        n=4,
        limits=_limits(long=[False, False, True, False], long_price=[0, 0, 95.0, 0]),
        barriers=barriers,
    )

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_index == 3, "成交根（第 2 根）不得判止盈，最早从下一根起算"
    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(96.0)


def test_limit_fill_event_without_touch_raises() -> None:
    frame = _frame([100.0, 100.0, 100.0], lows=[99.0, 99.0, 96.0])
    signals = _signals(
        n=3,
        limits=_limits(long=[False, True, False], long_price=[0, 95.0, 0]),
    )

    with pytest.raises(ValueError, match="限价"):
        run_backtest(frame, signals, _SPOT)


def test_limit_fill_while_position_open_raises() -> None:
    frame = _frame([100.0, 100.0, 100.0, 100.0], lows=[99.0, 99.0, 94.0, 99.0])
    signals = _signals(
        n=4,
        entry_long=[False, True, False, False],
        limits=_limits(long=[False, False, True, False], long_price=[0, 0, 95.0, 0]),
    )

    with pytest.raises(ValueError, match="空仓"):
        run_backtest(frame, signals, _SPOT)


def test_fill_event_cannot_share_bar_with_market_entry() -> None:
    limits = _limits(long=[False, True, False], long_price=[0, 95.0, 0])

    with pytest.raises(ValueError, match="限价"):
        _signals(
            n=3,
            entry_long=[False, True, False],
            limits=limits,
        )


def test_fill_event_cannot_share_bar_with_exit_signal() -> None:
    limits = _limits(short=[False, True, False], short_price=[0, 105.0, 0])

    with pytest.raises(ValueError, match="限价"):
        _signals(
            n=3,
            exit_short=[False, True, False],
            limits=limits,
        )


def test_long_and_short_fill_on_same_bar_raises() -> None:
    with pytest.raises(ValueError, match="限价"):
        _limits(
            long=[False, True, False],
            short=[False, True, False],
            long_price=[0, 95.0, 0],
            short_price=[0, 105.0, 0],
        )


def test_active_fill_requires_finite_positive_price() -> None:
    with pytest.raises(ValueError, match="限价"):
        _limits(long=[False, True, False], long_price=[0, float("nan"), 0])

    with pytest.raises(ValueError, match="限价"):
        _limits(short=[False, True, False], short_price=[0, -1.0, 0])


def test_limit_fill_arrays_must_match_signal_length() -> None:
    limits = _limits(long=[False, True], long_price=[0, 95.0])

    with pytest.raises(ValueError, match="限价"):
        _signals(n=3, limits=limits)


def test_market_only_signals_are_unchanged_without_limits() -> None:
    frame = _frame([100.0, 100.0, 110.0, 120.0])
    signals = _signals(
        n=4,
        entry_long=[False, True, False, False],
        exit_long=[False, False, False, True],
    )

    trades = run_backtest(frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)).trades

    assert len(trades) == 1
    assert (trades[0].entry_index, trades[0].entry_price) == (1, 100.0)
