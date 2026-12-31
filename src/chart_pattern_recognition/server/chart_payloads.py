"""图表 / 趋势 K 线 / 指标 study 的纯载荷组装（不依赖 FastAPI）。"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.chanlun.model import BiDirection
from ..analysis.dealing_range import dealing_range
from ..analysis.labels import PivotLabel, pivot_label
from ..analysis.leg_chips import LegChip
from ..analysis.liquidity import build_liquidity_pools, untapped_pools
from ..analysis.snapshot import DEFAULT_SNAPSHOT_SPEC
from ..analysis.structure_events import (
    detect_structure_events,
    structure_events_visible_at,
)
from ..analysis.swings import detect_swings
from ..analysis.trend_channel import ChannelBreak, ChannelLine
from ..analysis.trend_speed import (
    DEFAULT_TREND_SPEED_SPEC,
    TrendSpeed,
    trend_speed,
)
from ..core.atr import atr_series
from ..core.instruments import Instrument
from ..core.intervals import bars_between, next_open
from ..core.patterns import (
    DEFAULT_PATTERN_SPEC,
    PATTERN_NAMES,
    PatternMatch,
    detect_patterns,
)
from ..core.trend_bars import TrendBar, trend_bars_indicator
from ..core.zigzag import PivotKind, zigzag_indicator
from .chart_schemas import (
    AlphaPoint,
    AlphaTrendStudyDTO,
    Bar,
    ChanlunBiDTO,
    ChanlunDivergenceDTO,
    ChanlunSegmentDTO,
    ChanlunSignalDTO,
    ChanlunStudyDTO,
    ChanlunTrendDTO,
    ChanlunZhongshuDTO,
    ChartResponse,
    DailyOhlcBarDTO,
    DailyOhlcStudyDTO,
    LegChipBinDTO,
    LegChipPeakDTO,
    Pattern,
    PatternLine,
    PatternPoint,
    Pivot,
    SmcDealingRangeDTO,
    SmcDTO,
    SmcLiquidityPoolDTO,
    SmcStructureEventDTO,
    SqueezeMomentumPointDTO,
    SqueezeMomentumStudyDTO,
    StructureHealthPointDTO,
    StructureHealthStudyDTO,
    StudiesResponse,
    StudyChannelLineDTO,
    StudyDatasetDTO,
    StudyWindowDTO,
    TrendBarDTO,
    TrendBarsResponse,
    TrendChannelBreakDTO,
    TrendChannelLegChipDTO,
    TrendChannelStudyDTO,
    TrendSpeedDTO,
    TrendSpeedLineDTO,
    ZigzagStudyDTO,
)
from .studies import (
    AlphaTrendStudy,
    BuiltStudy,
    ChanlunStudy,
    DailyOhlcStudy,
    SqueezeMomentumStudy,
    StructureHealthStudy,
    StudyPivot,
    ZigzagStudy,
)

DEFAULT_ATR_PERIOD = 8
_SMC_CHART_VERSION = "smc-chart-v1"
_MAX_SMC_LIQUIDITY = 30


def build_trend_bars_response(
    df: DataFrame,
    instrument: Instrument,
    interval: str,
    *,
    atr_period: int = DEFAULT_ATR_PERIOD,
    atr_multiple: float = 1.0,
    stale: bool = False,
    last_bar_time: int | None = None,
    data_age_seconds: int | None = None,
    warning: str | None = None,
) -> TrendBarsResponse:
    """把 OHLCV DataFrame 聚合成趋势 K 线载荷。

    `time` 是 Binance K 线的开盘时间；段的起止时间都换算成收盘时间，
    因此相邻段严格首尾相接。`has_gap` 用真实时间跨度反推应有根数，
    用来标记原始行情缺口，不改变段的切分。
    """
    bars = trend_bars_indicator(
        df,
        period=atr_period,
        atr_multiple=atr_multiple,
    )
    times = df["time"].to_numpy(dtype=np.int64)
    payload = [_trend_bar_payload(bar, times, interval) for bar in bars]
    warmup_bars = bars[0].anchor_index if bars else len(times)

    return TrendBarsResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        atr_period=atr_period,
        atr_multiple=atr_multiple,
        generated_at=int(time.time()),
        warmup_bars=warmup_bars,
        bars=payload,
        stale=stale,
        last_bar_time=last_bar_time,
        data_age_seconds=data_age_seconds,
        warning=warning,
    )


def _trend_bar_payload(
    bar: TrendBar,
    times: NDArray[np.int64],
    interval: str,
) -> TrendBarDTO:
    """趋势段 → DTO；时间统一用 UTC 秒，`has_gap` 只做数据质量提示。"""
    anchor_time = int(times[bar.anchor_index])
    end_time_raw = int(times[bar.end_index])
    start_time = next_open(interval, anchor_time)
    end_time = next_open(interval, end_time_raw)
    duration_sec = max(0, end_time - start_time)
    expected_bars = max(
        1, bars_between(interval, anchor_time, end_time_raw) - 1
    )
    return TrendBarDTO(
        index=bar.index,
        start_time=start_time,
        end_time=end_time,
        bar_count=bar.bar_count,
        duration_sec=duration_sec,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        direction="up" if bar.close >= bar.open else "down",
        is_complete=bar.is_complete,
        has_gap=bar.bar_count < expected_bars,
        start_bar_index=bar.anchor_index + 1,
        end_bar_index=bar.end_index,
    )


def build_chart_response(
    df: DataFrame,
    instrument: Instrument,
    interval: str,
    *,
    pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score,
    stale: bool = False,
    last_bar_time: int | None = None,
    data_age_seconds: int | None = None,
    warning: str | None = None,
) -> ChartResponse:
    """把 OHLCV DataFrame（含 time 列）转换为 API 载荷。

    折点时间由 `ZigzagPivot.index` 映射到对应 K 线的 `time`，不依赖 DataFrame 标签。
    """
    result = zigzag_indicator(df, period=DEFAULT_ATR_PERIOD)
    enriched = result.df

    times = enriched["time"].to_numpy(dtype=np.int64)
    bars = [
        Bar(
            time=int(t),
            open=float(o),
            high=float(h),
            low=float(low),
            close=float(c),
            volume=float(v),
        )
        for t, o, h, low, c, v in zip(
            times,
            enriched["open"].to_numpy(dtype=np.float64),
            enriched["high"].to_numpy(dtype=np.float64),
            enriched["low"].to_numpy(dtype=np.float64),
            enriched["close"].to_numpy(dtype=np.float64),
            enriched["volume"].to_numpy(dtype=np.float64),
        )
    ]

    atr = atr_series(
        enriched["high"],
        enriched["low"],
        enriched["close"],
        period=DEFAULT_ATR_PERIOD,
    )
    last_confirmed_price: dict[str, float] = {}
    pivots: list[Pivot] = []
    for pivot in result.pivots:
        kind = "low" if pivot.kind is PivotKind.LOW else "high"
        label = PivotLabel.NA
        if pivot.confirmed:
            previous = last_confirmed_price.get(kind)
            if previous is not None:
                label = pivot_label(
                    pivot.price,
                    previous,
                    float(atr[pivot.index]),
                    kind,
                    DEFAULT_SNAPSHOT_SPEC.epsilon_atr,
                )
            last_confirmed_price[kind] = pivot.price
        pivots.append(
            Pivot(
                time=int(times[pivot.index]),
                value=pivot.price,
                kind=kind,
                confirmed=pivot.confirmed,
                label=label,
            )
        )

    matches = detect_patterns(
        result.pivots,
        atr,
        enriched["close"],
        settled_index=len(enriched) - 2,
        spec=replace(DEFAULT_PATTERN_SPEC, min_score=pattern_min_score),
    )
    patterns = [_pattern_payload(match, times) for match in matches]
    smc = _smc_payload(
        enriched,
        atr,
        times,
        as_of_index=max(len(enriched) - 2, 0),
    )
    settled_index = max(len(enriched) - 2, 0)
    speed = trend_speed(result.pivots, as_of_index=settled_index)

    return ChartResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        bars=bars,
        pivots=pivots,
        patterns=patterns,
        smc=smc,
        trend_speed=_trend_speed_payload(speed, times),
        stale=stale,
        last_bar_time=last_bar_time,
        data_age_seconds=data_age_seconds,
        warning=warning,
    )


def _smc_payload(
    df: DataFrame,
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    as_of_index: int,
) -> SmcDTO:
    """把 SMC 结构事实映射成图表 DTO；只做展示，不进入决策/证据链。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    open_arr = df["open"].to_numpy(dtype=np.float64)
    close_arr = df["close"].to_numpy(dtype=np.float64)
    swings = detect_swings(df, atr)
    events = structure_events_visible_at(
        detect_structure_events(swings, open_arr, close_arr),
        as_of_index,
    )
    range_fact = dealing_range(
        swings,
        as_of_index=as_of_index,
        close=float(close_arr[as_of_index]),
        atr_at=float(atr[as_of_index]),
    )
    pools = untapped_pools(
        build_liquidity_pools(
            swings,
            high,
            low,
            atr,
            as_of_index=as_of_index,
        )
    )
    close_at = float(close_arr[as_of_index])
    nearest = sorted(
        pools,
        key=lambda pool: abs(pool.price - close_at),
    )[:_MAX_SMC_LIQUIDITY]

    return SmcDTO(
        version=_SMC_CHART_VERSION,
        as_of_time=int(times[as_of_index]),
        structure=[
            SmcStructureEventDTO(
                kind=event.kind,
                direction=event.trend_after,
                time=int(times[event.index]),
                level_time=int(times[event.level_index]),
                level_price=event.level_price,
                level_kind=(
                    "high" if event.level_kind is PivotKind.HIGH else "low"
                ),
                break_price=event.close,
                trend_before=event.trend_before,
                trend_after=event.trend_after,
            )
            for event in events
        ],
        dealing_range=(
            None
            if range_fact is None
            else SmcDealingRangeDTO(
                high=range_fact.high,
                low=range_fact.low,
                equilibrium=range_fact.equilibrium,
                premium_low=range_fact.premium_low,
                discount_high=range_fact.discount_high,
                zone=range_fact.zone,
                start_time=int(times[range_fact.start_index]),
                confirm_time=int(times[range_fact.confirm_index]),
                end_time=int(times[as_of_index]),
                width_atr=range_fact.width_atr,
            )
        ),
        liquidity=[
            SmcLiquidityPoolDTO(
                kind=pool.kind,
                price=pool.price,
                price_low=pool.price_low,
                price_high=pool.price_high,
                time=int(times[pool.index]),
                confirm_time=int(times[pool.confirm_index]),
                swept_time=(
                    None
                    if pool.swept_index is None
                    else int(times[pool.swept_index])
                ),
                member_count=pool.member_count,
            )
            for pool in nearest
        ],
    )


