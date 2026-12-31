"""L4c 形态出场评估：同入场下比较固定 ATR 与结构分层出场。

只做聚合，不产生信号。口径见 `.memory/04-evaluation.md` 第十四节。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import ArrayLike
from pandas import DataFrame

from ..core.exits import (
    DEFAULT_EXIT_SPEC,
    ExitSpec,
    FillReason,
    TradeResult,
    build_exit_plan,
    build_fixed_atr_plan,
    simulate_exit,
)
from ..core.patterns import PatternKind, PatternMatch
from ..core.zigzag import ZigzagPivot
from ..research.stats import (
    DEFAULT_STATS_CONFIG,
    Distribution,
    StatsConfig,
    summarize,
)

_EVALUATED_KINDS = frozenset(
    {PatternKind.DOUBLE_TOP, PatternKind.DOUBLE_BOTTOM}
)


class ExitVariant(StrEnum):
    """评估中比较的出场模式。"""

    FIXED_1R = "fixed_1r"
    FIXED_2R = "fixed_2r"
    STRUCTURE = "structure_ladder"


@dataclass(frozen=True, slots=True)
class PatternExitSample:
    """一个形态、一种出场模式的样本。"""

    symbol: str
    interval: str
    pattern_id: str
    kind: PatternKind
    direction: int
    entry_time: int
    mode: ExitVariant
    r_gross: float
    r_net: float
    mfe_atr: float
    mae_atr: float
    mfe_capture: float
    tp1_hit: bool
    tp2_hit: bool
    final_reason: FillReason


@dataclass(frozen=True, slots=True)
class ExitSummary:
    """按 形态 × 出场模式 聚合后的结果。"""

    kind: PatternKind
    mode: ExitVariant
    distribution: Distribution
    tp1_rate: float
    tp2_rate: float
    mfe_capture: float
    reasons: dict[str, int]

    @property
    def n(self) -> int:
        return self.distribution.n

    @property
    def sufficient(self) -> bool:
        return self.n >= 30


def evaluate_pattern_exits(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    patterns: Sequence[PatternMatch],
    atr: ArrayLike,
    alpha_value: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    *,
    symbol: str = "",
    interval: str = "",
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
) -> list[PatternExitSample]:
    """对每个双顶/双底生成固定 ATR 与结构出场样本。"""
    samples: list[PatternExitSample] = []
    for pattern in patterns:
        if pattern.kind not in _EVALUATED_KINDS:
            continue
        if pattern.confirmed_at_index is None:
            continue

        structure = build_exit_plan(
            pattern,
            df,
            atr,
            pivots,
            alpha_value,
            spec,
        )
        if structure is not None:
            result = simulate_exit(
                structure,
                df,
                atr,
                alpha_value,
                trend,
                is_breakout,
                spec,
            )
            samples.append(
                _sample(
                    result,
                    ExitVariant.STRUCTURE,
                    symbol=symbol,
                    interval=interval,
                    entry_time=int(df["time"].iloc[structure.entry_index]),
                )
            )

        for variant, tp_atr in (
            (ExitVariant.FIXED_1R, 1.0),
            (ExitVariant.FIXED_2R, 2.0),
        ):
            plan = build_fixed_atr_plan(
                pattern,
                df,
                atr,
                pivots,
                tp_atr=tp_atr,
                sl_atr=1.0,
                spec=spec,
            )
            if plan is None:
                continue
            result = simulate_exit(
                plan,
                df,
                atr,
                alpha_value,
                trend,
                is_breakout,
                spec,
            )
            samples.append(
                _sample(
                    result,
                    variant,
                    symbol=symbol,
                    interval=interval,
                    entry_time=int(df["time"].iloc[plan.entry_index]),
                )
            )
    return samples


def split_by_time(
    samples: Sequence[PatternExitSample],
    fraction: float = 0.7,
) -> tuple[list[PatternExitSample], list[PatternExitSample]]:
    """按形态整体切分 train / holdout，避免同一形态跨集合。

    Raises
    ------
    ValueError
        `fraction` 不在 (0, 1) 内。
    """
    if not 0.0 < fraction < 1.0:
        raise ValueError(f"fraction 必须在 (0, 1) 内，实际 {fraction}")

    groups: dict[tuple[str, str, str], list[PatternExitSample]] = {}
    for sample in samples:
        key = (sample.symbol, sample.interval, sample.pattern_id)
        groups.setdefault(key, []).append(sample)

    ordered = sorted(
        groups.values(),
        key=lambda group: min(sample.entry_time for sample in group),
    )
    split = int(len(ordered) * fraction)
    train = [sample for group in ordered[:split] for sample in group]
    holdout = [sample for group in ordered[split:] for sample in group]
    return train, holdout


def aggregate(
    samples: Sequence[PatternExitSample],
    config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> list[ExitSummary]:
    """按 形态 × 出场模式 聚合。"""
    groups: dict[tuple[PatternKind, ExitVariant], list[PatternExitSample]] = {}
    for sample in samples:
        groups.setdefault((sample.kind, sample.mode), []).append(sample)

    summaries: list[ExitSummary] = []
    for (kind, mode), group in sorted(
        groups.items(),
        key=lambda item: (item[0][0].value, item[0][1].value),
    ):
        distribution = summarize(
            [sample.r_net for sample in group],
            config,
        )
        summaries.append(
            ExitSummary(
                kind=kind,
                mode=mode,
                distribution=distribution,
                tp1_rate=_rate([sample.tp1_hit for sample in group]),
                tp2_rate=_rate([sample.tp2_hit for sample in group]),
                mfe_capture=float(
                    np.mean([sample.mfe_capture for sample in group])
                ),
                reasons=dict(Counter(sample.final_reason.value for sample in group)),
            )
        )
    return summaries


def _sample(
    result: TradeResult,
    mode: ExitVariant,
    *,
    symbol: str,
    interval: str,
    entry_time: int,
) -> PatternExitSample:
    mfe_capture = (
        max(result.r_gross, 0.0) / result.mfe_atr
        if result.mfe_atr > 0.0
        else 0.0
    )
    return PatternExitSample(
        symbol=symbol,
        interval=interval,
        pattern_id=result.plan.pattern_id,
        kind=result.plan.kind,
        direction=result.plan.direction,
        entry_time=entry_time,
        mode=mode,
        r_gross=result.r_gross,
        r_net=result.r_net,
        mfe_atr=result.mfe_atr,
        mae_atr=result.mae_atr,
        mfe_capture=mfe_capture,
        tp1_hit=any(fill.reason is FillReason.TP1 for fill in result.fills),
        tp2_hit=any(fill.reason is FillReason.TP2 for fill in result.fills),
        final_reason=result.final_reason,
    )


def _rate(values: Sequence[bool]) -> float:
    if not values:
        return 0.0
    return float(np.count_nonzero(values) / len(values))
