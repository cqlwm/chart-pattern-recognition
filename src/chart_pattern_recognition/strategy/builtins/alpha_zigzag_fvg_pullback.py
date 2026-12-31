"""策略：AlphaTrend zigzag 段 × FVG 回撤限价（base `invert=1`）。

冻结规则（详见 `.memory/19-preregistration-alpha-zigzag-fvg-pullback.md`）：

- 段 `S_k` 在 `B = starts[k+1]` 确认；做 `S_k` 的方向（上升段做多、下降段做空）；
- 入场：`S_k` 内最早形成、`B` 时仍有效的同向 FVG 近端边缘（多 `gap_high`、
  空 `gap_low`），要求限价在 `close[B]` 的回撤侧；`[B+1, R-1]` 首触成交，
  每段最多一笔，未触及则下一反转重新挂；
- 回退：`entry_fvg=0` 或段内无可用 FVG → 在 `B` 收盘市价入场；
- 止盈：回调段最早形成、形成于 `[B, t-1]`、`t-1` 时有效的反向 FVG 近端边缘
  （多 `gap_low`、空 `gap_high`），须在成交价盈利侧；无目标则持有到 `R`；
- 出场：下一次反转收盘（`exit_long` 看涨突破、`exit_short` 看跌突破），无价格止损。

FVG 口径：`min_gap_atr=0`、年龄常数 `2**31-1`，保留收盘价失效。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.fvg import Fvg, FvgIndex, FvgSide, detect_fvgs
from ...core.atr import atr_series
from ...core.zigzag import PivotKind, ZigzagSegment, zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    LimitFills,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_FVG_MAX_AGE = 2**31 - 1


@dataclass(frozen=True, slots=True)
class PreparedSignals:
    """一次指标/缺口计算的产物；同一帧的多个实验臂可以复用。"""

    segments: tuple[ZigzagSegment, ...]
    fvgs: tuple[Fvg, ...]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]


def prepare(frame: DataFrame, *, period: int, multiple: float) -> PreparedSignals:
    """计算 zigzag 段与 FVG；纯读，不改 frame。"""
    result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=period)
    fvgs = detect_fvgs(
        high,
        low,
        close,
        atr,
        min_gap_atr=0.0,
        max_age_bars=_FVG_MAX_AGE,
    )
    return PreparedSignals(
        segments=tuple(result.segments),
        fvgs=fvgs,
        high=high,
        low=low,
        close=close,
    )


def plan_signals(
    segments: Sequence[ZigzagSegment],
    fvgs: tuple[Fvg, ...],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    *,
    entry_fvg: bool,
    exit_fvg: bool,
) -> SignalFrame:
    """按冻结规则把线段与 FVG 装配成信号；纯函数，便于合成数据测试。"""
    n = close.shape[0]
    bullish = FvgIndex.build(fvgs, FvgSide.BULLISH)
    bearish = FvgIndex.build(fvgs, FvgSide.BEARISH)
    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    limit_long = np.zeros(n, dtype=np.bool_)
    limit_short = np.zeros(n, dtype=np.bool_)
    limit_long_price = np.full(n, np.nan, dtype=np.float64)
    limit_short_price = np.full(n, np.nan, dtype=np.float64)
    target = np.full(n, np.nan, dtype=np.float64)
    exit_long = np.zeros(n, dtype=np.bool_)
    exit_short = np.zeros(n, dtype=np.bool_)

    # 每个段起点（除第一段）都是一次确认：段向上 → 看涨突破 → 平多；向下 → 平空。
    for segment in segments[1:]:
        if segment.pivot.kind is PivotKind.HIGH:
            exit_long[segment.start_index] = True
        else:
            exit_short[segment.start_index] = True

    for k, segment in enumerate(segments):
        confirm = segment.pivot.confirm_index
        if confirm is None:
            continue

        is_long = segment.pivot.kind is PivotKind.HIGH
        expiry = _next_confirmation(segments, k, n)
        entry = (bullish if is_long else bearish).first_in_range(
            start_index=segment.start_index,
            end_index=segment.end_index,
            active_at=confirm,
        )
        price = _near_edge(entry, is_long) if entry is not None else None

        if entry_fvg and price is not None and _is_pullback(price, close[confirm], is_long):
            fill = _first_touch(low, high, confirm, expiry, price, is_long)
            if fill is not None:
                if is_long:
                    limit_long[fill] = True
                    limit_long_price[fill] = price
                else:
                    limit_short[fill] = True
                    limit_short_price[fill] = price
                target[fill] = _take_profit(
                    bearish if is_long else bullish,
                    confirm,
                    fill - 1,
                    price,
                    is_long,
                    exit_fvg,
                )
            continue

        if is_long:
            entry_long[confirm] = True
        else:
            entry_short[confirm] = True
        target[confirm] = _take_profit(
            bearish if is_long else bullish,
            confirm,
            confirm,
            close[confirm],
            is_long,
            exit_fvg,
        )

    has_limit = bool(limit_long.any() or limit_short.any())
    limits = (
        LimitFills(
            long=limit_long,
            short=limit_short,
            long_price=limit_long_price,
            short_price=limit_short_price,
        )
        if has_limit
        else None
    )
    barriers = Barriers(
        stop=np.full(n, np.nan, dtype=np.float64),
        target=target,
        deadline=np.full(n, -1, dtype=np.int64),
    )
    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        barriers=barriers,
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.DROP,
        limits=limits,
    )


def _next_confirmation(
    segments: Sequence[ZigzagSegment], index: int, length: int
) -> int:
    """段 `index` 的下一次确认根；下一段未确认时返回帧尾（开区间上界）。"""
    if index + 1 < len(segments):
        confirm = segments[index + 1].pivot.confirm_index
        if confirm is not None:
            return confirm
    return length


def _near_edge(fvg: Fvg, is_long: bool) -> float:
    """从回撤方向接近 FVG 时先触到的边缘。"""
    return fvg.gap_high if is_long else fvg.gap_low


def _is_pullback(price: float, confirm_close: float, is_long: bool) -> bool:
    """限价必须在确认根收盘的回撤侧，否则不是“回调入场”。"""
    return price < confirm_close if is_long else price > confirm_close


def _first_touch(
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    confirm: int,
    expiry: int,
    price: float,
    is_long: bool,
) -> int | None:
    """`[confirm+1, expiry)` 内首次触及限价的根；未触及返回 None。"""
    for index in range(confirm + 1, expiry):
        if is_long and low[index] <= price:
            return index
        if not is_long and high[index] >= price:
            return index
    return None


def _take_profit(
    pullback: FvgIndex,
    pullback_start: int,
    last_known: int,
    entry_price: float,
    is_long: bool,
    enabled: bool,
) -> float:
    """回调段首个反向 FVG 的近端边缘；不满足因果或盈利侧时返回 NaN。"""
    if not enabled or last_known < pullback_start:
        return float("nan")

    fvg = pullback.first_in_range(
        start_index=pullback_start,
        end_index=last_known,
        active_at=last_known,
    )
    if fvg is None:
        return float("nan")

    price = fvg.gap_low if is_long else fvg.gap_high
    if is_long and price > entry_price:
        return price
    if not is_long and price < entry_price:
        return price
    return float("nan")


class AlphaZigzagFvgPullback:
    """AlphaTrend 段确认后回撤到段内首个 FVG 的限价策略。"""

    id: str = "alpha_zigzag_fvg_pullback"
    name: str = "AlphaTrend 段 × FVG 回撤限价"
    description: str = (
        "段确认后做已确认段方向（base invert=1）；段内首个同向 FVG 近端挂限价、"
        "首触成交，止盈放回调段首个反向 FVG；无 FVG 回退反转根收盘；"
        "下一反转收盘出场，无价格止损；单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-zigzag-fvg-pullback"
    hypothesis_id: str = "ALPHA_ZIGZAG_FVG_PULLBACK"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("15m", "1h", "4h", "1d")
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
            name="entry_fvg",
            label="FVG 限价入场(0/1)",
            kind="bool",
            default=1,
            min=0,
            max=1,
        ),
        ParamSpec(
            name="exit_fvg",
            label="FVG 止盈(0/1)",
            kind="bool",
            default=1,
            min=0,
            max=1,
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
        prepared = prepare(frame, period=period, multiple=multiple)
        return plan_signals(
            prepared.segments,
            prepared.fvgs,
            prepared.high,
            prepared.low,
            prepared.close,
            entry_fvg=bool(int(params["entry_fvg"])),
            exit_fvg=bool(int(params["exit_fvg"])),
        )
