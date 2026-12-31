"""策略：日线偏向 × 5m 结构入场。

两个独立策略共用同一套日偏向与关键位工具：

- `daily_bias_trend_pullback`：日偏向与 5m 结构同向时，价格回抽 EMA200，
  AlphaTrend 重新同向且收盘越过 `alpha_value` 才入场。
- `daily_bias_countertrend_retest`：日偏向与结构反向时，结构第一次出现
  LH/HL，等价格回抽该折点后 AlphaTrend 重新同向且收盘越过 `alpha_value` 才入场。

日线只提供方向许可：前一个**已收盘 UTC 日 K** 的实体方向为 +1/-1/0。
折点只提供结构上下文与关键位，入场触发始终是 AlphaTrend 翻转 + 收盘越过
`alpha_value`，不把 `confirm_index` 本身当信号。口径见
`.memory/28-preregistration-daily-bias-structure.md`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.labels import PivotLabel
from ...analysis.snapshot import StructureState, structure_state_series
from ...core.atr import atr_series, ema_series
from ...core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
    frame_close,
    frame_high,
    frame_low,
    frame_times,
)
from ..htf import confirmed_labels
from ..levels import select_key_level_target, visible_pivot_series

_DAY_SECONDS = 86_400
_ALPHA_VALUE = "alpha_value"
_TREND = "trend"
_BREAKOUT = "is_breakout"


@dataclass(frozen=True, slots=True)
class EntrySelection:
    """两条分支共用的入场选择结果：方向掩码与逐 bar 止损/止盈价。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]
    target: NDArray[np.float64]


def daily_bias_series(
    frame: DataFrame, htf: DataFrame | None
) -> NDArray[np.int8]:
    """逐 5m bar 的日偏向：前一个已收盘 UTC 日 K 的实体方向。

    `htf` 必须是 1d 行情；日 K 的 `open_time + 86400 <= 当前 bar 时间` 才可用，
    因此当日日 K 不参与，且不存在前视。没有可用日 K 的 bar 返回 0。
    """
    if htf is None:
        raise ValueError("日线偏向需要 1d 上位周期：请通过 htf 传入日线行情")
    htf_times = htf["time"].to_numpy(dtype=np.int64)
    if htf_times.ndim != 1 or htf_times.size == 0:
        raise ValueError("htf 日线行情为空")
    if htf_times.size >= 2:
        diffs = np.diff(htf_times)
        if np.any(diffs <= 0):
            raise ValueError("htf time 必须严格递增")
        if np.any(diffs % _DAY_SECONDS != 0):
            raise ValueError(
                f"日线偏向需要 1d 上位周期，实际间隔 {int(diffs[0])} 秒"
            )
        # 允许个别缺失日，但多数相邻间隔必须是 1 天；2d/周/月等周期会被拒绝。
        days = (diffs // _DAY_SECONDS).astype(np.int64)
        if int(np.bincount(days).argmax()) != 1:
            raise ValueError("日线偏向需要 1d 上位周期：多数间隔不是 1 天")

    opens = htf["open"].to_numpy(dtype=np.float64)
    closes = htf["close"].to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(opens)) or not np.all(np.isfinite(closes)):
        raise ValueError("htf 日线 open/close 必须有限")

    direction = np.sign(closes - opens).astype(np.int8)
    times = frame_times(frame)
    cutoff = times - _DAY_SECONDS
    indices = np.searchsorted(htf_times, cutoff, side="right") - 1
    values = np.zeros(times.shape[0], dtype=np.int8)
    valid = indices >= 0
    values[valid] = direction[indices[valid]]
    return values


def _recent_touch(
    touch: NDArray[np.bool_], window: int
) -> NDArray[np.bool_]:
    """`[i-window, i-1]` 内是否发生过触碰；不含当根。"""
    n = touch.shape[0]
    if window <= 0:
        return np.zeros(n, dtype=np.bool_)
    prefix = np.concatenate(
        (np.zeros(1, dtype=np.int64), np.cumsum(touch, dtype=np.int64))
    )
    indices = np.arange(n, dtype=np.int64)
    starts = np.maximum(indices - window, 0)
    return (prefix[indices] - prefix[starts]) > 0