def _pattern_payload(
    match: PatternMatch,
    times: NDArray[np.int64],
) -> Pattern:
    """把形态命中的下标映射为 UTC 秒，与 pivots 使用同一口径。"""
    confirmed_at_time = (
        None
        if match.confirmed_at_index is None
        else int(times[match.confirmed_at_index])
    )
    return Pattern(
        id=match.id,
        kind=match.kind,
        name=PATTERN_NAMES[match.kind],
        direction=match.direction,
        status=match.status,
        forming_reason=match.forming_reason,
        score=match.score,
        start_time=int(times[match.start_index]),
        end_time=int(times[match.end_index]),
        confirmed_at_time=confirmed_at_time,
        points=[
            PatternPoint(
                time=int(times[point.index]),
                value=point.price,
                role=point.role,
                kind="high" if point.kind is PivotKind.HIGH else "low",
            )
            for point in match.points
        ],
        lines=[
            PatternLine(
                role=guide.role,
                start_time=int(times[guide.start_index]),
                start_value=guide.start_price,
                end_time=int(times[guide.end_index]),
                end_value=guide.end_price,
            )
            for guide in match.guides
        ],
    )


def _trend_speed_payload(
    speed: TrendSpeed | None,
    times: NDArray[np.int64],
) -> TrendSpeedDTO | None:
    """把趋势速度的下标映射为 UTC 秒；无有效样本时返回 None。"""
    if speed is None:
        return None
    start_time = int(times[speed.start_index])
    end_time = int(times[speed.end_index])
    return TrendSpeedDTO(
        version=DEFAULT_TREND_SPEED_SPEC.version,
        shape=speed.shape,
        high_speed_pct=speed.high_speed_pct,
        low_speed_pct=speed.low_speed_pct,
        high_change_pct=speed.high_change_pct,
        low_change_pct=speed.low_change_pct,
        width_speed_pct=speed.width_speed_pct,
        width_change_pct=speed.width_change_pct,
        high_r2=speed.high_r2,
        low_r2=speed.low_r2,
        high_count=speed.high_count,
        low_count=speed.low_count,
        span_bars=speed.span_bars,
        start_time=start_time,
        end_time=end_time,
        lines=[
            TrendSpeedLineDTO(
                role="high",
                start_time=start_time,
                start_value=speed.upper_start,
                end_time=end_time,
                end_value=speed.upper_end,
            ),
            TrendSpeedLineDTO(
                role="low",
                start_time=start_time,
                start_value=speed.lower_start,
                end_time=end_time,
                end_value=speed.lower_end,
            ),
        ],
    )


