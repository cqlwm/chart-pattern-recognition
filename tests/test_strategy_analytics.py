"""回测展示派生分析：分布、连续、时间形态、波动幅度、期刊、基准与增长衰退。"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.strategy.account import (
    AccountConfig,
    AccountSizing,
    build_account_curve,
)
from chart_pattern_recognition.strategy.analytics import (
    BacktestAnalytics,
    build_analytics,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    PathUnit,
    StrategyTrade,
)
from chart_pattern_recognition.strategy.stats import summarize_trades

_START = 1_700_000_000


def _ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp())


def _config(
    *,
    initial_capital: float = 1_000.0,
    sizing: AccountSizing = AccountSizing.FIXED_NOTIONAL,
    order_notional: float = 1_000.0,
    leverage_long: float = 1.0,
    leverage_short: float = 1.0,
) -> AccountConfig:
    return AccountConfig(
        initial_capital=initial_capital,
        sizing=sizing,
        order_notional=order_notional,
        leverage_long=leverage_long,
        leverage_short=leverage_short,
    )


def _frame(
    n: int,
    *,
    start: int = _START,
    step: int = 300,
    close_start: float = 100.0,
    close_step: float = 1.0,
) -> pd.DataFrame:
    index = np.arange(n, dtype=np.int64)
    close = close_start + close_step * index.astype(np.float64)
    return pd.DataFrame(
        {
            "time": start + index * step,
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": 1.0,
        }
    )


def _trade(
    *,
    net: float,
    direction: int = 1,
    entry_index: int = 0,
    exit_index: int = 1,
    start: int = _START,
    step: int = 300,
    notional: float = 1.0,
    mfe_pct: float = 0.0,
    mae_pct: float = 0.0,
    mfe_r: float | None = None,
    mae_r: float | None = None,
    r_net: float | None = None,
    entry_time: int | None = None,
    exit_time: int | None = None,
) -> StrategyTrade:
    entry_time = start + entry_index * step if entry_time is None else entry_time
    exit_time = start + exit_index * step if exit_time is None else exit_time
    return StrategyTrade(
        symbol="BTCUSDT",
        market=Market.SPOT,
        direction=direction,
        entry_index=entry_index,
        exit_index=exit_index,
        entry_time=entry_time,
        exit_time=exit_time,
        entry_price=100.0,
        exit_price=100.0 * (1.0 + net * direction),
        bars=max(exit_index - entry_index, 0),
        gross=net,
        net=net,
        notional=notional,
        mfe=0.0,
        mae=0.0,
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        risk=1.0 if r_net is not None else None,
        r_gross=r_net,
        r_net=r_net,
        exit_kind=ExitKind.SIGNAL,
        mfe_r=mfe_r,
        mae_r=mae_r,
    )


def _build(
    trades: tuple[StrategyTrade, ...],
    frame: pd.DataFrame,
    config: AccountConfig | None = None,
) -> BacktestAnalytics:
    cfg = _config() if config is None else config
    stats = summarize_trades(trades)
    account = build_account_curve(trades, frame, cfg)
    return build_analytics(trades, frame, stats, account, cfg)


def _daily_trades(start: int) -> tuple[StrategyTrade, ...]:
    """日线窗口里的三笔成交：+10%（第 2 根）、-5%（第 5 根）、+2%（第 7 根）。"""
    return (
        _trade(
            net=0.10,
            entry_index=0,
            exit_index=2,
            start=start,
            step=86_400,
            mfe_pct=0.12,
            mae_pct=-0.03,
        ),
        _trade(
            net=-0.05,
            entry_index=3,
            exit_index=5,
            start=start,
            step=86_400,
            mfe_pct=0.02,
            mae_pct=-0.07,
        ),
        _trade(
            net=0.02,
            entry_index=6,
            exit_index=7,
            start=start,
            step=86_400,
            mfe_pct=0.04,
            mae_pct=-0.01,
        ),
    )


# ---------------------------------------------------------------- 分布


def test_distribution_empty() -> None:
    analytics = _build((), _frame(3))
    dist = analytics.trade_analysis.distribution

    assert dist.bins == ()
    assert dist.expectancy_pct == 0.0
    assert dist.expectancy_u == 0.0
    assert dist.outlier_pnl_pct == 0.0
    assert dist.outlier_pnl_u == 0.0
    assert dist.break_even == 0
    assert dist.break_even_share == 0.0


def test_distribution_single_trade_is_one_bin() -> None:
    trade = _trade(net=0.05, exit_index=1)
    dist = _build((trade,), _frame(2)).trade_analysis.distribution

    assert len(dist.bins) == 1
    bucket = dist.bins[0]
    assert bucket.lower == pytest.approx(0.05)
    assert bucket.upper == pytest.approx(0.05)
    assert (bucket.all_count, bucket.long_count, bucket.short_count) == (1, 1, 0)
    assert dist.bin_width == 0.0
    assert dist.expectancy_pct == pytest.approx(0.05)
    assert dist.expectancy_u == pytest.approx(50.0)


def test_distribution_bins_counts_and_break_even() -> None:
    trades = (
        _trade(net=-0.02, direction=-1, exit_index=1),
        _trade(net=-0.01, direction=1, exit_index=2),
        _trade(net=0.0, direction=1, exit_index=3),
        _trade(net=0.01, direction=1, exit_index=4),
        _trade(net=0.02, direction=-1, exit_index=5),
        _trade(net=0.03, direction=1, exit_index=6),
    )
    dist = _build(trades, _frame(7)).trade_analysis.distribution

    assert len(dist.bins) == 10, "k = min(30, max(10, ceil(sqrt(6)))) = 10"
    assert dist.bin_width == pytest.approx(0.005)
    assert sum(bucket.all_count for bucket in dist.bins) == 6
    assert sum(bucket.long_count for bucket in dist.bins) == 4
    assert sum(bucket.short_count for bucket in dist.bins) == 2
    assert dist.break_even == 1
    assert dist.break_even_share == pytest.approx(1 / 6)
    mean_net = float(np.mean([-0.02, -0.01, 0.0, 0.01, 0.02, 0.03]))
    assert dist.expectancy_pct == pytest.approx(mean_net)
    assert dist.expectancy_u == pytest.approx(1_000.0 * mean_net)


def test_distribution_outliers_use_two_sigma() -> None:
    trades = tuple(
        _trade(net=0.01, exit_index=index) for index in range(1, 10)
    ) + (_trade(net=5.0, exit_index=10),)
    dist = _build(trades, _frame(11)).trade_analysis.distribution

    assert dist.outlier_pnl_pct == pytest.approx(5.0), "只有 5.0 超过均值 + 2σ"
    assert dist.outlier_pnl_u == pytest.approx(5_000.0)


def test_distribution_outliers_are_zero_for_small_or_constant_samples() -> None:
    small = (_trade(net=0.01, exit_index=1), _trade(net=5.0, exit_index=2))
    assert _build(small, _frame(3)).trade_analysis.distribution.outlier_pnl_pct == 0.0

    constant = tuple(_trade(net=0.02, exit_index=i) for i in range(1, 6))
    dist = _build(constant, _frame(6)).trade_analysis.distribution
    assert dist.outlier_pnl_pct == 0.0, "标准差为 0 时没有异常值"
    assert dist.outlier_pnl_u == 0.0
    assert len(dist.bins) == 1, "所有值相等时退化为单箱"


# ---------------------------------------------------------------- 连续


def test_streaks_runs_and_averages() -> None:
    nets = [0.01, 0.02, -0.01, 0.0, -0.02, -0.03, 0.01]
    trades = tuple(_trade(net=net, exit_index=i + 1) for i, net in enumerate(nets))
    streaks = _build(trades, _frame(8)).trade_analysis.streaks

    assert streaks.longest_win == 2
    assert streaks.longest_loss == 2
    assert streaks.avg_win == pytest.approx(1.5)
    assert streaks.avg_loss == pytest.approx(1.5)
    assert [
        (run.kind, run.length, run.start_trade, run.end_trade)
        for run in streaks.runs
    ] == [
        ("win", 2, 1, 2),
        ("loss", 1, 3, 3),
        ("loss", 2, 5, 6),
        ("win", 1, 7, 7),
    ], "net==0 中断连续段且不计数"


def test_streaks_best_and_worst_trades() -> None:
    nets = [0.05, -0.02, 0.03, -0.01, 0.04, 0.02, -0.03]
    trades = tuple(_trade(net=net, exit_index=i + 1) for i, net in enumerate(nets))
    streaks = _build(trades, _frame(8)).trade_analysis.streaks

    assert [item.number for item in streaks.best_trades] == [1, 5, 3, 6, 4]
    assert [item.number for item in streaks.worst_trades] == [7, 2, 4, 6, 3]
    assert streaks.best_trades[0].pnl_u == pytest.approx(50.0)
    assert streaks.best_trades[0].entry_time == _START


def test_streaks_order_trades_by_exit_time() -> None:
    trades = (
        _trade(net=-0.03, exit_index=3),
        _trade(net=0.02, exit_index=1),
        _trade(net=-0.01, exit_index=2),
    )
    streaks = _build(trades, _frame(4)).trade_analysis.streaks

    assert streaks.runs[0].kind == "win"
    assert streaks.runs[0].start_trade == 1
    assert streaks.best_trades[0].number == 1, "按平仓时间排序后的 1-based 序号"
    assert streaks.best_trades[0].net == pytest.approx(0.02)


def test_streaks_empty() -> None:
    streaks = _build((), _frame(2)).trade_analysis.streaks

    assert streaks.longest_win == 0
    assert streaks.longest_loss == 0
    assert streaks.avg_win is None
    assert streaks.avg_loss is None
    assert streaks.runs == ()
    assert streaks.best_trades == ()
    assert streaks.worst_trades == ()


# ---------------------------------------------------------------- 时间形态


def test_time_patterns_bucket_by_utc_hour_weekday_month() -> None:
    trades = (
        _trade(
            net=0.02,
            entry_index=0,
            exit_index=1,
            entry_time=_ts(2026, 1, 5, 9, 0),
            exit_time=_ts(2026, 1, 5, 10, 0),
        ),
        _trade(
            net=-0.01,
            entry_index=1,
            exit_index=2,
            entry_time=_ts(2026, 1, 6, 9, 30),
            exit_time=_ts(2026, 1, 6, 10, 0),
        ),
        _trade(
            net=0.04,
            entry_index=2,
            exit_index=3,
            entry_time=_ts(2026, 1, 7, 10, 0),
            exit_time=_ts(2026, 1, 7, 11, 0),
        ),
        _trade(
            net=0.01,
            entry_index=3,
            exit_index=4,
            entry_time=_ts(2026, 2, 1, 9, 0),
            exit_time=_ts(2026, 2, 1, 11, 0),
        ),
    )
    patterns = _build(trades, _frame(5)).trade_analysis.time_patterns

    assert len(patterns.by_hour) == 24
    assert len(patterns.by_weekday) == 7
    assert len(patterns.by_month) == 12
    hour9 = patterns.by_hour[9]
    assert (hour9.key, hour9.n, hour9.wins, hour9.losses) == (9, 3, 2, 1)
    assert hour9.net == pytest.approx(0.02)
    assert hour9.win_rate == pytest.approx(2 / 3)
    assert patterns.by_hour[10].net == pytest.approx(0.04)
    assert patterns.best_entry_hour == 10

    assert patterns.by_weekday[0].net == pytest.approx(0.02), "周一=0"
    assert patterns.by_weekday[2].net == pytest.approx(0.04), "周三=2"
    assert patterns.best_entry_weekday == 2
    assert patterns.by_weekday[6].n == 1, "周日=6"

    assert patterns.by_month[0].key == 1, "月份桶按 1..12 排列，下标 0 为 1 月"
    assert patterns.by_month[0].net == pytest.approx(0.05)
    assert patterns.by_month[1].net == pytest.approx(0.01)
    assert patterns.best_entry_month == 1
    assert patterns.avg_duration_seconds == pytest.approx(4_050.0)


def test_time_patterns_best_tie_takes_smaller_key() -> None:
    trades = (
        _trade(
            net=0.02,
            entry_time=_ts(2026, 1, 5, 5, 0),
            exit_time=_ts(2026, 1, 5, 6, 0),
        ),
        _trade(
            net=0.02,
            entry_time=_ts(2026, 1, 5, 2, 0),
            exit_time=_ts(2026, 1, 5, 3, 0),
        ),
    )
    patterns = _build(trades, _frame(3)).trade_analysis.time_patterns

    assert patterns.best_entry_hour == 2


def test_time_patterns_empty() -> None:
    patterns = _build((), _frame(2)).trade_analysis.time_patterns

    assert patterns.best_entry_hour is None
    assert patterns.best_entry_weekday is None
    assert patterns.best_entry_month is None
    assert patterns.avg_duration_seconds == 0.0
    assert len(patterns.by_hour) == 24
    assert all(bucket.n == 0 for bucket in patterns.by_hour)
    assert all(bucket.win_rate == 0.0 for bucket in patterns.by_weekday)
    assert len(patterns.by_month) == 12


# ---------------------------------------------------------------- 波动幅度


def test_excursions_percentage_unit() -> None:
    trades = (
        _trade(net=0.05, exit_index=1, mfe_pct=0.10, mae_pct=-0.04),
        _trade(net=-0.02, exit_index=2, mfe_pct=0.03, mae_pct=-0.06),
    )
    excursions = _build(trades, _frame(3)).trade_analysis.excursions

    assert excursions.unit is PathUnit.PCT
    assert excursions.max_mfe == pytest.approx(0.10)
    assert excursions.max_mae == pytest.approx(0.06)
    assert excursions.mean_mfe == pytest.approx(0.065)
    assert excursions.mean_mae == pytest.approx(0.05)
    assert excursions.ratio == pytest.approx(1.3)
    assert [
        (point.number, point.net, point.mfe, point.mae) for point in excursions.points
    ] == [(1, 0.05, 0.10, -0.04), (2, -0.02, 0.03, -0.06)]


def test_excursions_r_unit_when_all_trades_have_stops() -> None:
    trades = (
        _trade(
            net=0.05,
            exit_index=1,
            mfe_pct=0.10,
            mae_pct=-0.04,
            r_net=2.0,
            mfe_r=3.0,
            mae_r=-1.0,
        ),
        _trade(
            net=-0.02,
            exit_index=2,
            mfe_pct=0.03,
            mae_pct=-0.06,
            r_net=-1.0,
            mfe_r=1.0,
            mae_r=-2.0,
        ),
    )
    excursions = _build(trades, _frame(3)).trade_analysis.excursions

    assert excursions.unit is PathUnit.R
    assert excursions.max_mfe == pytest.approx(3.0)
    assert excursions.max_mae == pytest.approx(2.0)
    assert excursions.mean_mfe == pytest.approx(2.0)
    assert excursions.mean_mae == pytest.approx(1.5)
    assert excursions.ratio == pytest.approx(2.0 / 1.5)
    assert [point.mfe for point in excursions.points] == [3.0, 1.0]
    assert [point.mae for point in excursions.points] == [-1.0, -2.0]


def test_excursions_ratio_is_none_without_adverse_excursion() -> None:
    trades = (_trade(net=0.05, exit_index=1, mfe_pct=0.05, mae_pct=0.0),)
    excursions = _build(trades, _frame(2)).trade_analysis.excursions

    assert excursions.mean_mae == 0.0
    assert excursions.ratio is None


def test_excursions_empty() -> None:
    excursions = _build((), _frame(2)).trade_analysis.excursions

    assert excursions.unit is PathUnit.PCT
    assert excursions.max_mfe is None
    assert excursions.max_mae is None
    assert excursions.mean_mfe is None
    assert excursions.mean_mae is None
    assert excursions.ratio is None
    assert excursions.points == ()


# ---------------------------------------------------------------- 期刊


def test_periodical_cagr_sharpe_sortino() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400)
    periodical = _build(trades, frame).periodical

    assert periodical.total_return == pytest.approx(0.07)
    assert periodical.cagr == pytest.approx((1.07) ** (365 / 9) - 1)
    returns = np.array(
        [0.0, 0.0, 0.1, 0.0, 0.0, 1_050 / 1_100 - 1, 0.0, 1_070 / 1_050 - 1, 0.0, 0.0]
    )
    assert periodical.sharpe == pytest.approx(
        float(returns.mean() / returns.std(ddof=1) * np.sqrt(365))
    )
    assert periodical.sortino == pytest.approx(
        float(
            returns.mean()
            / np.sqrt(np.mean(np.minimum(returns, 0.0) ** 2))
            * np.sqrt(365)
        )
    )


def test_periodical_period_groups_and_returns() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400)
    periods = _build(trades, frame).periodical.periods

    assert [item.period for item in periods["daily"]] == [
        "2026-01-01",
        "2026-01-04",
        "2026-01-06",
    ], "只返回有成交的周期，不补零"
    first, second, third = periods["daily"]
    assert first.pnl_u == pytest.approx(100.0)
    assert first.period_return == pytest.approx(0.1)
    assert first.realized_profit_u == pytest.approx(100.0)
    assert first.realized_loss_u == 0.0
    assert first.favorable_excursion_u == pytest.approx(120.0)
    assert first.adverse_excursion_u == pytest.approx(-30.0)
    assert second.pnl_u == pytest.approx(-50.0)
    assert second.period_return == pytest.approx(-50 / 1_100)
    assert second.realized_profit_u == 0.0
    assert second.realized_loss_u == pytest.approx(-50.0)
    assert third.pnl_u == pytest.approx(20.0)
    assert third.period_return == pytest.approx(20 / 1_050)

    weekly = periods["weekly"]
    assert [item.period for item in weekly] == ["2026-W01", "2026-W02"]
    assert weekly[0].pnl_u == pytest.approx(50.0)
    assert weekly[0].period_return == pytest.approx(0.05)
    assert weekly[0].realized_profit_u == pytest.approx(100.0)
    assert weekly[0].realized_loss_u == pytest.approx(-50.0)
    assert weekly[0].favorable_excursion_u == pytest.approx(140.0)
    assert weekly[0].adverse_excursion_u == pytest.approx(-100.0)
    assert weekly[1].pnl_u == pytest.approx(20.0)
    assert weekly[1].period_return == pytest.approx(20 / 1_050)

    quarterly = periods["quarterly"]
    assert [item.period for item in quarterly] == ["2026-Q1"]
    assert quarterly[0].pnl_u == pytest.approx(70.0)
    assert quarterly[0].period_return == pytest.approx(0.07)

    yearly = periods["yearly"]
    assert [item.period for item in yearly] == ["2026"]
    assert yearly[0].pnl_u == pytest.approx(70.0)


def test_periodical_empty_trades_has_zero_return_and_null_ratios() -> None:
    start = _ts(2025, 12, 30)
    frame = _frame(10, start=start, step=86_400)
    periodical = _build((), frame).periodical

    assert periodical.total_return == 0.0
    assert periodical.cagr == pytest.approx(0.0)
    assert periodical.sharpe is None
    assert periodical.sortino is None
    assert periodical.periods == {
        "daily": (),
        "weekly": (),
        "quarterly": (),
        "yearly": (),
    }


def test_periodical_cagr_is_none_when_final_equity_non_positive() -> None:
    start = _ts(2025, 12, 30)
    frame = _frame(4, start=start, step=86_400)
    trades = (_trade(net=-1.5, entry_index=0, exit_index=1, start=start, step=86_400),)
    periodical = _build(trades, frame).periodical

    assert periodical.cagr is None


def test_periodical_sharpe_requires_two_daily_returns() -> None:
    start = _ts(2026, 1, 1)
    frame = _frame(1, start=start, step=86_400)
    periodical = _build((), frame).periodical

    assert periodical.sharpe is None
    assert periodical.sortino is None


# ---------------------------------------------------------------- 基准


def test_benchmark_return_excess_and_curves() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400, close_start=100.0, close_step=10.0)
    benchmark = _build(trades, frame).benchmark

    assert benchmark.buy_hold_return == pytest.approx(190 / 100 - 1)
    assert benchmark.strategy_return == pytest.approx(0.07)
    assert benchmark.excess_return == pytest.approx(0.07 - 0.9)
    assert len(benchmark.curves) == 10
    first, last = benchmark.curves[0], benchmark.curves[-1]
    assert first.time == start
    assert first.strategy_pnl_u == 0.0
    assert first.benchmark_pnl_u == 0.0
    assert last.strategy_pnl_u == pytest.approx(70.0)
    assert last.benchmark_pnl_u == pytest.approx(900.0)


def test_benchmark_correlation_and_periods() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400, close_start=100.0, close_step=10.0)
    benchmark = _build(trades, frame).benchmark

    strategy_returns = np.array(
        [0.0, 0.0, 0.1, 0.0, 0.0, 1_050 / 1_100 - 1, 0.0, 1_070 / 1_050 - 1, 0.0, 0.0]
    )
    closes = np.arange(100.0, 200.0, 10.0)
    benchmark_returns = np.concatenate(([0.0], closes[1:] / closes[:-1] - 1))
    expected = float(np.corrcoef(strategy_returns, benchmark_returns)[0, 1])
    assert benchmark.correlation["daily"] == pytest.approx(expected)
    assert benchmark.correlation["weekly"] is None, "2 个周周期 < 3"
    assert benchmark.correlation["quarterly"] is None
    assert benchmark.correlation["yearly"] is None

    daily = benchmark.periods["daily"]
    assert [item.period for item in daily] == [
        "2026-01-01",
        "2026-01-04",
        "2026-01-06",
    ]
    first = daily[0]
    assert first.strategy_return == pytest.approx(0.1)
    assert first.benchmark_return == pytest.approx(100 / 1_100)
    assert first.strategy_pnl_u == pytest.approx(100.0)
    assert first.benchmark_pnl_u == pytest.approx(100.0)
    second = daily[1]
    assert second.benchmark_pnl_u == pytest.approx(100.0)
    assert second.benchmark_return == pytest.approx(100 / 1_400)
    third = daily[2]
    assert third.benchmark_return == pytest.approx(100 / 1_600)


def test_benchmark_flat_market_has_zero_correlation() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400, close_start=100.0, close_step=0.0)
    benchmark = _build(trades, frame).benchmark

    assert benchmark.buy_hold_return == 0.0
    assert benchmark.correlation["daily"] is None, "基准收益方差为 0"


def test_benchmark_empty_trades() -> None:
    start = _ts(2025, 12, 30)
    frame = _frame(10, start=start, step=86_400, close_start=100.0, close_step=10.0)
    benchmark = _build((), frame).benchmark

    assert benchmark.strategy_return == 0.0
    assert benchmark.buy_hold_return == pytest.approx(0.9)
    assert benchmark.excess_return == pytest.approx(-0.9)
    assert benchmark.periods == {
        "daily": (),
        "weekly": (),
        "quarterly": (),
        "yearly": (),
    }
    assert benchmark.curves[-1].strategy_pnl_u == 0.0


# ---------------------------------------------------------------- 增长与衰退


def test_growth_decline_segments_and_comparison() -> None:
    frame = _frame(5, start=1_000, step=300)
    trades = (
        _trade(net=0.10, entry_index=0, exit_index=1, start=1_000, step=300),
        _trade(net=-0.20, entry_index=1, exit_index=2, start=1_000, step=300),
        _trade(net=0.05, entry_index=2, exit_index=4, start=1_000, step=300),
    )
    growth = _build(trades, frame).growth_decline

    assert [
        (segment.kind, segment.start_time, segment.end_time, segment.duration_seconds)
        for segment in growth.segments
    ] == [
        ("growth", 1_000, 1_300, 300.0),
        ("decline", 1_300, 1_600, 300.0),
        ("growth", 1_600, 2_200, 600.0),
    ]
    assert [segment.amplitude_u for segment in growth.segments] == pytest.approx(
        [100.0, 200.0, 50.0]
    )
    assert [segment.amplitude_pct for segment in growth.segments] == pytest.approx(
        [0.1, 0.2, 0.05]
    )
    assert growth.avg_growth_duration_seconds == pytest.approx(450.0)
    assert growth.avg_decline_duration_seconds == pytest.approx(300.0)
    assert growth.max_drawdown == pytest.approx(-200.0)
    assert growth.max_drawdown_pct == pytest.approx(-0.2)
    assert growth.current_kind == "growth"
    assert growth.current_amplitude_pct == pytest.approx(0.05)
    assert growth.growth_max_pct == pytest.approx(0.1)
    assert growth.growth_avg_pct == pytest.approx(0.075)
    assert growth.growth_current_pct == pytest.approx(0.05)
    assert growth.decline_max_pct == pytest.approx(0.2)
    assert growth.decline_avg_pct == pytest.approx(0.2)


def test_growth_decline_groups_same_exit_time() -> None:
    frame = _frame(4, start=1_000, step=300)
    trades = (
        _trade(net=0.10, exit_index=2, start=1_000, step=300),
        _trade(net=-0.05, exit_index=2, start=1_000, step=300),
    )
    growth = _build(trades, frame).growth_decline

    assert len(growth.segments) == 1
    segment = growth.segments[0]
    assert segment.kind == "growth"
    assert segment.start_time == 1_000
    assert segment.end_time == 1_900, "末尾持平点并入当前段"
    assert segment.duration_seconds == 900.0
    assert segment.amplitude_u == pytest.approx(50.0)
    assert growth.growth_current_pct == pytest.approx(0.05)


def test_growth_decline_empty_and_flat() -> None:
    frame = _frame(4, start=1_000, step=300)
    empty = _build((), frame).growth_decline
    assert empty.segments == ()
    assert empty.avg_growth_duration_seconds is None
    assert empty.avg_decline_duration_seconds is None
    assert empty.current_kind is None
    assert empty.current_amplitude_pct is None
    assert empty.growth_max_pct is None
    assert empty.decline_max_pct is None
    assert empty.max_drawdown == 0.0

    flat_trades = (
        _trade(net=0.0, exit_index=1, start=1_000, step=300),
        _trade(net=0.0, exit_index=2, start=1_000, step=300),
    )
    flat = _build(flat_trades, frame).growth_decline
    assert flat.segments == (), "权益不变不产生涨势或回撤段"
    assert flat.current_kind is None


def test_growth_decline_decline_current_state() -> None:
    frame = _frame(4, start=1_000, step=300)
    trades = (
        _trade(net=0.10, exit_index=1, start=1_000, step=300),
        _trade(net=-0.05, exit_index=2, start=1_000, step=300),
    )
    growth = _build(trades, frame).growth_decline

    assert growth.current_kind == "decline"
    assert growth.current_amplitude_pct == pytest.approx(50 / 1_000), (
        "幅度相对初始资金，而不是相对峰值"
    )
    assert growth.growth_current_pct is None, "当前处于回撤时没有当前上涨"
    assert growth.growth_max_pct == pytest.approx(0.1)


# ---------------------------------------------------------------- 集成与边界


def test_analytics_is_idempotent() -> None:
    start = _ts(2025, 12, 30)
    trades = _daily_trades(start)
    frame = _frame(10, start=start, step=86_400)

    assert _build(trades, frame) == _build(trades, frame)


def test_empty_frame_returns_empty_analytics() -> None:
    analytics = _build((), _frame(0))

    assert analytics.benchmark.curves == ()
    assert analytics.benchmark.buy_hold_return == 0.0
    assert analytics.benchmark.correlation == {
        "daily": None,
        "weekly": None,
        "quarterly": None,
        "yearly": None,
    }
    assert analytics.periodical.cagr is None
    assert analytics.periodical.periods == {
        "daily": (),
        "weekly": (),
        "quarterly": (),
        "yearly": (),
    }
    assert analytics.growth_decline.segments == ()
    assert analytics.trade_analysis.distribution.bins == ()
    assert analytics.trade_analysis.excursions.points == ()


def test_strategy_notional_account_flows_into_analytics() -> None:
    start = _ts(2025, 12, 30)
    trades = (
        _trade(
            net=0.10,
            notional=10.0,
            entry_index=0,
            exit_index=1,
            start=start,
            step=86_400,
        ),
    )
    frame = _frame(3, start=start, step=86_400)
    config = _config(sizing=AccountSizing.STRATEGY_NOTIONAL, initial_capital=500.0)
    analytics = _build(trades, frame, config)

    assert analytics.periodical.total_return == pytest.approx(1.0 / 500.0)
    assert analytics.benchmark.strategy_return == pytest.approx(1.0 / 500.0)
    assert analytics.growth_decline.growth_max_pct == pytest.approx(1.0 / 500.0)
