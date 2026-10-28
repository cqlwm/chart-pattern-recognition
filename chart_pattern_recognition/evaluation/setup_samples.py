"""L4.5c Setup 样本：把触发翻译成 Episode，并生成方向匹配基线。

setup 规则只回答“是否触发、方向是什么”；本模块才调用 `build_episode` 计算三重屏障。
基线 = 同 `symbol × interval × pivot_kind × direction` 的全部已判定 episode，
不附加任何 setup 条件。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike
from pandas import DataFrame

from ..analysis.setups import (
    DEFAULT_SETUP_SPEC,
    SetupId,
    SetupSpec,
    detect_setups,
)
from ..analysis.snapshot import StructureState, TrendSide
from ..zigzag import PivotKind, ZigzagPivot
from .episodes import (
    DEFAULT_EPISODE_CONFIG,
    Episode,
    EpisodeConfig,
    build_episode,
    build_episodes,
)


@dataclass(frozen=True, slots=True)
class SetupSample:
    """一个 setup 触发对应的已判定样本。"""

    setup_id: SetupId
    setup_version: str
    symbol: str
    interval: str
    pivot_kind: PivotKind
    direction: int
    trigger_index: int
    trigger_time: int
    trigger_price: float
    state: StructureState
    ema_side: TrendSide
    regime: str
    episode: Episode


@dataclass(frozen=True, slots=True)
class SetupDataset:
    """一个 symbol × interval 的 setup 样本与方向匹配基线。"""

    symbol: str
    interval: str
    samples: tuple[SetupSample, ...]
    baselines: dict[tuple[PivotKind, int], tuple[Episode, ...]]


def build_setup_dataset(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    symbol: str,
    interval: str,
    *,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
    setup_spec: SetupSpec = DEFAULT_SETUP_SPEC,
) -> SetupDataset:
    """遍历已确认折点，生成 setup 样本与基线。

    Raises
    ------
    ValueError
        缺少 `time` 列、数组长度不一致，或 setup 方向与基础 episode 矛盾。
    """
    if "time" not in df.columns:
        raise ValueError("setup 样本需要 time 列")
    times = df["time"].to_numpy(dtype=np.int64)
    if times.shape[0] != len(df):
        raise ValueError("time 列长度与行情不一致")

    episodes = build_episodes(
        df=df,
        pivots=pivots,
        atr=atr,
        symbol=symbol,
        interval=interval,
        config=config,
        ema=ema,
    )
    base_by_pivot = {episode.pivot_index: episode for episode in episodes}

    samples: list[SetupSample] = []
    for k, pivot in enumerate(pivots):
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            continue
        triggers = detect_setups(
            df,
            pivots,
            atr,
            ema,
            as_of_index=confirm_index,
            spec=setup_spec,
        )
        if not triggers:
            continue
        boundary = (
            pivots[k + 1].confirm_index if k + 1 < len(pivots) else None
        )
        if boundary is None:
            continue
        for trigger in triggers:
            episode = _episode_for(
                df,
                pivot=pivot,
                confirm_index=confirm_index,
                boundary=boundary,
                direction=trigger.direction,
                atr=atr,
                ema=ema,
                symbol=symbol,
                interval=interval,
                config=config,
                base=base_by_pivot.get(pivot.index),
                setup_id=trigger.setup_id,
            )
            if episode is None or episode.r_net is None:
                continue
            samples.append(
                SetupSample(
                    setup_id=trigger.setup_id,
                    setup_version=setup_spec.version,
                    symbol=symbol,
                    interval=interval,
                    pivot_kind=pivot.kind,
                    direction=trigger.direction,
                    trigger_index=confirm_index,
                    trigger_time=int(times[confirm_index]),
                    trigger_price=trigger.trigger_price,
                    state=trigger.state,
                    ema_side=trigger.ema_side,
                    regime=episode.regime,
                    episode=episode,
                )
            )

    baselines = _baselines(
        df,
        pivots,
        atr,
        ema,
        symbol=symbol,
        interval=interval,
        config=config,
        base_by_pivot=base_by_pivot,
    )
    return SetupDataset(
        symbol=symbol,
        interval=interval,
        samples=tuple(samples),
        baselines=baselines,
    )


def _episode_for(
    df: DataFrame,
    *,
    pivot: ZigzagPivot,
    confirm_index: int,
    boundary: int,
    direction: int,
    atr: ArrayLike,
    ema: ArrayLike,
    symbol: str,
    interval: str,
    config: EpisodeConfig,
    base: Episode | None,
    setup_id: SetupId,
) -> Episode | None:
    if base is not None and base.direction == direction:
        return base
    if setup_id in (SetupId.TREND_PULLBACK, SetupId.RANGE_REVERSAL):
        raise ValueError(
            f"{setup_id} 方向 {direction} 与基础 episode 方向 "
            f"{None if base is None else base.direction} 矛盾"
        )
    return build_episode(
        df,
        pivot=pivot,
        confirm_index=confirm_index,
        boundary=boundary,
        direction=direction,
        atr=atr,
        symbol=symbol,
        interval=interval,
        config=config,
        ema=ema,
    )


def _baselines(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    *,
    symbol: str,
    interval: str,
    config: EpisodeConfig,
    base_by_pivot: dict[int, Episode],
) -> dict[tuple[PivotKind, int], tuple[Episode, ...]]:
    grouped: dict[tuple[PivotKind, int], list[Episode]] = {}
    cache: dict[tuple[int, int], Episode] = {}
    for k, pivot in enumerate(pivots):
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            continue
        boundary = (
            pivots[k + 1].confirm_index if k + 1 < len(pivots) else None
        )
        if boundary is None:
            continue
        for direction in (-1, 1):
            key = (pivot.index, direction)
            episode = cache.get(key)
            if episode is None:
                episode = base_by_pivot.get(pivot.index)
                if episode is None or episode.direction != direction:
                    episode = build_episode(
                        df,
                        pivot=pivot,
                        confirm_index=confirm_index,
                        boundary=boundary,
                        direction=direction,
                        atr=atr,
                        symbol=symbol,
                        interval=interval,
                        config=config,
                        ema=ema,
                    )
                cache[key] = episode
            if episode.r_net is None:
                continue
            grouped.setdefault((pivot.kind, direction), []).append(episode)

    return {key: tuple(values) for key, values in grouped.items()}
