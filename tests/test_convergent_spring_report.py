"""收敛内破未破外层低点：1:1 屏障成交与汇总。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.convergent_spring import (
    DEFAULT_CONVERGENT_SPRING_SPEC,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.convergent_spring_report import (
    SpringTrade,
    build_spring_scan,
    net_breakeven_win_rate,
    summarize_trades,
)
from chart_pattern_recognition.research.stats import wilson_interval


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int | None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _example_pivots() -> list[ZigzagPivot]:
    return [
        _pivot(0, 1416.83, PivotKind.LOW, 10),
        _pivot(5, 1518.35, PivotKind.HIGH, 14),
        _pivot(20, 1437.70, PivotKind.LOW, 24),
        _pivot(25, 1485.15, PivotKind.HIGH, 28),
        _pivot(38, 1441.57, PivotKind.LOW, 42),
        _pivot(45, 1476.39, PivotKind.HIGH, 48),
        _pivot(60, 1423.80, PivotKind.LOW, 75),
        _pivot(90, 1457.38, PivotKind.HIGH, None),
    ]


def _bars(
    n: int = 100,
    *,
    after_high: float = 1500.0,
    after_low: float = 1400.0,
) -> pd.DataFrame:
    high = np.full(n, 1500.0)
    low = np.full(n, 1400.0)
    close = np.full(n, 1450.0)
    high[75] = 1445.0
    low[75] = 1430.0
    close[75] = 1439.64
    high[76:] = after_high
    low[76:] = after_low
    time = np.arange(n, dtype=np.int64) * 300
    return pd.DataFrame(
        {"time": time, "high": high, "low": low, "close": close}
    )


def _atr(n: int = 100) -> NDArray[np.float64]:
    return np.full(n, 10.0, dtype=np.float64)


def _scan_with_after_entry(
    *,
    high: float,
    low: float,
    reward_r: float = 1.0,
) -> tuple[SpringTrade, ...]:
    bars = _bars(after_high=high, after_low=low)
    scan = build_spring_scan(
        "ETHUSDT",
        _example_pivots(),
        bars,
        _atr(),
        market="usdm",
        interval="5m",
        settled_index=79,
        spec=DEFAULT_CONVERGENT_SPRING_SPEC,
        reward_r=reward_r,
    )
    assert scan.events == 1
    assert scan.skipped_nonpositive_risk == 0
    return scan.trades


def test_build_spring_scan_target_hit() -> None:
    trades = _scan_with_after_entry(high=1456.0, low=1430.0)

    assert len(trades) == 1
    trade = trades[0]
    assert trade.pattern_id == "convergent-spring-0-60"
    assert trade.entry == pytest.approx(1439.64)
    assert trade.stop == pytest.approx(1423.80)
    assert trade.risk == pytest.approx(15.84)
    assert trade.target == pytest.approx(1455.48)
    assert trade.outcome is BarrierKind.TARGET
    assert trade.exit_index == 76
    assert trade.exit_price == pytest.approx(1455.48)
    assert trade.r_gross == pytest.approx(1.0)
    assert trade.cost_r == pytest.approx(1439.64 * 0.0014 / 15.84)
    assert trade.r_net == pytest.approx(1.0 - trade.cost_r)
    assert trade.risk_atr == pytest.approx(15.84 / 10.0)
    assert trade.risk_pct == pytest.approx(15.84 / 1439.64)
    assert trade.bars_held == 1
    assert trade.confirm_time == 75 * 300
    assert trade.exit_time == 76 * 300


def test_build_spring_scan_stop_hit() -> None:
    trades = _scan_with_after_entry(high=1450.0, low=1400.0)

    trade = trades[0]
    assert trade.outcome is BarrierKind.STOP
    assert trade.exit_price == pytest.approx(1423.80)
    assert trade.r_gross == pytest.approx(-1.0)
    assert trade.r_net == pytest.approx(-1.0 - trade.cost_r)


def test_same_bar_stop_and_target_resolves_to_stop() -> None:
    trades = _scan_with_after_entry(high=1460.0, low=1400.0)

    assert trades[0].outcome is BarrierKind.STOP, "同根双触按止损，保守口径"


def test_unresolved_bracket_is_open() -> None:
    trades = _scan_with_after_entry(high=1450.0, low=1430.0)

    trade = trades[0]
    assert trade.outcome is BarrierKind.OPEN
    assert trade.r_gross is None
    assert trade.r_net is None


def test_build_spring_scan_2r_target() -> None:
    trades = _scan_with_after_entry(high=1472.0, low=1430.0, reward_r=2.0)

    trade = trades[0]
    assert trade.target == pytest.approx(1439.64 + 2.0 * 15.84)
    assert trade.outcome is BarrierKind.TARGET
    assert trade.exit_price == pytest.approx(trade.target)
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.r_net == pytest.approx(2.0 - trade.cost_r)


def test_build_spring_scan_3r_target_not_reached_is_open() -> None:
    # 1480 已越过 2R（1471.32），但未到 3R（1487.16）
    trades = _scan_with_after_entry(high=1480.0, low=1430.0, reward_r=3.0)

    trade = trades[0]
    assert trade.target == pytest.approx(1439.64 + 3.0 * 15.84)
    assert trade.outcome is BarrierKind.OPEN


def test_rejects_nonpositive_reward_r() -> None:
    with pytest.raises(ValueError, match="reward_r"):
        _scan_with_after_entry(high=1472.0, low=1430.0, reward_r=0.0)


def test_unconfirmed_final_low_is_not_traded() -> None:
    pivots = _example_pivots()
    pivots[6] = _pivot(60, 1423.80, PivotKind.LOW, None)
    scan = build_spring_scan(
        "ETHUSDT",
        pivots,
        _bars(),
        _atr(),
        market="usdm",
        interval="5m",
        settled_index=79,
        spec=DEFAULT_CONVERGENT_SPRING_SPEC,
    )

    assert scan.events == 0
    assert scan.trades == ()


def _trade(
    *,
    symbol: str = "ETHUSDT",
    outcome: BarrierKind,
    r_gross: float | None,
    r_net: float | None,
    cost_r: float = 0.1,
) -> SpringTrade:
    return SpringTrade(
        symbol=symbol,
        market="usdm",
        interval="5m",
        pattern_id="convergent-spring-0-60",
        outer_low_index=0,
        outer_low_time=0,
        outer_low_price=1416.83,
        outer_high_index=5,
        outer_high_time=1500,
        outer_high_price=1518.35,
        internal_high_count=2,
        internal_low_count=2,
        final_low_index=60,
        final_low_time=18000,
        final_low_price=1423.80,
        confirm_index=75,
        confirm_time=22500,
        entry=1439.64,
        stop=1423.80,
        target=1455.48,
        risk=15.84,
        risk_pct=0.011,
        risk_atr=1.58,
        cost_r=cost_r,
        outcome=outcome,
        exit_index=76,
        exit_time=22800,
        exit_price=1439.64,
        r_gross=r_gross,
        r_net=r_net,
        bars_held=1,
    )


def test_summarize_trades_counts_and_rates() -> None:
    trades = (
        _trade(outcome=BarrierKind.TARGET, r_gross=1.0, r_net=0.9),
        _trade(outcome=BarrierKind.STOP, r_gross=-1.0, r_net=-1.1),
        _trade(outcome=BarrierKind.OPEN, r_gross=None, r_net=None),
    )

    summary = summarize_trades(trades, symbol="ALL")

    assert summary.events == 3
    assert summary.resolved == 2
    assert summary.wins == 1
    assert summary.open == 1
    assert summary.win_rate == pytest.approx(0.5)
    assert summary.mean_r_gross == pytest.approx(0.0)
    assert summary.mean_r_net == pytest.approx(-0.1)
    assert summary.median_r_net == pytest.approx(-0.1)
    assert summary.mean_cost_r == pytest.approx(0.1)
    assert summary.ci_low is not None
    assert summary.ci_high is not None
    assert summary.ci_low < 0.5 < summary.ci_high


def test_summarize_empty_trades() -> None:
    summary = summarize_trades((), symbol="ETHUSDT")

    assert summary.events == 0
    assert summary.resolved == 0
    assert summary.win_rate is None
    assert summary.mean_r_net is None
    assert summary.ci_low is None


def test_net_breakeven_win_rate() -> None:
    summary = summarize_trades(
        (
            _trade(outcome=BarrierKind.TARGET, r_gross=1.0, r_net=0.9),
            _trade(outcome=BarrierKind.STOP, r_gross=-1.0, r_net=-1.1),
        ),
        symbol="ALL",
    )

    assert net_breakeven_win_rate(summary) == pytest.approx(0.55)
    assert net_breakeven_win_rate(summary, reward_r=2.0) == pytest.approx(1.1 / 3.0)
    assert net_breakeven_win_rate(summary, reward_r=3.0) == pytest.approx(1.1 / 4.0)


def test_wilson_interval_bounds() -> None:
    assert wilson_interval(0, 0) is None
    all_wins = wilson_interval(10, 10)
    assert all_wins is not None
    assert 0.0 <= all_wins[0] < 0.9 < all_wins[1] <= 1.0
    all_losses = wilson_interval(0, 10)
    assert all_losses is not None
    assert all_losses[0] == pytest.approx(0.0)
    assert all_losses[1] < 0.35
