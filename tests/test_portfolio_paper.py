"""L5 组合 paper：风险预算、并发上限、回撤节流与已实现复利。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation import portfolio_paper as pp
from chart_pattern_recognition.evaluation.portfolio_paper import (
    PortfolioSpec,
    PortfolioTrade,
)


def _trade(
    *, entry: int, exit: int, r: float, stop_pct: float = 0.02,
    symbol: str = "X", direction: int = -1,
) -> PortfolioTrade:
    return PortfolioTrade(
        symbol=symbol,
        entry_time=entry,
        exit_time=exit,
        r_net=r,
        stop_pct=stop_pct,
        direction=direction,
    )


def test_risk_amount_and_notional_follow_risk_budget() -> None:
    amount, notional = pp.size_position(
        equity=1000.0, risk_pct=0.01, stop_pct=0.02, max_notional_pct=1.0
    )

    assert amount == pytest.approx(10.0)
    assert notional == pytest.approx(500.0)


def test_notional_cap_reduces_risk_not_stop() -> None:
    amount, notional = pp.size_position(
        equity=1000.0, risk_pct=0.01, stop_pct=0.005, max_notional_pct=1.0
    )

    assert notional == pytest.approx(1000.0)
    assert amount == pytest.approx(5.0), "名义被限，风险按同一止损比例缩减"


def test_single_trade_compounds_equity() -> None:
    spec = PortfolioSpec(initial_equity=1000.0, risk_pct=0.01)
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=2.0),
            _trade(entry=10, exit=20, r=-1.0),
        ],
    )

    assert result.taken == 2
    assert result.final_equity == pytest.approx(1000.0 + 20.0 - 10.2)


def test_slot_limit_skips_when_positions_full() -> None:
    spec = PortfolioSpec(
        initial_equity=1000.0,
        risk_pct=0.01,
        max_positions=1,
        max_total_risk=1.0,
        max_side_risk=1.0,
    )
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=1.0, symbol="A"),
            _trade(entry=1, exit=11, r=1.0, symbol="B"),
        ],
    )

    assert result.taken == 1
    assert result.skipped == 1
    assert result.skips_by_reason.get("slots") == 1


def test_total_risk_cap_skips() -> None:
    spec = PortfolioSpec(
        initial_equity=1000.0,
        risk_pct=0.01,
        max_positions=10,
        max_total_risk=0.01,
        max_side_risk=1.0,
    )
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=1.0, symbol="A"),
            _trade(entry=1, exit=11, r=1.0, symbol="B", direction=1),
        ],
    )

    assert result.taken == 1
    assert result.skips_by_reason.get("total_risk") == 1


def test_same_side_cap_skips_only_that_side() -> None:
    spec = PortfolioSpec(
        initial_equity=1000.0,
        risk_pct=0.01,
        max_positions=10,
        max_total_risk=1.0,
        max_side_risk=0.01,
    )
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=1.0, symbol="A", direction=-1),
            _trade(entry=1, exit=11, r=1.0, symbol="B", direction=-1),
            _trade(entry=2, exit=12, r=1.0, symbol="C", direction=1),
        ],
    )

    assert result.taken == 2
    assert result.skips_by_reason.get("side_risk") == 1


def test_throttle_halves_risk_after_ten_percent_drawdown() -> None:
    assert pp.throttle_factor(0.05, (0.10, 0.20)) == 1.0
    assert pp.throttle_factor(0.10, (0.10, 0.20)) == 0.5
    assert pp.throttle_factor(0.19, (0.10, 0.20)) == 0.5
    assert pp.throttle_factor(0.20, (0.10, 0.20)) == 0.0


def test_throttle_stops_new_positions_after_twenty_percent() -> None:
    spec = PortfolioSpec(
        initial_equity=1000.0,
        risk_pct=0.10,
        max_positions=10,
        max_total_risk=1.0,
        max_side_risk=1.0,
        max_notional_pct=10.0,
        throttle=(0.10, 0.20),
    )
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=-2.0),
            _trade(entry=10, exit=20, r=1.0),
        ],
    )

    assert result.taken == 1
    assert result.skips_by_reason.get("throttle") == 1


def test_max_drawdown_uses_realized_equity() -> None:
    spec = PortfolioSpec(
        initial_equity=1000.0,
        risk_pct=0.10,
        max_total_risk=1.0,
        max_side_risk=1.0,
        max_positions=10,
        max_notional_pct=10.0,
        throttle=(1.0, 1.0),
    )
    result = pp.run(
        spec,
        [
            _trade(entry=0, exit=10, r=-1.0),
            _trade(entry=10, exit=20, r=1.0),
        ],
    )

    assert result.max_drawdown == pytest.approx(0.10)
    assert result.final_equity == pytest.approx(990.0)
    assert len(result.equity) == 2


def test_ordering_is_deterministic() -> None:
    spec = PortfolioSpec(initial_equity=1000.0, risk_pct=0.01, max_positions=1)
    trades = [
        _trade(entry=5, exit=15, r=1.0, symbol="B"),
        _trade(entry=5, exit=15, r=-1.0, symbol="A"),
    ]

    first = pp.run(spec, trades)
    second = pp.run(spec, list(reversed(trades)))

    assert first.taken == second.taken == 1
    assert first.final_equity == second.final_equity


def test_invalid_trade_rejected() -> None:
    with pytest.raises(ValueError):
        pp.run(
            PortfolioSpec(),
            [_trade(entry=10, exit=10, r=1.0)],
        )
    with pytest.raises(ValueError):
        pp.run(
            PortfolioSpec(),
            [_trade(entry=0, exit=10, r=1.0, stop_pct=0.0)],
        )
