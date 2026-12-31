"""收敛突破后的未来走势指标：单样本计算。

口径（用户确认）：

- 主口径——``breakout`` 为收盘突破结构边界（``BreakoutEvent.source == "boundary"``），
  方向即突破方向；折点锚点突破等级 ``stage`` 仅作为辅助维度，不单独构成样本；
- 确认级别分组——``4pt``（突破时仍是 4 点，含之后才升级的）、
  ``6pt``（首次发现即 6 点）、``4to6``（4 点确认后升级到 6 点、升级后突破）；
- 突破当根收盘价为入场价；区间高度 ``width`` 为突破当根的上下边界差；
- 固定未来窗口 ``1/3/5/10/20`` 根：同时给百分比收益与区间高度倍数；
- 事件型指标（固定视界 ``EVENT_HORIZON = 20`` 根，只用收盘价）：
  MFE / MAE、到达 1× 区间高度、假突破（收盘回到突破边界内侧）、
  反向突破对侧边界、视界内折点突破等级（stage）演进；
- 对照组——未发生边界突破且已终结（``expired`` / ``invalidated``）的候选，
  以终结当根收盘为基准，统计无方向的前瞻走势（以 ATR 为尺度）。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.convergence import (
    TERMINAL_STATES,
    ConvergenceDirection,
    ConvergenceLevel,
    ConvergenceState,
)
from ..core.atr import atr_series
from .convergence_replay import ReplayEpisode

__all__ = [
    "EVENT_HORIZON",
    "FORWARD_WINDOWS",
    "GROUP_4PT",
    "GROUP_4TO6",
    "GROUP_6PT",
    "BaselineSummary",
    "BreakoutSample",
    "ControlSample",
    "FrameAnalysis",
    "WindowOutcome",
    "analyze_frame",
    "baseline_summary",
    "breakout_sample",
    "classify_group",
    "control_sample",
]

#: 固定前瞻窗口（根数）。
FORWARD_WINDOWS: tuple[int, ...] = (1, 3, 5, 10, 20)
#: 事件型指标的统一视界（根数）。
EVENT_HORIZON = 20

GROUP_4PT = "4pt"
GROUP_6PT = "6pt"
GROUP_4TO6 = "4to6"


@dataclass(frozen=True, slots=True)
class WindowOutcome:
    """单个固定窗口的前瞻结果。

    ``signed_ret_pct`` / ``unit_multiple`` / ``hit`` 对突破组带方向；
    ``unit_multiple`` 在突破组是区间高度倍数、在对照组是 ATR 倍数。
    """

    bars: int
    ret_pct: float
    signed_ret_pct: float
    unit_multiple: float
    hit: bool


@dataclass(frozen=True, slots=True)
class BreakoutSample:
    """一笔边界突破样本。"""

    symbol: str
    interval: str
    group: str
    direction: ConvergenceDirection
    breakout_bar: int
    breakout_time: int
    entry: float
    width: float
    width_atr: float
    level_at_breakout: ConvergenceLevel
    upgraded_later: bool
    stage_at_breakout: int
    stage_at_horizon: int | None
    stage_gain_at_horizon: int | None
    windows: tuple[WindowOutcome, ...]
    mfe_pct: float | None
    mae_pct: float | None
    mfe_width: float | None
    mae_width: float | None
    reach_1x: bool | None
    bars_to_1x: int | None
    false_breakout: bool | None
    bars_to_false: int | None
    reverse_break: bool | None


@dataclass(frozen=True, slots=True)
class ControlSample:
    """一笔未突破即终结的对照样本（无方向）。"""

    symbol: str
    interval: str
    terminal_state: ConvergenceState
    terminal_bar: int
    terminal_time: int
    entry: float
    atr: float
    windows: tuple[WindowOutcome, ...]
    mfe_up_pct: float | None
    mfe_down_pct: float | None
    reach_up_1atr: bool | None
    reach_down_1atr: bool | None


@dataclass(frozen=True, slots=True)
class BaselineSummary:
    """同 (symbol, interval) 全体 bar 的无方向前瞻基准。

    每个窗口字典：``bars -> (样本数, 平均收益%, 上涨占比)``；``mfe_up_pct`` /
    ``mfe_down_pct`` 为视界内平均最大上行 / 下行幅度百分比。
    """

    windows: dict[int, tuple[int, float, float]]
    mfe_up_pct: float | None
    mfe_down_pct: float | None


@dataclass(frozen=True, slots=True)
class FrameAnalysis:
    """一个 (symbol, interval) 的回放统计产物。"""

    symbol: str
    interval: str
    bars: int
    first_time: int
    last_time: int
    episodes: int
    breakouts: tuple[BreakoutSample, ...]
    controls: tuple[ControlSample, ...]
    censored_open: int
    baseline: BaselineSummary


def classify_group(episode: ReplayEpisode) -> str | None:
    """按确认级别给突破样本分组；非边界突破返回 None。"""
    breakout = episode.breakout
    if breakout is None or breakout.source != "boundary":
        return None
    if episode.level_initial is ConvergenceLevel.CONFIRMED_6PT:
        return GROUP_6PT
    if breakout.level is ConvergenceLevel.CONFIRMED_6PT:
        return GROUP_4TO6
    return GROUP_4PT


def analyze_frame(
    symbol: str,
    interval: str,
    frame: DataFrame,
    *,
    episodes: list[ReplayEpisode] | None = None,
    windows: tuple[int, ...] = FORWARD_WINDOWS,
    horizon: int = EVENT_HORIZON,
) -> FrameAnalysis:
    """把回放结果转成突破样本 + 对照样本 + 基准。"""
    if episodes is None:
        from .convergence_replay import replay_frame

        episodes = replay_frame(symbol, interval, frame)
    times = frame["time"].to_numpy(dtype=np.int64)
    close = frame["close"].to_numpy(dtype=np.float64)
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        close,
    )
    breakouts: list[BreakoutSample] = []
    controls: list[ControlSample] = []
    censored = 0
    for episode in episodes:
        group = classify_group(episode)
        if group is not None:
            sample = breakout_sample(
                episode,
                group=group,
                close=close,
                atr=atr,
                windows=windows,
                horizon=horizon,
            )
            if sample is not None:
                breakouts.append(sample)
            continue
        if episode.state is ConvergenceState.BROKEN_OUT:
            continue
        if episode.state in TERMINAL_STATES and episode.terminal_bar is not None:
            control = control_sample(
                episode,
                close=close,
                atr=atr,
                windows=windows,
                horizon=horizon,
            )
            if control is not None:
                controls.append(control)
            continue
        censored += 1
    return FrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=int(times.shape[0]),
        first_time=int(times[0]),
        last_time=int(times[-1]),
        episodes=len(episodes),
        breakouts=tuple(breakouts),
        controls=tuple(controls),
        censored_open=censored,
        baseline=baseline_summary(close, windows=windows, horizon=horizon),
    )


def breakout_sample(
    episode: ReplayEpisode,
    *,
    group: str,
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    windows: tuple[int, ...],
    horizon: int,
) -> BreakoutSample | None:
    breakout = episode.breakout
    if breakout is None:
        return None
    n = close.shape[0]
    bar = breakout.bar
    if not 0 <= bar < n:
        return None
    entry = breakout.close
    width = breakout.width
    if entry <= 0.0 or width <= 0.0:
        return None
    atr_value = float(atr[bar])
    width_atr = width / atr_value if np.isfinite(atr_value) and atr_value > 0 else float("nan")
    sign = 1.0 if breakout.direction is ConvergenceDirection.UP else -1.0
    outcomes: list[WindowOutcome] = []
    for bars in windows:
        index = bar + bars
        if index >= n:
            continue
        move = float(close[index]) - entry
        signed = sign * move
        outcomes.append(
            WindowOutcome(
                bars=bars,
                ret_pct=move / entry * 100.0,
                signed_ret_pct=signed / entry * 100.0,
                unit_multiple=signed / width,
                hit=signed > 0.0,
            )
        )
    stage_at_breakout = _stage_by_bar(episode, bar)
    mfe_pct: float | None = None
    mae_pct: float | None = None
    mfe_width: float | None = None
    mae_width: float | None = None
    reach_1x: bool | None = None
    bars_to_1x: int | None = None
    false_breakout: bool | None = None
    bars_to_false: int | None = None
    reverse_break: bool | None = None
    stage_at_horizon: int | None = None
    stage_gain: int | None = None
    if bar + horizon < n:
        future = close[bar + 1 : bar + horizon + 1]
        favorable = sign * (future - entry)
        mfe_price = max(0.0, float(favorable.max()))
        mae_price = max(0.0, float((-favorable).max()))
        mfe_pct = mfe_price / entry * 100.0
        mae_pct = mae_price / entry * 100.0
        mfe_width = mfe_price / width
        mae_width = mae_price / width
        target = entry + sign * width
        reached = future >= target if sign > 0 else future <= target
        reach_1x = bool(reached.any())
        if reach_1x:
            bars_to_1x = int(np.argmax(reached)) + 1
        if sign > 0:
            failed = future < breakout.upper
            reversed_ = future < breakout.lower
        else:
            failed = future > breakout.lower
            reversed_ = future > breakout.upper
        false_breakout = bool(failed.any())
        if false_breakout:
            bars_to_false = int(np.argmax(failed)) + 1
        reverse_break = bool(reversed_.any())
        stage_at_horizon = _stage_by_bar(episode, bar + horizon)
        stage_gain = max(0, stage_at_horizon - stage_at_breakout)
    return BreakoutSample(
        symbol=episode.symbol,
        interval=episode.interval,
        group=group,
        direction=breakout.direction,
        breakout_bar=bar,
        breakout_time=breakout.time,
        entry=entry,
        width=width,
        width_atr=width_atr,
        level_at_breakout=breakout.level,
        upgraded_later=(
            episode.upgraded_bar is not None and episode.upgraded_bar > bar
        ),
        stage_at_breakout=stage_at_breakout,
        stage_at_horizon=stage_at_horizon,
        stage_gain_at_horizon=stage_gain,
        windows=tuple(outcomes),
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        mfe_width=mfe_width,
        mae_width=mae_width,
        reach_1x=reach_1x,
        bars_to_1x=bars_to_1x,
        false_breakout=false_breakout,
        bars_to_false=bars_to_false,
        reverse_break=reverse_break,
    )


def control_sample(
    episode: ReplayEpisode,
    *,
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    windows: tuple[int, ...],
    horizon: int,
) -> ControlSample | None:
    bar = episode.terminal_bar
    if bar is None or not 0 <= bar < close.shape[0]:
        return None
    entry = float(close[bar])
    atr_value = float(atr[bar])
    if entry <= 0.0 or not np.isfinite(atr_value) or atr_value <= 0.0:
        return None
    n = close.shape[0]
    outcomes: list[WindowOutcome] = []
    for bars in windows:
        index = bar + bars
        if index >= n:
            continue
        move = float(close[index]) - entry
        outcomes.append(
            WindowOutcome(
                bars=bars,
                ret_pct=move / entry * 100.0,
                signed_ret_pct=move / entry * 100.0,
                unit_multiple=move / atr_value,
                hit=move > 0.0,
            )
        )
    mfe_up_pct: float | None = None
    mfe_down_pct: float | None = None
    reach_up: bool | None = None
    reach_down: bool | None = None
    if bar + horizon < n:
        future = close[bar + 1 : bar + horizon + 1]
        mfe_up_pct = max(0.0, float(future.max()) - entry) / entry * 100.0
        mfe_down_pct = max(0.0, entry - float(future.min())) / entry * 100.0
        reach_up = bool((future >= entry + atr_value).any())
        reach_down = bool((future <= entry - atr_value).any())
    return ControlSample(
        symbol=episode.symbol,
        interval=episode.interval,
        terminal_state=episode.state,
        terminal_bar=bar,
        terminal_time=int(episode.terminal_time or 0),
        entry=entry,
        atr=atr_value,
        windows=tuple(outcomes),
        mfe_up_pct=mfe_up_pct,
        mfe_down_pct=mfe_down_pct,
        reach_up_1atr=reach_up,
        reach_down_1atr=reach_down,
    )


def _stage_by_bar(episode: ReplayEpisode, bar: int) -> int:
    stage = 0
    for event in episode.stage_events:
        if event.bar <= bar:
            stage = max(stage, event.stage)
    return stage


def baseline_summary(
    close: NDArray[np.float64],
    *,
    windows: tuple[int, ...] = FORWARD_WINDOWS,
    horizon: int = EVENT_HORIZON,
) -> BaselineSummary:
    """全体 bar 的无方向前瞻统计（每个 bar 当入场点）。"""
    n = close.shape[0]
    stats: dict[int, tuple[int, float, float]] = {}
    for bars in windows:
        if n <= bars:
            continue
        base = close[:-bars]
        future = close[bars:]
        valid = (base > 0.0) & np.isfinite(base) & np.isfinite(future)
        if not bool(valid.any()):
            continue
        ret = (future[valid] / base[valid] - 1.0) * 100.0
        stats[bars] = (int(ret.shape[0]), float(ret.mean()), float((ret > 0).mean()))
    mfe_up: float | None = None
    mfe_down: float | None = None
    if n > horizon:
        base = close[:-horizon]
        window = np.lib.stride_tricks.sliding_window_view(close, horizon + 1)[:, 1:]
        valid = (base > 0.0) & np.isfinite(base)
        if bool(valid.any()):
            up = (window.max(axis=1)[valid] - base[valid]) / base[valid] * 100.0
            down = (base[valid] - window.min(axis=1)[valid]) / base[valid] * 100.0
            mfe_up = float(np.maximum(up, 0.0).mean())
            mfe_down = float(np.maximum(down, 0.0).mean())
    return BaselineSummary(windows=stats, mfe_up_pct=mfe_up, mfe_down_pct=mfe_down)