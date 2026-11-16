"""策略：5m 趋势内 1m 回调衰竭（HTF Pullback Resumption）。

规则（`.memory/11-strategy-htf-pullback.md`）：

- 做多：5m 确认 HH 为锚点；1m 先走出 DOWNTREND（LH+LL），再确认一个 HL 低点
  时按收盘做多，止损取锚点极值根以来的最低 `low`；入场后第一个确认 LH 高点
  或跌破入场 HL 的 LL 低点平仓。
- 做空：5m 确认 LL 为锚点；1m 先走出 UPTREND（HH+HL），再确认一个 LH 高点
  时按收盘做空，止损取锚点极值根以来的最高 `high`；出场镜像。
- 单仓、无目标价、无时间屏障；R 以硬止损计。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.labels import PivotLabel
from ...atr import atr_series
from ...zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..contracts import (
    Barriers,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)
from ..htf import confirmed_labels, pullback_windows

_HIGH = "high"
_LOW = "low"
_CLOSE = "close"


@dataclass(frozen=True, slots=True)
class PullbackSelection:
    """四路信号与逐 bar 止损价（只在入场根非 NaN）。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    exit_long: NDArray[np.bool_]
    exit_short: NDArray[np.bool_]
    stop: NDArray[np.float64]


def select_pullback_signals(
    *,
    pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    long_extreme: NDArray[np.float64],
    short_extreme: NDArray[np.float64],
    close: NDArray[np.float64],
    length: int,
    signal_profit_exit: bool = True,
) -> PullbackSelection:
    """按 1m 结构状态机产出信号；只使用 `confirm_index <= i` 的信息。

    - 多头入场要求"上一状态为 DOWNTREND 且当前 LOW 标签为 HL"；
    - 空头入场要求"上一状态为 UPTREND 且当前 HIGH 标签为 LH"；
    - 出场/失效按标签逐根触发，由撮合引擎决定当时是否有持仓。
    """
    if len(labels) != len(pivots):
        raise ValueError(f"标签数 {len(labels)} 与折点数 {len(pivots)} 不一致")

    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    exit_long = np.zeros(length, dtype=np.bool_)
    exit_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)

    high_label: PivotLabel | None = None
    low_label: PivotLabel | None = None

    for pivot, label in zip(pivots, labels, strict=True):
        index = pivot.confirm_index
        if index is None:
            continue
        if not 0 <= index < length:
            raise ValueError(f"confirm_index={index} 越界")

        prior_uptrend = high_label is PivotLabel.HH and low_label is PivotLabel.HL
        prior_downtrend = high_label is PivotLabel.LH and low_label is PivotLabel.LL

        if pivot.kind is PivotKind.HIGH:
            if label is PivotLabel.LH:
                if signal_profit_exit:
                    exit_long[index] = True
            elif label is PivotLabel.HH:
                exit_short[index] = True

            if label is PivotLabel.LH and prior_uptrend:
                level = float(short_extreme[index])
                if np.isfinite(level) and level > close[index]:
                    entry_short[index] = True
                    stop[index] = level
            high_label = label
        else:
            if label is PivotLabel.LL:
                exit_long[index] = True
            elif label is PivotLabel.HL and signal_profit_exit:
                exit_short[index] = True

            if label is PivotLabel.HL and prior_downtrend:
                level = float(long_extreme[index])
                if np.isfinite(level) and level < close[index]:
                    entry_long[index] = True
                    stop[index] = level
            low_label = label

    return PullbackSelection(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        stop=stop,
    )


