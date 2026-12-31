"""策略：AlphaTrend 二次跌破 + 同向 4h FVG 位置过滤。

在 `alpha_double_break_v3` 之上只加一个位置过滤：

- 做空：15m 上涨段第二次跌破 alpha，且信号根收盘落在 4h 看跌 FVG 内；
- 做多：15m 下跌段第二次升破 alpha，且信号根收盘落在 4h 看涨 FVG 内；
- FVG 只屏蔽入场，不改段极值止损与 3R/无目标几何。

FVG 的几何、失效与因果映射在 `analysis/fvg.py`；本模块只负责把 15m 信号
与 4h 缺口对齐，并装配 `SignalFrame`。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.fvg import (
    Fvg,
    FvgSide,
    active_fvgs_by_bar,
    detect_fvgs,
    map_ltf_to_htf_bar,
    select_fvg,
)
from ...core.atr import atr_series
from ..contracts import Barriers, Lifecycle, ParamSpec, SignalFrame
from .alpha_double_break import AlphaDoubleBreakV3

_LTF_BAR_SECONDS = 900
_HTF_BAR_SECONDS = 14_400
_CLOSE = "close"
_TIME = "time"
_HIGH = "high"
_LOW = "low"


def filter_entries_by_fvg(
    signals: SignalFrame,
    frame: DataFrame,
    htf: DataFrame,
    fvgs: tuple[Fvg, ...],
    *,
    ltf_bar_seconds: int = _LTF_BAR_SECONDS,
    htf_bar_seconds: int = _HTF_BAR_SECONDS,
) -> SignalFrame:
    """只保留「信号收盘落在同向 4h FVG 内」的入场。

    被屏蔽的入场同时清空 stop/target，保证 `Barriers` 在非入场根上全为 NaN。
    """
    if len(frame) != signals.length:
        raise ValueError(f"信号长度 {signals.length} 与行情长度 {len(frame)} 不一致")
    close = frame[_CLOSE].to_numpy(dtype=np.float64)
    ltf_times = frame[_TIME].to_numpy(dtype=np.int64)
    htf_times = htf[_TIME].to_numpy(dtype=np.int64)
    mapped = map_ltf_to_htf_bar(
        ltf_times,
        htf_times,
        ltf_bar_seconds=ltf_bar_seconds,
        htf_bar_seconds=htf_bar_seconds,
    )
    active = active_fvgs_by_bar(fvgs, len(htf))

    entry_long = signals.entry_long.copy()
    entry_short = signals.entry_short.copy()
    for index in np.flatnonzero(entry_long):
        if not _keep_entry(int(index), mapped, active, FvgSide.BULLISH, close):
            entry_long[index] = False
    for index in np.flatnonzero(entry_short):
        if not _keep_entry(int(index), mapped, active, FvgSide.BEARISH, close):
            entry_short[index] = False

    if signals.barriers is None:
        return _replace_signals(signals, entry_long, entry_short, None)

    stop = signals.barriers.stop.copy()
    target = signals.barriers.target.copy()
    removed = ~(entry_long | entry_short) & (
        signals.entry_long | signals.entry_short
    )
    stop[removed] = np.nan
    target[removed] = np.nan
    barriers = Barriers(
        stop=stop,
        target=target,
        deadline=signals.barriers.deadline,
        trail=signals.barriers.trail,
        trail_stop=signals.barriers.trail_stop,
    )
    return _replace_signals(signals, entry_long, entry_short, barriers)


def retarget(
    signals: SignalFrame,
    close: NDArray[np.float64],
    risk_reward: float | None,
) -> SignalFrame:
    """按入场到段极值止损的距离重算固定止盈；None/0 表示无目标。"""
    if signals.barriers is None:
        raise ValueError("二次跌破信号缺少 barriers，无法重算止盈")
    stop = signals.barriers.stop
    target = np.full(close.shape[0], np.nan, dtype=np.float64)
    if risk_reward is not None and risk_reward > 0.0:
        for index in np.flatnonzero(signals.entry_long):
            risk = float(close[index]) - float(stop[index])
            if np.isfinite(risk) and risk > 0.0:
                target[index] = float(close[index]) + risk_reward * risk
        for index in np.flatnonzero(signals.entry_short):
            risk = float(stop[index]) - float(close[index])
            if np.isfinite(risk) and risk > 0.0:
                target[index] = float(close[index]) - risk_reward * risk
    barriers = Barriers(
        stop=stop,
        target=target,
        deadline=signals.barriers.deadline,
        trail=signals.barriers.trail,
        trail_stop=signals.barriers.trail_stop,
    )
    return _replace_signals(signals, signals.entry_long, signals.entry_short, barriers)


def _keep_entry(
    index: int,
    mapped: NDArray[np.int64],
    active: tuple[tuple[Fvg, ...], ...],
    side: FvgSide,
    close: NDArray[np.float64],
) -> bool:
    if index < 0 or index >= mapped.shape[0]:
        return False
    bar = int(mapped[index])
    if bar < 0 or bar >= len(active):
        return False
    return select_fvg(active[bar], side, float(close[index])) is not None


def _replace_signals(
    signals: SignalFrame,
    entry_long: NDArray[np.bool_],
    entry_short: NDArray[np.bool_],
    barriers: Barriers | None,
) -> SignalFrame:
    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=signals.exit_long,
        exit_short=signals.exit_short,
        barriers=barriers,
        position=signals.position,
        frame_end=signals.frame_end,
        cooldown_bars=signals.cooldown_bars,
        exit_requires_profit=signals.exit_requires_profit,
        limits=signals.limits,
    )


class AlphaDoubleBreakFvg(AlphaDoubleBreakV3):
    """AlphaTrend 二次跌破 + 同向 HTF FVG 过滤。"""

    id: str = "alpha_double_break_fvg"
    name: str = "AlphaTrend 二次跌破 + 同向 FVG"
    description: str = (
        "15m 二次跌破/升破（V2 口径）只在该信号收盘落在同向 4h FVG 内时入场；"
        "止损取段极值，止盈可选 3R 或无目标；单仓，反向入场平旧仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-double-break-fvg"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_FVG"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("15m",)
    requires_htf: bool = True
    params: tuple[ParamSpec, ...] = (
        *AlphaDoubleBreakV3.params,
        ParamSpec(
            name="htf_minutes",
            label="上位周期（分钟，240=4h）",
            kind="int",
            default=240,
            min=0,
            max=1440,
            step=60,
        ),
        ParamSpec(
            name="fvg_enabled",
            label="同向 FVG 过滤（1=开/0=关）",
            kind="bool",
            default=1,
            min=0,
            max=1,
        ),
        ParamSpec(
            name="target_rr",
            label="固定止盈 R 倍数（0=无目标）",
            kind="float",
            default=3.0,
            min=0.0,
            max=10.0,
            step=0.5,
        ),
        ParamSpec(
            name="min_gap_atr",
            label="FVG 最小高度（ATR 倍数）",
            kind="float",
            default=0.25,
            min=0.0,
            max=2.0,
            step=0.05,
        ),
        ParamSpec(
            name="max_age_bars",
            label="FVG 最大年龄（4h 根数）",
            kind="int",
            default=100,
            min=1,
            max=500,
            step=10,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        """V3 信号 + 可选同向 FVG 过滤 + 可选止盈倍数。"""
        period = int(params["atr_period"])
        target_rr = float(params["target_rr"])
        fvg_enabled = bool(int(params["fvg_enabled"]))
        min_gap_atr = float(params["min_gap_atr"])
        max_age_bars = int(params["max_age_bars"])

        base = super().signals(frame, params, htf=htf)
        close = frame[_CLOSE].to_numpy(dtype=np.float64)
        if target_rr != 3.0:
            base = retarget(base, close, target_rr if target_rr > 0.0 else None)

        if not fvg_enabled:
            return base
        if htf is None:
            raise ValueError("fvg_enabled=1 需要 4h 上下文：请通过 htf 传入 4h 行情")

        htf_atr = atr_series(
            htf[_HIGH].to_numpy(dtype=np.float64),
            htf[_LOW].to_numpy(dtype=np.float64),
            htf[_CLOSE].to_numpy(dtype=np.float64),
            period=period,
        )
        fvgs = detect_fvgs(
            htf[_HIGH].to_numpy(dtype=np.float64),
            htf[_LOW].to_numpy(dtype=np.float64),
            htf[_CLOSE].to_numpy(dtype=np.float64),
            htf_atr,
            min_gap_atr=min_gap_atr,
            max_age_bars=max_age_bars,
        )
        return filter_entries_by_fvg(base, frame, htf, fvgs)
