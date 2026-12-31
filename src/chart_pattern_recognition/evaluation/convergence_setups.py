"""收敛区间突破事件上的候选交易模式探索（描述性统计）。

候选臂共 8 个，组成 4 对同入场根的反向对照：

- ``stage_break`` / ``stage_fade``：触发根（收盘首次越过内部首个顶点）收盘入场，
  沿突破方向 / 反向；
- ``follow_confirm`` / ``follow_fade``：顺势三笔结构确认根收盘入场，沿突破方向 / 反向；
- ``reverse_confirm`` / ``reverse_cont``：反向突破命中根收盘入场，沿反转方向 / 沿原突破方向；
- ``boundary_break`` / ``boundary_fade``：区间边界收盘突破根收盘入场，沿突破方向 / 反向。

统一交易模型：信号根收盘价入场；止损 = 入场价 ∓ 1×ATR(8)；目标 = 入场价 ± rr×ATR(8)；
时间屏障 72 根（到期按收盘价出场）；同根先止损（保守）；往返 14bp 成本计入 ``r_net``。

纯描述性探索，不构成策略证据。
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
from ..core.atr import atr_series
from ..core.zigzag import zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .convergence_breakout import BreakoutSample
from .convergence_breakout import analyze_frame as analyze_breakout_frame
from .convergence_follow_structure import FollowOutcome, FollowSample
from .convergence_follow_structure import (
    samples_from_episodes as follow_samples_from_episodes,
)
from .convergence_replay import replay_frame
from .convergence_reverse_break import ReverseBreakSample, ReverseOutcome
from .convergence_reverse_break import (
    samples_from_episodes as reverse_samples_from_episodes,
)

__all__ = [
    "ARM_ORDER",
    "DEFAULT_RR",
    "MAX_HOLD_BARS",
    "BarrierTrade",
    "SetupArm",
    "SetupFrameAnalysis",
    "SetupTrade",
    "analyze_frame",
    "build_trades",
    "simulate_barrier",
]

MAX_HOLD_BARS = 72
DEFAULT_RR: tuple[float, ...] = (2.0, 3.0)
_DEFAULT_FEE = DEFAULT_EPISODE_CONFIG.fee
_DEFAULT_SLIPPAGE = DEFAULT_EPISODE_CONFIG.slippage


class SetupArm(StrEnum):
    """候选交易臂。"""

    STAGE_BREAK = "stage_break"
    STAGE_FADE = "stage_fade"
    FOLLOW_CONFIRM = "follow_confirm"
    FOLLOW_FADE = "follow_fade"
    REVERSE_CONFIRM = "reverse_confirm"
    REVERSE_CONT = "reverse_cont"
    BOUNDARY_BREAK = "boundary_break"
    BOUNDARY_FADE = "boundary_fade"


ARM_ORDER: tuple[str, ...] = tuple(arm.value for arm in SetupArm)


@dataclass(frozen=True, slots=True)
class BarrierTrade:
    """一笔屏障交易的模拟结果（未计方向，仅按入场后的价格路径）。"""

    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float


@dataclass(frozen=True, slots=True)
class SetupTrade:
    """一个候选臂样本的一笔交易。"""

    symbol: str
    interval: str
    group: str
    arm: str
    breakout_direction: str
    direction: int
    rr: float
    entry_bar: int
    entry_time: int
    entry: float
    atr: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float


@dataclass(frozen=True, slots=True)
class SetupFrameAnalysis:
    """一个 (symbol, interval) 的候选交易模式探索产物。"""

    symbol: str
    interval: str
    bars: int
    first_time: int
    last_time: int
    episodes: int
    follow_triggers: int
    follow_success: int
    reverse_success: int
    trades: tuple[SetupTrade, ...]
    skipped: int


def _direction_sign(direction: ConvergenceDirection) -> int:
    """向上突破 = +1（做多），向下突破 = -1（做空）。"""
    return 1 if direction is ConvergenceDirection.UP else -1


def simulate_barrier(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    entry_bar: int,
    direction: int,
    entry: float,
    atr: float,
    rr: float,
    max_hold_bars: int = MAX_HOLD_BARS,
    fee: float = _DEFAULT_FEE,
    slippage: float = _DEFAULT_SLIPPAGE,
) -> BarrierTrade | None:
    """固定 1×ATR 止损 + ``rr``×ATR 目标，逐根扫描；同根先止损（保守）。

    入场根之后没有 K 线、ATR 无效（NaN / ≤ 0）或入场价非有限时返回 ``None``
    （该信号不可交易，由调用方计入跳过）。
    """
    if direction not in (-1, 1):
        raise ValueError(f"direction 只能是 +1 / -1，实际 {direction}")
    if rr <= 0.0:
        raise ValueError(f"rr 必须为正，实际 {rr}")
    if not (0 <= entry_bar < close.shape[0] - 1):
        return None
    if not math.isfinite(atr) or atr <= 0.0 or not math.isfinite(entry):
        return None
    stop = entry - direction * atr
    target = entry + direction * rr * atr
    end = min(close.shape[0] - 1, entry_bar + max_hold_bars)
    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - entry_bar
    for index in range(entry_bar + 1, end + 1):
        if (direction > 0 and float(low[index]) <= stop) or (
            direction < 0 and float(high[index]) >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - entry_bar
            break
        if (direction > 0 and float(high[index]) >= target) or (
            direction < 0 and float(low[index]) <= target
        ):
            exit_reason = "target"
            exit_price = target
            bars_held = index - entry_bar
            break
    r_gross = direction * (exit_price - entry) / atr
    cost = entry * (2.0 * fee + 2.0 * slippage) / atr
    return BarrierTrade(
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_gross,
        r_net=r_gross - cost,
    )


def build_trades(
    *,
    symbol: str,
    interval: str,
    follow_samples: Sequence[FollowSample],
    reverse_samples: Sequence[ReverseBreakSample],
    breakouts: Sequence[BreakoutSample] = (),
    times: NDArray[np.int64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    rr_values: Sequence[float] = DEFAULT_RR,
    max_hold_bars: int = MAX_HOLD_BARS,
) -> tuple[tuple[SetupTrade, ...], int]:
    """把三类样本展开成 8 个候选臂的交易；返回 ``(交易, 跳过数)``。

    跳过 = 入场根之后没有 K 线或该根 ATR 无效（NaN / ≤ 0），按信号计数。
    """
    trades: list[SetupTrade] = []
    skipped = 0

    def _add(
        arm: SetupArm,
        *,
        group: str,
        breakout_direction: ConvergenceDirection,
        direction: int,
        entry_bar: int,
    ) -> None:
        nonlocal skipped
        if not (0 <= entry_bar < close.shape[0] - 1):
            skipped += 1
            return
        atr_value = float(atr[entry_bar])
        entry_price = float(close[entry_bar])
        if not math.isfinite(atr_value) or atr_value <= 0.0 or not math.isfinite(entry_price):
            skipped += 1
            return
        for rr in rr_values:
            result = simulate_barrier(
                high=high,
                low=low,
                close=close,
                entry_bar=entry_bar,
                direction=direction,
                entry=entry_price,
                atr=atr_value,
                rr=rr,
                max_hold_bars=max_hold_bars,
            )
            if result is None:  # pragma: no cover - 前置校验已排除
                skipped += 1
                continue
            trades.append(
                SetupTrade(
                    symbol=symbol,
                    interval=interval,
                    group=group,
                    arm=arm.value,
                    breakout_direction=breakout_direction.value,
                    direction=direction,
                    rr=float(rr),
                    entry_bar=int(entry_bar),
                    entry_time=int(times[entry_bar]),
                    entry=entry_price,
                    atr=atr_value,
                    exit_reason=result.exit_reason,
                    bars_held=result.bars_held,
                    r_gross=result.r_gross,
                    r_net=result.r_net,
                )
            )

    for follow in follow_samples:
        sign = _direction_sign(follow.direction)
        _add(
            SetupArm.STAGE_BREAK,
            group=follow.group,
            breakout_direction=follow.direction,
            direction=sign,
            entry_bar=follow.trigger_bar,
        )
        _add(
            SetupArm.STAGE_FADE,
            group=follow.group,
            breakout_direction=follow.direction,
            direction=-sign,
            entry_bar=follow.trigger_bar,
        )
        if follow.outcome is FollowOutcome.SUCCESS and follow.confirm_bar is not None:
            _add(
                SetupArm.FOLLOW_CONFIRM,
                group=follow.group,
                breakout_direction=follow.direction,
                direction=sign,
                entry_bar=follow.confirm_bar,
            )
            _add(
                SetupArm.FOLLOW_FADE,
                group=follow.group,
                breakout_direction=follow.direction,
                direction=-sign,
                entry_bar=follow.confirm_bar,
            )

    for reverse in reverse_samples:
        if reverse.outcome is not ReverseOutcome.SUCCESS or reverse.hit_bar is None:
            continue
        sign = _direction_sign(reverse.direction)
        _add(
            SetupArm.REVERSE_CONFIRM,
            group=reverse.group,
            breakout_direction=reverse.direction,
            direction=-sign,
            entry_bar=reverse.hit_bar,
        )
        _add(
            SetupArm.REVERSE_CONT,
            group=reverse.group,
            breakout_direction=reverse.direction,
            direction=sign,
            entry_bar=reverse.hit_bar,
        )

    for breakout in breakouts:
        sign = _direction_sign(breakout.direction)
        _add(
            SetupArm.BOUNDARY_BREAK,
            group=breakout.group,
            breakout_direction=breakout.direction,
            direction=sign,
            entry_bar=breakout.breakout_bar,
        )
        _add(
            SetupArm.BOUNDARY_FADE,
            group=breakout.group,
            breakout_direction=breakout.direction,
            direction=-sign,
            entry_bar=breakout.breakout_bar,
        )

    return tuple(trades), skipped


def analyze_frame(
    symbol: str,
    interval: str,
    frame: DataFrame,
    *,
    rr_values: Sequence[float] = DEFAULT_RR,
    max_hold_bars: int = MAX_HOLD_BARS,
) -> SetupFrameAnalysis:
    """回放单个 ``(symbol, interval)`` 并展开全部候选臂的交易。"""
    ordered = (
        frame.sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )
    times = ordered["time"].to_numpy(dtype=np.int64)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close)
    pivots = zigzag_indicator(ordered).pivots
    episodes = replay_frame(symbol, interval, ordered)
    follow_samples, _ = follow_samples_from_episodes(
        episodes, pivots=pivots, close=close
    )
    reverse_samples, _ = reverse_samples_from_episodes(
        episodes, pivots=pivots, close=close
    )
    breakouts = analyze_breakout_frame(
        symbol, interval, ordered, episodes=episodes
    ).breakouts
    trades, skipped = build_trades(
        symbol=symbol,
        interval=interval,
        follow_samples=follow_samples,
        reverse_samples=reverse_samples,
        breakouts=breakouts,
        times=times,
        high=high,
        low=low,
        close=close,
        atr=atr,
        rr_values=rr_values,
        max_hold_bars=max_hold_bars,
    )
    return SetupFrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=int(times.shape[0]),
        first_time=int(times[0]),
        last_time=int(times[-1]),
        episodes=len(episodes),
        follow_triggers=len(follow_samples),
        follow_success=sum(
            1 for sample in follow_samples if sample.outcome is FollowOutcome.SUCCESS
        ),
        reverse_success=sum(
            1 for sample in reverse_samples if sample.outcome is ReverseOutcome.SUCCESS
        ),
        trades=trades,
        skipped=skipped,
    )