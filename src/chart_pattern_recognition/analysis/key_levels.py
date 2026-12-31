"""L4.5b 关键位：单周期事实 + 跨周期平铺表。

口径见 `.memory/02-domain-model.md` 的 MarketOverview 与 `.memory/03-coding-design.md`
的「L4.5b 关键位表设计」。

- 来源：confirmed Zigzag 折点、as-of AlphaValue、as-of EMA200。
- 折点关键位三态生命周期（只使用该周期自己 <= as_of 的收盘价）：
  ACTIVE（未破：高点=阻力、低点=支撑）→ 确认后首次收盘越过（高点 close>price /
  低点 close<price）转 FLIPPED（潜在支撑 / 潜在阻力，`break_time` 为首次越过的 K 线时间）
  → 翻转后任一收盘回到原侧（高点 close<=price / 低点 close>=price）转 INVALIDATED
  （终态：不恢复原角色、不因再次突破复活，不输出到关键位表）。
- 突破只认收盘价，不加 buffer；AlphaValue / EMA200 按 as-of 收盘价归为支撑或阻力。
- 回溯上限由调用方传入的行情窗口决定（概览每周期 600 根），不额外拉历史。
- 跨周期平铺不合并；距离统一以 5m as-of 收盘价为参考价，按 |distance_pct| 升序。

纯函数：不 import FastAPI，不做 IO。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.zigzag import PivotKind, ZigzagPivot
from .snapshot import SnapshotInputs, bar_times

KEY_LEVELS_VERSION = "key-levels-v1"
REFERENCE_INTERVAL = "5m"

_CLOSE = "close"


class KeyLevelKind(StrEnum):
    """关键位当前角色；潜在* 表示折点已被收盘突破后的角色翻转。"""

    SUPPORT = "support"
    RESISTANCE = "resistance"
    POTENTIAL_SUPPORT = "potential_support"
    POTENTIAL_RESISTANCE = "potential_resistance"


class KeyLevelSource(StrEnum):
    """关键位来源。"""

    PIVOT = "pivot"
    ALPHA = "alpha"
    EMA = "ema"


class _LifecycleState(StrEnum):
    """折点关键位内部生命周期；INVALIDATED 为终态且不对外输出。"""

    ACTIVE = "active"
    FLIPPED = "flipped"
    INVALIDATED = "invalidated"


@dataclass(frozen=True, slots=True)
class KeyLevelFact:
    """单周期关键位事实；时间均为 UTC 秒。"""

    price: float
    kind: KeyLevelKind
    source: KeyLevelSource
    formed_time: int | None
    break_time: int | None


@dataclass(frozen=True, slots=True)
class KeyLevelFrame:
    """聚合输入：一个周期的关键位事实与距离所需字段。"""

    interval: str
    last_price: float
    atr: float | None
    facts: tuple[KeyLevelFact, ...]


@dataclass(frozen=True, slots=True)
class KeyLevelRow:
    """跨周期平铺表的一行；距离以 reference_price 为基准，带符号。"""

    price: float
    interval: str
    kind: KeyLevelKind
    source: KeyLevelSource
    distance_atr: float | None
    distance_pct: float | None
    formed_time: int | None
    break_time: int | None


@dataclass(frozen=True, slots=True)
class KeyLevelTable:
    """跨周期关键位表；5m 行不可用时 reference_price 与全部距离为 None。"""

    reference_price: float | None
    rows: tuple[KeyLevelRow, ...]


def build_key_level_facts(
    inputs: SnapshotInputs,
    *,
    as_of_index: int,
) -> tuple[KeyLevelFact, ...]:
    """从已按 as-of 截断的 ``SnapshotInputs`` 生成单周期关键位事实。

    Raises
    ------
    ValueError
        ``as_of_index`` 越界、数组长度与行情不一致、缺少 ``close`` 或收盘价非有限。
    """
    bars = inputs.bars
    n = len(bars)
    if n == 0:
        raise ValueError("行情为空")
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")
    if _CLOSE not in bars.columns:
        raise ValueError(f"行情缺少 {_CLOSE} 列")

    close = bars[_CLOSE].to_numpy(dtype=np.float64)
    atr = np.asarray(inputs.atr, dtype=np.float64)
    ema = np.asarray(inputs.ema, dtype=np.float64)
    alpha = np.asarray(inputs.alpha_value, dtype=np.float64)
    for name, values in (("atr", atr), ("ema", ema), ("alpha_value", alpha)):
        if values.ndim != 1 or values.shape[0] != n:
            raise ValueError(f"{name} 长度必须与行情一致（{n}）")
    last_price = float(close[as_of_index])
    if not isfinite(last_price):
        raise ValueError(f"last_price 非有限：{last_price}")

    times = inputs.times if inputs.times is not None else bar_times(bars)
    as_of_time = _time_at(times, as_of_index)
    facts: list[KeyLevelFact] = []

    for pivot in inputs.pivots:
        confirm_index = _visible_confirm_index(pivot, as_of_index, n)
        if confirm_index is None:
            continue
        fact = _pivot_fact(
            pivot,
            confirm_index=confirm_index,
            close=close,
            times=times,
            as_of_index=as_of_index,
        )
        if fact is not None:
            facts.append(fact)

    alpha_at = float(alpha[as_of_index])
    if isfinite(alpha_at):
        facts.append(
            _dynamic_fact(
                price=alpha_at,
                last_price=last_price,
                source=KeyLevelSource.ALPHA,
                formed_time=as_of_time,
            )
        )
    ema_at = float(ema[as_of_index])
    if isfinite(ema_at):
        facts.append(
            _dynamic_fact(
                price=ema_at,
                last_price=last_price,
                source=KeyLevelSource.EMA,
                formed_time=as_of_time,
            )
        )

    facts.sort(key=_fact_sort_key)
    return tuple(facts)


def aggregate_key_levels(
    frames: Sequence[KeyLevelFrame],
    *,
    reference_interval: str = REFERENCE_INTERVAL,
) -> KeyLevelTable:
    """把各周期关键位平铺成一张表；参考价取 ``reference_interval`` 行的 as-of 收盘价。"""
    reference_price = _reference_price(frames, reference_interval)
    entries: list[tuple[int, KeyLevelRow]] = []
    for rank, frame in enumerate(frames):
        atr_value = frame.atr
        atr_ready = (
            atr_value is not None and isfinite(atr_value) and atr_value > 0.0
        )
        for fact in frame.facts:
            if reference_price is not None:
                distance_pct: float | None = (
                    fact.price - reference_price
                ) / reference_price
                distance_atr: float | None = (
                    (fact.price - reference_price) / atr_value
                    if atr_ready and atr_value is not None
                    else None
                )
            else:
                distance_pct = None
                distance_atr = None
            entries.append(
                (
                    rank,
                    KeyLevelRow(
                        price=fact.price,
                        interval=frame.interval,
                        kind=fact.kind,
                        source=fact.source,
                        distance_atr=distance_atr,
                        distance_pct=distance_pct,
                        formed_time=fact.formed_time,
                        break_time=fact.break_time,
                    ),
                )
            )
    entries.sort(key=_row_sort_key)
    return KeyLevelTable(
        reference_price=reference_price,
        rows=tuple(row for _, row in entries),
    )


def _visible_confirm_index(
    pivot: ZigzagPivot,
    as_of_index: int,
    n: int,
) -> int | None:
    if not 0 <= pivot.index < n:
        raise ValueError(f"pivot.index={pivot.index} 越界（行情长度 {n}）")
    confirm_index = pivot.confirm_index
    if not pivot.confirmed or confirm_index is None:
        return None
    if confirm_index < 0 or confirm_index > as_of_index or pivot.index > as_of_index:
        return None
    return confirm_index


def _pivot_fact(
    pivot: ZigzagPivot,
    *,
    confirm_index: int,
    close: NDArray[np.float64],
    times: NDArray[np.int64] | None,
    as_of_index: int,
) -> KeyLevelFact | None:
    price = float(pivot.price)
    formed_time = _pivot_time(pivot, times)
    is_high = pivot.kind is PivotKind.HIGH
    state = _LifecycleState.ACTIVE
    break_index: int | None = None
    for index in range(confirm_index, as_of_index + 1):
        value = float(close[index])
        if is_high:
            if state is _LifecycleState.ACTIVE:
                if value > price:
                    state = _LifecycleState.FLIPPED
                    break_index = index
            elif value <= price:
                state = _LifecycleState.INVALIDATED
                break
        else:
            if state is _LifecycleState.ACTIVE:
                if value < price:
                    state = _LifecycleState.FLIPPED
                    break_index = index
            elif value >= price:
                state = _LifecycleState.INVALIDATED
                break

    if state is _LifecycleState.INVALIDATED:
        return None
    if state is _LifecycleState.FLIPPED:
        kind = (
            KeyLevelKind.POTENTIAL_SUPPORT
            if is_high
            else KeyLevelKind.POTENTIAL_RESISTANCE
        )
        break_time = _time_at(times, break_index) if break_index is not None else None
    else:
        kind = KeyLevelKind.RESISTANCE if is_high else KeyLevelKind.SUPPORT
        break_time = None
    return KeyLevelFact(
        price=price,
        kind=kind,
        source=KeyLevelSource.PIVOT,
        formed_time=formed_time,
        break_time=break_time,
    )


def _dynamic_fact(
    *,
    price: float,
    last_price: float,
    source: KeyLevelSource,
    formed_time: int | None,
) -> KeyLevelFact:
    return KeyLevelFact(
        price=price,
        kind=(
            KeyLevelKind.SUPPORT
            if price <= last_price
            else KeyLevelKind.RESISTANCE
        ),
        source=source,
        formed_time=formed_time,
        break_time=None,
    )


def _reference_price(
    frames: Sequence[KeyLevelFrame],
    reference_interval: str,
) -> float | None:
    for frame in frames:
        if frame.interval != reference_interval:
            continue
        price = float(frame.last_price)
        return price if isfinite(price) and price > 0.0 else None
    return None


def _fact_sort_key(fact: KeyLevelFact) -> tuple[float, str, str, int]:
    formed = -1 if fact.formed_time is None else fact.formed_time
    return (fact.price, fact.source.value, fact.kind.value, formed)


def _row_sort_key(item: tuple[int, KeyLevelRow]) -> tuple[float, float, int, str, str, int]:
    rank, row = item
    distance_rank = (
        abs(row.distance_pct) if row.distance_pct is not None else float("inf")
    )
    formed = -1 if row.formed_time is None else row.formed_time
    return (
        distance_rank,
        row.price,
        rank,
        row.kind.value,
        row.source.value,
        formed,
    )


def _pivot_time(
    pivot: ZigzagPivot,
    times: NDArray[np.int64] | None,
) -> int | None:
    if pivot.datetime is not None:
        return _timestamp_seconds(pivot.datetime)
    return _time_at(times, pivot.index)


def _time_at(
    times: NDArray[np.int64] | None,
    index: int,
) -> int | None:
    if times is None or not 0 <= index < len(times):
        return None
    return int(times[index])


def _timestamp_seconds(value: object) -> int:
    timestamp = pd.Timestamp(cast(Any, value))
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    return int(timestamp.timestamp())