def _chanlun_study_payload(
    item: BuiltStudy,
    dataset: ChanlunStudy,
    times: NDArray[np.int64],
) -> ChanlunStudyDTO:
    return ChanlunStudyDTO(
        key=item.key,
        kind="chanlun",
        period=item.spec.period,
        atr_multiple=item.spec.atr_multiple,
        version=dataset.version,
        bis=[
            ChanlunBiDTO(
                start_time=int(times[bi.start_index]),
                end_time=int(times[bi.end_index]),
                start_price=bi.start_price,
                end_price=bi.end_price,
                direction=str(bi.direction),
                confirmed=bi.confirmed,
                known_time=_time_at(bi.known_index, times),
            )
            for bi in dataset.bis
        ],
        segments=[
            ChanlunSegmentDTO(
                start_time=int(times[segment.start_index]),
                end_time=int(times[segment.end_index]),
                start_price=segment.start_price,
                end_price=segment.end_price,
                direction=str(segment.direction),
                bi_count=segment.bi_count,
                confirmed=segment.confirmed,
                known_time=_time_at(segment.known_index, times),
            )
            for segment in dataset.segments
        ],
        zhongshus=[
            ChanlunZhongshuDTO(
                start_time=int(times[zhongshu.start_index]),
                end_time=int(times[zhongshu.end_index]),
                zg=zhongshu.zg,
                zd=zhongshu.zd,
                gg=zhongshu.gg,
                dd=zhongshu.dd,
                segment_count=zhongshu.segment_count,
                relation=str(zhongshu.relation),
                confirmed=zhongshu.confirmed,
                known_time=_time_at(zhongshu.known_index, times),
            )
            for zhongshu in dataset.zhongshus
        ],
        trends=[
            ChanlunTrendDTO(
                kind=str(trend.kind),
                start_time=int(times[trend.start_index]),
                end_time=int(times[trend.end_index]),
                zhongshu_count=trend.zhongshu_count,
                confirmed=trend.confirmed,
                known_time=_time_at(trend.known_index, times),
            )
            for trend in dataset.trends
        ],
        divergences=[
            ChanlunDivergenceDTO(
                time=int(times[divergence.index]),
                price=divergence.price,
                kind=str(divergence.kind),
                direction=str(divergence.direction),
                area_a=divergence.area_a,
                area_c=divergence.area_c,
                ratio=divergence.ratio,
                known_time=_time_at(divergence.known_index, times),
            )
            for divergence in dataset.divergences
        ],
        signals=[
            ChanlunSignalDTO(
                time=int(times[signal.index]),
                price=signal.price,
                kind=str(signal.kind),
                source=signal.source,
                confirmed=signal.confirmed,
                known_time=_time_at(signal.known_index, times),
            )
            for signal in dataset.signals
        ],
    )