def _validate_lengths(
    n: int,
    **arrays: NDArray[np.generic],
) -> None:
    for name, array in arrays.items():
        if array.shape[0] != n:
            raise ValueError(f"{name} 长度必须与 bias 一致，实际 {array.shape[0]} / {n}")


def _short_stop(
    entry: float,
    level: float,
    atr_value: float,
    *,
    buffer_atr: float,
    min_risk_atr: float,
) -> float:
    return max(
        level + buffer_atr * atr_value,
        entry + min_risk_atr * atr_value,
    )


def _long_stop(
    entry: float,
    level: float,
    atr_value: float,
    *,
    buffer_atr: float,
    min_risk_atr: float,
) -> float:
    return min(
        level - buffer_atr * atr_value,
        entry - min_risk_atr * atr_value,
    )


def _valid_risk(
    direction: int,
    entry: float,
    stop_value: float,
    atr_value: float,
    max_risk_atr: float,
) -> bool:
    risk = direction * (entry - stop_value)
    return bool(np.isfinite(risk) and 0.0 < risk <= max_risk_atr * atr_value)


def select_trend_pullback_entries(
    *,
    bias: NDArray[np.int8],
    uptrend: NDArray[np.bool_],
    downtrend: NDArray[np.bool_],
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    alpha_value: NDArray[np.float64],
    ema: NDArray[np.float64],
    atr: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    pivots: Sequence[ZigzagPivot],
    retest_bars: int,
    ema_tolerance_atr: float,
    stop_buffer_atr: float,
    min_risk_atr: float,
    max_risk_atr: float,
    min_rr: float,
    key_level_lookback: int,
) -> EntrySelection:
    """顺势回踩：结构同向 + 回抽 EMA200 + AlphaTrend 重新同向且收盘越过 AlphaValue。"""
    n = int(bias.shape[0])
    _validate_lengths(
        n,
        uptrend=uptrend,
        downtrend=downtrend,
        bull_flip=bull_flip,
        bear_flip=bear_flip,
        alpha_value=alpha_value,
        ema=ema,
        atr=atr,
        high=high,
        low=low,
        close=close,
    )
    if retest_bars < 1:
        raise ValueError(f"retest_bars 必须 >= 1，实际 {retest_bars}")
    if ema_tolerance_atr < 0.0 or stop_buffer_atr < 0.0:
        raise ValueError("ema_tolerance_atr / stop_buffer_atr 不能为负")
    if min_risk_atr <= 0.0 or max_risk_atr < min_risk_atr:
        raise ValueError("风险约束必须满足 0 < min_risk_atr <= max_risk_atr")
    if min_rr <= 0.0:
        raise ValueError(f"min_rr 必须为正，实际 {min_rr}")
    if key_level_lookback < 1:
        raise ValueError(f"key_level_lookback 必须 >= 1，实际 {key_level_lookback}")

    with np.errstate(invalid="ignore"):
        touch_short = (
            np.isfinite(ema)
            & np.isfinite(atr)
            & (high >= ema - ema_tolerance_atr * atr)
        )
        touch_long = (
            np.isfinite(ema)
            & np.isfinite(atr)
            & (low <= ema + ema_tolerance_atr * atr)
        )
    prior_short = _recent_touch(touch_short, retest_bars)
    prior_long = _recent_touch(touch_long, retest_bars)

    short_candidates = (
        (bias == -1)
        & downtrend
        & bear_flip
        & (close < alpha_value)
        & (close < ema)
        & (prior_short | touch_short)
    )
    long_candidates = (
        (bias == 1)
        & uptrend
        & bull_flip
        & (close > alpha_value)
        & (close > ema)
        & (prior_long | touch_long)
    )

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    stop = np.full(n, np.nan, dtype=np.float64)
    target = np.full(n, np.nan, dtype=np.float64)
    prior_high = visible_pivot_series(pivots, n, PivotKind.HIGH)
    prior_low = visible_pivot_series(pivots, n, PivotKind.LOW)

    for index in np.flatnonzero(short_candidates):
        i = int(index)
        atr_value = float(atr[i])
        if not np.isfinite(atr_value) or atr_value <= 0.0:
            continue
        start = max(0, i - retest_bars)
        if start >= i:
            continue
        window_high = float(np.max(high[start:i]))
        if not np.isfinite(window_high):
            continue
        level = window_high
        known_high = float(prior_high[i])
        if np.isfinite(known_high):
            level = max(level, known_high)
        entry = float(close[i])
        stop_value = _short_stop(
            entry,
            level,
            atr_value,
            buffer_atr=stop_buffer_atr,
            min_risk_atr=min_risk_atr,
        )
        if not _valid_risk(-1, entry, stop_value, atr_value, max_risk_atr):
            continue
        target_value = select_key_level_target(
            pivots,
            direction=-1,
            entry=entry,
            risk=stop_value - entry,
            min_rr=min_rr,
            lookback=key_level_lookback,
            as_of_index=i,
        )
        if target_value is None:
            continue
        entry_short[i] = True
        stop[i] = stop_value
        target[i] = target_value

    for index in np.flatnonzero(long_candidates):
        i = int(index)
        atr_value = float(atr[i])
        if not np.isfinite(atr_value) or atr_value <= 0.0:
            continue
        start = max(0, i - retest_bars)
        if start >= i:
            continue
        window_low = float(np.min(low[start:i]))
        if not np.isfinite(window_low):
            continue
        level = window_low
        known_low = float(prior_low[i])
        if np.isfinite(known_low):
            level = min(level, known_low)
        entry = float(close[i])
        stop_value = _long_stop(
            entry,
            level,
            atr_value,
            buffer_atr=stop_buffer_atr,
            min_risk_atr=min_risk_atr,
        )
        if not _valid_risk(1, entry, stop_value, atr_value, max_risk_atr):
            continue
        target_value = select_key_level_target(
            pivots,
            direction=1,
            entry=entry,
            risk=entry - stop_value,
            min_rr=min_rr,
            lookback=key_level_lookback,
            as_of_index=i,
        )
        if target_value is None:
            continue
        entry_long[i] = True
        stop[i] = stop_value
        target[i] = target_value

    return EntrySelection(
        entry_long=entry_long,
        entry_short=entry_short,
        stop=stop,
        target=target,
    )


