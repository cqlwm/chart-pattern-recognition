"""L4.7 回测展示派生分析：分布、连续、时间形态、波动幅度、期刊、基准与增长衰退。

全部为纯函数：输入为已平仓成交、行情帧与账户派生层；不触网、不读盘，
不改变研究口径与 `spec_hash`。口径见
`.memory/57-tradingview-backtest-alignment-design.md` 第四节。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import ceil, sqrt
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from .account import (
    AccountConfig,
    AccountCurve,
    bar_equity,
    sample_indices,
    trade_notional_u,
    trade_pnl_u,
)
from .contracts import PathUnit, StrategyTrade
from .stats import BacktestStats

PeriodGranularity = Literal["daily", "weekly", "quarterly", "yearly"]
_GRANULARITIES: tuple[PeriodGranularity, ...] = (
    "daily",
    "weekly",
    "quarterly",
    "yearly",
)
_MAX_BINS = 30
_MIN_BINS = 10
_TOP_TRADES = 5
_ANNUALIZATION = sqrt(365.0)


@dataclass(frozen=True, slots=True)
class BenchmarkPoint:
    time: int
    strategy_pnl_u: float
    benchmark_pnl_u: float


@dataclass(frozen=True, slots=True)
class BenchmarkPeriod:
    period: str
    strategy_return: float
    benchmark_return: float
    strategy_pnl_u: float
    benchmark_pnl_u: float


@dataclass(frozen=True, slots=True)
class BenchmarkStats:
    strategy_return: float
    buy_hold_return: float
    excess_return: float
    correlation: dict[str, float | None]
    curves: tuple[BenchmarkPoint, ...]
    periods: dict[str, tuple[BenchmarkPeriod, ...]]


@dataclass(frozen=True, slots=True)
class PeriodStats:
    period: str
    pnl_u: float
    period_return: float
    realized_profit_u: float
    realized_loss_u: float
    favorable_excursion_u: float
    adverse_excursion_u: float


@dataclass(frozen=True, slots=True)
class PeriodicalStats:
    cagr: float | None
    total_return: float
    sharpe: float | None
    sortino: float | None
    periods: dict[str, tuple[PeriodStats, ...]]


@dataclass(frozen=True, slots=True)
class GrowthSegment:
    kind: Literal["growth", "decline"]
    start_time: int
    end_time: int
    duration_seconds: float
    amplitude_u: float
    amplitude_pct: float


@dataclass(frozen=True, slots=True)
class GrowthDeclineStats:
    avg_growth_duration_seconds: float | None
    avg_decline_duration_seconds: float | None
    max_drawdown: float
    max_drawdown_pct: float
    current_kind: Literal["growth", "decline"] | None
    current_amplitude_pct: float | None
    growth_max_pct: float | None
    growth_avg_pct: float | None
    growth_current_pct: float | None
    decline_max_pct: float | None
    decline_avg_pct: float | None
    segments: tuple[GrowthSegment, ...]


@dataclass(frozen=True, slots=True)
class DistributionBin:
    lower: float
    upper: float
    all_count: int
    long_count: int
    short_count: int


@dataclass(frozen=True, slots=True)
class DistributionStats:
    bin_width: float
    bins: tuple[DistributionBin, ...]
    expectancy_pct: float
    expectancy_u: float
    outlier_pnl_pct: float
    outlier_pnl_u: float
    break_even: int
    break_even_share: float


@dataclass(frozen=True, slots=True)
class TradeBrief:
    number: int
    entry_time: int
    direction: int
    net: float
    pnl_u: float


@dataclass(frozen=True, slots=True)
class StreakRun:
    kind: Literal["win", "loss"]
    length: int
    start_trade: int
    end_trade: int


@dataclass(frozen=True, slots=True)
class StreakStats:
    longest_win: int
    longest_loss: int
    avg_win: float | None
    avg_loss: float | None
    runs: tuple[StreakRun, ...]
    best_trades: tuple[TradeBrief, ...]
    worst_trades: tuple[TradeBrief, ...]


@dataclass(frozen=True, slots=True)
class TimeBucket:
    key: int
    n: int
    net: float
    wins: int
    losses: int
    win_rate: float


@dataclass(frozen=True, slots=True)
class TimePatternStats:
    best_entry_hour: int | None
    best_entry_weekday: int | None
    best_entry_month: int | None
    avg_duration_seconds: float
    by_hour: tuple[TimeBucket, ...]
    by_weekday: tuple[TimeBucket, ...]
    by_month: tuple[TimeBucket, ...]


@dataclass(frozen=True, slots=True)
class ExcursionPoint:
    number: int
    net: float
    mfe: float
    mae: float


@dataclass(frozen=True, slots=True)
class ExcursionStats:
    unit: PathUnit
    max_mfe: float | None
    max_mae: float | None
    mean_mfe: float | None
    mean_mae: float | None
    ratio: float | None
    points: tuple[ExcursionPoint, ...]


@dataclass(frozen=True, slots=True)
class TradeAnalysis:
    distribution: DistributionStats
    streaks: StreakStats
    time_patterns: TimePatternStats
    excursions: ExcursionStats


@dataclass(frozen=True, slots=True)
class BacktestAnalytics:
    account: AccountCurve
    benchmark: BenchmarkStats
    periodical: PeriodicalStats
    growth_decline: GrowthDeclineStats
    trade_analysis: TradeAnalysis


def build_analytics(
    trades: Sequence[StrategyTrade],
    frame: DataFrame,
    stats: BacktestStats,
    account: AccountCurve,
    config: AccountConfig,
) -> BacktestAnalytics:
    """由全量已平仓成交与行情帧派生展示分析；空帧返回空分析。"""
    ordered = _ordered_trades(trades)
    times = frame["time"].to_numpy(dtype=np.int64)
    if len(times) == 0:
        return _empty_analytics(account, stats.path_unit)

    closes = frame["close"].to_numpy(dtype=np.float64)
    equity = bar_equity(trades, frame, config)
    dts = [datetime.fromtimestamp(int(value), tz=UTC) for value in times]
    tables = {
        granularity: _period_table(ordered, dts, closes, config, granularity)
        for granularity in _GRANULARITIES
    }
    return BacktestAnalytics(
        account=account,
        benchmark=_benchmark(times, closes, equity, account, config, tables),
        periodical=_periodical(times, equity, account, config, tables),
        growth_decline=_growth_decline(ordered, times, account, config),
        trade_analysis=TradeAnalysis(
            distribution=_distribution(ordered, stats, config),
            streaks=_streaks(ordered, config),
            time_patterns=_time_patterns(ordered),
            excursions=_excursions(ordered, stats.path_unit),
        ),
    )


# ---------------------------------------------------------------- 通用


def _ordered_trades(
    trades: Sequence[StrategyTrade],
) -> tuple[tuple[int, StrategyTrade], ...]:
    """按 (exit_time, entry_time, exit_index) 排序并编号（1-based 全量序号）。"""
    ordered = sorted(
        trades, key=lambda trade: (trade.exit_time, trade.entry_time, trade.exit_index)
    )
    return tuple((number, trade) for number, trade in enumerate(ordered, start=1))


def _mean_optional(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _max_optional(values: Sequence[float]) -> float | None:
    return max(values) if values else None


# ---------------------------------------------------------------- 分布


def _distribution(
    ordered: Sequence[tuple[int, StrategyTrade]],
    stats: BacktestStats,
    config: AccountConfig,
) -> DistributionStats:
    n = len(ordered)
    if n == 0:
        return DistributionStats(
            bin_width=0.0,
            bins=(),
            expectancy_pct=0.0,
            expectancy_u=0.0,
            outlier_pnl_pct=0.0,
            outlier_pnl_u=0.0,
            break_even=0,
            break_even_share=0.0,
        )
    nets = np.asarray([trade.net for _, trade in ordered], dtype=np.float64)
    pnls = np.asarray(
        [trade_pnl_u(trade, config) for _, trade in ordered], dtype=np.float64
    )
    bins, bin_width = _histogram(ordered, nets)
    mean_net = float(stats.mean_net)
    outlier_pnl_pct = 0.0
    outlier_pnl_u = 0.0
    if n >= 3:
        std = float(nets.std(ddof=1))
        if std > 0.0:
            mask = np.abs(nets - mean_net) > 2.0 * std
            outlier_pnl_pct = float(nets[mask].sum())
            outlier_pnl_u = float(pnls[mask].sum())
    break_even = int(np.count_nonzero(nets == 0.0))
    return DistributionStats(
        bin_width=bin_width,
        bins=bins,
        expectancy_pct=mean_net,
        expectancy_u=float(pnls.mean()),
        outlier_pnl_pct=outlier_pnl_pct,
        outlier_pnl_u=outlier_pnl_u,
        break_even=break_even,
        break_even_share=float(break_even / n),
    )


def _histogram(
    ordered: Sequence[tuple[int, StrategyTrade]],
    nets: NDArray[np.float64],
) -> tuple[tuple[DistributionBin, ...], float]:
    n = len(ordered)
    low = float(nets.min())
    high = float(nets.max())
    if n == 1 or high <= low:
        long_count = sum(1 for _, trade in ordered if trade.direction > 0)
        short_count = sum(1 for _, trade in ordered if trade.direction < 0)
        return (
            DistributionBin(
                lower=low,
                upper=high,
                all_count=n,
                long_count=long_count,
                short_count=short_count,
            ),
        ), 0.0
    count = min(_MAX_BINS, max(_MIN_BINS, ceil(sqrt(n))))
    width = (high - low) / count
    all_counts = [0] * count
    long_counts = [0] * count
    short_counts = [0] * count
    for index, (_, trade) in enumerate(ordered):
        value = float(nets[index])
        bucket = min(count - 1, max(0, int((value - low) / width)))
        all_counts[bucket] += 1
        if trade.direction > 0:
            long_counts[bucket] += 1
        elif trade.direction < 0:
            short_counts[bucket] += 1
    bins = tuple(
        DistributionBin(
            lower=low + index * width,
            upper=low + (index + 1) * width,
            all_count=all_counts[index],
            long_count=long_counts[index],
            short_count=short_counts[index],
        )
        for index in range(count)
    )
    return bins, float(width)


# ---------------------------------------------------------------- 连续


def _streaks(
    ordered: Sequence[tuple[int, StrategyTrade]], config: AccountConfig
) -> StreakStats:
    runs: list[StreakRun] = []
    current_kind: Literal["win", "loss"] | None = None
    current_length = 0
    current_start = 0
    for number, trade in ordered:
        kind: Literal["win", "loss"] | None
        if trade.net > 0.0:
            kind = "win"
        elif trade.net < 0.0:
            kind = "loss"
        else:
            kind = None
        if kind is None:
            if current_kind is not None:
                runs.append(
                    StreakRun(
                        kind=current_kind,
                        length=current_length,
                        start_trade=current_start,
                        end_trade=number - 1,
                    )
                )
                current_kind = None
                current_length = 0
            continue
        if kind == current_kind:
            current_length += 1
        else:
            if current_kind is not None:
                runs.append(
                    StreakRun(
                        kind=current_kind,
                        length=current_length,
                        start_trade=current_start,
                        end_trade=number - 1,
                    )
                )
            current_kind = kind
            current_length = 1
            current_start = number
    if current_kind is not None:
        runs.append(
            StreakRun(
                kind=current_kind,
                length=current_length,
                start_trade=current_start,
                end_trade=len(ordered),
            )
        )
    win_lengths = [float(run.length) for run in runs if run.kind == "win"]
    loss_lengths = [float(run.length) for run in runs if run.kind == "loss"]
    briefs = [
        TradeBrief(
            number=number,
            entry_time=int(trade.entry_time),
            direction=int(trade.direction),
            net=float(trade.net),
            pnl_u=float(trade_pnl_u(trade, config)),
        )
        for number, trade in ordered
    ]
    best = tuple(
        sorted(briefs, key=lambda item: (-item.net, item.number))[:_TOP_TRADES]
    )
    worst = tuple(
        sorted(briefs, key=lambda item: (item.net, item.number))[:_TOP_TRADES]
    )
    return StreakStats(
        longest_win=max((run.length for run in runs if run.kind == "win"), default=0),
        longest_loss=max((run.length for run in runs if run.kind == "loss"), default=0),
        avg_win=_mean_optional(win_lengths),
        avg_loss=_mean_optional(loss_lengths),
        runs=tuple(runs),
        best_trades=best,
        worst_trades=worst,
    )


# ---------------------------------------------------------------- 时间形态


@dataclass(slots=True)
class _BucketAccumulator:
    n: int = 0
    net: float = 0.0
    wins: int = 0
    losses: int = 0

    def add(self, net: float) -> None:
        self.n += 1
        self.net += net
        if net > 0.0:
            self.wins += 1
        elif net < 0.0:
            self.losses += 1


def _time_patterns(ordered: Sequence[tuple[int, StrategyTrade]]) -> TimePatternStats:
    hours = {hour: _BucketAccumulator() for hour in range(24)}
    weekdays = {day: _BucketAccumulator() for day in range(7)}
    months = {month: _BucketAccumulator() for month in range(1, 13)}
    durations: list[float] = []
    for _, trade in ordered:
        moment = datetime.fromtimestamp(int(trade.entry_time), tz=UTC)
        hours[moment.hour].add(trade.net)
        weekdays[moment.weekday()].add(trade.net)
        months[moment.month].add(trade.net)
        durations.append(float(trade.exit_time - trade.entry_time))
    return TimePatternStats(
        best_entry_hour=_best_bucket(hours),
        best_entry_weekday=_best_bucket(weekdays),
        best_entry_month=_best_bucket(months),
        avg_duration_seconds=float(np.mean(durations)) if durations else 0.0,
        by_hour=tuple(_time_bucket(key, acc) for key, acc in hours.items()),
        by_weekday=tuple(_time_bucket(key, acc) for key, acc in weekdays.items()),
        by_month=tuple(_time_bucket(key, acc) for key, acc in months.items()),
    )


def _time_bucket(key: int, acc: _BucketAccumulator) -> TimeBucket:
    return TimeBucket(
        key=key,
        n=acc.n,
        net=acc.net,
        wins=acc.wins,
        losses=acc.losses,
        win_rate=(acc.wins / acc.n) if acc.n > 0 else 0.0,
    )


def _best_bucket(buckets: dict[int, _BucketAccumulator]) -> int | None:
    best_key: int | None = None
    best_net = float("-inf")
    for key in sorted(buckets):
        acc = buckets[key]
        if acc.n == 0:
            continue
        if acc.net > best_net:
            best_net = acc.net
            best_key = key
    return best_key


# ---------------------------------------------------------------- 波动幅度


def _excursions(
    ordered: Sequence[tuple[int, StrategyTrade]], unit: PathUnit
) -> ExcursionStats:
    if not ordered:
        return ExcursionStats(
            unit=unit,
            max_mfe=None,
            max_mae=None,
            mean_mfe=None,
            mean_mae=None,
            ratio=None,
            points=(),
        )
    points: list[ExcursionPoint] = []
    mfe_values: list[float] = []
    mae_values: list[float] = []
    for number, trade in ordered:
        if unit is PathUnit.R:
            raw_mfe = trade.mfe_r
            raw_mae = trade.mae_r
            mfe = 0.0 if raw_mfe is None else float(raw_mfe)
            mae = 0.0 if raw_mae is None else float(raw_mae)
        else:
            mfe = float(trade.mfe_pct)
            mae = float(trade.mae_pct)
        points.append(
            ExcursionPoint(number=number, net=float(trade.net), mfe=mfe, mae=mae)
        )
        mfe_values.append(max(0.0, mfe))
        mae_values.append(abs(mae))
    mean_mfe = float(np.mean(mfe_values))
    mean_mae = float(np.mean(mae_values))
    ratio = (mean_mfe / mean_mae) if mean_mae > 0.0 else None
    return ExcursionStats(
        unit=unit,
        max_mfe=float(max(mfe_values)),
        max_mae=float(max(mae_values)),
        mean_mfe=mean_mfe,
        mean_mae=mean_mae,
        ratio=ratio,
        points=tuple(points),
    )


# ---------------------------------------------------------------- 周期网格


@dataclass(frozen=True, slots=True)
class _PeriodTable:
    grid: tuple[str, ...]
    strategy_pnl: dict[str, float]
    strategy_return: dict[str, float]
    benchmark_pnl: dict[str, float]
    benchmark_return: dict[str, float]
    trades_by_key: dict[str, tuple[tuple[int, StrategyTrade], ...]]


def _period_key(moment: datetime, granularity: PeriodGranularity) -> str:
    if granularity == "daily":
        return moment.strftime("%Y-%m-%d")
    if granularity == "weekly":
        iso = moment.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if granularity == "quarterly":
        quarter = (moment.month - 1) // 3 + 1
        return f"{moment.year}-Q{quarter}"
    return f"{moment.year}"


def _period_keys(
    first: datetime, last: datetime, granularity: PeriodGranularity
) -> list[str]:
    if granularity == "daily":
        keys: list[str] = []
        cursor = first.date()
        end = last.date()
        while cursor <= end:
            keys.append(cursor.strftime("%Y-%m-%d"))
            cursor += timedelta(days=1)
        return keys
    if granularity == "weekly":
        keys = []
        cursor_date = first.date() - timedelta(days=first.weekday())
        end = last.date()
        while cursor_date <= end:
            iso = cursor_date.isocalendar()
            keys.append(f"{iso.year}-W{iso.week:02d}")
            cursor_date += timedelta(days=7)
        return keys
    if granularity == "quarterly":
        keys = []
        year = first.year
        quarter_index = (first.month - 1) // 3
        last_year = last.year
        last_quarter_index = (last.month - 1) // 3
        while (year, quarter_index) <= (last_year, last_quarter_index):
            keys.append(f"{year}-Q{quarter_index + 1}")
            quarter_index += 1
            if quarter_index == 4:
                quarter_index = 0
                year += 1
        return keys
    return [str(year) for year in range(first.year, last.year + 1)]


def _period_table(
    ordered: Sequence[tuple[int, StrategyTrade]],
    dts: Sequence[datetime],
    closes: NDArray[np.float64],
    config: AccountConfig,
    granularity: PeriodGranularity,
) -> _PeriodTable:
    grid = _period_keys(dts[0], dts[-1], granularity)
    close_by_key: dict[str, float] = {}
    for moment, close in zip(dts, closes):
        close_by_key[_period_key(moment, granularity)] = float(close)

    initial = config.initial_capital
    close0 = float(closes[0])
    current_close = close0
    previous_equity = initial
    benchmark_pnl: dict[str, float] = {}
    benchmark_return: dict[str, float] = {}
    for key in grid:
        current_close = close_by_key.get(key, current_close)
        equity = initial * current_close / close0 if close0 > 0.0 else initial
        pnl = equity - previous_equity
        benchmark_pnl[key] = pnl
        benchmark_return[key] = (
            pnl / previous_equity if previous_equity > 0.0 else 0.0
        )
        previous_equity = equity

    trades_by_key: dict[str, list[tuple[int, StrategyTrade]]] = {}
    for number, trade in ordered:
        key = _period_key(
            datetime.fromtimestamp(int(trade.exit_time), tz=UTC), granularity
        )
        trades_by_key.setdefault(key, []).append((number, trade))

    strategy_pnl: dict[str, float] = {}
    strategy_return: dict[str, float] = {}
    equity_before = initial
    for key in grid:
        items = trades_by_key.get(key, [])
        pnl = sum(trade_pnl_u(trade, config) for _, trade in items)
        strategy_pnl[key] = pnl
        strategy_return[key] = pnl / equity_before if equity_before > 0.0 else 0.0
        equity_before += pnl

    return _PeriodTable(
        grid=tuple(grid),
        strategy_pnl=strategy_pnl,
        strategy_return=strategy_return,
        benchmark_pnl=benchmark_pnl,
        benchmark_return=benchmark_return,
        trades_by_key={key: tuple(items) for key, items in trades_by_key.items()},
    )


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    x = np.asarray(xs, dtype=np.float64)
    y = np.asarray(ys, dtype=np.float64)
    if float(x.std(ddof=1)) == 0.0 or float(y.std(ddof=1)) == 0.0:
        return None
    corr = float(np.corrcoef(x, y)[0, 1])
    return corr if np.isfinite(corr) else None


# ---------------------------------------------------------------- 期刊


def _daily_returns(
    times: NDArray[np.int64], equity: NDArray[np.float64], initial: float
) -> NDArray[np.float64]:
    first = datetime.fromtimestamp(int(times[0]), tz=UTC).date()
    last = datetime.fromtimestamp(int(times[-1]), tz=UTC).date()
    last_by_date: dict[date, float] = {}
    for time_value, value in zip(times, equity):
        day = datetime.fromtimestamp(int(time_value), tz=UTC).date()
        last_by_date[day] = float(value)
    day_equities: list[float] = []
    current = initial
    cursor = first
    while cursor <= last:
        current = last_by_date.get(cursor, current)
        day_equities.append(current)
        cursor += timedelta(days=1)
    previous = np.asarray([initial, *day_equities[:-1]], dtype=np.float64)
    current_values = np.asarray(day_equities, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = np.where(
            previous > 0.0, current_values / previous - 1.0, 0.0
        )
    return returns


def _cagr(
    times: NDArray[np.int64], final_equity: float, initial: float
) -> float | None:
    if final_equity <= 0.0:
        return None
    days = max(1.0, (int(times[-1]) - int(times[0])) / 86_400.0)
    return float((final_equity / initial) ** (365.0 / days) - 1.0)


def _sharpe(returns: NDArray[np.float64]) -> float | None:
    if returns.size < 2:
        return None
    std = float(returns.std(ddof=1))
    if std == 0.0:
        return None
    return float(returns.mean() / std * _ANNUALIZATION)


def _sortino(returns: NDArray[np.float64]) -> float | None:
    if returns.size == 0:
        return None
    downside = float(np.sqrt(np.mean(np.minimum(returns, 0.0) ** 2)))
    if downside == 0.0:
        return None
    return float(returns.mean() / downside * _ANNUALIZATION)


def _periodical(
    times: NDArray[np.int64],
    equity: NDArray[np.float64],
    account: AccountCurve,
    config: AccountConfig,
    tables: dict[str, _PeriodTable],
) -> PeriodicalStats:
    periods: dict[str, tuple[PeriodStats, ...]] = {}
    for granularity in _GRANULARITIES:
        table = tables[granularity]
        rows: list[PeriodStats] = []
        for key, items in table.trades_by_key.items():
            pnls = [trade_pnl_u(trade, config) for _, trade in items]
            rows.append(
                PeriodStats(
                    period=key,
                    pnl_u=float(sum(pnls)),
                    period_return=table.strategy_return.get(key, 0.0),
                    realized_profit_u=float(sum(p for p in pnls if p > 0.0)),
                    realized_loss_u=float(sum(p for p in pnls if p < 0.0)),
                    favorable_excursion_u=float(
                        sum(
                            trade.mfe_pct * trade_notional_u(trade, config)
                            for _, trade in items
                        )
                    ),
                    adverse_excursion_u=float(
                        sum(
                            trade.mae_pct * trade_notional_u(trade, config)
                            for _, trade in items
                        )
                    ),
                )
            )
        periods[granularity] = tuple(rows)

    returns = _daily_returns(times, equity, config.initial_capital)
    return PeriodicalStats(
        cagr=_cagr(times, account.final_equity, config.initial_capital),
        total_return=account.total_return,
        sharpe=_sharpe(returns),
        sortino=_sortino(returns),
        periods=periods,
    )


# ---------------------------------------------------------------- 基准


def _benchmark(
    times: NDArray[np.int64],
    closes: NDArray[np.float64],
    equity: NDArray[np.float64],
    account: AccountCurve,
    config: AccountConfig,
    tables: dict[str, _PeriodTable],
) -> BenchmarkStats:
    initial = config.initial_capital
    close0 = float(closes[0])
    buy_hold_return = float(closes[-1] / close0 - 1.0) if close0 > 0.0 else 0.0
    strategy_return = account.total_return
    indices = sample_indices(len(times))
    curves = tuple(
        BenchmarkPoint(
            time=int(times[index]),
            strategy_pnl_u=float(equity[index] - initial),
            benchmark_pnl_u=(
                float(initial * closes[index] / close0 - initial)
                if close0 > 0.0
                else 0.0
            ),
        )
        for index in indices
    )
    correlation: dict[str, float | None] = {}
    periods: dict[str, tuple[BenchmarkPeriod, ...]] = {}
    for granularity in _GRANULARITIES:
        table = tables[granularity]
        correlation[granularity] = _pearson(
            [table.strategy_return[key] for key in table.grid],
            [table.benchmark_return[key] for key in table.grid],
        )
        periods[granularity] = tuple(
            BenchmarkPeriod(
                period=key,
                strategy_return=table.strategy_return.get(key, 0.0),
                benchmark_return=table.benchmark_return.get(key, 0.0),
                strategy_pnl_u=table.strategy_pnl.get(key, 0.0),
                benchmark_pnl_u=table.benchmark_pnl.get(key, 0.0),
            )
            for key in table.trades_by_key
        )
    return BenchmarkStats(
        strategy_return=strategy_return,
        buy_hold_return=buy_hold_return,
        excess_return=strategy_return - buy_hold_return,
        correlation=correlation,
        curves=curves,
        periods=periods,
    )


# ---------------------------------------------------------------- 增长与衰退


def _growth_decline(
    ordered: Sequence[tuple[int, StrategyTrade]],
    times: NDArray[np.int64],
    account: AccountCurve,
    config: AccountConfig,
) -> GrowthDeclineStats:
    initial = config.initial_capital
    start_time = int(times[0])
    end_time = int(times[-1])
    events: dict[int, float] = {}
    for _, trade in ordered:
        moment = int(trade.exit_time)
        events[moment] = events.get(moment, 0.0) + trade_pnl_u(trade, config)

    points: list[tuple[int, float]] = [(start_time, initial)]
    value = initial
    for moment in sorted(events):
        value += events[moment]
        if points[-1][0] == moment:
            points[-1] = (moment, value)
        else:
            points.append((moment, value))
    if points[-1][0] < end_time:
        points.append((end_time, value))

    segments: list[GrowthSegment] = []
    direction = 0
    segment_start = 0
    for index in range(1, len(points)):
        delta = points[index][1] - points[index - 1][1]
        if delta == 0.0:
            continue
        step = 1 if delta > 0.0 else -1
        if direction == 0:
            direction = step
            segment_start = index - 1
        elif step != direction:
            segments.append(
                _growth_segment(points, segment_start, index - 1, direction, initial)
            )
            direction = step
            segment_start = index - 1
    if direction != 0:
        segments.append(
            _growth_segment(points, segment_start, len(points) - 1, direction, initial)
        )

    growth = [segment for segment in segments if segment.kind == "growth"]
    decline = [segment for segment in segments if segment.kind == "decline"]
    last = segments[-1] if segments else None
    sampled = tuple(
        segments[index] for index in sample_indices(len(segments))
    )
    return GrowthDeclineStats(
        avg_growth_duration_seconds=_mean_optional(
            [segment.duration_seconds for segment in growth]
        ),
        avg_decline_duration_seconds=_mean_optional(
            [segment.duration_seconds for segment in decline]
        ),
        max_drawdown=account.max_drawdown,
        max_drawdown_pct=account.max_drawdown_pct,
        current_kind=last.kind if last is not None else None,
        current_amplitude_pct=last.amplitude_pct if last is not None else None,
        growth_max_pct=_max_optional(
            [segment.amplitude_pct for segment in growth]
        ),
        growth_avg_pct=_mean_optional([segment.amplitude_pct for segment in growth]),
        growth_current_pct=(
            last.amplitude_pct
            if last is not None and last.kind == "growth"
            else None
        ),
        decline_max_pct=_max_optional(
            [segment.amplitude_pct for segment in decline]
        ),
        decline_avg_pct=_mean_optional(
            [segment.amplitude_pct for segment in decline]
        ),
        segments=sampled,
    )


def _growth_segment(
    points: Sequence[tuple[int, float]],
    start: int,
    end: int,
    direction: int,
    initial: float,
) -> GrowthSegment:
    start_time, start_equity = points[start]
    end_time, end_equity = points[end]
    amplitude_u = abs(end_equity - start_equity)
    return GrowthSegment(
        kind="growth" if direction > 0 else "decline",
        start_time=int(start_time),
        end_time=int(end_time),
        duration_seconds=float(end_time - start_time),
        amplitude_u=float(amplitude_u),
        amplitude_pct=float(amplitude_u / initial),
    )


# ---------------------------------------------------------------- 空结果


def _empty_analytics(account: AccountCurve, unit: PathUnit) -> BacktestAnalytics:
    return BacktestAnalytics(
        account=account,
        benchmark=BenchmarkStats(
            strategy_return=account.total_return,
            buy_hold_return=0.0,
            excess_return=account.total_return,
            correlation={granularity: None for granularity in _GRANULARITIES},
            curves=(),
            periods={granularity: () for granularity in _GRANULARITIES},
        ),
        periodical=PeriodicalStats(
            cagr=None,
            total_return=account.total_return,
            sharpe=None,
            sortino=None,
            periods={granularity: () for granularity in _GRANULARITIES},
        ),
        growth_decline=GrowthDeclineStats(
            avg_growth_duration_seconds=None,
            avg_decline_duration_seconds=None,
            max_drawdown=account.max_drawdown,
            max_drawdown_pct=account.max_drawdown_pct,
            current_kind=None,
            current_amplitude_pct=None,
            growth_max_pct=None,
            growth_avg_pct=None,
            growth_current_pct=None,
            decline_max_pct=None,
            decline_avg_pct=None,
            segments=(),
        ),
        trade_analysis=TradeAnalysis(
            distribution=DistributionStats(
                bin_width=0.0,
                bins=(),
                expectancy_pct=0.0,
                expectancy_u=0.0,
                outlier_pnl_pct=0.0,
                outlier_pnl_u=0.0,
                break_even=0,
                break_even_share=0.0,
            ),
            streaks=StreakStats(
                longest_win=0,
                longest_loss=0,
                avg_win=None,
                avg_loss=None,
                runs=(),
                best_trades=(),
                worst_trades=(),
            ),
            time_patterns=TimePatternStats(
                best_entry_hour=None,
                best_entry_weekday=None,
                best_entry_month=None,
                avg_duration_seconds=0.0,
                by_hour=tuple(
                    TimeBucket(
                        key=hour, n=0, net=0.0, wins=0, losses=0, win_rate=0.0
                    )
                    for hour in range(24)
                ),
                by_weekday=tuple(
                    TimeBucket(
                        key=day, n=0, net=0.0, wins=0, losses=0, win_rate=0.0
                    )
                    for day in range(7)
                ),
                by_month=tuple(
                    TimeBucket(
                        key=month, n=0, net=0.0, wins=0, losses=0, win_rate=0.0
                    )
                    for month in range(1, 13)
                ),
            ),
            excursions=ExcursionStats(
                unit=unit,
                max_mfe=None,
                max_mae=None,
                mean_mfe=None,
                mean_mae=None,
                ratio=None,
                points=(),
            ),
        ),
    )