def _time_at(
    index: int | None, times: NDArray[np.int64]
) -> int | None:
    return None if index is None else int(times[index])


def build_studies_response(
    built: Sequence[BuiltStudy],
    df: DataFrame,
    *,
    instrument: Instrument,
    interval: str,
) -> StudiesResponse:
    """把 study dataclass 的下标映射为 UTC 秒，并打包成 API 响应。"""
    times = df["time"].to_numpy(dtype=np.int64)
    if len(times) == 0:
        raise ValueError("区间内没有可用的 K 线")
    settled_index = max(len(times) - 2, 0)

    datasets: list[StudyDatasetDTO] = []
    for item in built:
        dataset = item.dataset
        if isinstance(dataset, AlphaTrendStudy):
            datasets.append(
                AlphaTrendStudyDTO(
                    key=item.key,
                    kind="alpha_trend",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    points=[
                        AlphaPoint(
                            time=int(times[sample.index]),
                            value=sample.value,
                        )
                        for sample in dataset.samples
                    ],
                )
            )
        elif isinstance(dataset, ZigzagStudy):
            datasets.append(
                ZigzagStudyDTO(
                    key=item.key,
                    kind="zigzag",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    pivots=_study_pivot_payload(dataset.pivots, times),
                )
            )
        elif isinstance(dataset, ChanlunStudy):
            datasets.append(_chanlun_study_payload(item, dataset, times))
        elif isinstance(dataset, SqueezeMomentumStudy):
            datasets.append(
                SqueezeMomentumStudyDTO(
                    key=item.key,
                    kind="squeeze_momentum",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    points=[
                        SqueezeMomentumPointDTO(
                            time=int(times[sample.index]),
                            momentum=sample.momentum,
                            state=sample.state.value,
                        )
                        for sample in dataset.samples
                    ],
                )
            )
        elif isinstance(dataset, DailyOhlcStudy):
            datasets.append(
                DailyOhlcStudyDTO(
                    key=item.key,
                    kind="daily_ohlc",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    bars=[
                        DailyOhlcBarDTO(
                            time=bar.time,
                            open=bar.open,
                            high=bar.high,
                            low=bar.low,
                            close=bar.close,
                        )
                        for bar in dataset.bars
                    ],
                )
            )
        elif isinstance(dataset, StructureHealthStudy):
            datasets.append(
                StructureHealthStudyDTO(
                    key=item.key,
                    kind="structure_health",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    points=[
                        StructureHealthPointDTO(
                            time=int(times[point.index]),
                            grade=str(point.grade),
                            side=point.side,
                            ratio=point.ratio,
                            amplitude_atr=point.amplitude_atr,
                        )
                        for point in dataset.points
                    ],
                )
            )
        else:
            datasets.append(
                TrendChannelStudyDTO(
                    key=item.key,
                    kind="trend_channel",
                    period=item.spec.period,
                    atr_multiple=item.spec.atr_multiple,
                    version=dataset.version,
                    leg_chip_version=dataset.leg_chip_version,
                    alpha_trend=[
                        AlphaPoint(
                            time=int(times[sample.index]),
                            value=sample.value,
                        )
                        for sample in dataset.alpha
                    ],
                    pivots=_study_pivot_payload(dataset.pivots, times),
                    lines=[
                        _study_line_payload(line, times)
                        for line in dataset.lines
                    ],
                    breaks=[
                        _channel_break_payload(event, times)
                        for event in dataset.breaks
                    ],
                    leg_chips=[
                        _leg_chip_payload(leg, times)
                        for leg in dataset.leg_chips
                    ],
                )
            )

    return StudiesResponse(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        window=StudyWindowDTO(
            first_time=int(times[0]),
            last_time=int(times[-1]),
            bars=len(times),
            settled_time=int(times[settled_index]),
        ),
        datasets=datasets,
    )


