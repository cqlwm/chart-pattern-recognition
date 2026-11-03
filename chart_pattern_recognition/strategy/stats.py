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

from ..evaluation.stats import StatsConfig, summarize
from ..evidence_tier import EvidenceTier
from .contracts import DEFAULT_COST, CostModel, ExitKind, StrategyTrade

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
