"""L4.5a as-of 市场状态快照。

快照只描述 **事实**：结构、regime、关键位、形态状态与数据质量。它不产生 setup、
不计算收益、不判断能否交易。所有字段必须能由 ``as_of_index``（最后一根已收盘
K 线）及之前的数据算出。

设计约束见 `.memory/02-domain-model.md` 与 `.memory/03-coding-design.md`：

- ``build_snapshot`` 是纯函数，只读 ``<= as_of_index``。
- ``prepare_inputs`` 可以跑指标/形态，但过滤 confirmed / forming / patterns 的责任
  在 ``build_snapshot``，不信任调用方传入的“已经过滤好”的输入。
- ``snapshot_to_dict`` 是稳定序列化，不含 NaN；``snapshot_hash`` 对其规范化 JSON
  取 SHA-256。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from math import isfinite
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.atr import atr_series, ema_series
from ..core.patterns import (
    DEFAULT_PATTERN_SPEC,
    FormingReason,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    detect_patterns,
)
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from .labels import PivotLabel, pivot_label
from .range import (
    DEFAULT_RANGE_SPEC,
    RangeContext,
    RangeSpec,
    range_context,
)

_high = "high"
_low = "low"
_close = "close"
_volume = "volume"
_time = "time"
_datetime = "datetime"
_alpha_value = "alpha_value"


class VolBand(StrEnum):
    """ATR/close 在过去窗口中的分位。"""

    LOW = "low"
    MID = "mid"
    HIGH = "high"
    NA = "na"


class TrendSide(StrEnum):
    """收盘价相对 EMA 的位置。"""

    ABOVE = "above"
    BELOW = "below"
    NA = "na"


class StructureState(StrEnum):
    """已确认折点构成的结构状态。"""

    UPTREND = "uptrend"
    DOWNTREND = "downtrend"
    RANGE = "range"
    UNKNOWN = "unknown"


class LevelKind(StrEnum):
    """关键位在现价的上方或下方。"""

    SUPPORT = "support"
    RESISTANCE = "resistance"


class LevelSource(StrEnum):
    """关键位的来源。"""

    PIVOT = "pivot"
    ALPHA = "alpha"


@dataclass(frozen=True, slots=True)
class SnapshotSpec:
    """快照口径。

    Attributes
    ----------
    version : str
        快照契约版本；字段增删必须提升。
    pivot_lookback : int
        ``structure.pivots`` 保留的最近折点数。
    level_lookback : int
        计算支撑/阻力时考察的最近 confirmed 折点数。
    pattern_lookback : int
        保留的最近形态数。
    pattern_max_age_bars : int
        形态末点距 as_of 的最大年龄；更老的形态不进入当前快照。
    epsilon_atr : float
        同类折点判等容差，以 ATR 归一化。
    min_history_bars : int
        判定 warmup 完成所需的最少 K 线数。
    vol_window : int
        regime 波动率分位回溯窗口（根），不含当前根。
    vol_bands : tuple[float, float]
        vol 分位两档切分点。
    """

    version: str = "snapshot-v2"
    pivot_lookback: int = 6
    level_lookback: int = 4
    pattern_lookback: int = 4
    pattern_max_age_bars: int = 60
    epsilon_atr: float = 0.1
    min_history_bars: int = 20
    vol_window: int = 500
    vol_bands: tuple[float, float] = (1.0 / 3.0, 2.0 / 3.0)
    range_spec: RangeSpec = DEFAULT_RANGE_SPEC

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.pivot_lookback <= 0:
            raise ValueError("pivot_lookback 必须为正")
        if self.level_lookback <= 0:
            raise ValueError("level_lookback 必须为正")
        if self.pattern_lookback < 0:
            raise ValueError("pattern_lookback 不能为负")
        if self.pattern_max_age_bars < 0:
            raise ValueError("pattern_max_age_bars 不能为负")
        if self.epsilon_atr < 0.0:
            raise ValueError("epsilon_atr 不能为负")
        if self.min_history_bars < 0:
            raise ValueError("min_history_bars 不能为负")
        if self.vol_window <= 0:
            raise ValueError("vol_window 必须为正")
        low, high = self.vol_bands
        if not 0.0 <= low < high <= 1.0:
            raise ValueError("vol_bands 必须满足 0 <= low < high <= 1")


DEFAULT_SNAPSHOT_SPEC = SnapshotSpec()


@dataclass(frozen=True, slots=True)
class RegimeSnapshot:
    """波动率与趋势位置的 regime 事实。"""

    vol: VolBand
    trend: TrendSide
    atr_pct: float | None
    ema_distance_atr: float | None


@dataclass(frozen=True, slots=True)
class PivotFact:
    """一个 as-of 可见的折点事实。"""

    index: int
    time: int | None
    price: float
    kind: PivotKind
    confirmed: bool
    confirm_index: int | None
    label: PivotLabel
    amplitude_atr: float | None


@dataclass(frozen=True, slots=True)
class StructureSnapshot:
    """折点序列与结构状态。"""

    state: StructureState
    pivots: tuple[PivotFact, ...]
    last_confirmed: PivotFact | None
    forming: PivotFact | None
    last_high_label: PivotLabel | None
    last_low_label: PivotLabel | None
    range: RangeContext | None


@dataclass(frozen=True, slots=True)
class KeyLevel:
    """一个关键价位。"""

    price: float
    kind: LevelKind
    source: LevelSource
    index: int
    time: int | None
    distance_atr: float | None


@dataclass(frozen=True, slots=True)
class PatternFact:
    """一个 as-of 可见的形态状态。"""

    id: str
    kind: PatternKind
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None
    score: float
    start_index: int
    end_index: int
    confirmed_at_index: int | None


@dataclass(frozen=True, slots=True)
class DataQuality:
    """数据可用性，缺失时显式暴露。"""

    bars: int
    first_time: int | None
    last_time: int | None
    warmup_ok: bool
    atr_ready: bool
    ema_ready: bool


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """一次决策时点的完整市场事实。"""

    version: str
    symbol: str
    interval: str
    as_of_index: int
    as_of_time: int | None
    last_price: float
    alpha_value: float | None
    regime: RegimeSnapshot
    structure: StructureSnapshot
    levels: tuple[KeyLevel, ...]
    patterns: tuple[PatternFact, ...]
    quality: DataQuality


@dataclass(frozen=True, slots=True)
class SnapshotInputs:
    """快照的原始输入；数组与 ``bars`` 等长、同下标对齐。"""

    bars: DataFrame
    pivots: tuple[ZigzagPivot, ...]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]
    alpha_value: NDArray[np.float64]
    patterns: tuple[PatternMatch, ...]
    #: 每根 K 线的时间（UTC 秒），与 ``bars`` 等长；行情没有时间列时为 None。
    times: NDArray[np.int64] | None = None


def bar_times(bars: DataFrame) -> NDArray[np.int64] | None:
    """一次向量化取出整段行情的时间轴（UTC 秒）；没有 ``time`` / ``datetime`` 列时为 None。

    逐帧构建快照时每个可见折点都要取时间，逐个 ``iloc`` 会占掉九成耗时；
    调用方（``prepare_inputs``）只算一次，之后按下标取值。
    """
    if _time in bars.columns:
        return bars[_time].to_numpy(dtype=np.int64)
    if _datetime in bars.columns:
        stamps = pd.to_datetime(bars[_datetime])
        if stamps.dt.tz is None:
            stamps = stamps.dt.tz_localize("UTC")
        return stamps.dt.as_unit("ns").to_numpy(dtype=np.int64) // 1_000_000_000
    return None


def prepare_inputs(
    df: DataFrame,
    *,
    settled_index: int,
    atr_multiple: float = 1.0,
    period: int = 8,
    ema_period: int = 200,
    pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score,
) -> SnapshotInputs:
    """从 OHLCV 计算指标、折点与形态，组装成快照输入。

    Parameters
    ----------
    df : DataFrame
        必须包含 ``high, low, close, volume``；可选 ``datetime``。
    settled_index : int
        最后一根已收盘 K 线的下标，必须落在 ``[0, len(df))``。
    atr_multiple, period : optional
        透传给 AlphaTrend；``period`` 同时作为 ATR 周期。
    ema_period : int, optional
        EMA 周期，默认 200。

    Raises
    ------
    ValueError
        ``settled_index`` 越界、缺少行情列或指标输入非法。
    """
    n = len(df)
    if not 0 <= settled_index < n:
        raise ValueError(f"settled_index={settled_index} 越界（行情长度 {n}）")
    for column in (_high, _low, _close, _volume):
        if column not in df.columns:
            raise ValueError(f"行情缺少 {column} 列")

    result = zigzag_indicator(df, atr_multiple=atr_multiple, period=period)
    enriched = result.df
    high = _column(enriched, _high)
    low = _column(enriched, _low)
    close = _column(enriched, _close)
    atr = atr_series(high, low, close, period=period)
    ema = ema_series(close, period=ema_period)
    alpha = _column(enriched, _alpha_value)
    patterns = tuple(
        detect_patterns(
            result.pivots,
            atr,
            close,
            settled_index=settled_index,
            spec=replace(DEFAULT_PATTERN_SPEC, min_score=pattern_min_score),
        )
    )

    return SnapshotInputs(
        bars=enriched,
        pivots=tuple(result.pivots),
        atr=atr,
        ema=ema,
        alpha_value=alpha,
        patterns=patterns,
        times=bar_times(enriched),
    )


def build_snapshot(
    inputs: SnapshotInputs,
    *,
    symbol: str,
    interval: str,
    as_of_index: int,
    spec: SnapshotSpec = DEFAULT_SNAPSHOT_SPEC,
) -> MarketSnapshot:
    """由预计算输入构造 as-of 快照。

    所有可见性判断都在本函数内完成：折点必须 confirmed 且 ``confirm_index <= as_of_index``；
    形态必须 confirmed、``confirmed_at_index <= as_of_index`` 且不早于
    ``pattern_max_age_bars``。

    Raises
    ------
    ValueError
        ``as_of_index`` 越界、数组长度不一致、折点下标越界、缺少 ``close`` 或收盘价非有限。
    """
    bars = inputs.bars
    n = len(bars)
    if n == 0:
        raise ValueError("行情为空")
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")

    atr = np.asarray(inputs.atr, dtype=np.float64)
    ema = np.asarray(inputs.ema, dtype=np.float64)
    alpha = np.asarray(inputs.alpha_value, dtype=np.float64)
    for name, values in (("atr", atr), ("ema", ema), ("alpha_value", alpha)):
        if values.ndim != 1 or values.shape[0] != n:
            raise ValueError(f"{name} 长度必须与行情一致（{n}）")

    close = _column(bars, _close)
    last_price = float(close[as_of_index])
    if not isfinite(last_price):
        raise ValueError(f"last_price 非有限：{last_price}")

    times = inputs.times if inputs.times is not None else bar_times(bars)
    as_of_time = _bar_time(times, as_of_index)
    atr_at = float(atr[as_of_index])
    atr_ready = bool(isfinite(atr_at) and atr_at > 0.0)
    ema_at = float(ema[as_of_index])
    ema_ready = bool(isfinite(ema_at))

    atr_pct = atr_at / last_price if atr_ready and last_price > 0.0 else None
    ema_distance = (
        (last_price - ema_at) / atr_at
        if atr_ready and ema_ready
        else None
    )
    trend = TrendSide.NA
    if ema_ready:
        trend = TrendSide.ABOVE if last_price > ema_at else TrendSide.BELOW
    regime = RegimeSnapshot(
        vol=_vol_band(close, atr, as_of_index, spec, atr_ready),
        trend=trend,
        atr_pct=atr_pct,
        ema_distance_atr=ema_distance,
    )

    alpha_at = float(alpha[as_of_index])
    alpha_value = alpha_at if isfinite(alpha_at) else None

    facts = pivot_facts_at(
        inputs.pivots,
        bars,
        atr,
        as_of_index=as_of_index,
        epsilon_atr=spec.epsilon_atr,
        times=times,
    )
    structure = _structure_snapshot(
        facts,
        spec,
        atr_at=atr_at,
        close=last_price,
    )
    levels = _levels(
        facts,
        last_price,
        atr_at,
        atr_ready,
        alpha_value,
        as_of_index,
        as_of_time,
        level_lookback=spec.level_lookback,
    )
    patterns = _pattern_facts(inputs.patterns, as_of_index, spec)

    quality = DataQuality(
        bars=as_of_index + 1,
        first_time=_bar_time(times, 0),
        last_time=as_of_time,
        warmup_ok=as_of_index + 1 >= spec.min_history_bars,
        atr_ready=atr_ready,
        ema_ready=ema_ready,
    )

    return MarketSnapshot(
        version=spec.version,
        symbol=symbol,
        interval=interval,
        as_of_index=as_of_index,
        as_of_time=as_of_time,
        last_price=last_price,
        alpha_value=alpha_value,
        regime=regime,
        structure=structure,
        levels=levels,
        patterns=patterns,
        quality=quality,
    )


def snapshot_from_frame(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    as_of_index: int | None = None,
    atr_multiple: float = 1.0,
    period: int = 8,
    ema_period: int = 200,
    pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score,
    spec: SnapshotSpec = DEFAULT_SNAPSHOT_SPEC,
) -> MarketSnapshot:
    """从行情直接生成快照。

    ``as_of_index`` 缺省为倒数第二根（最后一根通常未收盘）；显式传入时按该下标
    截断行情，保证指标与形态只看得到 ``<= as_of_index`` 的数据。
    """
    n = len(df)
    if n == 0:
        raise ValueError("行情为空")
    if as_of_index is None:
        as_of_index = max(n - 2, 0)
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")

    frame = df.iloc[: as_of_index + 1]
    inputs = prepare_inputs(
        frame,
        settled_index=as_of_index,
        atr_multiple=atr_multiple,
        period=period,
        ema_period=ema_period,
        pattern_min_score=pattern_min_score,
    )
    return build_snapshot(
        inputs,
        symbol=symbol,
        interval=interval,
        as_of_index=as_of_index,
        spec=spec,
    )


def snapshot_to_dict(snapshot: MarketSnapshot) -> dict[str, object]:
    """稳定序列化；枚举转字符串、缺失值转 None，不含 NaN。"""
    return {
        "version": snapshot.version,
        "symbol": snapshot.symbol,
        "interval": snapshot.interval,
        "as_of_index": snapshot.as_of_index,
        "as_of_time": snapshot.as_of_time,
        "last_price": snapshot.last_price,
        "alpha_value": snapshot.alpha_value,
        "regime": {
            "vol": snapshot.regime.vol.value,
            "trend": snapshot.regime.trend.value,
            "atr_pct": snapshot.regime.atr_pct,
            "ema_distance_atr": snapshot.regime.ema_distance_atr,
        },
        "structure": {
            "state": snapshot.structure.state.value,
            "pivots": [_pivot_fact_dict(fact) for fact in snapshot.structure.pivots],
            "last_confirmed": (
                None
                if snapshot.structure.last_confirmed is None
                else _pivot_fact_dict(snapshot.structure.last_confirmed)
            ),
            "forming": (
                None
                if snapshot.structure.forming is None
                else _pivot_fact_dict(snapshot.structure.forming)
            ),
            "last_high_label": (
                None
                if snapshot.structure.last_high_label is None
                else snapshot.structure.last_high_label.value
            ),
            "last_low_label": (
                None
                if snapshot.structure.last_low_label is None
                else snapshot.structure.last_low_label.value
            ),
            "range": (
                None
                if snapshot.structure.range is None
                else _range_context_dict(snapshot.structure.range)
            ),
        },
        "levels": [_level_dict(level) for level in snapshot.levels],
        "patterns": [_pattern_fact_dict(pattern) for pattern in snapshot.patterns],
        "quality": {
            "bars": snapshot.quality.bars,
            "first_time": snapshot.quality.first_time,
            "last_time": snapshot.quality.last_time,
            "warmup_ok": snapshot.quality.warmup_ok,
            "atr_ready": snapshot.quality.atr_ready,
            "ema_ready": snapshot.quality.ema_ready,
        },
    }


def snapshot_hash(snapshot: MarketSnapshot) -> str:
    """对规范化 JSON 取 SHA-256，作为快照身份。"""
    payload = json.dumps(
        snapshot_to_dict(snapshot),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def pivot_facts_at(
    pivots: Sequence[ZigzagPivot],
    bars: DataFrame,
    atr: NDArray[np.float64],
    *,
    as_of_index: int,
    epsilon_atr: float,
    times: NDArray[np.int64] | None = None,
) -> tuple[PivotFact, ...]:
    """``times`` 是 ``bar_times(bars)`` 的结果；省略时现算一次（调用方逐帧取值时应传入）。"""
    n = len(bars)
    for pivot in pivots:
        if not 0 <= pivot.index < n:
            raise ValueError(
                f"pivot.index={pivot.index} 越界（行情长度 {n}）"
            )

    # P0 只收 confirmed 折点：未确认折点的价格是“整段极值”，可能被未来 K 线改写，
    # 不是 as-of 事实。等后续能按 as_of 因果重算当前段时再启用 forming。
    visible = sorted(
        (
            pivot
            for pivot in pivots
            if pivot.index <= as_of_index
            and pivot.confirmed
            and pivot.confirm_index is not None
            and pivot.confirm_index <= as_of_index
        ),
        key=lambda pivot: pivot.index,
    )
    if not visible:
        return ()

    facts: list[PivotFact] = []
    last_by_kind: dict[PivotKind, PivotFact] = {}
    for k, pivot in enumerate(visible):
        amplitude = None
        if k > 0:
            amplitude = _amplitude_atr(
                pivot.price,
                visible[k - 1].price,
                float(atr[pivot.index]),
            )
        previous = last_by_kind.get(pivot.kind)
        label = PivotLabel.NA
        if previous is not None:
            label = pivot_label(
                pivot.price,
                previous.price,
                float(atr[pivot.index]),
                "high" if pivot.kind is PivotKind.HIGH else "low",
                epsilon_atr,
            )
        fact = PivotFact(
            index=pivot.index,
            time=_pivot_time(pivot, times if times is not None else bar_times(bars)),
            price=pivot.price,
            kind=pivot.kind,
            confirmed=True,
            confirm_index=pivot.confirm_index,
            label=label,
            amplitude_atr=amplitude,
        )
        facts.append(fact)
        last_by_kind[pivot.kind] = fact

    return tuple(facts)


def _structure_snapshot(
    facts: tuple[PivotFact, ...],
    spec: SnapshotSpec,
    *,
    atr_at: float,
    close: float,
) -> StructureSnapshot:
    if not facts:
        return StructureSnapshot(
            state=StructureState.UNKNOWN,
            pivots=(),
            last_confirmed=None,
            forming=None,
            last_high_label=None,
            last_low_label=None,
            range=None,
        )

    last_confirmed = facts[-1]
    last_high = next(
        (
            fact
            for fact in reversed(facts)
            if fact.confirmed and fact.kind is PivotKind.HIGH
        ),
        None,
    )
    last_low = next(
        (
            fact
            for fact in reversed(facts)
            if fact.confirmed and fact.kind is PivotKind.LOW
        ),
        None,
    )
    last_high_label = None if last_high is None else last_high.label
    last_low_label = None if last_low is None else last_low.label
    state = structure_state_from_facts(facts)
    range_ctx = None
    if state is StructureState.RANGE:
        range_ctx = range_context(facts, atr_at, close, spec.range_spec)

    return StructureSnapshot(
        state=state,
        pivots=facts[-spec.pivot_lookback :],
        last_confirmed=last_confirmed,
        forming=None,
        last_high_label=last_high_label,
        last_low_label=last_low_label,
        range=range_ctx,
    )


def structure_state_from_facts(
    facts: Sequence[PivotFact],
) -> StructureState:
    """由 as-of 折点事实判定结构状态；样本不足时返回 ``unknown``。"""
    last_high = next(
        (
            fact
            for fact in reversed(facts)
            if fact.confirmed and fact.kind is PivotKind.HIGH
        ),
        None,
    )
    last_low = next(
        (
            fact
            for fact in reversed(facts)
            if fact.confirmed and fact.kind is PivotKind.LOW
        ),
        None,
    )
    return _structure_state(
        None if last_high is None else last_high.label,
        None if last_low is None else last_low.label,
    )


def structure_state_series(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    *,
    epsilon_atr: float = 0.1,
) -> tuple[StructureState, ...]:
    """逐 bar 的结构状态；只使用 `confirm_index <= i` 的已确认折点。

    与 `build_snapshot` 的标签口径一致，供评估层在长序列上做因果上下文，
    不参与快照序列化，也不改变 `snapshot-v2` 契约。
    """
    atr_arr = np.asarray(atr, dtype=np.float64)
    n = len(df)
    if atr_arr.shape[0] != n:
        raise ValueError("atr 长度与行情不一致")

    labels: list[tuple[int, PivotLabel, PivotKind]] = []
    last_high: float | None = None
    last_low: float | None = None
    for pivot in pivots:
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            continue
        if not 0 <= confirm_index < n:
            raise ValueError(f"confirm_index={confirm_index} 越界")
        atr_value = float(atr_arr[confirm_index])
        if pivot.kind is PivotKind.HIGH:
            previous = last_high
            last_high = pivot.price
        else:
            previous = last_low
            last_low = pivot.price
        label = (
            PivotLabel.NA
            if previous is None
            else pivot_label(
                pivot.price,
                previous,
                atr_value,
                "high" if pivot.kind is PivotKind.HIGH else "low",
                epsilon_atr,
            )
        )
        labels.append((confirm_index, label, pivot.kind))

    states: list[StructureState] = []
    high_label: PivotLabel | None = None
    low_label: PivotLabel | None = None
    cursor = 0
    for i in range(n):
        while cursor < len(labels) and labels[cursor][0] == i:
            _, label, kind = labels[cursor]
            cursor += 1
            if kind is PivotKind.HIGH:
                high_label = label
            else:
                low_label = label
        states.append(_structure_state(high_label, low_label))
    return tuple(states)


def _structure_state(
    high_label: PivotLabel | None,
    low_label: PivotLabel | None,
) -> StructureState:
    if (
        high_label is None
        or low_label is None
        or high_label is PivotLabel.NA
        or low_label is PivotLabel.NA
    ):
        return StructureState.UNKNOWN
    if high_label is PivotLabel.HH and low_label is PivotLabel.HL:
        return StructureState.UPTREND
    if high_label is PivotLabel.LH and low_label is PivotLabel.LL:
        return StructureState.DOWNTREND
    return StructureState.RANGE


def _levels(
    facts: tuple[PivotFact, ...],
    last_price: float,
    atr_at: float,
    atr_ready: bool,
    alpha_value: float | None,
    as_of_index: int,
    as_of_time: int | None,
    *,
    level_lookback: int = DEFAULT_SNAPSHOT_SPEC.level_lookback,
) -> tuple[KeyLevel, ...]:
    confirmed = [fact for fact in facts if fact.confirmed]
    candidates = confirmed[-level_lookback:]

    supports = [
        fact
        for fact in candidates
        if fact.kind is PivotKind.LOW and fact.price <= last_price
    ]
    resistances = [
        fact
        for fact in candidates
        if fact.kind is PivotKind.HIGH and fact.price >= last_price
    ]

    levels: list[KeyLevel] = []
    if supports:
        support = max(supports, key=lambda fact: fact.price)
        levels.append(_pivot_level(support, LevelKind.SUPPORT, last_price, atr_at, atr_ready))
    if resistances:
        resistance = min(resistances, key=lambda fact: fact.price)
        levels.append(
            _pivot_level(
                resistance,
                LevelKind.RESISTANCE,
                last_price,
                atr_at,
                atr_ready,
            )
        )
    if alpha_value is not None:
        kind = (
            LevelKind.SUPPORT
            if alpha_value <= last_price
            else LevelKind.RESISTANCE
        )
        levels.append(
            KeyLevel(
                price=alpha_value,
                kind=kind,
                source=LevelSource.ALPHA,
                index=as_of_index,
                time=as_of_time,
                distance_atr=(
                    (alpha_value - last_price) / atr_at if atr_ready else None
                ),
            )
        )

    return tuple(
        sorted(
            levels,
            key=lambda level: (
                abs(level.distance_atr) if level.distance_atr is not None else float("inf"),
                -level.price,
            ),
        )
    )


def _pivot_level(
    fact: PivotFact,
    kind: LevelKind,
    last_price: float,
    atr_at: float,
    atr_ready: bool,
) -> KeyLevel:
    return KeyLevel(
        price=fact.price,
        kind=kind,
        source=LevelSource.PIVOT,
        index=fact.index,
        time=fact.time,
        distance_atr=(fact.price - last_price) / atr_at if atr_ready else None,
    )


def _pattern_facts(
    patterns: Sequence[PatternMatch],
    as_of_index: int,
    spec: SnapshotSpec,
) -> tuple[PatternFact, ...]:
    if spec.pattern_lookback == 0:
        return ()
    visible = [
        pattern
        for pattern in patterns
        if _pattern_visible(
            pattern,
            as_of_index,
            spec.pattern_max_age_bars,
        )
    ]
    visible.sort(key=lambda pattern: (pattern.end_index, pattern.id))
    return tuple(
        PatternFact(
            id=pattern.id,
            kind=pattern.kind,
            direction=pattern.direction,
            status=pattern.status,
            forming_reason=pattern.forming_reason,
            score=pattern.score,
            start_index=pattern.start_index,
            end_index=pattern.end_index,
            confirmed_at_index=pattern.confirmed_at_index,
        )
        for pattern in visible[-spec.pattern_lookback :]
    )


def _pattern_visible(
    pattern: PatternMatch,
    as_of_index: int,
    max_age_bars: int,
) -> bool:
    if pattern.end_index > as_of_index or pattern.start_index > as_of_index:
        return False
    if pattern.end_index < as_of_index - max_age_bars:
        return False
    if pattern.status is not PatternStatus.CONFIRMED:
        return False
    return (
        pattern.confirmed_at_index is not None
        and pattern.confirmed_at_index <= as_of_index
    )


def _vol_band(
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    as_of_index: int,
    spec: SnapshotSpec,
    atr_ready: bool,
) -> VolBand:
    if not atr_ready or close[as_of_index] <= 0.0:
        return VolBand.NA
    current = atr[as_of_index] / close[as_of_index]
    start = max(0, as_of_index - spec.vol_window)
    with np.errstate(divide="ignore", invalid="ignore"):
        history = atr[start:as_of_index] / close[start:as_of_index]
    history = history[np.isfinite(history)]
    if history.size == 0:
        return VolBand.NA
    rank = float(np.count_nonzero(history < current)) / float(history.size)
    low_band, high_band = spec.vol_bands
    if rank < low_band:
        return VolBand.LOW
    if rank < high_band:
        return VolBand.MID
    return VolBand.HIGH


def _amplitude_atr(price: float, previous_price: float, atr_value: float) -> float | None:
    if not isfinite(atr_value) or atr_value <= 0.0:
        return None
    return abs(price - previous_price) / atr_value


def _column(bars: DataFrame, name: str) -> NDArray[np.float64]:
    if name not in bars.columns:
        raise ValueError(f"行情缺少 {name} 列")
    return bars[name].to_numpy(dtype=np.float64)


def _bar_time(times: NDArray[np.int64] | None, index: int) -> int | None:
    return None if times is None else int(times[index])


def _pivot_time(pivot: ZigzagPivot, times: NDArray[np.int64] | None) -> int | None:
    if pivot.datetime is not None:
        return _timestamp_seconds(pivot.datetime)
    return _bar_time(times, pivot.index)


def _timestamp_seconds(value: object) -> int:
    timestamp = pd.Timestamp(cast(Any, value))
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    return int(timestamp.timestamp())


def _pivot_fact_dict(fact: PivotFact) -> dict[str, object]:
    return {
        "index": fact.index,
        "time": fact.time,
        "price": fact.price,
        "kind": "high" if fact.kind is PivotKind.HIGH else "low",
        "confirmed": fact.confirmed,
        "confirm_index": fact.confirm_index,
        "label": fact.label.value,
        "amplitude_atr": fact.amplitude_atr,
    }


def _range_context_dict(context: RangeContext) -> dict[str, object]:
    return {
        "shape": context.shape.value,
        "location": context.location.value,
        "high": context.high,
        "low": context.low,
        "width_atr": context.width_atr,
        "upper_touches": context.upper_touches,
        "lower_touches": context.lower_touches,
        "label_sequence": [label.value for label in context.label_sequence],
    }


def _level_dict(level: KeyLevel) -> dict[str, object]:
    return {
        "price": level.price,
        "kind": level.kind.value,
        "source": level.source.value,
        "index": level.index,
        "time": level.time,
        "distance_atr": level.distance_atr,
    }


def _pattern_fact_dict(pattern: PatternFact) -> dict[str, object]:
    return {
        "id": pattern.id,
        "kind": pattern.kind.value,
        "direction": pattern.direction.value,
        "status": pattern.status.value,
        "forming_reason": (
            None if pattern.forming_reason is None else pattern.forming_reason.value
        ),
        "score": pattern.score,
        "start_index": pattern.start_index,
        "end_index": pattern.end_index,
        "confirmed_at_index": pattern.confirmed_at_index,
    }