def _study_pivot_payload(
    pivots: Sequence[StudyPivot],
    times: NDArray[np.int64],
) -> list[Pivot]:
    return [
        Pivot(
            time=int(times[pivot.index]),
            value=pivot.price,
            kind="high" if pivot.kind is PivotKind.HIGH else "low",
            confirmed=pivot.confirmed,
            label=pivot.label,
        )
        for pivot in pivots
    ]


def _study_line_payload(
    line: ChannelLine,
    times: NDArray[np.int64],
) -> StudyChannelLineDTO:
    if line.valid_until is None:
        draw_end_index = len(times) - 1
        valid_until_time: int | None = None
    else:
        draw_end_index = line.valid_until
        valid_until_time = int(times[line.valid_until])
    return StudyChannelLineDTO(
        role=line.role,
        first_time=int(times[line.first_index]),
        first_value=line.first_price,
        second_time=int(times[line.second_index]),
        second_value=line.second_price,
        valid_from_time=int(times[line.valid_from]),
        valid_until_time=valid_until_time,
        draw_end_time=int(times[draw_end_index]),
        draw_end_value=line.value_at(draw_end_index),
    )


def _channel_break_payload(
    event: ChannelBreak,
    times: NDArray[np.int64],
) -> TrendChannelBreakDTO:
    return TrendChannelBreakDTO(
        time=int(times[event.index]),
        break_time=int(times[event.break_index]),
        side=event.side,
        role=event.role,
        trigger=event.trigger,
        price=event.price,
        line_price=event.line_price,
        first_time=int(times[event.first_index]),
        second_time=int(times[event.second_index]),
    )


def _leg_chip_payload(
    leg: LegChip,
    times: NDArray[np.int64],
) -> TrendChannelLegChipDTO:
    return TrendChannelLegChipDTO(
        start_time=int(times[leg.start_index]),
        end_time=int(times[leg.end_index]),
        start_price=leg.start_price,
        end_price=leg.end_price,
        direction="up" if leg.direction is BiDirection.UP else "down",
        confirmed=leg.confirmed,
        known_time=None if leg.known_index is None else int(times[leg.known_index]),
        total_volume=leg.total_volume,
        average_cost=leg.average_cost,
        poc=leg.poc,
        poc_share=leg.poc_share,
        peaks=[
            LegChipPeakDTO(
                price=peak.price,
                low=peak.low,
                high=peak.high,
                share=peak.share,
            )
            for peak in leg.peaks
        ],
        bins=[
            LegChipBinDTO(
                low=item.low,
                high=item.high,
                center=item.center,
                weight=item.weight,
            )
            for item in leg.bins
        ],
    )