def select_countertrend_entries(
    *,
    bias: NDArray[np.int8],
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    alpha_value: NDArray[np.float64],
    atr: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    retest_bars: int,
    retest_tolerance_atr: float,
    invalidation_buffer_atr: float,
    stop_buffer_atr: float,
    min_risk_atr: float,
    max_risk_atr: float,
    min_rr: float,
    key_level_lookback: int,
) -> EntrySelection:
    """逆势转折：结构首次 LH/HL 后回抽该折点，AlphaTrend 重新同向才入场。"""
    n = int(bias.shape[0])
    _validate_lengths(
        n,
        bull_flip=bull_flip,
        bear_flip=bear_flip,
        alpha_value=alpha_value,
        atr=atr,
        high=high,
        low=low,
        close=close,
    )
    if len(labels) != len(pivots):
        raise ValueError(f"标签数 {len(labels)} 与折点数 {len(pivots)} 不一致")
    if retest_bars < 1:
        raise ValueError(f"retest_bars 必须 >= 1，实际 {retest_bars}")
    if (
        retest_tolerance_atr < 0.0
        or invalidation_buffer_atr < 0.0
        or stop_buffer_atr < 0.0
    ):
        raise ValueError(
            "retest_tolerance_atr / invalidation_buffer_atr / stop_buffer_atr 不能为负"
        )
    if min_risk_atr <= 0.0 or max_risk_atr < min_risk_atr:
        raise ValueError("风险约束必须满足 0 < min_risk_atr <= max_risk_atr")
    if min_rr <= 0.0:
        raise ValueError(f"min_rr 必须为正，实际 {min_rr}")
    if key_level_lookback < 1:
        raise ValueError(f"key_level_lookback 必须 >= 1，实际 {key_level_lookback}")

    events: dict[int, list[tuple[int, float]]] = {}
    last_high_label: PivotLabel | None = None
    last_low_label: PivotLabel | None = None
    for pivot, label in zip(pivots, labels, strict=True):
        confirm = pivot.confirm_index
        if confirm is None:
            continue
        if not 0 <= confirm < n:
            raise ValueError(f"confirm_index={confirm} 越界")
        if pivot.kind is PivotKind.HIGH:
            if (
                label is PivotLabel.LH
                and last_high_label is PivotLabel.HH
                and last_low_label is PivotLabel.HL
            ):
                events.setdefault(confirm, []).append((-1, float(pivot.price)))
            last_high_label = label
        else:
            if (
                label is PivotLabel.HL
                and last_low_label is PivotLabel.LL
                and last_high_label is PivotLabel.LH
            ):
                events.setdefault(confirm, []).append((1, float(pivot.price)))
            last_low_label = label

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    stop = np.full(n, np.nan, dtype=np.float64)
    target = np.full(n, np.nan, dtype=np.float64)

    active_short: tuple[float, int] | None = None
    active_long: tuple[float, int] | None = None
    short_retested = False
    long_retested = False

    for i in range(n):
        for direction, level in events.get(i, ()):
            if direction < 0:
                active_short = (level, i)
                short_retested = False
            else:
                active_long = (level, i)
                long_retested = False

        atr_value = float(atr[i])
        if active_short is not None:
            level, confirmed = active_short
            if i - confirmed > retest_bars or (
                np.isfinite(atr_value)
                and close[i] > level + invalidation_buffer_atr * atr_value
            ):
                active_short = None
            elif (
                i > confirmed
                and np.isfinite(atr_value)
                and high[i] >= level - retest_tolerance_atr * atr_value
            ):
                short_retested = True

        if active_long is not None:
            level, confirmed = active_long
            if i - confirmed > retest_bars or (
                np.isfinite(atr_value)
                and close[i] < level - invalidation_buffer_atr * atr_value
            ):
                active_long = None
            elif (
                i > confirmed
                and np.isfinite(atr_value)
                and low[i] <= level + retest_tolerance_atr * atr_value
            ):
                long_retested = True

        if (
            active_short is not None
            and short_retested
            and bias[i] == -1
            and bear_flip[i]
        ):
            level, _ = active_short
            entry = float(close[i])
            if (
                np.isfinite(atr_value)
                and atr_value > 0.0
                and np.isfinite(alpha_value[i])
                and entry < float(alpha_value[i])
                and entry < level
            ):
                stop_value = _short_stop(
                    entry,
                    level,
                    atr_value,
                    buffer_atr=stop_buffer_atr,
                    min_risk_atr=min_risk_atr,
                )
                if _valid_risk(-1, entry, stop_value, atr_value, max_risk_atr):
                    target_value = select_key_level_target(
                        pivots,
                        direction=-1,
                        entry=entry,
                        risk=stop_value - entry,
                        min_rr=min_rr,
                        lookback=key_level_lookback,
                        as_of_index=i,
                    )
                    if target_value is not None:
                        entry_short[i] = True
                        stop[i] = stop_value
                        target[i] = target_value
                        active_short = None

        if (
            active_long is not None
            and long_retested
            and bias[i] == 1
            and bull_flip[i]
        ):
            level, _ = active_long
            entry = float(close[i])
            if (
                np.isfinite(atr_value)
                and atr_value > 0.0
                and np.isfinite(alpha_value[i])
                and entry > float(alpha_value[i])
                and entry > level
            ):
                stop_value = _long_stop(
                    entry,
                    level,
                    atr_value,
                    buffer_atr=stop_buffer_atr,
                    min_risk_atr=min_risk_atr,
                )
                if _valid_risk(1, entry, stop_value, atr_value, max_risk_atr):
                    target_value = select_key_level_target(
                        pivots,
                        direction=1,
                        entry=entry,
                        risk=entry - stop_value,
                        min_rr=min_rr,
                        lookback=key_level_lookback,
                        as_of_index=i,
                    )
                    if target_value is not None:
                        entry_long[i] = True
                        stop[i] = stop_value
                        target[i] = target_value
                        active_long = None

    return EntrySelection(
        entry_long=entry_long,
        entry_short=entry_short,
        stop=stop,
        target=target,
    )


