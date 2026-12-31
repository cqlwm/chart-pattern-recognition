from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.evaluation.alpha_breakout_5m import flip_trades
from chart_pattern_recognition.strategy.contracts import CostModel
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params


def _oscillating_frame(length: int = 400) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )
    return frame


def test_flip_strategy_supports_1m_and_1d_timeframes() -> None:
    strategy = get_strategy("alpha_breakout_flip")

    assert {"1m", "1d"} <= set(strategy.intervals), (
        f"{strategy.name} 应支持 1m 与 1d，实际 {strategy.intervals}"
    )


@pytest.mark.parametrize("invert", [False, True])
def test_engine_reproduces_flip_trades_exactly(invert: bool) -> None:
    frame = _oscillating_frame()
    strategy = get_strategy("alpha_breakout_flip")
    params = resolve_params(strategy, {"invert": 1.0 if invert else 0.0})

    signals = strategy.signals(frame, params)
    trades = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(),
    ).trades

    out = alpha_trend_indicator(frame)
    legacy = flip_trades(
        "TESTUSDT",
        frame["time"].to_numpy(dtype=np.int64),
        frame["close"].to_numpy(dtype=np.float64),
        out["is_breakout"].to_numpy(dtype=np.bool_),
        out["trend"].to_numpy(dtype=np.int64),
        cost=CostModel().round_trip,
        invert=invert,
    )

    assert 0 < len(trades) < 200, "合成行情应当产生若干次翻转，不能退化成全开或全关"
    assert len(trades) == len(legacy)
    for engine_trade, legacy_trade in zip(trades, legacy, strict=True):
        assert engine_trade.direction == legacy_trade.direction
        assert engine_trade.entry_time == legacy_trade.entry_time
        assert engine_trade.exit_time == legacy_trade.exit_time
        assert engine_trade.entry_price == pytest.approx(legacy_trade.entry_price)
        assert engine_trade.exit_price == pytest.approx(legacy_trade.exit_price)
        assert engine_trade.net == pytest.approx(legacy_trade.net)
