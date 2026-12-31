"""策略：AlphaTrend 翻转 + 前段时长过滤 + EMA 均线过滤 + 结构止损 + 1:3 止盈。

规则
----
- 信号：`is_breakout` 根收盘入场，方向取 `trend` 符号（不反转）。
- 过滤：前一段趋势必须持续 `min_prior_bars <= L < max_prior_bars` 根。
  前一段指翻转前最后一个连续同号 `trend` 段。
- 均线过滤：入场根收盘价必须站在 EMA(`ema_period`) 的对应一侧——
  收盘在 EMA 上方只做多，收盘在 EMA 下方只做空；等于 EMA 或 EMA 未就绪时跳过。
- 止损：空头取前一段（多头段）最高 `high`，多头取前一段（空头段）最低 `low`。
- 止盈：入场到止损的距离为 1R，止盈放在 `reward_multiple` R。
- 持仓：每笔独立，允许同向/反向并发；不加时间离场，也不因反向突破离场。
- 周期：支持 1m/5m/15m/1h/4h/1d；默认 24–52 根、3R、EMA200 只对应 1h 研究口径，
  其他周期属于探索性使用，段长参数需按目标周期自行调整，尚无有效性证据。

口径见 `.data/trade-review/ALPHA_BREAKOUT_5M_INVERT.md` 与 1h 段长研究。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ...core.atr import ema_series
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

_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"


@dataclass(frozen=True, slots=True)
class SegmentSelection:
    """段长过滤后的入场掩码、逐 bar 止损价与前段长度（仅入场根非零）。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]
    prior_bars: NDArray[np.int64]


def _segment_layout(trend: NDArray[np.int64]) -> tuple[NDArray[np.int64], list[int]]:
    """按 `trend` 符号切段：返回每根所属段 id 与每段起点。"""
    length = trend.shape[0]
    segment = np.full(length, -1, dtype=np.int64)
    starts: list[int] = []
    for i in range(length):
        if (
            i == 0
            or trend[i] == 0
            or trend[i - 1] == 0
            or np.sign(trend[i]) != np.sign(trend[i - 1])
        ):
            starts.append(i)
        segment[i] = len(starts) - 1
    return segment, starts


def select_segment_entries(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    ema: NDArray[np.float64] | None,
    min_prior_bars: int,
    max_prior_bars: int,
) -> SegmentSelection:
    """选出「前段长度落在区间内」的翻转根，并给出结构止损。

    `ema` 非 None 时按均线方向过滤：多头只允许 `close > ema`，空头只允许
    `close < ema`；等于或 NaN 均跳过。None 表示关闭均线过滤（仅用于研究对照）。

    Raises
    ------
    ValueError
        五条序列（含 `ema`）长度不一致。
    InvalidParamsError
        段长区间非法（`min_prior_bars < 1` 或 `max_prior_bars <= min_prior_bars`）。
    """
    lengths = {high.shape[0], low.shape[0], close.shape[0], trend.shape[0], breakout.shape[0]}
    if ema is not None:
        lengths.add(ema.shape[0])
    if len(lengths) != 1:
        raise ValueError(
            f"high/low/close/trend/breakout/ema 长度必须一致，实际 {sorted(lengths)}"
        )
    if min_prior_bars < 1:
        raise InvalidParamsError(f"min_prior_bars 必须 >= 1，实际 {min_prior_bars}")
    if max_prior_bars <= min_prior_bars:
        raise InvalidParamsError(
            f"max_prior_bars 必须大于 min_prior_bars，实际 {min_prior_bars} / {max_prior_bars}"
        )

    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)
    prior_bars = np.zeros(length, dtype=np.int64)

    segment, starts = _segment_layout(trend)
    seg_high = np.full(len(starts), -np.inf, dtype=np.float64)
    seg_low = np.full(len(starts), np.inf, dtype=np.float64)
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else length
        if end > start:
            seg_high[index] = float(high[start:end].max())
            seg_low[index] = float(low[start:end].min())

    for raw_index in np.flatnonzero(breakout):
        i = int(raw_index)
        if i == 0 or trend[i] == 0 or trend[i - 1] == 0:
            continue
        direction = 1 if trend[i] > 0 else -1
        if np.sign(trend[i - 1]) == direction:
            continue
        if ema is not None:
            if direction > 0 and not close[i] > ema[i]:
                continue
            if direction < 0 and not close[i] < ema[i]:
                continue
        current = int(segment[i])
        if current <= 0:
            continue
        prior = current - 1
        length_prior = i - starts[prior]
        if not (min_prior_bars <= length_prior < max_prior_bars):
            continue
        level = float(seg_low[prior]) if direction > 0 else float(seg_high[prior])
        entry = float(close[i])
        if direction > 0 and level >= entry:
            continue
        if direction < 0 and level <= entry:
            continue
        stop[i] = level
        prior_bars[i] = length_prior
        if direction > 0:
            entry_long[i] = True
        else:
            entry_short[i] = True

    return SegmentSelection(
        entry_long=entry_long,
        entry_short=entry_short,
        stop=stop,
        prior_bars=prior_bars,
    )