def median_target_prices(
    *,
    entry_long: NDArray[np.bool_],
    entry_short: NDArray[np.bool_],
    stop: NDArray[np.float64],
    close: NDArray[np.float64],
    length: int,
    multiple: float,
) -> NDArray[np.float64]:
    """按「过往止损距离中位数 × multiple」给每个入场根定固定目标价。

    - 止损距离按入场价百分比计，只统计**已经发生**的入场，不含当前笔；
    - 首笔没有历史时用自身止损距离兜底；
    - 非入场根为 NaN。

    Raises
    ------
    ValueError
        multiple 非正。
    """
    if multiple <= 0.0:
        raise ValueError(f"multiple 必须为正，实际 {multiple}")

    target = np.full(length, np.nan, dtype=np.float64)
    history: list[float] = []

    for index in np.flatnonzero(entry_long | entry_short):
        position = int(index)
        price = float(close[position])
        risk = abs(float(stop[position]) - price) / price
        if not np.isfinite(risk) or risk <= 0.0:
            continue
        reference = float(np.median(history)) if history else risk
        distance = multiple * reference
        if entry_long[position]:
            target[position] = price * (1.0 + distance)
        else:
            target[position] = price * (1.0 - distance)
        history.append(risk)

    return target


def build_signal_frame(
    *,
    selection: PullbackSelection,
    close: NDArray[np.float64],
    target_multiple: float,
) -> SignalFrame:
    """把选择结果装配成 `SignalFrame`；`target_multiple=0` 表示不设目标价。"""
    length = len(close)
    if target_multiple > 0.0:
        target = median_target_prices(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            stop=selection.stop,
            close=close,
            length=length,
            multiple=target_multiple,
        )
    else:
        target = np.full(length, np.nan, dtype=np.float64)

    barriers = Barriers(
        stop=selection.stop,
        target=target,
        deadline=np.full(length, -1, dtype=np.int64),
    )
    return SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=selection.exit_long,
        exit_short=selection.exit_short,
        barriers=barriers,
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.DROP,
    )


class HtfPullback:
    """5m 趋势内 1m 回调衰竭策略。"""

    id: str = "htf_pullback"
    name: str = "多周期趋势内回调衰竭"
    description: str = (
        "执行周期 1m–1h，上位周期由 htf_minutes 指定（0=自动）：上位周期确认 "
        "HH/LL 为锚点，执行周期逆向结构衰竭（HL/LH）时顺势入场；止损取回调极值，"
        "执行周期顺势结构衰竭时平仓；单仓。"
    )
    version: str = "1.1.0"
    family: str = "strategy-htf-pullback"
    hypothesis_id: str = "HTF_PULLBACK"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h")
    requires_htf: bool = True
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="htf_minutes",
            label="上位周期（分钟，0=自动）",
            kind="int",
            default=0,
            min=0,
            max=1440,
            step=5,
        ),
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
            name="target_median_multiple",
            label="止盈=止损中位数倍数（0=结构出场）",
            kind="float",
            default=0.0,
            min=0.0,
            max=5.0,
            step=0.5,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        """1m 信号；`htf` 必须是覆盖同一区间的 5m 行情。

        Raises
        ------
        ValueError
            未提供 htf 上下文。
        """
        if htf is None:
            raise ValueError("htf_pullback 需要 5m 上下文：请通过 htf 传入 5m 行情")

        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])
        target_multiple = float(params["target_median_multiple"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        atr = atr_series(
            frame[_HIGH].to_numpy(dtype=np.float64),
            frame[_LOW].to_numpy(dtype=np.float64),
            frame[_CLOSE].to_numpy(dtype=np.float64),
            period=period,
        )
        labels = confirmed_labels(result.pivots, atr)
        long_window, short_window = pullback_windows(
            frame,
            htf,
            atr_period=period,
            atr_multiple=multiple,
        )

        close = frame[_CLOSE].to_numpy(dtype=np.float64)
        length = len(frame)
        selection = select_pullback_signals(
            pivots=result.pivots,
            labels=labels,
            long_extreme=long_window.extreme,
            short_extreme=short_window.extreme,
            close=close,
            length=length,
            signal_profit_exit=target_multiple <= 0.0,
        )
        return build_signal_frame(
            selection=selection,
            close=close,
            target_multiple=target_multiple,
        )
