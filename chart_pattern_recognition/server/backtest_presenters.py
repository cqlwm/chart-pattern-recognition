"""策略清单与回测结果的 DTO 组装（不依赖 FastAPI）。"""

from __future__ import annotations

from ..strategy import (
    AccountCurve,
    BacktestAnalytics,
    BacktestRun,
    BenchmarkStats,
    CurvePoint,
    DistributionStats,
    ExcursionStats,
    GrowthDeclineStats,
    PeriodicalStats,
    Strategy,
    StrategyTrade,
    StreakStats,
    TimeBucket,
    TimePatternStats,
    TradeAnalysis,
    TradeBrief,
    open_position_pnl_u,
    trade_pnl_u,
)
from ..strategy.money_management import simulate_equity_fraction
from .strategy_schemas import (
    AccountAnalyticsDTO,
    AccountStatsDTO,
    BacktestAnalyticsDTO,
    BacktestOpenPositionDTO,
    BacktestResponse,
    BacktestStatsDTO,
    BacktestTradeDTO,
    BacktestWindowDTO,
    BenchmarkDTO,
    BenchmarkPeriodDTO,
    BenchmarkPointDTO,
    CurvePointDTO,
    DistributionBinDTO,
    DistributionDTO,
    EquityPointDTO,
    ExcursionPointDTO,
    ExcursionsDTO,
    GrowthDeclineDTO,
    GrowthSegmentDTO,
    LedgerStatusDTO,
    PeriodicalDTO,
    PeriodStatsDTO,
    PnlBreakdownDTO,
    StrategyParamDTO,
    StrategyRowDTO,
    StreakRunDTO,
    StreaksDTO,
    TimeBucketDTO,
    TimePatternsDTO,
    TradeAnalysisDTO,
    TradeBriefDTO,
)


def strategy_row_dto(strategy: Strategy) -> StrategyRowDTO:
    return StrategyRowDTO(
        id=strategy.id,
        name=strategy.name,
        description=strategy.description,
        version=strategy.version,
        family=strategy.family,
        intervals=list(strategy.intervals),
        requires_htf=strategy.requires_htf,
        exit_mode=strategy.exit_mode,
        params=[
            StrategyParamDTO(
                name=spec.name,
                label=spec.label,
                kind=spec.kind,
                default=spec.default,
                min=spec.min,
                max=spec.max,
                step=spec.step,
            )
            for spec in strategy.params
        ],
    )


def account_stats(
    trades: tuple[StrategyTrade, ...], risk_pct: float
) -> AccountStatsDTO:
    rows = [
        (trade.exit_time, float(trade.r_net))
        for trade in trades
        if trade.r_net is not None
    ]
    simulation = simulate_equity_fraction(rows, initial=10_000.0, risk=risk_pct / 100.0)
    return AccountStatsDTO(
        initial_capital=simulation.initial,
        risk_pct=risk_pct,
        n=simulation.n,
        final=simulation.final,
        low=simulation.low,
        high=simulation.high,
        max_drawdown=simulation.max_drawdown,
        total_return=simulation.total_return,
        worst_trade=simulation.worst_trade,
    )


def _curve_points(points: tuple[CurvePoint, ...]) -> list[CurvePointDTO]:
    return [CurvePointDTO(time=point.time, value=point.value) for point in points]


def account_analytics_dto(curve: AccountCurve) -> AccountAnalyticsDTO:
    config = curve.config
    return AccountAnalyticsDTO(
        initial_capital=config.initial_capital,
        sizing=config.sizing.value,
        order_notional=config.order_notional,
        leverage_long=config.leverage_long,
        leverage_short=config.leverage_short,
        final_equity=curve.final_equity,
        total_pnl=curve.total_pnl,
        total_return=curve.total_return,
        max_drawdown=curve.max_drawdown,
        max_drawdown_pct=curve.max_drawdown_pct,
        avg_margin_used=curve.avg_margin_used,
        margin_efficiency=curve.margin_efficiency,
        margin_calls=curve.margin_calls,
        margin_call_bars=curve.margin_call_bars,
        total_liquidations=curve.total_liquidations,
        equity_curve=_curve_points(curve.equity_curve),
        drawdown_curve=_curve_points(curve.drawdown_curve),
        margin_curve=_curve_points(curve.margin_curve),
        margin_utilization_curve=_curve_points(curve.margin_utilization_curve),
    )