def targets_from_selection(
    *,
    close: NDArray[np.float64],
    selection: SegmentSelection,
    reward_multiple: float,
) -> NDArray[np.float64]:
    """按入场根到止损的距离定义 1R，返回止盈价；非入场根为 NaN。"""
    target = np.full(close.shape[0], np.nan, dtype=np.float64)
    if reward_multiple <= 0.0:
        raise InvalidParamsError(f"reward_multiple 必须为正，实际 {reward_multiple}")
    risk = np.abs(selection.stop - close)
    target[selection.entry_long] = close[selection.entry_long] + reward_multiple * risk[selection.entry_long]
    target[selection.entry_short] = close[selection.entry_short] - reward_multiple * risk[selection.entry_short]
    return target


def build_signal_frame(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    ema: NDArray[np.float64] | None,
    min_prior_bars: int,
    max_prior_bars: int,
    reward_multiple: float,
) -> SignalFrame:
    """把指标序列与段长/均线过滤翻译成独立持仓信号。"""
    selection = select_segment_entries(
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        ema=ema,
        min_prior_bars=min_prior_bars,
        max_prior_bars=max_prior_bars,
    )
    target = targets_from_selection(
        close=close,
        selection=selection,
        reward_multiple=reward_multiple,
    )
    empty = Barriers.empty(close.shape[0])
    zeros = np.zeros(close.shape[0], dtype=np.bool_)
    return SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=zeros.copy(),
        exit_short=zeros.copy(),
        barriers=Barriers(stop=selection.stop, target=target, deadline=empty.deadline),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.MARK_OPEN,
    )


class AlphaSegmentFilter:
    """AlphaTrend 翻转里只做「前段 24–52 根」且顺势站在 EMA200 一侧的那部分。"""

    id: str = "alpha_segment_filter"
    name: str = "AlphaTrend 段长过滤 1:3"
    description: str = (
        "is_breakout 翻转入场；只做前一段趋势持续 min–max 根的信号（默认 24–52 根，"
        "对应 1h 研究口径）；收盘在 EMA200 上方只做多、下方只做空；"
        "止损取前段极值，止盈 3R；每笔独立、允许同向与反向并发。"
    )
    version: str = "1.1.0"
    family: str = "strategy-alpha-segment-filter"
    hypothesis_id: str = "ALPHA_SEGMENT_FILTER"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="atr_period", label="ATR/MFI 周期", kind="int", default=8, min=2, max=50, step=1),
        ParamSpec(name="atr_multiple", label="ATR 倍数", kind="float", default=1.0, min=0.2, max=5.0, step=0.1),
        ParamSpec(name="ema_period", label="EMA 过滤周期", kind="int", default=200, min=2, max=500, step=1),
        ParamSpec(name="min_prior_bars", label="前段最短根数", kind="int", default=24, min=1, max=500, step=1),
        ParamSpec(name="max_prior_bars", label="前段最长根数(不含)", kind="int", default=52, min=2, max=500, step=1),
        ParamSpec(name="reward_multiple", label="盈亏比(止盈/R)", kind="float", default=3.0, min=1.0, max=10.0, step=0.5),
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
        ema_period = int(params["ema_period"])
        min_prior_bars = int(params["min_prior_bars"])
        max_prior_bars = int(params["max_prior_bars"])
        reward_multiple = float(params["reward_multiple"])

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        ema = ema_series(close, ema_period)

        return build_signal_frame(
            high=high,
            low=low,
            close=close,
            trend=trend,
            breakout=breakout,
            ema=ema,
            min_prior_bars=min_prior_bars,
            max_prior_bars=max_prior_bars,
            reward_multiple=reward_multiple,
        )
