"""L4c 入场变体：突破、颈线回抽、回抽后延续、AlphaTrend 回抽/回落。

只返回**已触发**的入场计划；未触发返回 None，由评估层计入 fill rate。
纯函数：不碰网络、不读盘，AlphaTrend 数组由调用方传入。

口径见 `.memory/02-domain-model.md`。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from .patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    neckline_price,
)

_high = "high"
_low = "low"
_close = "close"


class EntryMode(StrEnum):
    """入场变体。"""

    BREAKOUT = "breakout"
    RETEST_NECKLINE = "retest_neckline"
    RETEST_CONTINUATION = "retest_continuation"
    ALPHA_RETEST = "alpha_retest"
    ALPHA_RESUMPTION = "alpha_resumption"


@dataclass(frozen=True, slots=True)
class EntrySpec:
    """入场等待窗口与容差。"""

    max_retest_bars: int = 30
    max_alpha_wait_bars: int = 120
    retest_tolerance_atr: float = 0.25

    def __post_init__(self) -> None:
        if self.max_retest_bars <= 0:
            raise ValueError("max_retest_bars 必须为正")
        if self.max_alpha_wait_bars <= 0:
            raise ValueError("max_alpha_wait_bars 必须为正")
        if self.retest_tolerance_atr < 0.0:
            raise ValueError("retest_tolerance_atr 不能为负")


DEFAULT_ENTRY_SPEC = EntrySpec()


@dataclass(frozen=True, slots=True)
class EntryPlan:
    """一次已触发的入场。"""

    mode: EntryMode
    pattern_id: str
    kind: PatternKind
    direction: int
    entry_index: int
    entry_price: float
    neckline_price: float | None
    retest_index: int | None = None
    retest_extreme: float | None = None
    pullback_index: int | None = None
    alpha_loss_index: int | None = None
    resumption_index: int | None = None


def build_entry_plan(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
    alpha_value: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    mode: EntryMode,
    spec: EntrySpec = DEFAULT_ENTRY_SPEC,
) -> EntryPlan | None:
    """按指定入场模式返回已触发的入场；未触发返回 None。

    Raises
    ------
    ValueError
        行情与指标数组长度不一致。
    """
    setup = _setup(pattern, bars, atr)
    if setup is None:
        return None
    confirmed, direction, atr_value = setup
    high = _column(bars, _high)
    low = _column(bars, _low)
    close = _column(bars, _close)
    alpha = _as_array(alpha_value, "alpha_value")
    trend_arr = _as_array(trend, "trend")
    breakout = np.asarray(is_breakout, dtype=np.bool_)
    length = int(close.shape[0])
    for name, arr in (
        ("high", high),
        ("low", low),
        ("close", close),
        ("alpha_value", alpha),
        ("trend", trend_arr),
        ("is_breakout", breakout),
    ):
        if arr.shape[0] != length:
            raise ValueError(f"{name} 与行情长度不一致")

    neckline = neckline_price(pattern, confirmed)
    if mode is EntryMode.BREAKOUT:
        return _plan(
            pattern,
            mode,
            direction,
            entry_index=confirmed,
            entry_price=float(close[confirmed]),
            neckline=neckline,
        )

    if mode in (
        EntryMode.RETEST_NECKLINE,
        EntryMode.RETEST_CONTINUATION,
    ):
        if neckline is None:
            return None
        retest = _find_retest(
            confirmed=confirmed,
            direction=direction,
            neckline=neckline,
            atr=atr_value,
            high=high,
            low=low,
            close=close,
            spec=spec,
        )
        if retest is None:
            return None
        retest_index, retest_extreme = retest
        if mode is EntryMode.RETEST_NECKLINE:
            return _plan(
                pattern,
                mode,
                direction,
                entry_index=retest_index,
                entry_price=float(close[retest_index]),
                neckline=neckline,
                retest_index=retest_index,
                retest_extreme=retest_extreme,
            )
        continuation = _find_continuation(
            start=retest_index + 1,
            direction=direction,
            trigger=retest_extreme,
            close=close,
            max_bars=spec.max_retest_bars,
        )
        if continuation is None:
            return None
        return _plan(
            pattern,
            mode,
            direction,
            entry_index=continuation,
            entry_price=float(close[continuation]),
            neckline=neckline,
            retest_index=retest_index,
            retest_extreme=retest_extreme,
        )

    alpha_setup = _find_alpha_sequence(
        confirmed=confirmed,
        direction=direction,
        close=close,
        alpha=alpha,
        trend=trend_arr,
        is_breakout=breakout,
        spec=spec,
    )
    if alpha_setup is None:
        return None
    pullback, alpha_loss = alpha_setup

    if mode is EntryMode.ALPHA_RETEST:
        return _plan(
            pattern,
            mode,
            direction,
            entry_index=alpha_loss,
            entry_price=float(close[alpha_loss]),
            neckline=neckline,
            pullback_index=pullback,
            alpha_loss_index=alpha_loss,
        )

    resumption = _find_resumption(
        start=alpha_loss + 1,
        direction=direction,
        close=close,
        trend=trend_arr,
        is_breakout=breakout,
        max_bars=max(
            0,
            confirmed + spec.max_alpha_wait_bars - (alpha_loss + 1),
        ),
    )
    if resumption is None:
        return None
    return _plan(
        pattern,
        mode,
        direction,
        entry_index=resumption,
        entry_price=float(close[resumption]),
        neckline=neckline,
        pullback_index=pullback,
        alpha_loss_index=alpha_loss,
        resumption_index=resumption,
    )


def _setup(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
) -> tuple[int, int, float] | None:
    if pattern.status is not PatternStatus.CONFIRMED:
        return None
    confirmed = pattern.confirmed_at_index
    if confirmed is None:
        return None
    if pattern.direction is PatternDirection.BULLISH:
        direction = 1
    elif pattern.direction is PatternDirection.BEARISH:
        direction = -1
    else:
        return None
    close = _column(bars, _close)
    atr_arr = _as_array(atr, "atr")
    length = int(close.shape[0])
    if atr_arr.shape[0] != length:
        raise ValueError("atr 与行情长度不一致")
    if not 0 <= confirmed < length:
        return None
    atr_value = float(atr_arr[confirmed])
    if not isfinite(atr_value) or atr_value <= 0.0:
        return None
    return confirmed, direction, atr_value


def _find_retest(
    *,
    confirmed: int,
    direction: int,
    neckline: float,
    atr: float,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    spec: EntrySpec,
) -> tuple[int, float] | None:
    start = confirmed + 1
    end = min(confirmed + spec.max_retest_bars, int(close.shape[0]) - 1)
    for index in range(start, end + 1):
        if direction < 0:
            touched = float(high[index]) >= neckline - spec.retest_tolerance_atr * atr
            rejected = float(close[index]) < neckline
            extreme = float(np.min(low[start : index + 1]))
        else:
            touched = float(low[index]) <= neckline + spec.retest_tolerance_atr * atr
            rejected = float(close[index]) > neckline
            extreme = float(np.max(high[start : index + 1]))
        if touched and rejected:
            return index, extreme
    return None


def _find_continuation(
    *,
    start: int,
    direction: int,
    trigger: float,
    close: NDArray[np.float64],
    max_bars: int,
) -> int | None:
    end = min(start + max_bars, int(close.shape[0]) - 1)
    for index in range(start, end + 1):
        if direction < 0:
            if float(close[index]) < trigger:
                return index
        elif float(close[index]) > trigger:
            return index
    return None


def _find_alpha_sequence(
    *,
    confirmed: int,
    direction: int,
    close: NDArray[np.float64],
    alpha: NDArray[np.float64],
    trend: NDArray[np.float64],
    is_breakout: NDArray[np.bool_],
    spec: EntrySpec,
) -> tuple[int, int] | None:
    end = min(confirmed + spec.max_alpha_wait_bars, int(close.shape[0]) - 1)
    pullback: int | None = None
    for index in range(confirmed + 1, end + 1):
        if bool(is_breakout[index]) and int(trend[index]) * direction < 0:
            pullback = index
            break
    if pullback is None:
        return None

    for index in range(pullback + 1, end + 1):
        alpha_value = float(alpha[index])
        if not isfinite(alpha_value):
            continue
        if direction < 0 and float(close[index]) < alpha_value:
            return pullback, index
        if direction > 0 and float(close[index]) > alpha_value:
            return pullback, index
    return None


def _find_resumption(
    *,
    start: int,
    direction: int,
    close: NDArray[np.float64],
    trend: NDArray[np.float64],
    is_breakout: NDArray[np.bool_],
    max_bars: int,
) -> int | None:
    if max_bars <= 0:
        return None
    end = min(start + max_bars, int(close.shape[0]) - 1)
    for index in range(start, end + 1):
        if bool(is_breakout[index]) and int(trend[index]) * direction > 0:
            return index
    return None


def _plan(
    pattern: PatternMatch,
    mode: EntryMode,
    direction: int,
    *,
    entry_index: int,
    entry_price: float,
    neckline: float | None,
    retest_index: int | None = None,
    retest_extreme: float | None = None,
    pullback_index: int | None = None,
    alpha_loss_index: int | None = None,
    resumption_index: int | None = None,
) -> EntryPlan:
    return EntryPlan(
        mode=mode,
        pattern_id=pattern.id,
        kind=pattern.kind,
        direction=direction,
        entry_index=entry_index,
        entry_price=entry_price,
        neckline_price=neckline,
        retest_index=retest_index,
        retest_extreme=retest_extreme,
        pullback_index=pullback_index,
        alpha_loss_index=alpha_loss_index,
        resumption_index=resumption_index,
    )


def _column(bars: DataFrame, name: str) -> NDArray[np.float64]:
    return bars[name].to_numpy(dtype=np.float64)


def _as_array(values: ArrayLike, name: str) -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 必须是一维数组")
    return arr
