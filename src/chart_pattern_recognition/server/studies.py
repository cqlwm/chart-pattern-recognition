"""图表 study 的纯组装层：同一窗口批量计算指标实例数据。

只做组装，不 import FastAPI：输入 OHLCV DataFrame 与 `StudySpec` 列表，输出按
`kind:period:atr_multiple` 去重的数据集。同参的 AlphaTrend / Zigzag / 趋势通道
共享一次 `zigzag_indicator` 计算；趋势通道的破线仍从窗口起点扫描全部 epoch，
最近 N 条只在输出层截断。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.chanlun import (
    CHANLUN_VERSION,
    Bi,
    ChanlunSignal,
    Divergence,
    Segment,
    TrendSpan,
    Zhongshu,
    chanlun_from_zigzag,
)
from ..analysis.labels import PivotLabel, pivot_label
from ..analysis.leg_chips import LEG_CHIP_VERSION, LegChip, build_leg_chips
from ..analysis.snapshot import DEFAULT_SNAPSHOT_SPEC
from ..analysis.structure_health import (
    DEFAULT_STRUCTURE_SPEC,
    Grade,
    structure_state,
)
from ..analysis.trend_channel import (
    TREND_CHANNEL_VERSION,
    ChannelBreak,
    ChannelLine,
    build_trend_channel,
    latest_channel_lines,
)
from ..core.atr import atr_series
from ..core.intervals import bar_open
from ..core.squeeze_momentum import SqueezeState, squeeze_momentum
from ..core.zigzag import PivotKind, ZigzagPivot, ZigzagResult, zigzag_indicator

__all__ = [
    "ALPHA_TREND_STUDY_VERSION",
    "CHANLUN_STUDY_VERSION",
    "DAILY_OHLC_STUDY_VERSION",
    "SQUEEZE_MOMENTUM_STUDY_VERSION",
    "STRUCTURE_HEALTH_STUDY_VERSION",
    "STUDY_MAX_CHANNEL_LINES",
    "TREND_CHANNEL_STUDY_VERSION",
    "ZIGZAG_STUDY_VERSION",
    "AlphaSample",
    "AlphaTrendStudy",
    "BuiltStudy",
    "ChanlunStudy",
    "DailyOhlcBar",
    "DailyOhlcStudy",
    "SqueezeMomentumSample",
    "SqueezeMomentumStudy",
    "SqueezeSpec",
    "StructureHealthStudy",
    "StructurePoint",
    "StudyKind",
    "StudyPivot",
    "StudySpec",
    "TrendChannelStudy",
    "ZigzagStudy",
    "build_study_datasets",
]

ALPHA_TREND_STUDY_VERSION = "alpha-trend-v1"
CHANLUN_STUDY_VERSION = CHANLUN_VERSION
DAILY_OHLC_STUDY_VERSION = "daily-ohlc-v1"
SQUEEZE_MOMENTUM_STUDY_VERSION = "squeeze-momentum-v1"
ZIGZAG_STUDY_VERSION = "zigzag-v1"
TREND_CHANNEL_STUDY_VERSION = TREND_CHANNEL_VERSION
STRUCTURE_HEALTH_STUDY_VERSION = DEFAULT_STRUCTURE_SPEC.version
STUDY_MAX_CHANNEL_LINES = 10


class StudyKind(StrEnum):
    """前端指标实例对应的 study 类型。"""

    ALPHA_TREND = "alpha_trend"
    ZIGZAG = "zigzag"
    TREND_CHANNEL = "trend_channel"
    STRUCTURE_HEALTH = "structure_health"
    CHANLUN = "chanlun"
    DAILY_OHLC = "daily_ohlc"
    SQUEEZE_MOMENTUM = "squeeze_momentum"


@dataclass(frozen=True, slots=True)
class SqueezeSpec:
    """`squeeze_momentum` 的指标参数；其余 kind 不使用。"""

    bb_length: int = 20
    bb_multiple: float = 1.5
    kc_length: int = 20
    kc_multiple: float = 1.5
    use_true_range: bool = True


@dataclass(frozen=True, slots=True)
class StudySpec:
    """一个指标实例的计算规格。"""

    kind: StudyKind
    period: int = 8
    atr_multiple: float = 1.0
    squeeze: SqueezeSpec = SqueezeSpec()

    @property
    def key(self) -> str:
        """稳定的 dataset key，前端必须用同一格式生成。"""
        if self.kind is StudyKind.SQUEEZE_MOMENTUM:
            params = self.squeeze
            return (
                f"{self.kind.value}:{params.bb_length}:"
                f"{params.bb_multiple:.6f}:{params.kc_length}:"
                f"{params.kc_multiple:.6f}:{int(params.use_true_range)}"
            )
        return f"{self.kind.value}:{self.period}:{self.atr_multiple:.6f}"


@dataclass(frozen=True, slots=True)
class AlphaSample:
    """AlphaTrend 曲线上的一个非 NaN 点。"""

    index: int
    value: float


@dataclass(frozen=True, slots=True)
class StudyPivot:
    """带结构标签的 zigzag 折点。"""

    index: int
    price: float
    kind: PivotKind
    confirmed: bool
    label: PivotLabel


@dataclass(frozen=True, slots=True)
class AlphaTrendStudy:
    """AlphaTrend 实例的数据集。"""

    version: str
    samples: tuple[AlphaSample, ...]


@dataclass(frozen=True, slots=True)
class ZigzagStudy:
    """Zigzag 实例的数据集。"""

    version: str
    pivots: tuple[StudyPivot, ...]


@dataclass(frozen=True, slots=True)
class StructurePoint:
    """一根 K 线上的结构健康度；PENDING 时 ratio/amplitude 为 None。"""

    index: int
    grade: Grade
    side: int
    ratio: float | None
    amplitude_atr: float | None


@dataclass(frozen=True, slots=True)
class StructureHealthStudy:
    """结构健康度实例的数据集：逐根一个点。"""

    version: str
    points: tuple[StructurePoint, ...]


@dataclass(frozen=True, slots=True)
class TrendChannelStudy:
    """趋势通道实例的数据集：自己的骨架、最近 N 条线、全部破线与逐笔筹码。"""

    version: str
    leg_chip_version: str
    alpha: tuple[AlphaSample, ...]
    pivots: tuple[StudyPivot, ...]
    lines: tuple[ChannelLine, ...]
    breaks: tuple[ChannelBreak, ...]
    leg_chips: tuple[LegChip, ...]


@dataclass(frozen=True, slots=True)
class ChanlunStudy:
    """缠论结构实例的数据集：直接持有领域对象，DTO 层负责映射时间。"""

    version: str
    bis: tuple[Bi, ...]
    segments: tuple[Segment, ...]
    zhongshus: tuple[Zhongshu, ...]
    trends: tuple[TrendSpan, ...]
    divergences: tuple[Divergence, ...]
    signals: tuple[ChanlunSignal, ...]


@dataclass(frozen=True, slots=True)
class DailyOhlcBar:
    """一根 UTC 自然日的日线 OHLC；time 为当日 00:00 UTC。"""

    time: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True, slots=True)
class DailyOhlcStudy:
    """日内日线 OHLC 价位实例的数据集：只含与图表窗口相交的 UTC 自然日。"""

    version: str
    bars: tuple[DailyOhlcBar, ...]


@dataclass(frozen=True, slots=True)
class SqueezeMomentumSample:
    """动量有效段内的一根 K 线：线性回归值与挤压三态。"""

    index: int
    momentum: float
    state: SqueezeState


@dataclass(frozen=True, slots=True)
class SqueezeMomentumStudy:
    """挤压动量实例的数据集：只含动量已脱离 warmup 的样本。"""

    version: str
    samples: tuple[SqueezeMomentumSample, ...]


StudyDataset = (
    AlphaTrendStudy
    | ZigzagStudy
    | TrendChannelStudy
    | StructureHealthStudy
    | ChanlunStudy
    | DailyOhlcStudy
    | SqueezeMomentumStudy
)


@dataclass(frozen=True, slots=True)
class BuiltStudy:
    """一个已计算的数据集及其规格。"""

    key: str
    spec: StudySpec
    dataset: StudyDataset


def build_study_datasets(
    df: DataFrame,
    specs: Sequence[StudySpec],
    *,
    max_channel_lines: int = STUDY_MAX_CHANNEL_LINES,
    daily_frame: DataFrame | None = None,
) -> tuple[BuiltStudy, ...]:
    """按 specs 计算数据集；同参 zigzag 只算一次，重复 key 只保留首次。

    Parameters
    ----------
    df : DataFrame
        与图表同一窗口的 OHLCV；必须含 `high/low/close/volume`。
    specs : Sequence[StudySpec]
        计算规格；重复 `spec.key` 会被静默去重。
    max_channel_lines : int, optional
        趋势通道每个角色最多返回的最近线数，只影响输出，不影响破线。
    daily_frame : DataFrame | None, optional
        1d OHLC 帧，供 `daily_ohlc` 裁剪出与窗口相交的 UTC 自然日；
        非日内周期不需要日线数据时传 None，数据集为空 bars。

    Raises
    ------
    ValueError
        窗口少于 2 根、period/atr_multiple 非法、或 max_channel_lines 非正。
    """
    if max_channel_lines < 1:
        raise ValueError("max_channel_lines 必须 >= 1")
    if len(df) < 2:
        raise ValueError("study 至少需要 2 根 K 线")

    unique: list[StudySpec] = []
    seen: set[str] = set()
    for spec in specs:
        _validate_spec(spec)
        if spec.key not in seen:
            seen.add(spec.key)
            unique.append(spec)

    zigzag_cache: dict[tuple[int, float], ZigzagResult] = {}
    built: list[BuiltStudy] = []
    for spec in unique:
        if spec.kind is StudyKind.DAILY_OHLC:
            built.append(
                BuiltStudy(
                    key=spec.key,
                    spec=spec,
                    dataset=_daily_ohlc_study(df, daily_frame),
                )
            )
            continue
        if spec.kind is StudyKind.SQUEEZE_MOMENTUM:
            built.append(
                BuiltStudy(
                    key=spec.key,
                    spec=spec,
                    dataset=_squeeze_momentum_study(df, spec.squeeze),
                )
            )
            continue

        cache_key = (spec.period, spec.atr_multiple)
        result = zigzag_cache.get(cache_key)
        if result is None:
            result = zigzag_indicator(
                df,
                period=spec.period,
                atr_multiple=spec.atr_multiple,
            )
            zigzag_cache[cache_key] = result

        if spec.kind is StudyKind.ALPHA_TREND:
            dataset: StudyDataset = AlphaTrendStudy(
                version=ALPHA_TREND_STUDY_VERSION,
                samples=_alpha_samples(result.df),
            )
        elif spec.kind is StudyKind.ZIGZAG:
            dataset = ZigzagStudy(
                version=ZIGZAG_STUDY_VERSION,
                pivots=_study_pivots(result.pivots, spec=spec, df=df),
            )
        elif spec.kind is StudyKind.CHANLUN:
            dataset = _chanlun_study(result, df)
        elif spec.kind is StudyKind.STRUCTURE_HEALTH:
            dataset = _structure_health_study(result, df, spec=spec)
        else:
            dataset = _trend_channel_study(
                result,
                df,
                spec=spec,
                max_channel_lines=max_channel_lines,
            )
        built.append(BuiltStudy(key=spec.key, spec=spec, dataset=dataset))
    return tuple(built)


def _daily_ohlc_study(
    df: DataFrame,
    daily_frame: DataFrame | None,
) -> DailyOhlcStudy:
    """裁剪出与日内窗口首尾自然日相交的日线 OHLC。"""
    if daily_frame is None or daily_frame.empty:
        return DailyOhlcStudy(version=DAILY_OHLC_STUDY_VERSION, bars=())

    first_day = bar_open("1d", int(df["time"].iloc[0]))
    last_day = bar_open("1d", int(df["time"].iloc[-1]))
    times = daily_frame["time"].to_numpy(dtype=np.int64)
    selected = np.flatnonzero((times >= first_day) & (times <= last_day))
    order = selected[np.argsort(times[selected], kind="stable")]
    bars = tuple(
        DailyOhlcBar(
            time=int(time),
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
        )
        for time, open_, high, low, close in zip(
            daily_frame["time"].to_numpy(dtype=np.int64)[order],
            daily_frame["open"].to_numpy(dtype=np.float64)[order],
            daily_frame["high"].to_numpy(dtype=np.float64)[order],
            daily_frame["low"].to_numpy(dtype=np.float64)[order],
            daily_frame["close"].to_numpy(dtype=np.float64)[order],
            strict=True,
        )
    )
    return DailyOhlcStudy(version=DAILY_OHLC_STUDY_VERSION, bars=bars)


def _squeeze_momentum_study(
    df: DataFrame,
    params: SqueezeSpec,
) -> SqueezeMomentumStudy:
    """逐根挤压动量；只保留动量已脱离 warmup 且有限的样本。"""
    result = squeeze_momentum(
        df["high"],
        df["low"],
        df["close"],
        bb_length=params.bb_length,
        bb_mult=params.bb_multiple,
        kc_length=params.kc_length,
        kc_mult=params.kc_multiple,
        use_true_range=params.use_true_range,
    )
    samples = tuple(
        SqueezeMomentumSample(
            index=index,
            momentum=float(momentum),
            state=SqueezeState(int(state)),
        )
        for index, (momentum, state) in enumerate(
            zip(result.momentum, result.state, strict=True)
        )
        if isfinite(float(momentum))
    )
    return SqueezeMomentumStudy(
        version=SQUEEZE_MOMENTUM_STUDY_VERSION,
        samples=samples,
    )


def _trend_channel_study(
    result: ZigzagResult,
    df: DataFrame,
    *,
    spec: StudySpec,
    max_channel_lines: int,
) -> TrendChannelStudy:
    settled_index = max(len(df) - 2, 0)
    channel = build_trend_channel(
        result.pivots,
        df["close"],
        alpha_trend=result.df["trend"],
        settled_index=settled_index,
    )
    return TrendChannelStudy(
        version=TREND_CHANNEL_STUDY_VERSION,
        leg_chip_version=LEG_CHIP_VERSION,
        alpha=_alpha_samples(result.df),
        pivots=_study_pivots(result.pivots, spec=spec, df=df),
        lines=latest_channel_lines(
            channel.lines,
            per_role=max_channel_lines,
        ),
        breaks=channel.breaks,
        leg_chips=build_leg_chips(
            result.pivots,
            df["high"],
            df["low"],
            df["close"],
            df["volume"],
        ),
    )


def _chanlun_study(result: ZigzagResult, df: DataFrame) -> ChanlunStudy:
    analysis = chanlun_from_zigzag(result, df)
    return ChanlunStudy(
        version=analysis.version,
        bis=analysis.bis,
        segments=analysis.segments,
        zhongshus=analysis.zhongshus,
        trends=analysis.trends,
        divergences=analysis.divergences,
        signals=analysis.signals,
    )


def _structure_health_study(
    result: ZigzagResult,
    df: DataFrame,
    *,
    spec: StudySpec,
) -> StructureHealthStudy:
    """逐根判定：只用已确认折点构成 base 笔，未确认折点不推进。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    atr = atr_series(df["high"], df["low"], df["close"], period=spec.period)
    pivots = list(result.pivots)
    points: list[StructurePoint] = []
    cursor = -1
    side = 0
    extreme = 0.0
    base_end = 0.0
    for index in range(len(df)):
        while cursor + 1 < len(pivots):
            candidate = pivots[cursor + 1]
            if candidate.index > index or not candidate.confirmed:
                break
            cursor += 1
            side = -1 if candidate.kind is PivotKind.LOW else 1
            base_end = candidate.price
            extreme = candidate.price
        if cursor < 1:
            points.append(
                StructurePoint(
                    index=index,
                    grade=Grade.PENDING,
                    side=0,
                    ratio=None,
                    amplitude_atr=None,
                )
            )
            continue
        if side == -1:
            extreme = max(extreme, float(high[index]))
        else:
            extreme = min(extreme, float(low[index]))
        scale = float(atr[index])
        if not isfinite(scale) or scale <= 0.0:
            points.append(
                StructurePoint(
                    index=index,
                    grade=Grade.INVALID,
                    side=side,
                    ratio=None,
                    amplitude_atr=None,
                )
            )
            continue
        state = structure_state(
            base_start=pivots[cursor - 1].price,
            base_end=base_end,
            live_extreme=extreme,
            atr=scale,
            side=side,
        )
        points.append(
            StructurePoint(
                index=index,
                grade=state.grade,
                side=state.side,
                ratio=state.ratio_live,
                amplitude_atr=state.amplitude_atr,
            )
        )
    return StructureHealthStudy(
        version=STRUCTURE_HEALTH_STUDY_VERSION,
        points=tuple(points),
    )


