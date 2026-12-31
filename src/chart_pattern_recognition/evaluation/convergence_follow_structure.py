"""收敛区间突破内部首个顶点后，三笔 Zigzag 结构是否顺势的统计。

口径（2026-12-27 确认）：

- **触发**：回放 episode 的第一条折点突破事件（``stage == 1``，收盘价首次越过最近的
  内部顶点）。
- **三笔窗口**：以「突破内部极点的那一笔」为第 1 笔，加上之后两笔，共 3 笔（4 个折点）。
  腿 k 覆盖 ``[pivots[k-1].confirm_index, pivots[k].confirm_index - 1]``；包含触发根的
  那条腿就是突破腿，未闭合的末腿延伸到数据末尾。第 1 笔 + 后两笔恰好是
  ``pivots[k-1 : k+3]``。
- **分类**：直接复用 ``structure_stats.classify_window`` —— 高点抬高 + 低点抬高 = 上升；
  高点降低 + 低点降低 = 下降；其余为收敛 / 扩散，任一侧持平为无结构（``shape = None``）。
- **判定**：向上突破后三笔为上升 → ``success``；向下突破后三笔为下降 → ``success``；
  其余（逆势、收敛、扩散、无结构）→ ``failed``；第 3 笔终点折点尚未确认，或触发根早于
  任何一段 / 落在未确认末腿内 → ``censored``（不计入成功率分母）。
- **去重**：同一 ``(symbol, interval)`` 中，同一方向、同一内部顶点价且落在已采纳样本
  观察窗（触发根 → 三笔窗口最后一根）内的触发，视为被相邻 / 升级结构重复记录而剔除。

统计是历史回放的描述性结果，不构成策略证据。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.convergence import ConvergenceDirection
from ..analysis.structure_stats import WindowShape, classify_window
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from .convergence_replay import ReplayEpisode, StageEvent, replay_frame
from .convergence_reverse_break import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    classify_group,
)

__all__ = [
    "GROUP_4PT",
    "GROUP_4TO6",
    "GROUP_6PT",
    "FollowFrameAnalysis",
    "FollowOutcome",
    "FollowSample",
    "analyze_frame",
    "classify_group",
    "measure_sample",
    "samples_from_episodes",
]


class FollowOutcome(StrEnum):
    """突破腿 + 后两笔三笔结构的顺势判定结果。"""

    SUCCESS = "success"
    FAILED = "failed"
    CENSORED = "censored"


@dataclass(frozen=True, slots=True)
class FollowSample:
    """一笔「突破内部首个顶点 → 三笔结构是否顺势」的样本。"""

    symbol: str
    interval: str
    group: str
    direction: ConvergenceDirection
    trigger_bar: int
    trigger_time: int
    trigger_close: float
    trigger_level: float
    outcome: FollowOutcome
    shape: WindowShape | None
    breakout_leg_start_bar: int | None
    window_end_bar: int | None
    confirm_bar: int | None
    bars_to_confirm: int | None


@dataclass(frozen=True, slots=True)
class FollowFrameAnalysis:
    """一个 (symbol, interval) 的回放统计产物。"""

    symbol: str
    interval: str
    bars: int
    first_time: int
    last_time: int
    episodes: int
    triggers: int
    samples: tuple[FollowSample, ...]
    skipped_duplicate: int


def _first_trigger_event(episode: ReplayEpisode) -> StageEvent | None:
    """episode 的第一条折点突破事件；没有则无触发。"""
    if not episode.stage_events:
        return None
    return episode.stage_events[0]


def _leg_index_at(pivots: Sequence[ZigzagPivot], bar: int) -> int | None:
    """返回包含 ``bar`` 的 Zigzag 腿下标 k（腿 k 由折点 k-1 走向折点 k）。

    ``bar`` 早于任何一段的起点时返回 None；未闭合的末腿延伸到数据末尾。
    """
    for k in range(1, len(pivots)):
        previous = pivots[k - 1]
        if previous.confirm_index is None or previous.confirm_index > bar:
            return None
        current = pivots[k]
        if current.confirm_index is None or current.confirm_index > bar:
            return k
    return None


def measure_sample(
    episode: ReplayEpisode,
    *,
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
) -> FollowSample | None:
    """把一个回放 episode 转成一笔顺势判定样本；没有折点突破事件返回 None。"""
    event = _first_trigger_event(episode)
    if event is None:
        return None
    trigger_bar = int(event.bar)
    if not 0 <= trigger_bar < int(close.shape[0]):
        return None

    def sample(
        *,
        outcome: FollowOutcome,
        shape: WindowShape | None = None,
        breakout_leg_start_bar: int | None = None,
        window_end_bar: int | None = None,
        confirm_bar: int | None = None,
        bars_to_confirm: int | None = None,
    ) -> FollowSample:
        return FollowSample(
            symbol=episode.symbol,
            interval=episode.interval,
            group=classify_group(episode),
            direction=event.direction,
            trigger_bar=trigger_bar,
            trigger_time=int(event.time),
            trigger_close=float(close[trigger_bar]),
            trigger_level=float(event.level_price),
            outcome=outcome,
            shape=shape,
            breakout_leg_start_bar=breakout_leg_start_bar,
            window_end_bar=window_end_bar,
            confirm_bar=confirm_bar,
            bars_to_confirm=bars_to_confirm,
        )

    leg = _leg_index_at(pivots, trigger_bar)
    if leg is None:
        return sample(outcome=FollowOutcome.CENSORED)
    breakout_start = pivots[leg - 1].confirm_index
    if breakout_start is None:
        return sample(outcome=FollowOutcome.CENSORED)

    last_needed = leg + 2
    if last_needed >= len(pivots):
        return sample(
            outcome=FollowOutcome.CENSORED,
            breakout_leg_start_bar=int(breakout_start),
        )
    confirm_index = pivots[last_needed].confirm_index
    if confirm_index is None:
        return sample(
            outcome=FollowOutcome.CENSORED,
            breakout_leg_start_bar=int(breakout_start),
        )

    window = pivots[leg - 1 : leg + 3]
    structure = classify_window(window)
    shape = structure.shape if structure is not None else None
    wanted = (
        WindowShape.RISING
        if event.direction is ConvergenceDirection.UP
        else WindowShape.FALLING
    )
    outcome = FollowOutcome.SUCCESS if shape is wanted else FollowOutcome.FAILED
    return sample(
        outcome=outcome,
        shape=shape,
        breakout_leg_start_bar=int(breakout_start),
        window_end_bar=int(confirm_index) - 1,
        confirm_bar=int(confirm_index),
        bars_to_confirm=int(confirm_index) - trigger_bar,
    )


def _is_duplicate(
    sample: FollowSample,
    prior: FollowSample,
    *,
    last_bar: int,
) -> bool:
    """sample 是否为 prior 所记录的同一个触发（同方向、同顶点价、仍在观察窗内）。"""
    if sample.direction is not prior.direction:
        return False
    if not math.isclose(
        sample.trigger_level, prior.trigger_level, rel_tol=1e-9, abs_tol=1e-9
    ):
        return False
    window_end = prior.window_end_bar if prior.window_end_bar is not None else last_bar
    return sample.trigger_bar <= window_end


def samples_from_episodes(
    episodes: Sequence[ReplayEpisode],
    *,
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
) -> tuple[tuple[FollowSample, ...], int]:
    """把一段回放 episode 序列转成去重后的样本；返回 ``(样本, 重复剔除数)``。"""
    measured: list[FollowSample] = []
    for episode in episodes:
        sample = measure_sample(episode, pivots=pivots, close=close)
        if sample is not None:
            measured.append(sample)
    measured.sort(key=lambda item: (item.trigger_bar, item.trigger_time))

    accepted: list[FollowSample] = []
    skipped = 0
    last_bar = int(close.shape[0]) - 1
    for sample in measured:
        if any(
            _is_duplicate(sample, prior, last_bar=last_bar)
            for prior in accepted
        ):
            skipped += 1
            continue
        accepted.append(sample)
    return tuple(accepted), skipped


def analyze_frame(
    symbol: str,
    interval: str,
    frame: DataFrame,
    *,
    episodes: list[ReplayEpisode] | None = None,
) -> FollowFrameAnalysis:
    """回放单个 ``(symbol, interval)`` 并统计顺势三笔结构样本。"""
    ordered = (
        frame.sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )
    times = ordered["time"].to_numpy(dtype=np.int64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    pivots = zigzag_indicator(ordered).pivots
    if episodes is None:
        episodes = replay_frame(symbol, interval, ordered)
    samples, skipped = samples_from_episodes(
        episodes, pivots=pivots, close=close
    )
    triggers = sum(1 for episode in episodes if episode.stage_events)
    return FollowFrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=int(times.shape[0]),
        first_time=int(times[0]),
        last_time=int(times[-1]),
        episodes=len(episodes),
        triggers=triggers,
        samples=samples,
        skipped_duplicate=skipped,
    )