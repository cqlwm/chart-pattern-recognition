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
from .contracts import StrategyTrade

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
    )


def summarize_trades(trades: Sequence[StrategyTrade]) -> BacktestStats:
    """汇总成交；空样本返回零值而不是抛错（面板需要展示"无交易"）。"""
    if not trades:
        return empty_stats()

    nets = np.array([t.net for t in trades], dtype=np.float64)
    dist = summarize(nets.tolist(), _STATS)
    wins = int(np.count_nonzero(nets > 0.0))
    losses = int(np.count_nonzero(nets < 0.0))
    gross_win = float(nets[nets > 0.0].sum())
    gross_loss = float(-nets[nets < 0.0].sum())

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
        n_long=sum(1 for t in trades if t.direction > 0),
        n_short=sum(1 for t in trades if t.direction < 0),
    )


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
    """策略回测的 Tier 判定；没有同几何对照时最高只给 C。"""
    if stats.n < _MIN_SAMPLES:
        return EvidenceTier.INSUFFICIENT, f"样本 {stats.n} < {_MIN_SAMPLES}"
    if not isfinite(stats.mean_net) or stats.mean_net <= 0.0:
        return EvidenceTier.REJECTED, "每笔均值不为正"
    if not has_control:
        return EvidenceTier.C, "缺少同几何对照组，最高 C"
    return EvidenceTier.C, "仅有对照，仍需 holdout 与 FDR 才可升级"
