"""策略：AlphaTrend FVG 破线反转（`alpha_fvg_break`）。

冻结规则（详见 `.memory/59-preregistration-alpha-fvg-break.md`）：

- 看多段内（`trend > 0`）：收盘自 `alpha_value` 上方跌破（上一根 `close >= alpha`、
  当根 `close < alpha`）做空；看空段内（`trend < 0`）镜像做多；
- 反向 FVG（做空看跌、做多看涨）形成根 `f` 与破线根 `b` 允许 ±1 根缓冲
  （`f ∈ {b-1, b, b+1}`），在信号根 `s = max(b, f)` 收盘入场，且 FVG 在 `s` 仍有效；
- 止损 = 当前趋势段极值（做空取最近看多翻转根到 `s` 的最高 high，做多镜像最低 low），
  含入场根、无缓冲；止损不在入场价正确一侧时跳过；
- 无固定止盈、无时间屏障、无移动止损；空单等下一次看多翻转根收盘离场
  （`is_breakout & trend > 0`），多单等下一次看空翻转根收盘离场（`is_breakout & trend < 0`）；
- 每笔独立，`max_concurrent=2` + `max_per_direction=1`（最多 1 多 + 1 空，可同时在场）；
- 同根多空冲突整根放弃；FVG 沿用 `analysis/fvg.py` 三根定义与项目默认最小缺口。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...alpha_trend_indicator import alpha_trend_indicator
from ...analysis.fvg import Fvg, FvgSide, detect_fvgs
from ...atr import atr_series
from ...intervals import SUPPORTED_INTERVALS
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_ALPHA_COLUMN = "alpha_value"
_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"
_HIGH = "high"
_LOW = "low"
_CLOSE = "close"
#: 缓冲窗口 ±1 根：FVG 只需在形成根与下一根（信号根）有效。
_FVG_MAX_AGE = 1
_MAX_CONCURRENT = 2
_MAX_PER_DIRECTION = 1


def plan_signals(
    *,
    alpha: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    fvgs: Sequence[Fvg],
) -> SignalFrame:
    """把 AlphaTrend 状态、FVG 与 OHLC 数组装配成信号；纯函数，便于合成数据测试。"""
    lengths = {
        alpha.shape[0],
        high.shape[0],
        low.shape[0],
        close.shape[0],
        trend.shape[0],
        breakout.shape[0],
    }
    if len(lengths) != 1:
        raise ValueError(
            f"alpha/high/low/close/trend/breakout 必须等长，实际 {sorted(lengths)}"
        )
    n = close.shape[0]
    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    stop = np.full(n, np.nan, dtype=np.float64)
    exit_long = breakout & (trend < 0)
    exit_short = breakout & (trend > 0)
    if n == 0:
        return _signal_frame(entry_long, entry_short, exit_long, exit_short, stop)

    running_high, running_low = _running_extremes(high, low, breakout, trend)
    bearish = _group_by_formation(fvgs, FvgSide.BEARISH)
    bullish = _group_by_formation(fvgs, FvgSide.BULLISH)

    for index in range(1, n):
        current_alpha = float(alpha[index])
        previous_alpha = float(alpha[index - 1])
        if not (np.isfinite(current_alpha) and np.isfinite(previous_alpha)):
            continue
        if (
            trend[index] > 0
            and close[index] < current_alpha
            and close[index - 1] >= previous_alpha
        ):
            _apply_short_candidates(
                index,
                fvgs=bearish,
                close=close,
                high=high,
                running_high=running_high,
                entry=entry_short,
                stop=stop,
            )
        elif (
            trend[index] < 0
            and close[index] > current_alpha
            and close[index - 1] <= previous_alpha
        ):
            _apply_long_candidates(
                index,
                fvgs=bullish,
                close=close,
                low=low,
                running_low=running_low,
                entry=entry_long,
                stop=stop,
            )

    conflict = entry_long & entry_short
    if np.any(conflict):
        entry_long[conflict] = False
        entry_short[conflict] = False
        stop[conflict] = np.nan

    return _signal_frame(entry_long, entry_short, exit_long, exit_short, stop)


def _running_extremes(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    breakout: NDArray[np.bool_],
    trend: NDArray[np.int64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """逐根维护当前多头段最高 high 与空头段最低 low；翻转根重置对应段极值。"""
    n = high.shape[0]
    running_high = np.full(n, np.nan, dtype=np.float64)
    running_low = np.full(n, np.nan, dtype=np.float64)
    current_high = float("nan")
    current_low = float("nan")
    for index in range(n):
        if breakout[index] and trend[index] > 0:
            current_high = float(high[index])
            current_low = float("nan")
        elif breakout[index] and trend[index] < 0:
            current_low = float(low[index])
            current_high = float("nan")
        else:
            if np.isfinite(current_high):
                current_high = max(current_high, float(high[index]))
            if np.isfinite(current_low):
                current_low = min(current_low, float(low[index]))
        running_high[index] = current_high
        running_low[index] = current_low
    return running_high, running_low


def _group_by_formation(fvgs: Sequence[Fvg], side: FvgSide) -> dict[int, list[Fvg]]:
    grouped: dict[int, list[Fvg]] = {}
    for fvg in fvgs:
        if fvg.side is side:
            grouped.setdefault(fvg.formed_index, []).append(fvg)
    return grouped


def _apply_short_candidates(
    break_index: int,
    *,
    fvgs: dict[int, list[Fvg]],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    running_high: NDArray[np.float64],
    entry: NDArray[np.bool_],
    stop: NDArray[np.float64],
) -> None:
    base = float(running_high[break_index])
    if not np.isfinite(base):
        return
    for offset in (-1, 0, 1):
        formed = break_index + offset
        for fvg in fvgs.get(formed, ()):
            signal_index = max(break_index, formed)
            if not (formed <= signal_index < fvg.expires_index):
                continue
            level = max(base, float(high[signal_index]))
            if not np.isfinite(level) or level <= float(close[signal_index]):
                continue
            entry[signal_index] = True
            stop[signal_index] = level


def _apply_long_candidates(
    break_index: int,
    *,
    fvgs: dict[int, list[Fvg]],
    close: NDArray[np.float64],
    low: NDArray[np.float64],
    running_low: NDArray[np.float64],
    entry: NDArray[np.bool_],
    stop: NDArray[np.float64],
) -> None:
    base = float(running_low[break_index])
    if not np.isfinite(base):
        return
    for offset in (-1, 0, 1):
        formed = break_index + offset
        for fvg in fvgs.get(formed, ()):
            signal_index = max(break_index, formed)
            if not (formed <= signal_index < fvg.expires_index):
                continue
            level = min(base, float(low[signal_index]))
            if not np.isfinite(level) or level >= float(close[signal_index]):
                continue
            entry[signal_index] = True
            stop[signal_index] = level


def _signal_frame(
    entry_long: NDArray[np.bool_],
    entry_short: NDArray[np.bool_],
    exit_long: NDArray[np.bool_],
    exit_short: NDArray[np.bool_],
    stop: NDArray[np.float64],
) -> SignalFrame:
    empty = Barriers.empty(stop.shape[0])
    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        barriers=Barriers(
            stop=stop,
            target=empty.target,
            deadline=empty.deadline,
        ),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
        max_concurrent=_MAX_CONCURRENT,
        max_per_direction=_MAX_PER_DIRECTION,
    )


class AlphaFvgBreak:
    """AlphaTrend FVG 破线反转策略。"""

    id: str = "alpha_fvg_break"
    name: str = "AlphaTrend FVG 破线反转"
    description: str = (
        "看多段内看跌 FVG 与收盘跌破 alpha_value 在 ±1 根缓冲内同时成立时做空"
        "（看空段内看涨 FVG 与收盘升破做多）；止损取当前趋势段极值（含入场根、无缓冲）；"
        "无固定止盈，下一次反向翻转根收盘离场；最多同时 1 多 + 1 空。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-fvg-break"
    hypothesis_id: str = "ALPHA_FVG_BREAK"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = SUPPORTED_INTERVALS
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
            name="min_gap_atr",
            label="FVG 最小缺口（ATR 倍数）",
            kind="float",
            default=0.25,
            min=0.0,
            max=2.0,
            step=0.05,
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
        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        alpha = out[_ALPHA_COLUMN].to_numpy(dtype=np.float64)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        high = frame[_HIGH].to_numpy(dtype=np.float64)
        low = frame[_LOW].to_numpy(dtype=np.float64)
        close = frame[_CLOSE].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, period=period)
        fvgs = detect_fvgs(
            high,
            low,
            close,
            atr,
            min_gap_atr=float(params["min_gap_atr"]),
            max_age_bars=_FVG_MAX_AGE,
        )
        return plan_signals(
            alpha=alpha,
            high=high,
            low=low,
            close=close,
            trend=trend,
            breakout=breakout,
            fvgs=fvgs,
        )
