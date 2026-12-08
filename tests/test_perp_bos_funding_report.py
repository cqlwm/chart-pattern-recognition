"""USDT-M 永续 4h BOS + 资金费审计的单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.evaluation.excess_r import Frame, Plan
from chart_pattern_recognition.evaluation.msf_break_report import Criterion
from chart_pattern_recognition.evaluation.perp_bos_funding_report import (
    DirectionStats,
    FundingState,
    FundingVerdict,
    Sample,
    direction_criteria,
    direction_stats,
    make_side_verdict,
    render_markdown,
    simulate_trade,
)
from chart_pattern_recognition.evaluation.smc_ob_v2 import FundingSeries


def _frame() -> Frame:
    return Frame(
        times=np.asarray([0, 14_400, 28_800, 43_200], dtype=np.int64),
        high=np.asarray([100.0, 100.5, 100.5, 100.5]),
        low=np.asarray([99.0, 97.5, 97.5, 97.5]),
        close=np.asarray([100.0, 100.0, 100.0, 100.0]),
        atr=np.ones(4, dtype=np.float64),
    )


def _funding(rates: list[float], times: list[int]) -> FundingSeries:
    return FundingSeries(
        symbol="TESTUSDT",
        times=np.asarray(times, dtype=np.int64),
        rates=np.asarray(rates, dtype=np.float64),
    )


def test_simulate_trade_applies_fee_and_funding_income_for_short() -> None:
    funding = _funding([0.001, 0.001, 0.001], [7_200, 21_600, 36_000])

    sample = simulate_trade(
        _frame(), index=0, direction=-1, funding=funding, plan=Plan(interval="4h")
    )

    assert sample is not None
    assert sample.r_gross == pytest.approx(2.0)
    assert sample.fee_r == pytest.approx(0.14)
    assert sample.funding_r == pytest.approx(-0.1)
    assert sample.r_net == pytest.approx(1.96)


def test_simulate_trade_counts_only_settlements_inside_holding() -> None:
    # 7200 在入场前，21600 在持仓内，36000 在出场后。
    funding = _funding([9.0, 0.001, 9.0], [7_200, 21_600, 36_000])

    sample = simulate_trade(
        _frame(), index=0, direction=-1, funding=funding, plan=Plan(interval="4h")
    )

    assert sample is not None
    assert sample.funding_r == pytest.approx(-0.1)


def test_simulate_trade_returns_none_when_funding_coverage_is_short() -> None:
    funding = _funding([0.001], [7_200])

    sample = simulate_trade(
        _frame(), index=0, direction=-1, funding=funding, plan=Plan(interval="4h")
    )

    assert sample is None


def test_simulate_trade_returns_none_when_barrier_is_open() -> None:
    frame = Frame(
        times=np.asarray([0, 14_400], dtype=np.int64),
        high=np.asarray([100.0, 100.5]),
        low=np.asarray([99.0, 99.5]),
        close=np.asarray([100.0, 100.0]),
        atr=np.ones(2, dtype=np.float64),
    )
    funding = _funding([0.0], [0])

    sample = simulate_trade(
        frame, index=0, direction=1, funding=funding, plan=Plan(interval="4h")
    )

    assert sample is None


def _sample(direction: int = -1, r: float = 1.0, year: int = 2024, symbol: str = "BTCUSDT") -> Sample:
    return Sample(
        symbol=symbol,
        year=year,
        direction=direction,
        time=0,
        entry_time=14_400,
        exit_time=28_800,
        r_gross=r,
        fee_r=0.14,
        funding_r=-0.1,
        r_net=r - 0.14 + 0.1,
        bars_held=1,
        funding_pct=-0.001,
        risk_pct=0.023,
    )


def test_direction_stats_summarizes_net_and_attribution() -> None:
    samples = [
        _sample(direction=-1, r=2.0),
        _sample(direction=-1, r=0.0),
        _sample(direction=1, r=9.0),
    ]

    stats = direction_stats(samples, -1, n_boot=50, seed=1)

    assert stats.n == 2
    assert stats.net == pytest.approx(0.96)
    assert stats.gross == pytest.approx(1.0)
    assert stats.fee == pytest.approx(0.14)
    assert stats.funding == pytest.approx(-0.1)


def test_direction_criteria_requires_net_positive_and_breadth() -> None:
    samples = [_sample(direction=-1, r=1.0, symbol=f"S{index}") for index in range(8)]
    stats = direction_stats(samples, -1, n_boot=50, seed=1)

    checks = direction_criteria(samples, stats, min_n=8, min_symbol_n=1, breadth=5)
    by_name = {check.name: check for check in checks}

    assert by_name["net>0"].passed
    assert by_name["breadth>=5"].passed


def test_verdict_short_survives_when_all_checks_pass() -> None:
    stats = DirectionStats(-1, 207, 0.3, 0.2, 0.03, 0.08, 0.5, 0.01, 0.25, 0.6)
    checks = (Criterion("net>0", True, "+0.300"),)

    verdict = make_side_verdict(stats, checks)

    assert verdict.state is FundingState.SURVIVES


def test_verdict_short_fails_when_upper_bound_negative() -> None:
    stats = DirectionStats(
        -1, 207, -0.2, -0.1, -0.1, -0.4, -0.4, -0.05, 0.99, -0.3
    )
    checks = (Criterion("net>0", False, "-0.200"),)

    verdict = make_side_verdict(stats, checks)

    assert verdict.state is FundingState.FAILS


def test_render_markdown_contains_funding_attribution() -> None:
    from chart_pattern_recognition.evaluation.perp_bos_funding_report import (
        DirectionReport,
        DirectionRow,
    )

    stats = DirectionStats(-1, 207, 0.4, 0.3, 0.02, 0.08, -0.4, 0.1, 0.05, 0.5)
    long_stats = DirectionStats(1, 258, 0.1, 0.05, 0.03, -0.08, 0.2, 0.3, 0.0, 0.5)
    checks = (Criterion("net>0", True, "+0.400"),)
    verdict = FundingVerdict(FundingState.SURVIVES, "short survives")
    long_verdict = FundingVerdict(FundingState.INCONCLUSIVE, "long is context")
    row = DirectionRow("symbol", "BTCUSDT", 30, 0.3, 25, 0.1)

    report = DirectionReport(
        short=stats,
        long=long_stats,
        short_checks=checks,
        long_checks=checks,
        short_verdict=verdict,
        long_verdict=long_verdict,
        symbol_rows=(row,),
        year_rows=(DirectionRow("year", "2024", 30, 0.3, 25, 0.1),),
        funding_coverage=0.98,
        generated_at="2026-12-07T00:00:00+00:00",
    )

    text = render_markdown(report)

    assert "USDT-M 永续 4h BOS + 资金费审计" in text
    assert "9c01c0d40c889f22" in text
    assert "资金费" in text
    assert "仅空头" in text or "空头" in text
    assert "分品种" in text
