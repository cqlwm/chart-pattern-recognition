"""移动止损测试：只上移、不用当根高点、按追踪价成交、空头镜像。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.trailing_exits import (
    simulate_fixed,
    simulate_trailing,
)


def _frame(highs: list[float], lows: list[float], closes: list[float]) -> tuple[np.ndarray, ...]:
    frame = pd.DataFrame(
        {
            "time": np.arange(len(highs), dtype=np.int64) * 3600,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.ones(len(highs), dtype=np.float64),
        }
    )
    return (
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
    )


def test_trailing_ratchets_and_exits_at_trail_price() -> None:
    high, low, close = _frame(
        [100, 101, 105, 104],
        [99, 98, 100, 98],
        [99.5, 100, 104, 99],
    )

    kind, price, bars = simulate_trailing(
        high, low, close, trigger=0, direction=1, stop=97.0, atr=1.0, multiple=2.0
    )

    assert kind == "stop"
    assert price == pytest.approx(103.0), "止损已上移到 105 - 2×1"
    assert bars == 3


def test_trailing_does_not_use_current_bar_high() -> None:
    high, low, close = _frame(
        [100, 100, 110],
        [99, 99, 90],
        [99.5, 99.5, 95],
    )

    kind, price, bars = simulate_trailing(
        high, low, close, trigger=0, direction=1, stop=97.0, atr=1.0, multiple=2.0
    )

    assert kind == "stop"
    assert price == pytest.approx(98.0), "本根 110 不能用来抬高本根的止损"
    assert bars == 2


def test_trailing_never_moves_below_initial_stop() -> None:
    high, low, close = _frame(
        [100, 99, 98, 97],
        [99, 98, 96, 96],
        [99.5, 98.5, 96.5, 96.5],
    )

    kind, price, _ = simulate_trailing(
        high, low, close, trigger=0, direction=1, stop=97.0, atr=1.0, multiple=6.0
    )

    assert kind == "stop"
    assert price == pytest.approx(97.0), "追踪价不得低于初始止损"


def test_trailing_short_mirror() -> None:
    high, low, close = _frame(
        [101, 102, 98, 102],
        [100, 99, 95, 97],
        [100.5, 100, 96, 101],
    )

    kind, price, bars = simulate_trailing(
        high, low, close, trigger=0, direction=-1, stop=103.0, atr=1.0, multiple=2.0
    )

    assert kind == "stop"
    assert price == pytest.approx(97.0), "空头追踪 = 最低价 + 2×ATR"
    assert bars == 3


def test_trailing_times_out_at_close() -> None:
    high, low, close = _frame(
        [100, 101, 100, 101],
        [99, 100, 99, 100],
        [99.5, 100.5, 99.5, 100.5],
    )

    kind, price, _ = simulate_trailing(
        high, low, close, trigger=0, direction=1, stop=97.0, atr=1.0, multiple=6.0,
        max_hold=2,
    )

    assert kind == "timeout"
    assert price == pytest.approx(99.5)


def test_fixed_barrier_still_puts_stop_first() -> None:
    high, low, close = _frame(
        [100, 111],
        [99, 96],
        [99.5, 100],
    )

    kind, price, _ = simulate_fixed(
        high, low, close, trigger=0, direction=1, stop=97.0, target=110.0
    )

    assert kind == "stop"
    assert price == pytest.approx(97.0)
