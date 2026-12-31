"""策略：AlphaTrend 趋势回抽逆势（用最近一次盈利的原始翻转判趋势）。

规则
----
- 原始翻转：`is_breakout` 根的方向即 `trend` 符号，入场到下一次翻转为一段原始交易。
- 趋势状态：最近一次**原始交易盈利**的方向为 `UP/DOWN`；否则维持原状态，初始 `RANGE`。
- DOWN：只做空，且只在**多头信号**（反弹）上做空；止损 = 前一段（下跌段）最高 high。
- UP：只做多，且只在**空头信号**（回调）上做多；止损 = 前一段（上涨段）最低 low。
- RANGE：每个信号都逆势做（多头信号做空、空头信号做多），止损同上。
- 出场：下一个信号收盘平仓；止损在持仓期间随时生效。
- 状态切换：
  - DOWN 的逆势空单持有到下一个多头信号时仍未盈利 → RANGE；
  - UP 的逆势多单持有到下一个空头信号时仍未盈利 → RANGE；
  - RANGE 的逆势单盈利 → 对应 UP/DOWN。

口径：逆势单的“是否盈利”用入场到下一个同向信号的收盘 mark-to-market（含往返成本），
与是否在中间信号提前平仓无关。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ..contracts import (
    DEFAULT_COST,
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"

_RANGE = 0
_UP = 1
_DOWN = -1


@dataclass(frozen=True, slots=True)
class RegimeFadeSelection:
    """逐 bar 的入场/出场掩码、止损价与状态。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    exit_long: NDArray[np.bool_]
    exit_short: NDArray[np.bool_]
    stop: NDArray[np.float64]
    regime: NDArray[np.int8]


def _prior_extreme(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    trend: NDArray[np.int64],
    index: int,
    fade_direction: int,
) -> float:
    """信号根之前最后一段连续 trend 段的极值。

    做空取该段最高 high，做多取该段最低 low；无前段返回 NaN。
    """
    end = index
    start = index - 1
    if start < 0 or trend[start] == 0:
        return float("nan")
    sign = 1 if trend[start] > 0 else -1
    while start > 0 and trend[start - 1] != 0 and np.sign(trend[start - 1]) == sign:
        start -= 1
    segment = slice(start, end)
    if segment.stop <= segment.start:
        return float("nan")
    if fade_direction < 0:
        return float(high[segment].max())
    return float(low[segment].min())


def select_regime_fades(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    round_trip: float,
) -> RegimeFadeSelection:
    """把翻转序列翻译成「趋势状态 + 逆势单」的入场/出场掩码。

    逐信号推进，不使用信号之后的收盘价；`regime` 记录信号根当时的状态。
    """
    lengths = {high.shape[0], low.shape[0], close.shape[0], trend.shape[0], breakout.shape[0]}
    if len(lengths) != 1:
        raise ValueError(f"high/low/close/trend/breakout 长度必须一致，实际 {sorted(lengths)}")

    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    exit_long = np.zeros(length, dtype=np.bool_)
    exit_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)
    regime = np.zeros(length, dtype=np.int8)

    indices = [int(i) for i in np.flatnonzero(breakout) if trend[i] != 0 and i > 0]
    if not indices:
        return RegimeFadeSelection(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=exit_long,
            exit_short=exit_short,
            stop=stop,
            regime=regime,
        )

    faded: list[tuple[int, float] | None] = [None] * len(indices)
    current = _RANGE

    for k, index in enumerate(indices):
        # 1) 最近一次原始交易（上一信号 → 本信号）盈利则定向
        if k > 0:
            previous = indices[k - 1]
            previous_direction = 1 if trend[previous] > 0 else -1
            original_return = (
                previous_direction * (close[index] / close[previous] - 1.0) - round_trip
            )
            if original_return > 0.0:
                current = _UP if previous_direction > 0 else _DOWN

        # 2) 两信号前的逆势单，到下一个同向信号时是否盈利
        pending = faded[k - 2] if k >= 2 else None
        if pending is not None:
            fade_direction, fade_entry = pending
            fade_return = fade_direction * (close[index] / fade_entry - 1.0) - round_trip
            if current in (_DOWN, _UP) and fade_direction == current and fade_return <= 0.0:
                current = _RANGE
            elif current == _RANGE and fade_return > 0.0:
                current = _UP if fade_direction > 0 else _DOWN

        regime[index] = current

        # 3) 本信号是否开逆势单
        signal_direction = 1 if trend[index] > 0 else -1
        fade_direction = -signal_direction
        if current == _DOWN:
            take = fade_direction < 0
        elif current == _UP:
            take = fade_direction > 0
        else:
            take = True
        if not take:
            continue

        level = _prior_extreme(high, low, trend, index, fade_direction)
        entry = float(close[index])
        if not np.isfinite(level):
            continue
        if fade_direction < 0 and level <= entry:
            continue
        if fade_direction > 0 and level >= entry:
            continue

        stop[index] = level
        if fade_direction < 0:
            entry_short[index] = True
        else:
            entry_long[index] = True
        faded[k] = (fade_direction, entry)

        # 4) 下一个信号平仓
        if k + 1 < len(indices):
            next_index = indices[k + 1]
            if fade_direction < 0:
                exit_short[next_index] = True
            else:
                exit_long[next_index] = True

    return RegimeFadeSelection(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        stop=stop,
        regime=regime,
    )


class AlphaRegimeFade:
    """AlphaTrend 趋势回抽逆势策略。"""

    id: str = "alpha_regime_fade"
    name: str = "AlphaTrend 趋势回抽逆势"
    description: str = (
        "用最近一次盈利的原始翻转判断趋势；下跌趋势在多头信号（反弹）做空、"
        "上涨趋势在空头信号（回调）做多；止损取前段极值；下一个信号平仓；"
        "逆势单不盈利则切震荡，震荡中两边逆势做，哪边先盈利切回哪边。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-regime-fade"
    hypothesis_id: str = "ALPHA_REGIME_FADE"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1h",)
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.HYBRID
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="atr_period", label="ATR/MFI 周期", kind="int", default=8, min=2, max=50, step=1),
        ParamSpec(name="atr_multiple", label="ATR 倍数", kind="float", default=1.0, min=0.2, max=5.0, step=0.1),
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

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        selection = select_regime_fades(
            high=frame["high"].to_numpy(dtype=np.float64),
            low=frame["low"].to_numpy(dtype=np.float64),
            close=frame["close"].to_numpy(dtype=np.float64),
            trend=out[_TREND_COLUMN].to_numpy(dtype=np.int64),
            breakout=out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_),
            round_trip=DEFAULT_COST.round_trip,
        )
        empty = Barriers.empty(len(frame))
        return SignalFrame(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            exit_long=selection.exit_long,
            exit_short=selection.exit_short,
            barriers=Barriers(stop=selection.stop, target=empty.target, deadline=empty.deadline),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.MARK_OPEN,
        )
