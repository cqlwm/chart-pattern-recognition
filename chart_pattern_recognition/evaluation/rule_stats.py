"""按目标档位聚合事件记录的通用统计。

假设族只负责产出"一笔记录"与"对照记录"，统计口径统一放在这里：
分布 / 对照组 lift / 时间切分 / 品种广度 / 周期一致性 / 风险与成本 / 重叠率。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast

import numpy as np

from ..analysis.event import EventRole
from ..research.evidence import EvidenceTier
from ..research.stats import (
    DEFAULT_STATS_CONFIG,
    Distribution,
    LiftReport,
    StatsConfig,
    compare,
    summarize,
)
from .setup_registry import classify_tier

__all__ = ["RuleRecord", "RuleStats", "classify_rule", "summarize_rule"]


class RuleRecord(Protocol):
    """统计所需的最小字段集合（只读，frozen dataclass 可直接满足）。"""

    @property
    def symbol(self) -> str: ...

    @property
    def interval(self) -> str: ...

    @property
    def role(self) -> EventRole: ...

    @property
    def trigger_index(self) -> int: ...

    @property
    def trigger_time(self) -> int: ...

    @property
    def exit_index(self) -> int: ...

    @property
    def r_net(self) -> float | None: ...

    @property
    def risk_atr(self) -> float: ...

    @property
    def cost_r(self) -> float: ...


@dataclass(frozen=True, slots=True)
class RuleStats:
    """单档目标的统计中间量。"""

    distribution: Distribution
    baseline: Distribution | None
    lift: float | None
    p_value: float | None
    train_mean: float | None
    holdout_mean: float | None
    positive_symbols: int
    total_symbols: int
    timeframe_consistent: bool | None
    median_risk_atr: float | None
    mean_cost_r: float | None
    overlap_share: float | None
    by_symbol: tuple[dict[str, object], ...]


def summarize_rule(
    records: Sequence[RuleRecord],
    *,
    intervals: Sequence[str],
    train_share: float,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> RuleStats:
    """聚合一档目标下的本体与对照记录。"""
    ordered = sorted(
        (item for item in records if item.r_net is not None),
        key=lambda item: item.trigger_time,
    )
    primary = [cast(float, item.r_net) for item in ordered if item.role is EventRole.PRIMARY]
    control = [cast(float, item.r_net) for item in ordered if item.role is EventRole.CONTROL]

    distribution = summarize(primary, stats_config) if primary else _empty_distribution()
    baseline = summarize(control, stats_config) if control else None
    lift_report: LiftReport | None = (
        compare(primary, control, stats_config) if primary and control else None
    )

    split = int(len(ordered) * train_share)
    split = min(max(split, 1), len(ordered)) if ordered else 0
    train = [cast(float, item.r_net) for item in ordered[:split]]
    holdout = [cast(float, item.r_net) for item in ordered[split:]] or train

    by_symbol: list[dict[str, object]] = []
    for symbol in sorted({item.symbol for item in ordered}):
        values = [
            cast(float, item.r_net) for item in ordered if item.symbol == symbol
        ]
        by_symbol.append(
            {
                "symbol": symbol,
                "n": len(values),
                "mean": float(np.mean(values)),
                "win_rate": float(np.mean([value > 0.0 for value in values])),
            }
        )
    positive_symbols = sum(1 for item in by_symbol if cast(float, item["mean"]) > 0.0)

    primary_records = [
        item for item in ordered if item.role is EventRole.PRIMARY
    ]
    return RuleStats(
        distribution=distribution,
        baseline=baseline,
        lift=None if lift_report is None else lift_report.lift,
        p_value=None if lift_report is None else lift_report.p_value,
        train_mean=float(np.mean(train)) if train else None,
        holdout_mean=float(np.mean(holdout)) if holdout else None,
        positive_symbols=positive_symbols,
        total_symbols=len(by_symbol),
        timeframe_consistent=_timeframe_consistent(primary_records, intervals),
        median_risk_atr=(
            float(np.median([item.risk_atr for item in primary_records]))
            if primary_records
            else None
        ),
        mean_cost_r=(
            float(np.mean([item.cost_r for item in primary_records]))
            if primary_records
            else None
        ),
        overlap_share=_overlap_share(primary_records, intervals),
        by_symbol=tuple(by_symbol),
    )


def classify_rule(
    stats: RuleStats,
    p_adjusted: float | None,
    *,
    min_samples: int,
    min_risk_atr: float,
) -> tuple[EvidenceTier, str]:
    """统一判定：先看绝对期望，再看风险单位，最后走 Tier 门槛。"""
    if stats.distribution.n == 0:
        return EvidenceTier.INSUFFICIENT, "没有已判定样本"
    if stats.distribution.mean <= 0.0:
        return EvidenceTier.REJECTED, f"均值 {stats.distribution.mean:+.3f}R <= 0"
    if stats.median_risk_atr is not None and stats.median_risk_atr < min_risk_atr:
        return (
            EvidenceTier.INSUFFICIENT,
            f"风险单位过窄：median risk {stats.median_risk_atr:.2f} ATR < {min_risk_atr}",
        )
    return classify_tier(
        n=stats.distribution.n,
        baseline_n=None if stats.baseline is None else stats.baseline.n,
        mean=stats.distribution.mean,
        lift=stats.lift,
        p_adjusted=p_adjusted,
        train_mean=stats.train_mean,
        holdout_mean=stats.holdout_mean,
        positive_symbols=stats.positive_symbols,
        total_symbols=stats.total_symbols,
        timeframe_consistent=stats.timeframe_consistent,
        min_samples=min_samples,
    )


def _empty_distribution() -> Distribution:
    return Distribution(n=0, mean=0.0, median=0.0, win_rate=0.0, ci_low=0.0, ci_high=0.0)


def _timeframe_consistent(
    records: Sequence[RuleRecord],
    intervals: Sequence[str],
) -> bool | None:
    means: list[float] = []
    for interval in intervals:
        values = [
            item.r_net
            for item in records
            if item.interval == interval and item.r_net is not None
        ]
        if len(values) >= 30:
            means.append(float(np.mean(values)))
    if len(means) < 2:
        return None
    return (means[0] > 0.0) == (means[1] > 0.0)


def _overlap_share(
    records: Sequence[RuleRecord],
    intervals: Sequence[str],
) -> float | None:
    if not records:
        return None
    overlaps = 0
    for symbol in sorted({item.symbol for item in records}):
        for interval in intervals:
            stream = sorted(
                (
                    item
                    for item in records
                    if item.symbol == symbol and item.interval == interval
                ),
                key=lambda item: item.trigger_index,
            )
            max_exit = -1
            for item in stream:
                if item.trigger_index <= max_exit:
                    overlaps += 1
                max_exit = max(max_exit, item.exit_index)
    return overlaps / len(records)
