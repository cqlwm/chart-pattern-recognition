"""把 setup 与假设触发统一成图表可渲染的信号。

只做“在哪根 K 线、什么方向、什么价位”的翻译，不判断好坏、不看收益。
S1/S2/S3 没有 entry/stop/target，`entry/stop/target` 为 None；H3 三者齐全。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import ArrayLike
from pandas import DataFrame

from ..zigzag import ZigzagPivot
from .setups import DEFAULT_SETUP_SPEC, SetupId, SetupSpec, detect_setups
from .zone_entry import (
    DEFAULT_ZONE_ENTRY_SPEC,
    ZoneEntrySpec,
    detect_zone_setups,
)


class SignalSource(StrEnum):
    """信号来源；决定前端分组与后续可执行性。"""

    SETUP = "setup"
    HYPOTHESIS = "hypothesis"


class SignalLevelBasis(StrEnum):
    """价位的来源；决定 UI 怎么措辞，避免把评估屏障读成交易计划。"""

    RULE = "rule"
    BARRIER = "barrier"


@dataclass(frozen=True, slots=True)
class ChartSignal:
    """一个可在图上标注的触发点。"""

    signal_id: str
    source: SignalSource
    direction: int
    index: int
    time: int
    price: float
    label: str
    basis: SignalLevelBasis = SignalLevelBasis.RULE
    entry: float | None = None
    stop: float | None = None
    target: float | None = None


_DEFAULT_LABELS: dict[str, str] = {
    SetupId.TREND_PULLBACK.value: "趋势回撤",
    SetupId.RANGE_REVERSAL.value: "区间反转",
    SetupId.RANGE_BREAKOUT.value: "区间突破",
    "H3_ZONE_ENTRY": "区间入场",
}


def scan_setup_signals(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    *,
    spec: SetupSpec = DEFAULT_SETUP_SPEC,
    stop_atr: float = 1.0,
    target_atr: float = 2.0,
) -> tuple[ChartSignal, ...]:
    """在每个已确认折点上跑 S1/S2/S3，返回触发点。

    setup 本身不定义价位，这里用的是 P2 证据的同一套屏障（`EpisodeConfig`
    默认 1 ATR 止损 / 2 ATR 止盈），只用于在图上展示评估口径，不是交易计划。
    """
    close = df["close"].to_numpy(dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    time = df["time"].to_numpy(dtype=np.int64)
    signals: list[ChartSignal] = []
    seen: set[tuple[str, int]] = set()

    for pivot in pivots:
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            continue
        triggers = detect_setups(
            df, pivots, atr, ema, as_of_index=confirm_index, spec=spec
        )
        for trigger in triggers:
            key = (trigger.setup_id.value, confirm_index)
            if key in seen:
                continue
            seen.add(key)
            entry = float(close[confirm_index])
            atr_i = float(atr_arr[confirm_index])
            levels: dict[str, float | None] = {
                "entry": entry,
                "stop": None,
                "target": None,
            }
            if np.isfinite(atr_i) and atr_i > 0.0:
                levels["stop"] = entry - trigger.direction * stop_atr * atr_i
                levels["target"] = entry + trigger.direction * target_atr * atr_i
            signals.append(
                ChartSignal(
                    signal_id=trigger.setup_id.value,
                    source=SignalSource.SETUP,
                    direction=trigger.direction,
                    index=confirm_index,
                    time=int(time[confirm_index]),
                    price=entry,
                    label=_DEFAULT_LABELS.get(
                        trigger.setup_id.value, trigger.setup_id.value
                    ),
                    basis=SignalLevelBasis.BARRIER,
                    entry=levels["entry"],
                    stop=levels["stop"],
                    target=levels["target"],
                )
            )
    return tuple(signals)


def scan_zone_signals(
    df: DataFrame,
    atr: ArrayLike,
    htf_uptrend: ArrayLike,
    trend_uptrend: ArrayLike,
    *,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
) -> tuple[ChartSignal, ...]:
    """把 H3 的区间入场翻译成图表信号（带 entry/stop/target）。"""
    setups = detect_zone_setups(
        df,
        atr,
        htf_uptrend,
        trend_uptrend,
        symbol="",
        interval="",
        spec=spec,
    )
    return tuple(
        ChartSignal(
            signal_id="H3_ZONE_ENTRY",
            source=SignalSource.HYPOTHESIS,
            direction=1,
            index=setup.trigger_index,
            time=setup.trigger_time,
            price=setup.entry_price,
            label=_DEFAULT_LABELS["H3_ZONE_ENTRY"],
            basis=SignalLevelBasis.RULE,
            entry=setup.entry_price,
            stop=setup.stop_price,
            target=setup.target_price,
        )
        for setup in setups
    )


def scan_signals(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    *,
    htf_uptrend: ArrayLike | None = None,
    trend_uptrend: ArrayLike | None = None,
    setup_spec: SetupSpec = DEFAULT_SETUP_SPEC,
    zone_spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
) -> tuple[ChartSignal, ...]:
    """合并 setup 与 H3；`htf_uptrend` 缺省时跳过 H3。"""
    signals = list(
        scan_setup_signals(df, pivots, atr, ema, spec=setup_spec)
    )
    if htf_uptrend is not None and trend_uptrend is not None:
        signals.extend(
            scan_zone_signals(
                df,
                atr,
                htf_uptrend,
                trend_uptrend,
                spec=zone_spec,
            )
        )
    signals.sort(key=lambda item: (item.time, item.signal_id))
    return tuple(signals)