def _signal_frame(selection: EntrySelection, bias: NDArray[np.int8]) -> SignalFrame:
    """把入场选择翻译成 `SignalFrame`：日偏向反转即平仓，屏障按入场根给出。"""
    n = int(bias.shape[0])
    if selection.entry_long.shape[0] != n:
        raise ValueError("选择结果长度必须与 bias 一致")
    deadline = np.full(n, -1, dtype=np.int64)
    return SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=np.asarray(bias <= 0, dtype=np.bool_),
        exit_short=np.asarray(bias >= 0, dtype=np.bool_),
        barriers=Barriers(
            stop=selection.stop,
            target=selection.target,
            deadline=deadline,
        ),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
    )


def build_trend_pullback_signal_frame(
    *,
    bias: NDArray[np.int8],
    uptrend: NDArray[np.bool_],
    downtrend: NDArray[np.bool_],
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    alpha_value: NDArray[np.float64],
    ema: NDArray[np.float64],
    atr: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    pivots: Sequence[ZigzagPivot],
    retest_bars: int,
    ema_tolerance_atr: float,
    stop_buffer_atr: float,
    min_risk_atr: float,
    max_risk_atr: float,
    min_rr: float,
    key_level_lookback: int,
) -> SignalFrame:
    selection = select_trend_pullback_entries(
        bias=bias,
        uptrend=uptrend,
        downtrend=downtrend,
        bull_flip=bull_flip,
        bear_flip=bear_flip,
        alpha_value=alpha_value,
        ema=ema,
        atr=atr,
        high=high,
        low=low,
        close=close,
        pivots=pivots,
        retest_bars=retest_bars,
        ema_tolerance_atr=ema_tolerance_atr,
        stop_buffer_atr=stop_buffer_atr,
        min_risk_atr=min_risk_atr,
        max_risk_atr=max_risk_atr,
        min_rr=min_rr,
        key_level_lookback=key_level_lookback,
    )
    return _signal_frame(selection, bias)


