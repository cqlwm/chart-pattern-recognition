"""策略清单与回测结果的 DTO 组装（不依赖 FastAPI）。"""

from __future__ import annotations

from ..strategy import BacktestRun, Strategy, StrategyTrade
from ..strategy.money_management import simulate_equity_fraction
from .strategy_schemas import (
    AccountStatsDTO,
    BacktestOpenPositionDTO,
    BacktestResponse,
    BacktestStatsDTO,
    BacktestTradeDTO,
    BacktestWindowDTO,
    EquityPointDTO,
    LedgerStatusDTO,
    StrategyParamDTO,
    StrategyRowDTO,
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
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                direction=trade.direction,
                entry=trade.entry_price,
                exit=trade.exit_price,
                bars=trade.bars,
                net=trade.net,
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
            for trade in run.trades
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
            )
            for position in run.open_positions
        ],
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
        account=(
            account_stats(run.trades, float(run.params["risk_pct"]))
            if "risk_pct" in run.params and run.params["risk_pct"] > 0.0
            else None
        ),
    )
