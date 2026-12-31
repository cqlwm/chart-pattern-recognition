"""策略：AlphaTrend 加速后反弹。

规则
----
- 加速：翻转前最后一段 AlphaTrend 的 `|trend|` ≥ `min_prior_trend`（默认 8），
  即前一段在翻转前已连续加速至少 8 根。
- 入场：`is_breakout` 且 `trend` 符号翻转的根收盘，方向取翻转后的 `trend` 符号
  （空头加速后翻多做反弹、多头加速后翻空做回落）。
- 止损：翻转根确认的前段折点——多头用前低、空头用前高；折点不可用或不在
  入场价正确一侧则跳过该笔。
- 止盈：入场到止损距离为 1R，止盈放 `reward_multiple` R（默认 1:1）。
- 持仓：单仓；任意反向 AlphaTrend 翻转平旧仓，若该翻转也通过加速过滤则反手。
- 信号只使用当根及以前的收盘价；撮合由 `engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.zigzag import PivotKind, zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)
from ..errors import InvalidParamsError
from ..levels import visible_pivot_series

_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"


@dataclass(frozen=True, slots=True)
class ReboundSelection:
    """加速翻转的入场选择：两个掩码、逐 bar 止损/止盈与前段加速强度。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]
    target: NDArray[np.float64]
    prior_strength: NDArray[np.int64]


def select_accel_rebound_entries(
    *,
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    prior_low: NDArray[np.float64],
    prior_high: NDArray[np.float64],
    min_prior_trend: int,
    reward_multiple: float,
) -> ReboundSelection:
    """选出「前段加速后翻转」的入场，并给出折点止损与固定 R 止盈。

    Raises
    ------
    ValueError
        五条序列长度不一致。
    InvalidParamsError
        `min_prior_trend < 0` 或 `reward_multiple <= 0`。
    """
    lengths = {
        close.shape[0],
        trend.shape[0],
        breakout.shape[0],
        prior_low.shape[0],
        prior_high.shape[0],
    }
    if len(lengths) != 1:
        raise ValueError(f"close/trend/breakout/prior 序列长度必须一致，实际 {sorted(lengths)}")
    if min_prior_trend < 0:
        raise InvalidParamsError(f"min_prior_trend 不能为负，实际 {min_prior_trend}")
    if reward_multiple <= 0.0:
        raise InvalidParamsError(f"reward_multiple 必须为正，实际 {reward_multiple}")

    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)
    target = np.full(length, np.nan, dtype=np.float64)
    prior_strength = np.zeros(length, dtype=np.int64)

    for raw_index in np.flatnonzero(breakout):
        index = int(raw_index)
        if index == 0:
            continue
        current = int(trend[index])
        prior = int(trend[index - 1])
        if current == 0 or prior == 0:
            continue
        if (current > 0) == (prior > 0):
            continue
        strength = abs(prior)
        if strength < min_prior_trend:
            continue

        price = float(close[index])
        if not np.isfinite(price) or price <= 0.0:
            continue

        if current > 0:
            level = float(prior_low[index])
            if not np.isfinite(level) or level >= price:
                continue
            risk = price - level
            entry_long[index] = True
            stop[index] = level
            target[index] = price + reward_multiple * risk
        else:
            level = float(prior_high[index])
            if not np.isfinite(level) or level <= price:
                continue
            risk = level - price
            entry_short[index] = True
            stop[index] = level
            target[index] = price - reward_multiple * risk
        prior_strength[index] = strength

    return ReboundSelection(
        entry_long=entry_long,
        entry_short=entry_short,
        stop=stop,
        target=target,
        prior_strength=prior_strength,
    )


def build_signal_frame(
    *,
    selection: ReboundSelection,
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
) -> SignalFrame:
    """把选择结果与翻转掩码装配成单仓信号；反向翻转先平仓。"""
    empty = Barriers.empty(selection.entry_long.shape[0])
    return SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=bear_flip,
        exit_short=bull_flip,
        barriers=Barriers(
            stop=selection.stop,
            target=selection.target,
            deadline=empty.deadline,
        ),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.DROP,
    )


class AlphaAccelRebound:
    """AlphaTrend 前段加速后的逆向反弹。"""

    id: str = "alpha_accel_rebound"
    name: str = "AlphaTrend 加速后反弹"
    description: str = (
        "前一段 AlphaTrend 连续加速 >= min_prior_trend 根后，翻转根收盘做反弹；"
        "止损取翻转确认的前段折点，止盈默认 1:1；反向翻转平旧仓，单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-accel-rebound"
    hypothesis_id: str = "ALPHA_ACCEL_REBOUND"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.HYBRID
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="atr_period",
            label="ATR/MFI 周期",
            kind="int",
            default=8,
            min=2,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="atr_multiple",
            label="ATR 倍数",
            kind="float",
            default=1.0,
            min=0.2,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(
            name="min_prior_trend",
            label="前段加速根数下限",
            kind="int",
            default=8,
            min=0,
            max=200,
            step=1,
        ),
        ParamSpec(
            name="reward_multiple",
            label="盈亏比(止盈/R)",
            kind="float",
            default=1.0,
            min=0.5,
            max=5.0,
            step=0.1,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])
        min_prior_trend = int(params["min_prior_trend"])
        reward_multiple = float(params["reward_multiple"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        trend = result.df[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = result.df[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        close = frame["close"].to_numpy(dtype=np.float64)
        length = len(close)

        selection = select_accel_rebound_entries(
            close=close,
            trend=trend,
            breakout=breakout,
            prior_low=visible_pivot_series(result.pivots, length, PivotKind.LOW),
            prior_high=visible_pivot_series(result.pivots, length, PivotKind.HIGH),
            min_prior_trend=min_prior_trend,
            reward_multiple=reward_multiple,
        )
        return build_signal_frame(
            selection=selection,
            bull_flip=breakout & (trend > 0),
            bear_flip=breakout & (trend < 0),
        )