def build_countertrend_signal_frame(
    *,
    bias: NDArray[np.int8],
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    alpha_value: NDArray[np.float64],
    atr: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    pivots: Sequence[ZigzagPivot],
    labels: Sequence[PivotLabel],
    retest_bars: int,
    retest_tolerance_atr: float,
    invalidation_buffer_atr: float,
    stop_buffer_atr: float,
    min_risk_atr: float,
    max_risk_atr: float,
    min_rr: float,
    key_level_lookback: int,
) -> SignalFrame:
    selection = select_countertrend_entries(
        bias=bias,
        bull_flip=bull_flip,
        bear_flip=bear_flip,
        alpha_value=alpha_value,
        atr=atr,
        high=high,
        low=low,
        close=close,
        pivots=pivots,
        labels=labels,
        retest_bars=retest_bars,
        retest_tolerance_atr=retest_tolerance_atr,
        invalidation_buffer_atr=invalidation_buffer_atr,
        stop_buffer_atr=stop_buffer_atr,
        min_risk_atr=min_risk_atr,
        max_risk_atr=max_risk_atr,
        min_rr=min_rr,
        key_level_lookback=key_level_lookback,
    )
    return _signal_frame(selection, bias)


_COMMON_PARAMS: tuple[ParamSpec, ...] = (
    ParamSpec(
        name="htf_minutes",
        label="上位周期（分钟，固定 1d）",
        kind="int",
        default=1440,
        min=1440,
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
)


def _risk_params() -> tuple[ParamSpec, ...]:
    return (
        ParamSpec(
            name="stop_buffer_atr",
            label="止损缓冲(ATR)",
            kind="float",
            default=0.5,
            min=0.0,
            max=3.0,
            step=0.1,
        ),
        ParamSpec(
            name="min_risk_atr",
            label="最小风险(ATR)",
            kind="float",
            default=0.5,
            min=0.1,
            max=2.0,
            step=0.1,
        ),
        ParamSpec(
            name="max_risk_atr",
            label="最大风险(ATR)",
            kind="float",
            default=6.0,
            min=0.5,
            max=12.0,
            step=0.5,
        ),
        ParamSpec(
            name="min_rr",
            label="最小盈亏比",
            kind="float",
            default=1.5,
            min=0.5,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(
            name="key_level_lookback",
            label="关键位回溯折点数",
            kind="int",
            default=12,
            min=2,
            max=50,
            step=1,
        ),
    )


class DailyBiasTrendPullback:
    """5m 顺势回踩：日偏向 + 结构同向 + EMA200 回抽 + AlphaTrend 重启。"""

    id: str = "daily_bias_trend_pullback"
    name: str = "日线偏向 × 5m 顺势回踩"
    description: str = (
        "前一日日K实体定多空；5m 结构同向时，价格回抽 EMA200 后 AlphaTrend "
        "重新同向且收盘越过 AlphaValue 入场；止损取关键位 ± 缓冲，止盈取满足 "
        "最小盈亏比的最近对侧折点；日偏向反转或屏障出场；单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-daily-bias-trend-pullback"
    hypothesis_id: str = "DAILY_BIAS_TREND_PULLBACK"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("5m",)
    requires_htf: bool = True
    exit_mode: ExitMode = ExitMode.HYBRID
    params: tuple[ParamSpec, ...] = (
        *_COMMON_PARAMS,
        ParamSpec(
            name="ema_period",
            label="EMA 周期",
            kind="int",
            default=200,
            min=20,
            max=500,
            step=1,
        ),
        ParamSpec(
            name="retest_bars",
            label="回抽窗口根数",
            kind="int",
            default=48,
            min=2,
            max=288,
            step=1,
        ),
        ParamSpec(
            name="ema_tolerance_atr",
            label="EMA 回抽容差(ATR)",
            kind="float",
            default=0.25,
            min=0.0,
            max=2.0,
            step=0.05,
        ),
        *_risk_params(),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        if htf is None:
            raise ValueError(
                "daily_bias_trend_pullback 需要 1d 上位周期：请通过 htf 传入日线行情"
            )
        if int(params["htf_minutes"]) != 1440:
            raise ValueError("daily_bias_trend_pullback 只支持 htf_minutes=1440（1d）")
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])
        ema_period = int(params["ema_period"])
        retest_bars = int(params["retest_bars"])
        ema_tolerance_atr = float(params["ema_tolerance_atr"])
        stop_buffer_atr = float(params["stop_buffer_atr"])
        min_risk_atr = float(params["min_risk_atr"])
        max_risk_atr = float(params["max_risk_atr"])
        min_rr = float(params["min_rr"])
        key_level_lookback = int(params["key_level_lookback"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        pivots = result.pivots
        trend = result.df[_TREND].to_numpy(dtype=np.int64)
        breakout = result.df[_BREAKOUT].to_numpy(dtype=np.bool_)
        alpha_value = result.df[_ALPHA_VALUE].to_numpy(dtype=np.float64)
        high = frame_high(frame)
        low = frame_low(frame)
        close = frame_close(frame)
        atr = atr_series(high, low, close, period=period)
        states = structure_state_series(frame, pivots, atr)
        return build_trend_pullback_signal_frame(
            bias=daily_bias_series(frame, htf),
            uptrend=np.asarray(
                [state is StructureState.UPTREND for state in states],
                dtype=np.bool_,
            ),
            downtrend=np.asarray(
                [state is StructureState.DOWNTREND for state in states],
                dtype=np.bool_,
            ),
            bull_flip=np.asarray(breakout & (trend > 0), dtype=np.bool_),
            bear_flip=np.asarray(breakout & (trend < 0), dtype=np.bool_),
            alpha_value=alpha_value,
            ema=ema_series(close, ema_period),
            atr=atr,
            high=high,
            low=low,
            close=close,
            pivots=pivots,
            retest_bars=retest_bars,
            ema_tolerance_atr=ema_tolerance_atr,
            stop_buffer_atr=stop_buffer_atr,
            min_risk_atr=min_risk_atr,
            max_risk_atr=max_risk_atr,
            min_rr=min_rr,
            key_level_lookback=key_level_lookback,
        )


class DailyBiasCountertrendRetest:
    """5m 逆势转折：日偏向 + 首次 LH/HL + 回抽该折点 + AlphaTrend 重启。"""

    id: str = "daily_bias_countertrend_retest"
    name: str = "日线偏向 × 5m 逆势转折"
    description: str = (
        "前一日日K实体定多空；5m 结构第一次出现 LH/HL 后，等价格回抽该折点，"
        "AlphaTrend 重新同向且收盘越过 AlphaValue 入场；止损取该折点 ± 缓冲，"
        "止盈取满足最小盈亏比的最近对侧折点；日偏向反转或屏障出场；单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-daily-bias-countertrend-retest"
    hypothesis_id: str = "DAILY_BIAS_COUNTERTREND_RETEST"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("5m",)
    requires_htf: bool = True
    exit_mode: ExitMode = ExitMode.HYBRID
    params: tuple[ParamSpec, ...] = (
        *_COMMON_PARAMS,
        ParamSpec(
            name="retest_bars",
            label="回抽窗口根数",
            kind="int",
            default=288,
            min=2,
            max=288,
            step=1,
        ),
        ParamSpec(
            name="retest_tolerance_atr",
            label="折点回抽容差(ATR)",
            kind="float",
            default=0.25,
            min=0.0,
            max=2.0,
            step=0.05,
        ),
        ParamSpec(
            name="invalidation_buffer_atr",
            label="折点失效缓冲(ATR)",
            kind="float",
            default=1.0,
            min=0.0,
            max=3.0,
            step=0.1,
        ),
        *_risk_params(),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        if htf is None:
            raise ValueError(
                "daily_bias_countertrend_retest 需要 1d 上位周期：请通过 htf 传入日线行情"
            )
        if int(params["htf_minutes"]) != 1440:
            raise ValueError(
                "daily_bias_countertrend_retest 只支持 htf_minutes=1440（1d）"
            )
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])
        retest_bars = int(params["retest_bars"])
        retest_tolerance_atr = float(params["retest_tolerance_atr"])
        invalidation_buffer_atr = float(params["invalidation_buffer_atr"])
        stop_buffer_atr = float(params["stop_buffer_atr"])
        min_risk_atr = float(params["min_risk_atr"])
        max_risk_atr = float(params["max_risk_atr"])
        min_rr = float(params["min_rr"])
        key_level_lookback = int(params["key_level_lookback"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        pivots = result.pivots
        trend = result.df[_TREND].to_numpy(dtype=np.int64)
        breakout = result.df[_BREAKOUT].to_numpy(dtype=np.bool_)
        alpha_value = result.df[_ALPHA_VALUE].to_numpy(dtype=np.float64)
        high = frame_high(frame)
        low = frame_low(frame)
        close = frame_close(frame)
        atr = atr_series(high, low, close, period=period)
        labels = confirmed_labels(pivots, atr)
        return build_countertrend_signal_frame(
            bias=daily_bias_series(frame, htf),
            bull_flip=np.asarray(breakout & (trend > 0), dtype=np.bool_),
            bear_flip=np.asarray(breakout & (trend < 0), dtype=np.bool_),
            alpha_value=alpha_value,
            atr=atr,
            high=high,
            low=low,
            close=close,
            pivots=pivots,
            labels=labels,
            retest_bars=retest_bars,
            retest_tolerance_atr=retest_tolerance_atr,
            invalidation_buffer_atr=invalidation_buffer_atr,
            stop_buffer_atr=stop_buffer_atr,
            min_risk_atr=min_risk_atr,
            max_risk_atr=max_risk_atr,
            min_rr=min_rr,
            key_level_lookback=key_level_lookback,
        )