def _alpha_samples(df: DataFrame) -> tuple[AlphaSample, ...]:
    values = df["alpha_value"].to_numpy(dtype=np.float64)
    return tuple(
        AlphaSample(index=index, value=float(value))
        for index, value in enumerate(values)
        if isfinite(float(value))
    )


def _study_pivots(
    pivots: Sequence[ZigzagPivot],
    *,
    spec: StudySpec,
    df: DataFrame,
) -> tuple[StudyPivot, ...]:
    atr = atr_series(
        df["high"],
        df["low"],
        df["close"],
        period=spec.period,
    )
    return _label_pivots(pivots, atr=atr)


def _label_pivots(
    pivots: Sequence[ZigzagPivot],
    *,
    atr: NDArray[np.float64],
) -> tuple[StudyPivot, ...]:
    last_confirmed: dict[PivotKind, float] = {}
    labelled: list[StudyPivot] = []
    for pivot in pivots:
        label = PivotLabel.NA
        if pivot.confirmed:
            previous = last_confirmed.get(pivot.kind)
            if previous is not None:
                label = pivot_label(
                    pivot.price,
                    previous,
                    float(atr[pivot.index]),
                    "high" if pivot.kind is PivotKind.HIGH else "low",
                    DEFAULT_SNAPSHOT_SPEC.epsilon_atr,
                )
            last_confirmed[pivot.kind] = pivot.price
        labelled.append(
            StudyPivot(
                index=pivot.index,
                price=pivot.price,
                kind=pivot.kind,
                confirmed=pivot.confirmed,
                label=label,
            )
        )
    return tuple(labelled)


def _validate_spec(spec: StudySpec) -> None:
    if spec.period < 2:
        raise ValueError(f"period 必须 >= 2，实际 {spec.period}")
    if not isfinite(spec.atr_multiple) or spec.atr_multiple <= 0.0:
        raise ValueError(
            f"atr_multiple 必须为正的有限数，实际 {spec.atr_multiple}"
        )
    if spec.kind is StudyKind.SQUEEZE_MOMENTUM:
        params = spec.squeeze
        if params.bb_length < 2 or params.kc_length < 2:
            raise ValueError(
                "bb_length / kc_length 必须 >= 2，"
                f"实际 {params.bb_length} / {params.kc_length}"
            )
        for name, value in (
            ("bb_multiple", params.bb_multiple),
            ("kc_multiple", params.kc_multiple),
        ):
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} 必须为正的有限数，实际 {value}")
