"""收敛区间突破内部首个顶点后，随后两根反向 Zigzag 线段反向突破对侧内部顶点的统计。

口径（2026-12-27 确认）：

- **触发**：收敛结构（回放 episode）的第一条折点突破事件（``stage == 1``，收盘价首次
  越过最近的内部顶点）：向上越过最近内部高点（4 点结构为后一个高点），向下越过最近
  内部低点（4 点结构为后一个低点）。
- **反向目标**：对侧最近的内部顶点 —— 向上突破看内部低点（低点锚点价的最大值），
  向下突破看内部高点（高点锚点价的最小值）。
- **反向线段**：Zigzag 腿；自触发根起（腿首根 ``>=`` 触发根）的第一根、第二根与突破
  方向相反的腿（向上突破数下降腿：HIGH → LOW；向下突破数上升腿：LOW → HIGH）。
- **达成**：两根反向线段任一根的 bar 区间内，收盘价严格越过反向目标 → 成功；
  两根反向线段走完仍未越过 → 失败；数据结束前不足两根已确认的反向线段 → 删失。
- **观察窗**：触发根到第二根反向线段确认前一根；只检查两根反向线段自身的 bar 区间，
  中间反向腿（回抽腿）与窗外 bar 不算。
- **去重**：同一 ``(symbol, interval)`` 中，同一方向、同一内部顶点价的触发若落在已采纳
  样本的观察窗内，视为同一个触发被相邻/升级结构重复记录而剔除；不同顶点、不同方向或
  观察窗结束之后的触发各自独立成样本。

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

from ..analysis.convergence import ConvergenceDirection, ConvergenceLevel
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from .convergence_breakout import GROUP_4PT, GROUP_4TO6, GROUP_6PT
from .convergence_replay import ReplayEpisode, StageEvent, replay_frame

__all__ = [
    "GROUP_4PT",
    "GROUP_4TO6",
    "GROUP_6PT",
    "ReverseBreakSample",
    "ReverseFrameAnalysis",
    "ReverseOutcome",
    "analyze_frame",
    "classify_group",
    "measure_sample",
    "samples_from_episodes",
]


class ReverseOutcome(StrEnum):
    """反向突破的判定结果。"""

    SUCCESS = "success"
    FAILED = "failed"
    CENSORED = "censored"


@dataclass(frozen=True, slots=True)
class ReverseBreakSample:
    """一笔「突破内部首个顶点 → 两根反向线段能否反向突破对侧内部顶点」的样本。"""

    symbol: str
    interval: str
    group: str
    direction: ConvergenceDirection
    trigger_bar: int
    trigger_time: int
    trigger_close: float
    trigger_level: float
    target_price: float
    outcome: ReverseOutcome
    hit_leg: int | None
    hit_bar: int | None
    bars_to_hit: int | None
    first_leg_start_bar: int | None
    window_end_bar: int | None


@dataclass(frozen=True, slots=True)
class ReverseFrameAnalysis:
    """一个 (symbol, interval) 的回放统计产物。"""

    symbol: str
    interval: str
    bars: int
    first_time: int
    last_time: int
    episodes: int
    triggers: int
    samples: tuple[ReverseBreakSample, ...]
    skipped_duplicate: int


def classify_group(episode: ReplayEpisode) -> str:
    """按结构级别分组：4 点 / 6 点（首发）/ 4→6 升级。"""
    if episode.level_initial is ConvergenceLevel.CONFIRMED_6PT:
        return GROUP_6PT
    if episode.level is ConvergenceLevel.CONFIRMED_6PT:
        return GROUP_4TO6
    return GROUP_4PT


def _first_trigger_event(episode: ReplayEpisode) -> StageEvent | None:
    """episode 的第一条折点突破事件；没有则无触发。"""
    if not episode.stage_events:
        return None
    return episode.stage_events[0]


def _nearest_anchor_price(
    episode: ReplayEpisode, kind: PivotKind
) -> float | None:
    """结构里离现价最近的同类型锚点价：高点取最小值，低点取最大值。"""
    prices = [
        anchor.price
        for anchor in episode.structure.anchors
        if anchor.kind is kind
    ]
    if not prices:
        return None
    return min(prices) if kind is PivotKind.HIGH else max(prices)


def _find_reverse_legs(
    pivots: Sequence[ZigzagPivot], *, start_bar: int, want: PivotKind
) -> tuple[int, int | None] | None:
    """找自 ``start_bar`` 起的第一、第二根反向腿的终点折点下标。

    返回 ``None`` 表示触发后没有反向腿；``(first, None)`` 表示只有第一根
    （第二根未确认或不存在）。
    """
    first: int | None = None
    for index in range(1, len(pivots)):
        previous = pivots[index - 1]
        if previous.confirm_index is None:
            break
        if previous.confirm_index < start_bar:
            continue
        pivot = pivots[index]
        if pivot.kind is want and pivot.confirmed and pivot.confirm_index is not None:
            first = index
            break
    if first is None:
        return None
    second = first + 2
    if second < len(pivots):
        pivot = pivots[second]
        if pivot.kind is want and pivot.confirmed and pivot.confirm_index is not None:
            return first, second
    return first, None


def _confirm_index(pivot: ZigzagPivot) -> int:
    confirm_index = pivot.confirm_index
    if confirm_index is None:
        raise ValueError("未确认折点没有 confirm_index")
    return int(confirm_index)


def _first_hit(
    close: NDArray[np.float64],
    *,
    start: int,
    end: int,
    target: float,
    up: bool,
) -> int | None:
    """在 ``close[start..end]`` 中找第一根严格越过目标的 bar。"""
    if end < start:
        return None
    window = close[start : end + 1]
    mask = window < target if up else window > target
    if not bool(mask.any()):
        return None
    return start + int(np.argmax(mask))


def measure_sample(
    episode: ReplayEpisode,
    *,
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
) -> ReverseBreakSample | None:
    """把一个回放 episode 转成一笔反向突破样本；没有折点突破事件返回 None。"""
    event = _first_trigger_event(episode)
    if event is None:
        return None
    trigger_bar = int(event.bar)
    if not 0 <= trigger_bar < int(close.shape[0]):
        return None
    up = event.direction is ConvergenceDirection.UP
    target_price = _nearest_anchor_price(
        episode, PivotKind.LOW if up else PivotKind.HIGH
    )
    if target_price is None:
        return None

    want = PivotKind.LOW if up else PivotKind.HIGH
    legs = _find_reverse_legs(pivots, start_bar=trigger_bar, want=want)

    def sample(
        *,
        outcome: ReverseOutcome,
        hit_leg: int | None = None,
        hit_bar: int | None = None,
        bars_to_hit: int | None = None,
        first_leg_start_bar: int | None = None,
        window_end_bar: int | None = None,
    ) -> ReverseBreakSample:
        return ReverseBreakSample(
            symbol=episode.symbol,
            interval=episode.interval,
            group=classify_group(episode),
            direction=event.direction,
            trigger_bar=trigger_bar,
            trigger_time=int(event.time),
            trigger_close=float(close[trigger_bar]),
            trigger_level=float(event.level_price),
            target_price=float(target_price),
            outcome=outcome,
            hit_leg=hit_leg,
            hit_bar=hit_bar,
            bars_to_hit=bars_to_hit,
            first_leg_start_bar=first_leg_start_bar,
            window_end_bar=window_end_bar,
        )

    if legs is None:
        return sample(outcome=ReverseOutcome.CENSORED)
    first, second = legs
    first_start = _confirm_index(pivots[first - 1])
    if second is None:
        return sample(
            outcome=ReverseOutcome.CENSORED, first_leg_start_bar=first_start
        )

    first_end = _confirm_index(pivots[first]) - 1
    second_start = _confirm_index(pivots[second - 1])
    second_end = _confirm_index(pivots[second]) - 1

    hit_bar: int | None = None
    hit_leg: int | None = None
    for leg, (start, end) in enumerate(
        ((first_start, first_end), (second_start, second_end)), start=1
    ):
        hit = _first_hit(close, start=start, end=end, target=target_price, up=up)
        if hit is not None:
            hit_bar = hit
            hit_leg = leg
            break
    if hit_bar is None or hit_leg is None:
        return sample(
            outcome=ReverseOutcome.FAILED,
            first_leg_start_bar=first_start,
            window_end_bar=second_end,
        )
    return sample(
        outcome=ReverseOutcome.SUCCESS,
        hit_leg=hit_leg,
        hit_bar=hit_bar,
        bars_to_hit=hit_bar - trigger_bar,
        first_leg_start_bar=first_start,
        window_end_bar=second_end,
    )


def samples_from_episodes(
    episodes: Sequence[ReplayEpisode],
    *,
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
) -> tuple[tuple[ReverseBreakSample, ...], int]:
    """把一段回放 episode 序列转成去重后的样本；返回 ``(样本, 重复剔除数)``。"""
    measured: list[ReverseBreakSample] = []
    for episode in episodes:
        sample = measure_sample(episode, pivots=pivots, close=close)
        if sample is not None:
            measured.append(sample)
    measured.sort(key=lambda item: (item.trigger_bar, item.trigger_time))

    accepted: list[ReverseBreakSample] = []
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


def _is_duplicate(
    sample: ReverseBreakSample,
    prior: ReverseBreakSample,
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


def analyze_frame(
    symbol: str,
    interval: str,
    frame: DataFrame,
    *,
    episodes: list[ReplayEpisode] | None = None,
) -> ReverseFrameAnalysis:
    """回放单个 ``(symbol, interval)`` 并统计反向突破样本。"""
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
    return ReverseFrameAnalysis(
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