"""L4.7 回测统计：分布摘要、权益曲线与 Tier 判定。

均值/中位数/胜率/自助 CI 直接复用 `evaluation/stats.py`，不重复实现 bootstrap。
回撤与权益曲线是策略层新增：现有 `evaluation/trend_baseline.py` 的 `_streaks` 是私有 R 口径，
不能直接复用。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from ..core.evidence_tier import EvidenceTier
from ..research.stats import StatsConfig, summarize
from .contracts import (
    DEFAULT_COST,
    CostModel,
    ExitKind,
    PathShape,
    PathUnit,
    StrategyTrade,
)

_STATS = StatsConfig()
_MIN_SAMPLES = 30
_MAX_EQUITY_POINTS = 300


@dataclass(frozen=True, slots=True)
class BacktestStats:
    """一次回测的摘要；`total_net` 是算术加总的小数收益。"""

    n: int
    wins: int
    losses: int
    win_rate: float
    total_net: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    profit_factor: float | None
    max_drawdown: float
    avg_bars: float
    n_long: int
    n_short: int
    gross_profit: float
    gross_loss: float
    avg_win: float
    avg_loss: float
    largest_win: float
    largest_loss: float
    fee_cost: float
    slippage_cost: float
    net_long: float
    net_short: float
    win_rate_long: float
    win_rate_short: float
    mean_r: float | None
    median_r: float | None
    ci_r_low: float | None
    ci_r_high: float | None
    total_r: float | None
    max_drawdown_r: float | None
    n_stop: int
    n_target: int
    n_timeout: int
    n_open: int
    #: 路径分布：有止损用 R，无止损退回入场价百分比；n_path 统计全部成交。
    path_unit: PathUnit = PathUnit.PCT
    n_path: int = 0
    mean_mae: float | None = None
    median_mae: float | None = None
    p90_mae: float | None = None
    mean_mfe: float | None = None
    median_mfe: float | None = None
    p90_mfe: float | None = None
    mean_capture: float | None = None
    median_capture: float | None = None
    mean_giveback: float | None = None
    median_giveback: float | None = None
    winner_mean_mae: float | None = None
    winner_p90_mae: float | None = None
    loser_mean_mae: float | None = None
    loser_p90_mae: float | None = None
    mean_bars_to_mfe: float | None = None
    mean_bars_to_mae: float | None = None
    n_favorable_first: int = 0
    n_adverse_first: int = 0
    n_same_bar: int = 0
    n_favorable_only: int = 0
    n_adverse_only: int = 0
    n_flat_path: int = 0


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """一个平仓时点的累计净收益。"""

    time: int
    value: float


def empty_stats() -> BacktestStats:
    return BacktestStats(
        n=0,
        wins=0,
        losses=0,
        win_rate=0.0,
        total_net=0.0,
        mean_net=0.0,
        median_net=0.0,
        ci_low=0.0,
        ci_high=0.0,
        profit_factor=None,
        max_drawdown=0.0,
        avg_bars=0.0,
        n_long=0,
        n_short=0,
        gross_profit=0.0,
        gross_loss=0.0,
        avg_win=0.0,
        avg_loss=0.0,
        largest_win=0.0,
        largest_loss=0.0,
        fee_cost=0.0,
        slippage_cost=0.0,
        net_long=0.0,
        net_short=0.0,
        win_rate_long=0.0,
        win_rate_short=0.0,
        mean_r=None,
        median_r=None,
        ci_r_low=None,
        ci_r_high=None,
        total_r=None,
        max_drawdown_r=None,
        n_stop=0,
        n_target=0,
        n_timeout=0,
        n_open=0,
    )


@dataclass(frozen=True, slots=True)
class _PathAggregates:
    """路径分布的中间汇总；MAE 以正热度表示，单位由 `unit` 决定。"""

    unit: PathUnit
    n_path: int
    mean_mae: float | None
    median_mae: float | None
    p90_mae: float | None
    mean_mfe: float | None
    median_mfe: float | None
    p90_mfe: float | None
    mean_capture: float | None
    median_capture: float | None
    mean_giveback: float | None
    median_giveback: float | None
    winner_mean_mae: float | None
    winner_p90_mae: float | None
    loser_mean_mae: float | None
    loser_p90_mae: float | None
    mean_bars_to_mfe: float | None
    mean_bars_to_mae: float | None
    n_favorable_first: int
    n_adverse_first: int
    n_same_bar: int
    n_favorable_only: int
    n_adverse_only: int
    n_flat_path: int


def _path_unit(trades: Sequence[StrategyTrade]) -> PathUnit:
    """全部成交都有止损时用 R；否则统一退回入场价百分比。"""
    if all(
        trade.mfe_r is not None and trade.mae_r is not None and trade.r_net is not None
        for trade in trades
    ):
        return PathUnit.R
    return PathUnit.PCT


def _empty_path_aggregates() -> _PathAggregates:
    return _PathAggregates(
        unit=PathUnit.PCT,
        n_path=0,
        mean_mae=None,
        median_mae=None,
        p90_mae=None,
        mean_mfe=None,
        median_mfe=None,
        p90_mfe=None,
        mean_capture=None,
        median_capture=None,
        mean_giveback=None,
        median_giveback=None,
        winner_mean_mae=None,
        winner_p90_mae=None,
        loser_mean_mae=None,
        loser_p90_mae=None,
        mean_bars_to_mfe=None,
        mean_bars_to_mae=None,
        n_favorable_first=0,
        n_adverse_first=0,
        n_same_bar=0,
        n_favorable_only=0,
        n_adverse_only=0,
        n_flat_path=0,
    )


def _summarize_path(trades: Sequence[StrategyTrade]) -> _PathAggregates:
    if not trades:
        return _empty_path_aggregates()

    unit = _path_unit(trades)
    heat: list[float] = []
    mfe: list[float] = []
    final: list[float] = []
    bars_to_mfe: list[float] = []
    bars_to_mae: list[float] = []
    shapes: dict[PathShape, int] = {shape: 0 for shape in PathShape}

    for trade in trades:
        if unit is PathUnit.R:
            if trade.mfe_r is None or trade.mae_r is None or trade.r_net is None:
                continue
            heat.append(abs(trade.mae_r))
            mfe.append(trade.mfe_r)
            final.append(trade.r_net)
        else:
            heat.append(abs(trade.mae_pct))
            mfe.append(max(0.0, trade.mfe_pct))
            final.append(trade.net)
        if trade.bars_to_mfe is not None:
            bars_to_mfe.append(float(trade.bars_to_mfe))
        if trade.bars_to_mae is not None:
            bars_to_mae.append(float(trade.bars_to_mae))
        shapes[trade.path_shape] += 1

    if not heat:
        return _empty_path_aggregates()

    heat_arr = np.asarray(heat, dtype=np.float64)
    mfe_arr = np.asarray(mfe, dtype=np.float64)
    final_arr = np.asarray(final, dtype=np.float64)
    positive_mfe = mfe_arr > 0.0
    capture_arr = final_arr[positive_mfe] / mfe_arr[positive_mfe]
    giveback_arr = mfe_arr - final_arr
    winner_heat = heat_arr[final_arr > 0.0]
    loser_heat = heat_arr[final_arr < 0.0]

    return _PathAggregates(
        unit=unit,
        n_path=len(heat),
        mean_mae=float(heat_arr.mean()),
        median_mae=float(np.median(heat_arr)),
        p90_mae=float(np.percentile(heat_arr, 90)),
        mean_mfe=float(mfe_arr.mean()),
        median_mfe=float(np.median(mfe_arr)),
        p90_mfe=float(np.percentile(mfe_arr, 90)),
        mean_capture=_mean_or_none(capture_arr),
        median_capture=_median_or_none(capture_arr),
        mean_giveback=float(giveback_arr.mean()),
        median_giveback=float(np.median(giveback_arr)),
        winner_mean_mae=_mean_or_none(winner_heat),
        winner_p90_mae=_p90_or_none(winner_heat),
        loser_mean_mae=_mean_or_none(loser_heat),
        loser_p90_mae=_p90_or_none(loser_heat),
        mean_bars_to_mfe=_mean_or_none(
            np.asarray(bars_to_mfe, dtype=np.float64)
        ),
        mean_bars_to_mae=_mean_or_none(
            np.asarray(bars_to_mae, dtype=np.float64)
        ),
        n_favorable_first=shapes[PathShape.FAVORABLE_FIRST],
        n_adverse_first=shapes[PathShape.ADVERSE_FIRST],
        n_same_bar=shapes[PathShape.SAME_BAR],
        n_favorable_only=shapes[PathShape.FAVORABLE_ONLY],
        n_adverse_only=shapes[PathShape.ADVERSE_ONLY],
        n_flat_path=shapes[PathShape.FLAT],
    )


def _mean_or_none(values: NDArray[np.float64]) -> float | None:
    return float(values.mean()) if values.size else None


def _median_or_none(values: NDArray[np.float64]) -> float | None:
    return float(np.median(values)) if values.size else None


def _p90_or_none(values: NDArray[np.float64]) -> float | None:
    return float(np.percentile(values, 90)) if values.size else None


def summarize_trades(
    trades: Sequence[StrategyTrade], *, cost: CostModel = DEFAULT_COST
) -> BacktestStats:
    """汇总成交；空样本返回零值而不是抛错（面板需要展示"无交易"）。"""
    if not trades:
        return empty_stats()

    nets = np.array([t.net for t in trades], dtype=np.float64)
    dist = summarize(nets.tolist(), _STATS)
    winning = nets[nets > 0.0]
    losing = nets[nets < 0.0]
    wins = int(winning.size)
    losses = int(losing.size)
    gross_win = float(winning.sum())
    gross_loss = float(-losing.sum())
    long_nets = np.array([t.net for t in trades if t.direction > 0], dtype=np.float64)
    short_nets = np.array([t.net for t in trades if t.direction < 0], dtype=np.float64)
    r_values = np.array([t.r_net for t in trades if t.r_net is not None], dtype=np.float64)
    dist_r = summarize(r_values.tolist(), _STATS) if r_values.size else None
    path = _summarize_path(trades)

    return BacktestStats(
        n=len(trades),
        wins=wins,
        losses=losses,
        win_rate=wins / len(trades),
        total_net=float(nets.sum()),
        mean_net=dist.mean,
        median_net=dist.median,
        ci_low=dist.ci_low,
        ci_high=dist.ci_high,
        profit_factor=(gross_win / gross_loss) if gross_loss > 0.0 else None,
        max_drawdown=max_drawdown(trades),
        avg_bars=float(np.mean([t.bars for t in trades])),
        n_long=int(long_nets.size),
        n_short=int(short_nets.size),
        gross_profit=gross_win,
        gross_loss=gross_loss,
        avg_win=float(winning.mean()) if wins else 0.0,
        avg_loss=float(-losing.mean()) if losses else 0.0,
        largest_win=float(nets.max()) if nets.size else 0.0,
        largest_loss=float(nets.min()) if nets.size else 0.0,
        fee_cost=len(trades) * 2.0 * cost.fee,
        slippage_cost=len(trades) * 2.0 * cost.slippage,
        net_long=float(long_nets.sum()),
        net_short=float(short_nets.sum()),
        win_rate_long=float((long_nets > 0.0).mean()) if long_nets.size else 0.0,
        win_rate_short=float((short_nets > 0.0).mean()) if short_nets.size else 0.0,
        mean_r=float(r_values.mean()) if r_values.size else None,
        median_r=float(np.median(r_values)) if r_values.size else None,
        ci_r_low=dist_r.ci_low if dist_r is not None else None,
        ci_r_high=dist_r.ci_high if dist_r is not None else None,
        total_r=float(r_values.sum()) if r_values.size else None,
        max_drawdown_r=_max_drawdown_r(trades) if r_values.size else None,
        n_stop=sum(1 for t in trades if t.exit_kind is ExitKind.STOP),
        n_target=sum(1 for t in trades if t.exit_kind is ExitKind.TARGET),
        n_timeout=sum(1 for t in trades if t.exit_kind is ExitKind.TIMEOUT),
        n_open=sum(1 for t in trades if t.exit_kind is ExitKind.OPEN),
        n_path=path.n_path,
        path_unit=path.unit,
        mean_mae=path.mean_mae,
        median_mae=path.median_mae,
        p90_mae=path.p90_mae,
        mean_mfe=path.mean_mfe,
        median_mfe=path.median_mfe,
        p90_mfe=path.p90_mfe,
        mean_capture=path.mean_capture,
        median_capture=path.median_capture,
        mean_giveback=path.mean_giveback,
        median_giveback=path.median_giveback,
        winner_mean_mae=path.winner_mean_mae,
        winner_p90_mae=path.winner_p90_mae,
        loser_mean_mae=path.loser_mean_mae,
        loser_p90_mae=path.loser_p90_mae,
        mean_bars_to_mfe=path.mean_bars_to_mfe,
        mean_bars_to_mae=path.mean_bars_to_mae,
        n_favorable_first=path.n_favorable_first,
        n_adverse_first=path.n_adverse_first,
        n_same_bar=path.n_same_bar,
        n_favorable_only=path.n_favorable_only,
        n_adverse_only=path.n_adverse_only,
        n_flat_path=path.n_flat_path,
    )


def _max_drawdown_r(trades: Sequence[StrategyTrade]) -> float:
    equity = 0.0
    peak = 0.0
    worst = 0.0
    for trade in sorted(trades, key=lambda item: item.exit_time):
        if trade.r_net is None:
            continue
        equity += trade.r_net
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def max_drawdown(trades: Sequence[StrategyTrade]) -> float:
    """累计净收益的最大回撤（负值，小数收益口径）。"""
    equity = 0.0
    peak = 0.0
    worst = 0.0
    for trade in sorted(trades, key=lambda item: item.exit_time):
        equity += trade.net
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def equity_curve(
    trades: Sequence[StrategyTrade],
    *,
    max_points: int = _MAX_EQUITY_POINTS,
) -> tuple[EquityPoint, ...]:
    """按平仓时间累加；点太多时等距抽稀，但一定保留最后一个点。"""
    if not trades:
        return ()
    ordered = sorted(trades, key=lambda item: item.exit_time)
    curve: list[EquityPoint] = []
    equity = 0.0
    for trade in ordered:
        equity += trade.net
        curve.append(EquityPoint(time=trade.exit_time, value=equity))

    if len(curve) <= max_points:
        return tuple(curve)
    step = len(curve) / max_points
    sampled = [curve[min(len(curve) - 1, int(index * step))] for index in range(max_points)]
    sampled[-1] = curve[-1]
    return tuple(sampled)


def classify_strategy(stats: BacktestStats, *, has_control: bool = False) -> tuple[EvidenceTier, str]:
    """策略回测的 Tier 判定；有 R 口径时优先看 R，没有同几何对照时最高只给 C。"""
    if stats.n < _MIN_SAMPLES:
        return EvidenceTier.INSUFFICIENT, f"样本 {stats.n} < {_MIN_SAMPLES}"
    mean = stats.mean_r if stats.mean_r is not None else stats.mean_net
    if not isfinite(mean) or mean <= 0.0:
        return EvidenceTier.REJECTED, ("R 均值不为正" if stats.mean_r is not None else "每笔均值不为正")
    if not has_control:
        return EvidenceTier.C, "缺少同几何对照组，最高 C"
    return EvidenceTier.C, "仅有对照，仍需 holdout 与 FDR 才可升级"
