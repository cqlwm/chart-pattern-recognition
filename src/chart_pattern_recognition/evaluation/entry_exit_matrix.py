"""L4c 入场 × 出场矩阵：同一形态、同一入场下比较不同出场。

fill rate 的分母是“形态 × 入场模式”的机会数，未触发必须计入。
口径见 `.memory/04-evaluation.md`。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.entries import (
    DEFAULT_ENTRY_SPEC,
    EntryMode,
    EntrySpec,
    build_entry_plan,
)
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
from ..research.episodes import DEFAULT_EPISODE_CONFIG, EpisodeConfig, regime_at
from ..research.stats import (
    DEFAULT_STATS_CONFIG,
    Distribution,
    StatsConfig,
    summarize,
)
from .pattern_exits import ExitVariant

_EVALUATED_KINDS = frozenset(
    {PatternKind.DOUBLE_TOP, PatternKind.DOUBLE_BOTTOM}
)

_EXIT_VARIANTS: tuple[tuple[ExitVariant, float | None], ...] = (
    (ExitVariant.FIXED_1R, 1.0),
    (ExitVariant.FIXED_2R, 2.0),
    (ExitVariant.STRUCTURE, None),
)


@dataclass(frozen=True, slots=True)
class MatrixOpportunity:
    """一个形态 × 入场模式的机会，无论是否触发。"""

    symbol: str
    interval: str
    pattern_id: str
    kind: PatternKind
    entry_mode: EntryMode
    triggered: bool
    pattern_time: int


@dataclass(frozen=True, slots=True)
class MatrixResult:
    """矩阵样本与机会数。"""

    samples: list[EntryExitSample]
    opportunities: list[MatrixOpportunity]


@dataclass(frozen=True, slots=True)
class EntryExitSample:
    """一个形态、一种入场、一种出场的样本。"""

    symbol: str
    interval: str
    pattern_id: str
    kind: PatternKind
    direction: int
    entry_mode: EntryMode
    exit_mode: ExitVariant
    entry_time: int
    entry_price: float
    r_gross: float
    r_net: float
    mfe_atr: float
    mae_atr: float
    mfe_capture: float
    tp1_hit: bool
    tp2_hit: bool
    final_reason: FillReason
    regime: str = "vol_na/trend_na"
    pattern_time: int = 0


@dataclass(frozen=True, slots=True)
class MatrixSummary:
    """按 入场 × 出场 聚合后的结果。"""

    entry_mode: EntryMode
    exit_mode: ExitVariant
    n: int
    opportunities: int
    distribution: Distribution
    tp1_rate: float
    tp2_rate: float
    mfe_capture: float
    reasons: dict[str, int]

    @property
    def fill_rate(self) -> float:
        if self.opportunities == 0:
            return 0.0
        return self.n / self.opportunities

    @property
    def sufficient(self) -> bool:
        return self.n >= 30


def evaluate_entry_exit_matrix(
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
    entry_spec: EntrySpec = DEFAULT_ENTRY_SPEC,
    exit_spec: ExitSpec = DEFAULT_EXIT_SPEC,
    ema: ArrayLike | None = None,
    regime_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> MatrixResult:
    """生成入场 × 出场矩阵样本；未触发的入场也记入 opportunities。"""
    samples: list[EntryExitSample] = []
    opportunities: list[MatrixOpportunity] = []
    close = df["close"].to_numpy(dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    ema_arr: NDArray[np.float64] | None = None
    if ema is not None:
        ema_arr = np.asarray(ema, dtype=np.float64)
        if ema_arr.shape[0] != close.shape[0]:
            raise ValueError("ema 与行情长度不一致")

    for pattern in patterns:
        if pattern.kind not in _EVALUATED_KINDS:
            continue
        if pattern.confirmed_at_index is None:
            continue
        pattern_time = int(df["time"].iloc[pattern.confirmed_at_index])

        for entry_mode in EntryMode:
            entry = build_entry_plan(
                pattern,
                df,
                atr,
                alpha_value,
                trend,
                is_breakout,
                entry_mode,
                entry_spec,
            )
            opportunities.append(
                MatrixOpportunity(
                    symbol=symbol,
                    interval=interval,
                    pattern_id=pattern.id,
                    kind=pattern.kind,
                    entry_mode=entry_mode,
                    triggered=entry is not None,
                    pattern_time=pattern_time,
                )
            )
            if entry is None:
                continue

            regime = regime_at(
                close,
                ema_arr,
                atr_arr,
                entry.entry_index,
                regime_config,
            )
            for exit_mode, tp_atr in _EXIT_VARIANTS:
                exit_plan = (
                    build_exit_plan(
                        pattern,
                        df,
                        atr,
                        pivots,
                        alpha_value,
                        exit_spec,
                        entry_index=entry.entry_index,
                    )
                    if tp_atr is None
                    else build_fixed_atr_plan(
                        pattern,
                        df,
                        atr,
                        pivots,
                        tp_atr=tp_atr,
                        sl_atr=1.0,
                        spec=exit_spec,
                        entry_index=entry.entry_index,
                    )
                )
                if exit_plan is None:
                    continue
                result = simulate_exit(
                    exit_plan,
                    df,
                    atr,
                    alpha_value,
                    trend,
                    is_breakout,
                    exit_spec,
                )
                samples.append(
                    _sample(
                        result,
                        entry_mode=entry_mode,
                        exit_mode=exit_mode,
                        symbol=symbol,
                        interval=interval,
                        entry_time=int(df["time"].iloc[entry.entry_index]),
                        regime=regime,
                        pattern_time=pattern_time,
                    )
                )

    return MatrixResult(samples=samples, opportunities=opportunities)


def aggregate_matrix(
    result: MatrixResult,
    config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> list[MatrixSummary]:
    """按 入场 × 出场 聚合；fill rate 用机会数作分母。"""
    groups: dict[tuple[EntryMode, ExitVariant], list[EntryExitSample]] = {}
    for sample in result.samples:
        groups.setdefault((sample.entry_mode, sample.exit_mode), []).append(sample)

    opportunities = Counter(
        opportunity.entry_mode for opportunity in result.opportunities
    )
    summaries: list[MatrixSummary] = []
    for (entry_mode, exit_mode), group in sorted(
        groups.items(),
        key=lambda item: (
            list(EntryMode).index(item[0][0]),
            list(ExitVariant).index(item[0][1]),
        ),
    ):
        distribution = summarize(
            [sample.r_net for sample in group],
            config,
        )
        summaries.append(
            MatrixSummary(
                entry_mode=entry_mode,
                exit_mode=exit_mode,
                n=len(group),
                opportunities=opportunities[entry_mode],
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


def split_matrix_by_time(
    result: MatrixResult,
    fraction: float = 0.7,
) -> tuple[MatrixResult, MatrixResult]:
    """按形态整体切分矩阵，保证同一形态的入场/出场不跨集合。"""
    if not 0.0 < fraction < 1.0:
        raise ValueError(f"fraction 必须在 (0, 1) 内，实际 {fraction}")

    groups: dict[tuple[str, str, str], list[MatrixOpportunity]] = {}
    for opportunity in result.opportunities:
        key = (opportunity.symbol, opportunity.interval, opportunity.pattern_id)
        groups.setdefault(key, []).append(opportunity)

    ordered = sorted(
        groups.items(),
        key=lambda item: min(opportunity.pattern_time for opportunity in item[1]),
    )
    split = int(len(ordered) * fraction)
    train_keys = {key for key, _ in ordered[:split]}
    holdout_keys = {key for key, _ in ordered[split:]}

    train = MatrixResult(
        samples=[
            sample
            for sample in result.samples
            if (sample.symbol, sample.interval, sample.pattern_id) in train_keys
        ],
        opportunities=[
            opportunity
            for opportunity in result.opportunities
            if (
                opportunity.symbol,
                opportunity.interval,
                opportunity.pattern_id,
            )
            in train_keys
        ],
    )
    holdout = MatrixResult(
        samples=[
            sample
            for sample in result.samples
            if (sample.symbol, sample.interval, sample.pattern_id) in holdout_keys
        ],
        opportunities=[
            opportunity
            for opportunity in result.opportunities
            if (
                opportunity.symbol,
                opportunity.interval,
                opportunity.pattern_id,
            )
            in holdout_keys
        ],
    )
    return train, holdout


def fill_rates(result: MatrixResult) -> dict[EntryMode, tuple[int, int]]:
    """返回每个入场模式的 (触发数, 机会数)。"""
    total = Counter(opportunity.entry_mode for opportunity in result.opportunities)
    triggered = Counter(
        opportunity.entry_mode
        for opportunity in result.opportunities
        if opportunity.triggered
    )
    return {
        mode: (triggered[mode], total[mode])
        for mode in EntryMode
        if total[mode] > 0
    }


def _sample(
    result: TradeResult,
    *,
    entry_mode: EntryMode,
    exit_mode: ExitVariant,
    symbol: str,
    interval: str,
    entry_time: int,
    regime: str,
    pattern_time: int,
) -> EntryExitSample:
    mfe_capture = (
        max(result.r_gross, 0.0) / result.mfe_atr
        if result.mfe_atr > 0.0
        else 0.0
    )
    return EntryExitSample(
        symbol=symbol,
        interval=interval,
        pattern_id=result.plan.pattern_id,
        kind=result.plan.kind,
        direction=result.plan.direction,
        entry_mode=entry_mode,
        exit_mode=exit_mode,
        entry_time=entry_time,
        entry_price=result.plan.entry_price,
        r_gross=result.r_gross,
        r_net=result.r_net,
        mfe_atr=result.mfe_atr,
        mae_atr=result.mae_atr,
        mfe_capture=mfe_capture,
        tp1_hit=any(fill.reason is FillReason.TP1 for fill in result.fills),
        tp2_hit=any(fill.reason is FillReason.TP2 for fill in result.fills),
        final_reason=result.final_reason,
        regime=regime,
        pattern_time=pattern_time,
    )


def _rate(values: Sequence[bool]) -> float:
    if not values:
        return 0.0
    return float(np.count_nonzero(values) / len(values))
