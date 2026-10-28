"""P4 paper monitor 测试：target/stop/timeout/open 与 MFE/MAE。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.hypotheses import HypothesisId
from chart_pattern_recognition.analysis.paper_monitor import (
    PaperOutcome,
    monitor_trade,
)
from chart_pattern_recognition.analysis.trade_card import (
    TradeIntent,
    TradeMode,
    build_trade_card,
)


def _card(
    *,
    direction: int = 1,
    entry: float = 100.0,
    stop: float = 90.0,
    target: float = 120.0,
):
    intent = TradeIntent(
        hypothesis_id=HypothesisId.H1_MTF_REVERSAL,
        symbol="ETHUSDT",
        interval="15m",
        direction=direction,
        entry_time=0,
        entry_price=entry,
        stop_price=stop,
        target_price=target,
    )
    return build_trade_card(
        intent,
        evidence_tier="INSUFFICIENT",
        mode=TradeMode.PAPER,
        created_at="2026-10-27T00:00:00+00:00",
    )


def _bars(rows: list[tuple[float, float, float]]) -> pd.DataFrame:
    """rows: (high, low, close)，time 从 0 开始。"""
    values = np.asarray(rows, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(values.shape[0], dtype=np.int64),
            "high": values[:, 0],
            "low": values[:, 1],
            "close": values[:, 2],
        }
    )


def test_target_first() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (105, 99, 104),
            (121, 104, 119),
        ]
    )
    result = monitor_trade(_card(), bars)

    assert result.outcome is PaperOutcome.TARGET
    assert result.exit_time == 2
    assert result.exit_price == 120.0
    assert result.r_gross == pytest.approx(2.0)
    assert result.mfe_r == pytest.approx(2.1)
    assert result.mae_r == pytest.approx(0.1)


def test_stop_first() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (102, 89, 91),
        ]
    )
    result = monitor_trade(_card(), bars)

    assert result.outcome is PaperOutcome.STOP
    assert result.exit_price == 90.0
    assert result.r_gross == pytest.approx(-1.0)
    assert result.mae_r == pytest.approx(1.1)


def test_same_bar_both_hits_is_stop() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (125, 85, 110),
        ]
    )
    result = monitor_trade(_card(), bars)

    assert result.outcome is PaperOutcome.STOP
    assert result.exit_price == 90.0


def test_timeout_exits_at_close() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (103, 97, 102),
            (104, 98, 103),
            (105, 99, 104),
        ]
    )
    result = monitor_trade(_card(), bars, timeout_bars=2)

    assert result.outcome is PaperOutcome.TIMEOUT
    assert result.exit_time == 2
    assert result.exit_price == 103.0
    assert result.r_gross == pytest.approx(0.3)


def test_open_when_no_hit_and_no_timeout() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (103, 97, 102),
        ]
    )
    result = monitor_trade(_card(), bars)

    assert result.outcome is PaperOutcome.OPEN
    assert result.exit_time is None
    assert result.r_gross is None
    assert result.bars_held == 1


def test_short_mirror() -> None:
    card = _card(direction=-1, entry=100.0, stop=110.0, target=80.0)
    bars = _bars(
        [
            (101, 99, 100),
            (103, 79, 81),
        ]
    )
    result = monitor_trade(card, bars)

    assert result.outcome is PaperOutcome.TARGET
    assert result.exit_price == 80.0
    assert result.r_gross == pytest.approx(2.0)


def test_r_net_subtracts_cost() -> None:
    bars = _bars(
        [
            (101, 99, 100),
            (121, 99, 120),
        ]
    )
    result = monitor_trade(_card(), bars)

    assert result.r_net is not None
    assert result.r_gross is not None
    assert result.r_net < result.r_gross


def test_live_card_is_rejected() -> None:
    intent = TradeIntent(
        hypothesis_id=HypothesisId.H1_MTF_REVERSAL,
        symbol="ETHUSDT",
        interval="15m",
        direction=1,
        entry_time=0,
        entry_price=100.0,
        stop_price=90.0,
        target_price=120.0,
    )
    live = build_trade_card(
        intent,
        evidence_tier="A",
        mode=TradeMode.LIVE,
    )
    with pytest.raises(ValueError, match="paper"):
        monitor_trade(live, _bars([(101, 99, 100), (121, 99, 120)]))