def _benchmark_dto(benchmark: BenchmarkStats) -> BenchmarkDTO:
    return BenchmarkDTO(
        strategy_return=benchmark.strategy_return,
        buy_hold_return=benchmark.buy_hold_return,
        excess_return=benchmark.excess_return,
        correlation=dict(benchmark.correlation),
        curves=[
            BenchmarkPointDTO(
                time=point.time,
                strategy_pnl_u=point.strategy_pnl_u,
                benchmark_pnl_u=point.benchmark_pnl_u,
            )
            for point in benchmark.curves
        ],
        periods={
            granularity: [
                BenchmarkPeriodDTO(
                    period=row.period,
                    strategy_return=row.strategy_return,
                    benchmark_return=row.benchmark_return,
                    strategy_pnl_u=row.strategy_pnl_u,
                    benchmark_pnl_u=row.benchmark_pnl_u,
                )
                for row in rows
            ]
            for granularity, rows in benchmark.periods.items()
        },
    )


def _periodical_dto(periodical: PeriodicalStats) -> PeriodicalDTO:
    return PeriodicalDTO(
        cagr=periodical.cagr,
        total_return=periodical.total_return,
        sharpe=periodical.sharpe,
        sortino=periodical.sortino,
        periods={
            granularity: [
                PeriodStatsDTO(
                    period=row.period,
                    pnl_u=row.pnl_u,
                    period_return=row.period_return,
                    realized_profit_u=row.realized_profit_u,
                    realized_loss_u=row.realized_loss_u,
                    favorable_excursion_u=row.favorable_excursion_u,
                    adverse_excursion_u=row.adverse_excursion_u,
                )
                for row in rows
            ]
            for granularity, rows in periodical.periods.items()
        },
    )


def _growth_decline_dto(growth: GrowthDeclineStats) -> GrowthDeclineDTO:
    return GrowthDeclineDTO(
        avg_growth_duration_seconds=growth.avg_growth_duration_seconds,
        avg_decline_duration_seconds=growth.avg_decline_duration_seconds,
        max_drawdown=growth.max_drawdown,
        max_drawdown_pct=growth.max_drawdown_pct,
        current_kind=growth.current_kind,
        current_amplitude_pct=growth.current_amplitude_pct,
        growth_max_pct=growth.growth_max_pct,
        growth_avg_pct=growth.growth_avg_pct,
        growth_current_pct=growth.growth_current_pct,
        decline_max_pct=growth.decline_max_pct,
        decline_avg_pct=growth.decline_avg_pct,
        segments=[
            GrowthSegmentDTO(
                kind=segment.kind,
                start_time=segment.start_time,
                end_time=segment.end_time,
                duration_seconds=segment.duration_seconds,
                amplitude_u=segment.amplitude_u,
                amplitude_pct=segment.amplitude_pct,
            )
            for segment in growth.segments
        ],
    )


def _distribution_dto(distribution: DistributionStats) -> DistributionDTO:
    return DistributionDTO(
        bin_width=distribution.bin_width,
        bins=[
            DistributionBinDTO(
                lower=bucket.lower,
                upper=bucket.upper,
                all_count=bucket.all_count,
                long_count=bucket.long_count,
                short_count=bucket.short_count,
            )
            for bucket in distribution.bins
        ],
        expectancy_pct=distribution.expectancy_pct,
        expectancy_u=distribution.expectancy_u,
        outlier_pnl_pct=distribution.outlier_pnl_pct,
        outlier_pnl_u=distribution.outlier_pnl_u,
        break_even=distribution.break_even,
        break_even_share=distribution.break_even_share,
    )


def _trade_brief_dto(item: TradeBrief) -> TradeBriefDTO:
    return TradeBriefDTO(
        number=item.number,
        entry_time=item.entry_time,
        direction=item.direction,
        net=item.net,
        pnl_u=item.pnl_u,
    )


