"""把收敛扫描器的生命周期在历史 K 线上逐根回放。

背景：实时扫描器每 tick 只对最新已收盘的一根做判定，候选只在被扫描到之后才落库，
所以本地候选库只覆盖扫描开启以来的短窗口。要做"4 点 / 6 点确认后向上 / 向下突破
的未来走势"统计，需要把同一套判定逻辑在更长的历史 K 线上重放一遍。

回放严格镜像 ``ConvergenceScanner._handle`` 与 ``ConvergenceStore`` 的语义：

- 折点确认（``confirm_index``）当根重跑 ``evaluate_convergence``；其余 bar 沿用上次
  结构，只按当根收盘重算状态；结构 ``bars_to_apex <= 0`` 时同样重跑（与扫描器一致）；
- 首次发现即 ``broken_out`` 时套用 ``allow_first_seen`` 冷启动约束；
- 同一 ``known_at`` 的结构原地更新（4 点可升 6 点，不降级）；更晚的 ``known_at``
  视为新结构：同槽位所有未终结旧候选置 ``expired`` 后新建；
- 未检出结构时沿用 latest 续判：顶点已过只累计折点突破、收盘越界置
  ``broken_out``、收盘回到区间内且尚未突破则置 ``invalidated``；
- 折点突破等级（``track_breakouts``）每次在 upsert / 续判之后独立累计。

回放不模拟人工处置、关注、归档与候选入库延迟；它们不改变结构生命周期。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.convergence import (
    ACTIVE_STATES,
    DEFAULT_CONVERGENCE_SPEC,
    TERMINAL_STATES,
    TRACKED_STATES,
    ConvergenceBreakout,
    ConvergenceDirection,
    ConvergenceEvaluation,
    ConvergenceLevel,
    ConvergenceSpec,
    ConvergenceState,
    ConvergenceStructure,
    bars_to_apex,
    boundary_values,
    evaluate_convergence,
    structure_state,
    track_breakouts,
)
from ..core.atr import atr_series
from ..core.intervals import bar_close, bars_between
from ..core.zigzag import ZigzagPivot, zigzag_indicator

__all__ = [
    "BreakoutEvent",
    "EpisodeState",
    "ReplayArrays",
    "ReplayEpisode",
    "StageEvent",
    "allow_first_seen",
    "apply_broken_out",
    "replay_frame",
    "update_active",
    "upsert_episode",
]

#: 与 ``convergence_jobs._MAX_FIRST_SEEN_BREAKOUT_BARS`` 保持一致。
_MAX_FIRST_SEEN_BREAKOUT_BARS = 3


def _empty_stage_events() -> list[StageEvent]:
    return []


@dataclass(frozen=True, slots=True)
class BreakoutEvent:
    """候选首次进入 ``broken_out`` 的事件记录（主口径）。

    ``source == "boundary"`` 表示收盘突破结构边界（主口径）；
    ``source == "anchor_fallback"`` 表示由折点突破等级反向置位（理论上罕见，
    出现时说明该 bar 的折点突破发生在边界判定之前）。
    """

    bar: int
    time: int
    direction: ConvergenceDirection
    close: float
    upper: float
    lower: float
    level: ConvergenceLevel
    source: str

    @property
    def width(self) -> float:
        """突破当根的区间高度（上边界 - 下边界）。"""
        return self.upper - self.lower


@dataclass(frozen=True, slots=True)
class StageEvent:
    """一次折点锚点突破（``ConvergenceBreakout`` 的回放投影）。"""

    stage: int
    direction: ConvergenceDirection
    bar: int
    time: int
    price: float
    level_price: float


@dataclass(frozen=True, slots=True)
class ReplayEpisode:
    """一段回放出的收敛候选生命周期快照。

    ``state`` 是数据末尾的终态：``broken_out`` 表示已突破且仍在跟踪（不是终结）；
    ``expired`` / ``invalidated`` 是终结态；``forming`` / ``approaching`` 表示数据
    结束仍未突破、未失效。
    """

    symbol: str
    interval: str
    known_at: int
    created_bar: int
    created_time: int
    structure: ConvergenceStructure
    level_initial: ConvergenceLevel
    level: ConvergenceLevel
    upgraded_bar: int | None
    upgraded_time: int | None
    state: ConvergenceState
    breakout: BreakoutEvent | None
    stage: int
    stage_events: tuple[StageEvent, ...]
    terminal_bar: int | None
    terminal_time: int | None
    last_bar: int


@dataclass(slots=True)
class EpisodeState:
    """回放过程中的可变候选状态；只在 ``_snapshot`` 时转成 frozen 对象。"""

    symbol: str
    interval: str
    known_at: int
    created_bar: int
    created_time: int
    structure: ConvergenceStructure
    level_initial: ConvergenceLevel
    level: ConvergenceLevel
    upgraded_bar: int | None = None
    upgraded_time: int | None = None
    state: ConvergenceState = ConvergenceState.FORMING
    direction: ConvergenceDirection | None = None
    breakout: BreakoutEvent | None = None
    stage: int = 0
    stage_events: list[StageEvent] = field(default_factory=_empty_stage_events)
    terminal_bar: int | None = None
    terminal_time: int | None = None
    last_bar: int = 0

    def snapshot(self) -> ReplayEpisode:
        return ReplayEpisode(
            symbol=self.symbol,
            interval=self.interval,
            known_at=self.known_at,
            created_bar=self.created_bar,
            created_time=self.created_time,
            structure=self.structure,
            level_initial=self.level_initial,
            level=self.level,
            upgraded_bar=self.upgraded_bar,
            upgraded_time=self.upgraded_time,
            state=self.state,
            breakout=self.breakout,
            stage=self.stage,
            stage_events=tuple(self.stage_events),
            terminal_bar=self.terminal_bar,
            terminal_time=self.terminal_time,
            last_bar=self.last_bar,
        )


@dataclass(slots=True)
class ReplayArrays:
    """回放期间复用的 numpy 视图。"""

    times: NDArray[np.int64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]


def replay_frame(
    symbol: str,
    interval: str,
    frame: DataFrame,
    *,
    spec: ConvergenceSpec = DEFAULT_CONVERGENCE_SPEC,
) -> list[ReplayEpisode]:
    """回放单个 ``(symbol, interval)`` 的全部历史 K 线。

    Parameters
    ----------
    frame : DataFrame
        至少包含 ``time, high, low, close`` 列的已收盘 K 线（时间升序，
        ``time`` 为 UTC epoch 秒）。
    """
    ordered = frame.sort_values("time").drop_duplicates("time", keep="last")
    ordered = ordered.reset_index(drop=True)
    if len(ordered) < 60:
        return []
    arrays = ReplayArrays(
        times=ordered["time"].to_numpy(dtype=np.int64),
        high=ordered["high"].to_numpy(dtype=np.float64),
        low=ordered["low"].to_numpy(dtype=np.float64),
        close=ordered["close"].to_numpy(dtype=np.float64),
        atr=atr_series(
            ordered["high"].to_numpy(dtype=np.float64),
            ordered["low"].to_numpy(dtype=np.float64),
            ordered["close"].to_numpy(dtype=np.float64),
        ),
    )
    pivots = zigzag_indicator(ordered).pivots
    confirm_at: dict[int, list[ZigzagPivot]] = defaultdict(list)
    for pivot in pivots:
        if pivot.confirmed and pivot.confirm_index is not None:
            confirm_at[int(pivot.confirm_index)].append(pivot)

    confirmed: list[ZigzagPivot] = []
    eval_structure: ConvergenceStructure | None = None
    latest: EpisodeState | None = None
    states: list[EpisodeState] = []

    for t in range(len(ordered)):
        now = bar_close(interval, int(arrays.times[t]))
        evaluation = _detect_at(
            t,
            interval=interval,
            arrays=arrays,
            spec=spec,
            confirm_at=confirm_at,
            confirmed=confirmed,
            eval_structure=eval_structure,
        )
        eval_structure = evaluation.structure if evaluation is not None else None
        if evaluation is not None:
            if (
                evaluation.state is ConvergenceState.BROKEN_OUT
                and not allow_first_seen(
                    evaluation, latest, arrays, interval, t
                )
            ):
                continue
            latest = upsert_episode(
                latest,
                states,
                symbol=symbol,
                interval=interval,
                structure=evaluation.structure,
                state=evaluation.state,
                direction=evaluation.direction,
                upper=evaluation.upper_price,
                lower=evaluation.lower_price,
                arrays=arrays,
                t=t,
                now=now,
            )
            if latest.state not in TERMINAL_STATES:
                _track(latest, arrays, t)
            continue

        if latest is None or latest.state in TERMINAL_STATES:
            continue
        latest.last_bar = t
        if now >= latest.structure.apex_time:
            _track(latest, arrays, t)
            continue
        outcome = structure_state(
            latest.structure, close=float(arrays.close[t]), now=now
        )
        if outcome is None:
            if latest.state is ConvergenceState.BROKEN_OUT:
                _track(latest, arrays, t)
                continue
            latest.state = ConvergenceState.INVALIDATED
            latest.direction = None
            latest.terminal_bar = t
            latest.terminal_time = int(arrays.times[t])
            continue
        apply_broken_out(
            latest,
            direction=outcome.direction,
            close_t=float(arrays.close[t]),
            upper=outcome.upper_price,
            lower=outcome.lower_price,
            t=t,
            time_t=int(arrays.times[t]),
            source="boundary",
        )
        _track(latest, arrays, t)

    _mark_open_last_bar(states, len(ordered) - 1)
    return [state.snapshot() for state in states]


def _detect_at(
    t: int,
    *,
    interval: str,
    arrays: ReplayArrays,
    spec: ConvergenceSpec,
    confirm_at: dict[int, list[ZigzagPivot]],
    confirmed: list[ZigzagPivot],
    eval_structure: ConvergenceStructure | None,
) -> ConvergenceEvaluation | None:
    """给出第 ``t`` 根的检测结果；只在折点确认或结构顶点过期的当根重跑拟合。"""
    if t in confirm_at:
        confirmed.extend(confirm_at[t])
        if len(confirmed) < 4:
            return None
        return evaluate_convergence(
            confirmed,
            arrays.close,
            arrays.atr,
            arrays.times,
            interval=interval,
            settled_index=t,
            spec=spec,
        )
    if eval_structure is None:
        return None
    remaining = bars_to_apex(
        apex_time=eval_structure.apex_time,
        now=int(arrays.times[t]),
        interval=interval,
    )
    if remaining <= 0:
        return evaluate_convergence(
            confirmed,
            arrays.close,
            arrays.atr,
            arrays.times,
            interval=interval,
            settled_index=t,
            spec=spec,
        )
    structure = replace(eval_structure, bars_to_apex=remaining)
    values = boundary_values(structure, at_time=int(arrays.times[t]))
    if values is None:
        return None
    upper, lower = values
    close_t = float(arrays.close[t])
    if close_t > upper:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.UP,
            upper_price=upper,
            lower_price=lower,
        )
    if close_t < lower:
        return ConvergenceEvaluation(
            state=ConvergenceState.BROKEN_OUT,
            structure=structure,
            direction=ConvergenceDirection.DOWN,
            upper_price=upper,
            lower_price=lower,
        )
    state = (
        ConvergenceState.APPROACHING
        if remaining <= spec.approach_bars
        else ConvergenceState.FORMING
    )
    return ConvergenceEvaluation(
        state=state,
        structure=structure,
        direction=None,
        upper_price=upper,
        lower_price=lower,
    )


def allow_first_seen(
    evaluation: ConvergenceEvaluation,
    latest: EpisodeState | None,
    arrays: ReplayArrays,
    interval: str,
    t: int,
) -> bool:
    """镜像 ``ConvergenceScanner.allow_first_seen``（不含归档判定）。"""
    if evaluation.state is not ConvergenceState.BROKEN_OUT:
        return True
    if latest is not None:
        return True
    events = track_breakouts(
        evaluation.structure, arrays.close, arrays.times, settled_index=t
    )
    if not events:
        return False
    age = bars_between(interval, events[0].time, int(arrays.times[t])) - 1
    return age <= _MAX_FIRST_SEEN_BREAKOUT_BARS


def upsert_episode(
    latest: EpisodeState | None,
    states: list[EpisodeState],
    *,
    symbol: str,
    interval: str,
    structure: ConvergenceStructure,
    state: ConvergenceState,
    direction: ConvergenceDirection | None,
    upper: float,
    lower: float,
    arrays: ReplayArrays,
    t: int,
    now: int,
) -> EpisodeState:
    """镜像 ``ConvergenceStore.upsert`` + ``apply_state``（无持久化）。"""
    if latest is None:
        created = _create(
            symbol=symbol,
            interval=interval,
            structure=structure,
            state=state,
            direction=direction,
            upper=upper,
            lower=lower,
            arrays=arrays,
            t=t,
            now=now,
        )
        states.append(created)
        return created
    if latest.structure.known_at == structure.known_at:
        if latest.state in TERMINAL_STATES:
            return latest
        if (
            latest.level is ConvergenceLevel.CONFIRMED_6PT
            and structure.level is ConvergenceLevel.WARNING_4PT
        ):
            return latest
        update_active(
            latest,
            structure=structure,
            state=state,
            direction=direction,
            upper=upper,
            lower=lower,
            arrays=arrays,
            t=t,
        )
        return latest
    if structure.known_at <= latest.structure.known_at:
        return latest
    if latest.state not in TERMINAL_STATES:
        latest.state = ConvergenceState.EXPIRED
        latest.direction = None
        latest.terminal_bar = t
        latest.terminal_time = int(arrays.times[t])
    created = _create(
        symbol=symbol,
        interval=interval,
        structure=structure,
        state=state,
        direction=direction,
        upper=upper,
        lower=lower,
        arrays=arrays,
        t=t,
        now=now,
    )
    states.append(created)
    return created


def _create(
    *,
    symbol: str,
    interval: str,
    structure: ConvergenceStructure,
    state: ConvergenceState,
    direction: ConvergenceDirection | None,
    upper: float,
    lower: float,
    arrays: ReplayArrays,
    t: int,
    now: int,
) -> EpisodeState:
    episode = EpisodeState(
        symbol=symbol,
        interval=interval,
        known_at=structure.known_at,
        created_bar=t,
        created_time=now,
        structure=structure,
        level_initial=structure.level,
        level=structure.level,
        state=state,
        direction=direction,
        last_bar=t,
    )
    if state is ConvergenceState.BROKEN_OUT:
        apply_broken_out(
            episode,
            direction=direction,
            close_t=float(arrays.close[t]),
            upper=upper,
            lower=lower,
            t=t,
            time_t=int(arrays.times[t]),
            source="boundary",
        )
    return episode


def update_active(
    episode: EpisodeState,
    *,
    structure: ConvergenceStructure,
    state: ConvergenceState,
    direction: ConvergenceDirection | None,
    upper: float,
    lower: float,
    arrays: ReplayArrays,
    t: int,
) -> None:
    """镜像 ``ConvergenceStore.update_active``。"""
    if episode.state is ConvergenceState.BROKEN_OUT and state in ACTIVE_STATES:
        resolved_state = ConvergenceState.BROKEN_OUT
    else:
        resolved_state = state
    if direction is not None:
        resolved_direction = direction
    elif resolved_state is ConvergenceState.BROKEN_OUT:
        resolved_direction = episode.direction
    else:
        resolved_direction = None
    if (
        structure.level is ConvergenceLevel.CONFIRMED_6PT
        and episode.level is ConvergenceLevel.WARNING_4PT
    ):
        episode.level = ConvergenceLevel.CONFIRMED_6PT
        episode.upgraded_bar = t
        episode.upgraded_time = int(arrays.times[t])
    if (
        resolved_state is ConvergenceState.BROKEN_OUT
        and episode.state is not ConvergenceState.BROKEN_OUT
    ):
        apply_broken_out(
            episode,
            direction=direction,
            close_t=float(arrays.close[t]),
            upper=upper,
            lower=lower,
            t=t,
            time_t=int(arrays.times[t]),
            source="boundary",
        )
    else:
        episode.state = resolved_state
    episode.direction = resolved_direction
    episode.structure = structure
    episode.last_bar = t


def apply_broken_out(
    episode: EpisodeState,
    *,
    direction: ConvergenceDirection | None,
    close_t: float,
    upper: float,
    lower: float,
    t: int,
    time_t: int,
    source: str,
) -> None:
    if direction is None:
        return
    if episode.breakout is None:
        episode.breakout = BreakoutEvent(
            bar=t,
            time=time_t,
            direction=direction,
            close=close_t,
            upper=upper,
            lower=lower,
            level=episode.level,
            source=source,
        )
    episode.state = ConvergenceState.BROKEN_OUT
    episode.direction = direction
    episode.last_bar = t


def _track(episode: EpisodeState, arrays: ReplayArrays, t: int) -> None:
    """镜像 ``ConvergenceScanner._track_breakouts`` 与 ``apply_breakouts``。"""
    if episode.state not in TRACKED_STATES:
        return
    events: tuple[ConvergenceBreakout, ...] = track_breakouts(
        episode.structure, arrays.close, arrays.times, settled_index=t
    )
    if not events:
        return
    highest = events[-1]
    if highest.stage <= episode.stage:
        return
    for event in events:
        if event.stage <= episode.stage:
            continue
        bar = int(np.searchsorted(arrays.times, event.time, side="left"))
        episode.stage_events.append(
            StageEvent(
                stage=event.stage,
                direction=event.direction,
                bar=min(bar, t),
                time=event.time,
                price=event.price,
                level_price=event.level,
            )
        )
    episode.stage = highest.stage
    if episode.state is not ConvergenceState.BROKEN_OUT:
        values = boundary_values(episode.structure, at_time=int(arrays.times[t]))
        if values is not None:
            episode.breakout = BreakoutEvent(
                bar=t,
                time=int(arrays.times[t]),
                direction=highest.direction,
                close=float(arrays.close[t]),
                upper=values[0],
                lower=values[1],
                level=episode.level,
                source="anchor_fallback",
            )
    episode.state = ConvergenceState.BROKEN_OUT
    episode.direction = highest.direction
    episode.last_bar = t


def _mark_open_last_bar(states: list[EpisodeState], last_index: int) -> None:
    """数据结束时仍未终结的候选，存活到最后一根 bar。"""
    for state in states:
        if state.terminal_bar is None:
            state.last_bar = max(state.last_bar, last_index)