def _streaks_dto(streaks: StreakStats) -> StreaksDTO:
    return StreaksDTO(
        longest_win=streaks.longest_win,
        longest_loss=streaks.longest_loss,
        avg_win=streaks.avg_win,
        avg_loss=streaks.avg_loss,
        runs=[
            StreakRunDTO(
                kind=run.kind,
                length=run.length,
                start_trade=run.start_trade,
                end_trade=run.end_trade,
            )
            for run in streaks.runs
        ],
        best_trades=[_trade_brief_dto(item) for item in streaks.best_trades],
        worst_trades=[_trade_brief_dto(item) for item in streaks.worst_trades],
    )


def _time_bucket_dto(bucket: TimeBucket) -> TimeBucketDTO:
    return TimeBucketDTO(
        key=bucket.key,
        n=bucket.n,
        net=bucket.net,
        wins=bucket.wins,
        losses=bucket.losses,
        win_rate=bucket.win_rate,
    )


def _time_patterns_dto(patterns: TimePatternStats) -> TimePatternsDTO:
    return TimePatternsDTO(
        best_entry_hour=patterns.best_entry_hour,
        best_entry_weekday=patterns.best_entry_weekday,
        best_entry_month=patterns.best_entry_month,
        avg_duration_seconds=patterns.avg_duration_seconds,
        by_hour=[_time_bucket_dto(bucket) for bucket in patterns.by_hour],
        by_weekday=[_time_bucket_dto(bucket) for bucket in patterns.by_weekday],
        by_month=[_time_bucket_dto(bucket) for bucket in patterns.by_month],
    )


def _excursions_dto(excursions: ExcursionStats) -> ExcursionsDTO:
    return ExcursionsDTO(
        unit=excursions.unit,
        max_mfe=excursions.max_mfe,
        max_mae=excursions.max_mae,
        mean_mfe=excursions.mean_mfe,
        mean_mae=excursions.mean_mae,
        ratio=excursions.ratio,
        points=[
            ExcursionPointDTO(
                number=point.number, net=point.net, mfe=point.mfe, mae=point.mae
            )
            for point in excursions.points
        ],
    )


def _trade_analysis_dto(analysis: TradeAnalysis) -> TradeAnalysisDTO:
    return TradeAnalysisDTO(
        distribution=_distribution_dto(analysis.distribution),
        streaks=_streaks_dto(analysis.streaks),
        time_patterns=_time_patterns_dto(analysis.time_patterns),
        excursions=_excursions_dto(analysis.excursions),
    )


def analytics_dto(analytics: BacktestAnalytics) -> BacktestAnalyticsDTO:
    return BacktestAnalyticsDTO(
        account=account_analytics_dto(analytics.account),
        benchmark=_benchmark_dto(analytics.benchmark),
        periodical=_periodical_dto(analytics.periodical),
        growth_decline=_growth_decline_dto(analytics.growth_decline),
        trade_analysis=_trade_analysis_dto(analytics.trade_analysis),
    )


def backtest_response(run: BacktestRun) -> BacktestResponse:
    stats = run.stats
    return BacktestResponse(
        strategy_id=run.strategy.id,
        strategy_name=run.strategy.name,
        symbol=run.query.instrument.symbol,
        interval=run.query.interval,
        market=run.query.instrument.market,
        segment=run.query.segment,
        params={name: float(value) for name, value in run.params.items()},
        window=BacktestWindowDTO(
            stats_start=run.window.stats_start,
            stats_end=run.window.stats_end,
            bars=run.window.bars,
            split=run.window.split,
            split_time=run.window.split_time,
            chart_start=run.window.chart_start,
            chart_end=run.window.chart_end,
        ),
        metrics=BacktestStatsDTO(
            n=stats.n,
            wins=stats.wins,
            losses=stats.losses,
            win_rate=stats.win_rate,
            total_net=stats.total_net,
            mean_net=stats.mean_net,
            median_net=stats.median_net,
            ci_low=stats.ci_low,
            ci_high=stats.ci_high,
            profit_factor=stats.profit_factor,
            max_drawdown=stats.max_drawdown,
            avg_bars=stats.avg_bars,
            n_long=stats.n_long,
            n_short=stats.n_short,
            gross_profit=stats.gross_profit,
            gross_loss=stats.gross_loss,
            avg_win=stats.avg_win,
            avg_loss=stats.avg_loss,
            largest_win=stats.largest_win,
            largest_loss=stats.largest_loss,
            fee_cost=stats.fee_cost,
            slippage_cost=stats.slippage_cost,
            net_long=stats.net_long,
            net_short=stats.net_short,
            win_rate_long=stats.win_rate_long,
            win_rate_short=stats.win_rate_short,
            mean_r=stats.mean_r,
            median_r=stats.median_r,
            ci_r_low=stats.ci_r_low,
            ci_r_high=stats.ci_r_high,
            total_r=stats.total_r,
            n_stop=stats.n_stop,
            n_target=stats.n_target,
            n_timeout=stats.n_timeout,
            n_open=stats.n_open,
            n_path=stats.n_path,
            path_unit=stats.path_unit,
            mean_mae=stats.mean_mae,
            median_mae=stats.median_mae,
            p90_mae=stats.p90_mae,
            mean_mfe=stats.mean_mfe,
            median_mfe=stats.median_mfe,
            p90_mfe=stats.p90_mfe,
            mean_capture=stats.mean_capture,
            median_capture=stats.median_capture,
            mean_giveback=stats.mean_giveback,
            median_giveback=stats.median_giveback,
            winner_mean_mae=stats.winner_mean_mae,
            winner_p90_mae=stats.winner_p90_mae,
            loser_mean_mae=stats.loser_mean_mae,
            loser_p90_mae=stats.loser_p90_mae,
            mean_bars_to_mfe=stats.mean_bars_to_mfe,
            mean_bars_to_mae=stats.mean_bars_to_mae,
            n_favorable_first=stats.n_favorable_first,
            n_adverse_first=stats.n_adverse_first,
            n_same_bar=stats.n_same_bar,
            n_favorable_only=stats.n_favorable_only,
            n_adverse_only=stats.n_adverse_only,
            n_flat_path=stats.n_flat_path,
        ),
        equity=[EquityPointDTO(time=point.time, value=point.value) for point in run.equity],
        trades=[
            BacktestTradeDTO(
                number=run.trade_offset + index + 1,
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                direction=trade.direction,
                entry=trade.entry_price,
                exit=trade.exit_price,
                bars=trade.bars,
                net=trade.net,
                pnl_u=trade_pnl_u(trade, run.account.config),
                cumulative_net=run.trade_cumulative_net[index],
                duration_seconds=int(trade.exit_time - trade.entry_time),
                mfe=trade.mfe,
                mae=trade.mae,
                mfe_pct=trade.mfe_pct,
                mae_pct=trade.mae_pct,
                mfe_r=trade.mfe_r,
                mae_r=trade.mae_r,
                r_net=trade.r_net,
                capture=trade.capture,
                giveback_r=trade.giveback_r,
                bars_to_mfe=trade.bars_to_mfe,
                bars_to_mae=trade.bars_to_mae,
                path_shape=trade.path_shape,
                exit_kind=trade.exit_kind,
            )
            for index, trade in enumerate(run.trades)
        ],
        open_positions=[
            BacktestOpenPositionDTO(
                entry_time=position.entry_time,
                last_time=position.last_time,
                direction=position.direction,
                entry=position.entry_price,
                last=position.last_price,
                bars=position.bars,
                mfe=position.mfe,
                mae=position.mae,
                net=position.net,
                pnl_u=open_position_pnl_u(position, run.account.config),
            )
            for position in run.open_positions
        ],
        pnl_breakdown=PnlBreakdownDTO(
            realized_pnl=run.pnl_breakdown.realized_pnl,
            unrealized_pnl=run.pnl_breakdown.unrealized_pnl,
            total_pnl=run.pnl_breakdown.total_pnl,
            realized_count=run.pnl_breakdown.realized_count,
            open_count=run.pnl_breakdown.open_count,
        ),
        trades_truncated=run.trades_truncated,
        ledger=LedgerStatusDTO(
            spec_hash=run.ledger.spec_hash,
            family=run.ledger.family,
            attempts=run.ledger.attempts,
            budget=run.ledger.budget,
            holdout_consumed=run.ledger.holdout_consumed,
            recorded=run.ledger.recorded,
            trial_id=run.ledger.trial_id,
        ),
        tier=run.tier.value,
        tier_reason=run.tier_reason,
        warnings=list(run.warnings),
        analytics=analytics_dto(run.analytics),
        account=(
            account_stats(run.trades, float(run.params["risk_pct"]))
            if "risk_pct" in run.params and run.params["risk_pct"] > 0.0
            else None
        ),
    )
