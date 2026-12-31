"""L4.5c 逐笔复盘：把一个样本触发前后的结构折叠成可读结论。

只读 `evidence/samples/*.jsonl` 与 `.data/*.parquet`，打印并落盘到
`.data/trade-review/`。不改变证据、不参与 Tier 判定、不触网。

复盘回答三件事：

1. 入场当时能看到什么结构（as-of，含低周期与高周期）；
2. 入场是否满足预注册规则，几何上是否合理；
3. 盈利 / 亏损可以归因到哪些可计算事实上（影线止损、收回区间、无跟随、追突破等）。

所有结构事实都由行情重算，不信任样本里的派生字段；样本只提供触发时间、方向与结果。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.labels import PivotLabel
from ..analysis.range import (
    RangeContext,
    RangeLocation,
    RangeShape,
    range_context,
)
from ..analysis.setups import (
    DEFAULT_SETUP_SPEC,
    SetupId,
    SetupTrigger,
    detect_setups,
)
from ..analysis.snapshot import (
    PivotFact,
    StructureState,
    TrendSide,
    pivot_facts_at,
    structure_state_from_facts,
)
from ..core.atr import atr_series, ema_series
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from ..research.samples import SampleOutcome, SampleRecord, load_samples, sample_path
from .corpus import spot_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_SAMPLE_PATH = Path("evidence/samples/S3_RANGE_BREAKOUT.jsonl")

_INTERVAL_SECONDS: dict[str, int] = {
    "15m": 900,
    "1h": 3_600,
    "4h": 14_400,
}
_LOWER_INTERVAL: dict[str, str | None] = {
    "15m": None,
    "1h": "15m",
    "4h": "1h",
}
_HIGHER_INTERVAL: dict[str, str | None] = {
    "15m": "1h",
    "1h": "4h",
    "4h": None,
}

# 复盘阈值只用于描述，不参与 Tier 判定，也不回写任何证据。
_LATE_ENTRY_ATR = 1.0
_STALE_RANGE_BARS = 100
_SHORT_OF_MEASURED = 0.5
_GIVE_BACK_MFE_ATR = 1.0
_FAST_TARGET_BARS = 3
_WIDE_RANGE_ATR = 8.0

_STATE_LABEL: dict[StructureState, str] = {
    StructureState.UPTREND: "上升结构",
    StructureState.DOWNTREND: "下降结构",
    StructureState.RANGE: "区间",
    StructureState.UNKNOWN: "未知",
}
_EMA_LABEL: dict[TrendSide, str] = {
    TrendSide.ABOVE: "EMA 上方",
    TrendSide.BELOW: "EMA 下方",
    TrendSide.NA: "EMA 未知",
}


class ReasonKind(StrEnum):
    """原因归属：盈利、亏损或结构观察。"""

    PROFIT = "profit"
    LOSS = "loss"
    CAUTION = "caution"


@dataclass(frozen=True, slots=True)
class ReviewSpec:
    """复盘窗口与表格范围。

    Attributes
    ----------
    before_bars : int
        结构表向前覆盖的根数。
    after_bars : int
        结构表向后覆盖的根数；实际范围会延长到覆盖出场。
    table_before, table_after : int
        K 线表格在入场前后各显示的根数。
    lower_bars : int
        低周期入场后观察的根数。
    """

    before_bars: int = 24
    after_bars: int = 24
    table_before: int = 8
    table_after: int = 12
    lower_bars: int = 96

    def __post_init__(self) -> None:
        if self.before_bars < 0 or self.after_bars < 0:
            raise ValueError("before_bars / after_bars 不能为负")
        if self.table_before < 0 or self.table_after < 0:
            raise ValueError("table_before / table_after 不能为负")
        if self.lower_bars <= 0:
            raise ValueError("lower_bars 必须为正")


DEFAULT_REVIEW_SPEC = ReviewSpec()


@dataclass(frozen=True, slots=True)
class ReviewFrame:
    """一份已算好指标的行情；数组与 `bars` 等长、同下标对齐。"""

    interval: str
    bars: DataFrame
    pivots: tuple[ZigzagPivot, ...]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class PivotView:
    """结构表里的一行折点。"""

    index: int
    time: int | None
    price: float
    kind: PivotKind
    label: PivotLabel
    confirm_index: int | None
    known_at_entry: bool
    amplitude_atr: float | None


@dataclass(frozen=True, slots=True)
class RangeView:
    """入场时可见的区间上下文。"""

    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FollowThrough:
    """入场后逐根扫描的触及顺序；bars 为相对根数。"""

    interval: str
    atr: float
    bars_to_stop_wick: int | None
    bars_to_stop_close: int | None
    bars_to_reentry: int | None
    bars_to_target_wick: int | None
    mfe_atr: float | None
    mae_atr: float | None


@dataclass(frozen=True, slots=True)
class TimeframeView:
    """某一周期在 as-of 时点可见的结构。"""

    interval: str
    as_of_index: int
    as_of_time: int
    close: float
    atr: float
    ema: float | None
    ema_side: TrendSide
    state: StructureState
    range: RangeView | None
    pivots: tuple[PivotView, ...]
    follow: FollowThrough | None = None
    stop_distance_atr: float | None = None


@dataclass(frozen=True, slots=True)
class BreakoutFacts:
    """突破入场的几何事实；缺失时为 None。"""

    boundary: float | None
    extension_atr: float | None
    stop_vs_boundary_atr: float | None
    target_vs_boundary_atr: float | None
    measured_move_atr: float | None
    target_vs_measured: float | None
    first_breakout_index: int | None
    bars_since_breakout: int | None
    range_age_bars: int | None


@dataclass(frozen=True, slots=True)
class RuleCheck:
    """一条预注册规则的核对结果。"""

    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class Reason:
    """一条可归因事实。"""

    code: str
    kind: ReasonKind
    detail: str


@dataclass(frozen=True, slots=True)
class BarView:
    """K 线表格的一行。"""

    index: int
    time: int
    open: float
    high: float
    low: float
    close: float
    atr: float
    marker: str | None


@dataclass(frozen=True, slots=True)
class SampleReview:
    """一笔样本的完整复盘。"""

    record: SampleRecord
    entry_index: int
    entry: TimeframeView
    breakout: BreakoutFacts
    pivots_around: tuple[PivotView, ...]
    lower: TimeframeView | None
    higher: TimeframeView | None
    window: tuple[BarView, ...]
    checks: tuple[RuleCheck, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True, slots=True)
class ReviewSummary:
    """全部样本的描述性汇总。"""

    count: int
    wins: int
    losses: int
    mean_r: float | None
    total_r: float | None
    extension_min: float | None
    extension_median: float | None
    extension_max: float | None
    late_entries: int
    stop_inside_range: int
    stale_ranges: int
    wide_ranges: int
    failed_checks: int
    reproduced: int
    wick_stops: int
    reentry_losses: int
    segment_adverse_losses: int
    winner_mfe_min: float | None
    loser_mfe_max: float | None
    lower_aligned: int
    htf_counter: int


def prepare_frame(bars: DataFrame, interval: str) -> ReviewFrame:
    """从 OHLCV 计算折点 / ATR / EMA；入参不被修改。

    Raises
    ------
    ValueError
        缺少必需列，或 `interval` 不受支持。
    """
    if interval not in _INTERVAL_SECONDS:
        raise ValueError(f"不支持的 interval：{interval}")
    for column in ("time", "open", "high", "low", "close", "volume"):
        if column not in bars.columns:
            raise ValueError(f"行情缺少 {column} 列")

    result = zigzag_indicator(bars)
    enriched = result.df
    atr = atr_series(enriched["high"], enriched["low"], enriched["close"], period=8)
    ema = ema_series(enriched["close"], period=200)
    return ReviewFrame(
        interval=interval,
        bars=enriched,
        pivots=tuple(result.pivots),
        atr=np.asarray(atr, dtype=np.float64),
        ema=np.asarray(ema, dtype=np.float64),
    )


def index_at_time(frame: ReviewFrame, timestamp: int) -> int:
    """精确时间 → 下标；不存在时抛 `LookupError`。"""
    times = _times(frame)
    index = int(np.searchsorted(times, timestamp, side="left"))
    if index >= times.size or int(times[index]) != timestamp:
        raise LookupError(
            f"{frame.interval} 行情中找不到时间 {timestamp}（{_utc(timestamp)}）"
        )
    return index


def last_closed_at(frame: ReviewFrame, timestamp: int) -> int | None:
    """最后一根开盘时间 `<= timestamp` 的 K 线下标；没有时返回 None。"""
    times = _times(frame)
    index = int(np.searchsorted(times, timestamp, side="right")) - 1
    return None if index < 0 else index


def range_at(frame: ReviewFrame, as_of_index: int) -> RangeContext | None:
    """as-of 区间上下文；state 不是 range 时返回 None。

    与 `review_sample` 使用同一口径，供出场对照等诊断复用。
    """
    facts = _facts(frame, as_of_index)
    if structure_state_from_facts(facts) is not StructureState.RANGE:
        return None
    return range_context(
        facts,
        float(frame.atr[as_of_index]),
        float(_column(frame.bars, "close")[as_of_index]),
        DEFAULT_SETUP_SPEC.range_spec,
    )


def review_sample(
    record: SampleRecord,
    entry: ReviewFrame,
    *,
    lower: ReviewFrame | None = None,
    higher: ReviewFrame | None = None,
    spec: ReviewSpec = DEFAULT_REVIEW_SPEC,
) -> SampleReview:
    """复盘一笔样本；结构全部由 `entry` / `lower` / `higher` 重算。

    Raises
    ------
    LookupError
        `trigger_time` 不在行情中。
    ValueError
        ATR 非正、方向非法或数组长度不一致。
    """
    if record.direction not in (-1, 1):
        raise ValueError(f"direction 必须是 +1 或 -1，实际 {record.direction}")

    entry_index = index_at_time(entry, record.trigger_time)
    close = float(_column(entry.bars, "close")[entry_index])
    atr_at = float(entry.atr[entry_index])
    if not isfinite(atr_at) or atr_at <= 0.0:
        raise ValueError(f"idx={entry_index} 的 ATR 非正或非有限，无法复盘")

    facts = _facts(entry, entry_index)
    state = structure_state_from_facts(facts)
    context = (
        range_context(facts, atr_at, close, DEFAULT_SETUP_SPEC.range_spec)
        if state is StructureState.RANGE
        else None
    )
    follow = follow_through(
        entry,
        start_index=entry_index,
        end_index=(
            record.exit_index
            if record.exit_index is not None
            else entry_index + spec.after_bars
        ),
        direction=record.direction,
        stop=record.stop,
        target=record.target,
        range_high=None if context is None else context.high,
        range_low=None if context is None else context.low,
    )
    entry_view = _view(
        entry,
        entry_index,
        context,
        follow=follow,
        stop_distance_atr=(
            None
            if record.stop is None
            else abs(close - record.stop) / atr_at
        ),
    )
    breakout = _breakout_facts(
        record,
        entry,
        facts,
        entry_index,
        context,
        atr_at,
    )
    window_end = _window_end(entry, record, entry_index, spec)
    pivots_around = tuple(
        _pivot_views(entry, window_end, entry_index, spec)
    )
    lower_view = _lower_view(
        record,
        lower,
        spec,
        range_high=None if context is None else context.high,
        range_low=None if context is None else context.low,
    )
    higher_view = _higher_view(record, higher)
    checks = _checks(
        record,
        entry,
        entry_index,
        entry_view,
        breakout,
        context,
        atr_at,
        detect_setups(
            entry.bars,
            entry.pivots,
            entry.atr,
            entry.ema,
            as_of_index=entry_index,
            spec=DEFAULT_SETUP_SPEC,
        ),
    )
    reasons = _reasons(record, entry_view, breakout, lower_view, higher_view)
    return SampleReview(
        record=record,
        entry_index=entry_index,
        entry=entry_view,
        breakout=breakout,
        pivots_around=pivots_around,
        lower=lower_view,
        higher=higher_view,
        window=_window(
            entry,
            record,
            entry_index,
            window_end,
            spec,
            context,
            follow,
        ),
        checks=checks,
        reasons=reasons,
    )


def follow_through(
    frame: ReviewFrame,
    *,
    start_index: int,
    end_index: int,
    direction: int,
    stop: float | None,
    target: float | None,
    range_high: float | None,
    range_low: float | None,
) -> FollowThrough:
    """从 `start_index + 1` 扫描到 `end_index`，记录先触及的是什么。

    同一根同时触及止损与目标时，与 Episode 口径一致：按止损记录。
    """
    n = len(frame.bars)
    if not 0 <= start_index < n:
        raise ValueError(f"start_index={start_index} 越界（行情长度 {n}）")
    end = min(max(end_index, start_index), n - 1)
    high = _column(frame.bars, "high")
    low = _column(frame.bars, "low")
    close = _column(frame.bars, "close")

    bars_to_stop_wick: int | None = None
    bars_to_stop_close: int | None = None
    bars_to_reentry: int | None = None
    bars_to_target_wick: int | None = None

    for j in range(start_index + 1, end + 1):
        offset = j - start_index
        if (
            bars_to_stop_wick is None
            and stop is not None
            and (
                (direction > 0 and float(low[j]) <= stop)
                or (direction < 0 and float(high[j]) >= stop)
            )
        ):
            bars_to_stop_wick = offset
        if (
            bars_to_stop_close is None
            and stop is not None
            and (
                (direction > 0 and float(close[j]) <= stop)
                or (direction < 0 and float(close[j]) >= stop)
            )
        ):
            bars_to_stop_close = offset
        if (
            bars_to_reentry is None
            and (
                (
                    direction > 0
                    and range_high is not None
                    and float(close[j]) < range_high
                )
                or (
                    direction < 0
                    and range_low is not None
                    and float(close[j]) > range_low
                )
            )
        ):
            bars_to_reentry = offset
        if (
            bars_to_target_wick is None
            and target is not None
            and (
                (direction > 0 and float(high[j]) >= target)
                or (direction < 0 and float(low[j]) <= target)
            )
        ):
            bars_to_target_wick = offset

    atr_at = float(frame.atr[start_index])
    mfe_atr: float | None = None
    mae_atr: float | None = None
    if isfinite(atr_at) and atr_at > 0.0:
        window_high = float(np.max(high[start_index : end + 1]))
        window_low = float(np.min(low[start_index : end + 1]))
        entry_price = float(close[start_index])
        if direction > 0:
            mfe = window_high - entry_price
            mae = entry_price - window_low
        else:
            mfe = entry_price - window_low
            mae = window_high - entry_price
        mfe_atr = max(mfe, 0.0) / atr_at
        mae_atr = max(mae, 0.0) / atr_at

    return FollowThrough(
        interval=frame.interval,
        atr=atr_at,
        bars_to_stop_wick=bars_to_stop_wick,
        bars_to_stop_close=bars_to_stop_close,
        bars_to_reentry=bars_to_reentry,
        bars_to_target_wick=bars_to_target_wick,
        mfe_atr=mfe_atr,
        mae_atr=mae_atr,
    )


def summarize(reviews: Sequence[SampleReview]) -> ReviewSummary:
    """汇总描述性统计；不构造新的证据口径。"""
    r_values = [
        review.record.r_net
        for review in reviews
        if review.record.r_net is not None
    ]
    extensions = [
        review.breakout.extension_atr
        for review in reviews
        if review.breakout.extension_atr is not None
    ]
    winner_mfe = [
        review.record.mfe_atr
        for review in reviews
        if review.record.r_net is not None
        and review.record.r_net > 0.0
        and review.record.mfe_atr is not None
    ]
    loser_mfe = [
        review.record.mfe_atr
        for review in reviews
        if review.record.r_net is not None
        and review.record.r_net <= 0.0
        and review.record.mfe_atr is not None
    ]
    losses = [
        review
        for review in reviews
        if review.record.r_net is not None and review.record.r_net <= 0.0
    ]
    wick_stops = sum(
        1
        for review in losses
        if review.entry.follow is not None
        and review.entry.follow.bars_to_stop_wick is not None
        and review.entry.follow.bars_to_stop_close is None
    )
    reentry_losses = sum(
        1
        for review in losses
        if review.entry.follow is not None
        and review.entry.follow.bars_to_reentry is not None
        and review.entry.follow.bars_to_stop_wick is not None
        and review.entry.follow.bars_to_reentry
        <= review.entry.follow.bars_to_stop_wick
    )
    segment_adverse = sum(
        1
        for review in losses
        if review.record.label_atr is not None and review.record.label_atr < 0.0
    )
    lower_aligned = sum(
        1
        for review in reviews
        if review.lower is not None
        and review.record.r_net is not None
        and review.record.r_net > 0.0
        and _same_trend(review.lower.state, review.record.direction)
    )
    htf_counter = sum(
        1
        for review in reviews
        if review.higher is not None
        and (
            _opposite_trend(review.higher.state, review.record.direction)
            or _opposite_ema(review.higher.ema_side, review.record.direction)
        )
    )
    failed_checks = sum(
        1 for review in reviews for check in review.checks if not check.passed
    )
    reproduced = sum(
        1
        for review in reviews
        if any(check.name == "s3_trigger" and check.passed for check in review.checks)
    )

    return ReviewSummary(
        count=len(reviews),
        wins=sum(1 for value in r_values if value > 0.0),
        losses=sum(1 for value in r_values if value <= 0.0),
        mean_r=float(np.mean(r_values)) if r_values else None,
        total_r=float(np.sum(r_values)) if r_values else None,
        extension_min=min(extensions) if extensions else None,
        extension_median=float(np.median(extensions)) if extensions else None,
        extension_max=max(extensions) if extensions else None,
        late_entries=sum(1 for value in extensions if value > _LATE_ENTRY_ATR),
        stop_inside_range=sum(
            1
            for review in reviews
            if review.breakout.stop_vs_boundary_atr is not None
            and review.breakout.stop_vs_boundary_atr < 0.0
        ),
        stale_ranges=sum(
            1
            for review in reviews
            if review.breakout.range_age_bars is not None
            and review.breakout.range_age_bars > _STALE_RANGE_BARS
        ),
        wide_ranges=sum(
            1
            for review in reviews
            if review.entry.range is not None
            and review.entry.range.width_atr is not None
            and review.entry.range.width_atr >= _WIDE_RANGE_ATR
        ),
        failed_checks=failed_checks,
        reproduced=reproduced,
        wick_stops=wick_stops,
        reentry_losses=reentry_losses,
        segment_adverse_losses=segment_adverse,
        winner_mfe_min=min(winner_mfe) if winner_mfe else None,
        loser_mfe_max=max(loser_mfe) if loser_mfe else None,
        lower_aligned=lower_aligned,
        htf_counter=htf_counter,
    )


def render_markdown(
    reviews: Sequence[SampleReview],
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
    spec: ReviewSpec = DEFAULT_REVIEW_SPEC,
) -> str:
    """渲染整份复盘；同一输入输出逐字节一致。"""
    summary = summarize(reviews)
    lines: list[str] = [
        f"# {hypothesis_id} 逐笔复盘",
        "",
        f"- 生成时间：{generated_at}",
        f"- 样本来源：`{source}`（{summary.count} 笔）",
        "- 规则口径：setup-v1 / range-v1；结构由 `.data/*.parquet` 重算",
        (
            f"- 窗口：结构 ±{spec.before_bars}/{spec.after_bars} 根，"
            f"K 线 −{spec.table_before}/+{spec.table_after} 根，"
            f"低周期观察 {spec.lower_bars} 根"
        ),
        "",
        "> 复盘只描述当时可见的结构与事后的触及顺序，不改变 Tier、不构成 live 授权。",
        "",
        "## 汇总",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 样本 / 盈利 / 亏损 | {summary.count} / {summary.wins} / {summary.losses} |",
        f"| 合计 R / 均值 R | {_signed(summary.total_r)} / {_signed(summary.mean_r)} |",
        (
            f"| 边界外入场（ATR） | 最小 {_atr(summary.extension_min)} · "
            f"中位 {_atr(summary.extension_median)} · "
            f"最大 {_atr(summary.extension_max)} |"
        ),
        f"| 追突破（> {_LATE_ENTRY_ATR:.1f} ATR） | {summary.late_entries} |",
        f"| 1 ATR 止损落在区间内 | {summary.stop_inside_range} |",
        f"| 区间极值年龄 > {_STALE_RANGE_BARS} 根 | {summary.stale_ranges} |",
        f"| 区间宽度 ≥ {_WIDE_RANGE_ATR:.0f} ATR | {summary.wide_ranges} |",
        f"| 规则核对失败项 | {summary.failed_checks} |",
        f"| 复现 S3 触发 | {summary.reproduced} / {summary.count} |",
        f"| 亏损中影线止损 | {summary.wick_stops} / {summary.losses} |",
        f"| 亏损中先收回区间 | {summary.reentry_losses} / {summary.losses} |",
        f"| 亏损中段末方向不利 | {summary.segment_adverse_losses} / {summary.losses} |",
        (
            f"| 盈利 MFE 下限 / 亏损 MFE 上限 | "
            f"{_atr(summary.winner_mfe_min)} / {_atr(summary.loser_mfe_max)} |"
        ),
        f"| 低周期同向（盈利） | {summary.lower_aligned} / {summary.wins} |",
        f"| 高周期反向 | {summary.htf_counter} |",
        "",
        "### 共性观察",
        "",
    ]
    lines.extend(f"- {item}" for item in _summary_bullets(summary, reviews))
    lines.append("")

    for number, review in enumerate(reviews, start=1):
        lines.extend(_render_sample(number, review))
    return "\n".join(lines) + "\n"


def review_to_dict(review: SampleReview) -> dict[str, object]:
    """稳定序列化；枚举转字符串，缺失值保留 None。"""
    record = review.record
    return {
        "sample_id": record.sample_id,
        "symbol": record.symbol,
        "interval": record.interval,
        "direction": record.direction,
        "trigger_index": record.trigger_index,
        "trigger_time": record.trigger_time,
        "entry": record.entry,
        "stop": record.stop,
        "target": record.target,
        "outcome": record.outcome.value,
        "exit_index": record.exit_index,
        "exit_time": record.exit_time,
        "exit_price": record.exit_price,
        "r_net": record.r_net,
        "r_gross": record.r_gross,
        "mfe_atr": record.mfe_atr,
        "mae_atr": record.mae_atr,
        "label_atr": record.label_atr,
        "label_sign": record.label_sign,
        "bars_held": record.bars_held,
        "regime": record.regime,
        "state": record.state,
        "range_shape": record.range_shape,
        "range_location": record.range_location,
        "width_atr": record.width_atr,
        "distance_to_boundary_atr": record.distance_to_boundary_atr,
        "pivot_kind": record.pivot_kind,
        "entry_index": review.entry_index,
        "structure": _view_to_dict(review.entry),
        "breakout": {
            "boundary": review.breakout.boundary,
            "extension_atr": review.breakout.extension_atr,
            "stop_vs_boundary_atr": review.breakout.stop_vs_boundary_atr,
            "target_vs_boundary_atr": review.breakout.target_vs_boundary_atr,
            "measured_move_atr": review.breakout.measured_move_atr,
            "target_vs_measured": review.breakout.target_vs_measured,
            "first_breakout_index": review.breakout.first_breakout_index,
            "bars_since_breakout": review.breakout.bars_since_breakout,
            "range_age_bars": review.breakout.range_age_bars,
        },
        "pivots_around": [_pivot_to_dict(pivot) for pivot in review.pivots_around],
        "lower": None if review.lower is None else _view_to_dict(review.lower),
        "higher": None if review.higher is None else _view_to_dict(review.higher),
        "bars": [
            {
                "index": bar.index,
                "time": bar.time,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "atr": bar.atr,
                "marker": bar.marker,
            }
            for bar in review.window
        ],
        "checks": [
            {
                "name": check.name,
                "passed": check.passed,
                "detail": check.detail,
            }
            for check in review.checks
        ],
        "reasons": [
            {
                "code": reason.code,
                "kind": reason.kind.value,
                "detail": reason.detail,
            }
            for reason in review.reasons
        ],
    }


def payload_to_dict(
    reviews: Sequence[SampleReview],
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
    spec: ReviewSpec = DEFAULT_REVIEW_SPEC,
) -> dict[str, object]:
    """整份复盘的 JSON 载荷。"""
    summary = summarize(reviews)
    return {
        "hypothesis_id": hypothesis_id,
        "generated_at": generated_at,
        "source": source,
        "spec": {
            "before_bars": spec.before_bars,
            "after_bars": spec.after_bars,
            "table_before": spec.table_before,
            "table_after": spec.table_after,
            "lower_bars": spec.lower_bars,
        },
        "summary": {
            "count": summary.count,
            "wins": summary.wins,
            "losses": summary.losses,
            "mean_r": summary.mean_r,
            "total_r": summary.total_r,
            "extension_min": summary.extension_min,
            "extension_median": summary.extension_median,
            "extension_max": summary.extension_max,
            "late_entries": summary.late_entries,
            "stop_inside_range": summary.stop_inside_range,
            "stale_ranges": summary.stale_ranges,
            "wide_ranges": summary.wide_ranges,
            "failed_checks": summary.failed_checks,
            "reproduced": summary.reproduced,
            "wick_stops": summary.wick_stops,
            "reentry_losses": summary.reentry_losses,
            "segment_adverse_losses": summary.segment_adverse_losses,
            "winner_mfe_min": summary.winner_mfe_min,
            "loser_mfe_max": summary.loser_mfe_max,
            "lower_aligned": summary.lower_aligned,
            "htf_counter": summary.htf_counter,
        },
        "samples": [review_to_dict(review) for review in reviews],
    }


def write_reports(
    directory: Path,
    hypothesis_id: str,
    markdown: str,
    payload: Mapping[str, object],
) -> tuple[Path, Path]:
    """整体覆写 `{slug}.md` 与 `{slug}.json`；重跑幂等。"""
    directory.mkdir(parents=True, exist_ok=True)
    slug = sample_path(directory, hypothesis_id).stem
    markdown_path = directory / f"{slug}.md"
    json_path = directory / f"{slug}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return markdown_path, json_path


def load_review_frames(
    records: Sequence[SampleRecord],
    data_dir: Path,
) -> tuple[
    dict[tuple[str, str], ReviewFrame],
    dict[tuple[str, str], ReviewFrame],
    dict[tuple[str, str], ReviewFrame],
]:
    """读取样本所需的入场 / 低周期 / 高周期行情；缺失的可选周期不报错。"""
    entry_frames: dict[tuple[str, str], ReviewFrame] = {}
    lower_frames: dict[tuple[str, str], ReviewFrame] = {}
    higher_frames: dict[tuple[str, str], ReviewFrame] = {}

    for record in records:
        key = (record.symbol, record.interval)
        if key not in entry_frames:
            entry_frames[key] = _read_frame(data_dir, record.symbol, record.interval)
        lower_interval = _LOWER_INTERVAL.get(record.interval)
        if lower_interval is not None:
            lower_key = (record.symbol, lower_interval)
            if lower_key not in lower_frames:
                frame = _read_optional_frame(data_dir, record.symbol, lower_interval)
                if frame is not None:
                    lower_frames[lower_key] = frame
        higher_interval = _HIGHER_INTERVAL.get(record.interval)
        if higher_interval is not None:
            higher_key = (record.symbol, higher_interval)
            if higher_key not in higher_frames:
                frame = _read_optional_frame(data_dir, record.symbol, higher_interval)
                if frame is not None:
                    higher_frames[higher_key] = frame
    return entry_frames, lower_frames, higher_frames


def main(argv: Sequence[str] | None = None) -> None:
    """CLI：读样本 → 复盘 → 打印并写 `.data/trade-review/`。"""
    parser = argparse.ArgumentParser(description="逐笔复盘 S3 样本")
    parser.add_argument("--samples", type=Path, default=_SAMPLE_PATH)
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--hypothesis", default=SetupId.RANGE_BREAKOUT.value)
    args = parser.parse_args(argv)

    records = load_samples(args.samples)
    entry_frames, lower_frames, higher_frames = load_review_frames(
        records, args.data_dir
    )
    reviews: list[SampleReview] = []
    for record in records:
        lower_interval = _LOWER_INTERVAL.get(record.interval)
        higher_interval = _HIGHER_INTERVAL.get(record.interval)
        reviews.append(
            review_sample(
                record,
                entry_frames[(record.symbol, record.interval)],
                lower=(
                    None
                    if lower_interval is None
                    else lower_frames.get((record.symbol, lower_interval))
                ),
                higher=(
                    None
                    if higher_interval is None
                    else higher_frames.get((record.symbol, higher_interval))
                ),
            )
        )
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    source = str(args.samples)
    markdown = render_markdown(
        reviews,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
    )
    payload = payload_to_dict(
        reviews,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
    )
    markdown_path, json_path = write_reports(
        args.output_dir, args.hypothesis, markdown, payload
    )
    print(markdown)
    print(f"复盘已写入 {markdown_path} 与 {json_path}")


def _times(frame: ReviewFrame) -> NDArray[np.int64]:
    return frame.bars["time"].to_numpy(dtype=np.int64)


def _column(bars: DataFrame, name: str) -> NDArray[np.float64]:
    if name not in bars.columns:
        raise ValueError(f"行情缺少 {name} 列")
    return bars[name].to_numpy(dtype=np.float64)


def _facts(frame: ReviewFrame, as_of_index: int) -> tuple[PivotFact, ...]:
    return pivot_facts_at(
        frame.pivots,
        frame.bars,
        frame.atr,
        as_of_index=as_of_index,
        epsilon_atr=DEFAULT_SETUP_SPEC.epsilon_atr,
    )


def _view(
    frame: ReviewFrame,
    as_of_index: int,
    context: RangeContext | None,
    *,
    follow: FollowThrough | None = None,
    stop_distance_atr: float | None = None,
) -> TimeframeView:
    facts = _facts(frame, as_of_index)
    close = float(_column(frame.bars, "close")[as_of_index])
    atr_at = float(frame.atr[as_of_index])
    ema_at = float(frame.ema[as_of_index])
    ema = ema_at if isfinite(ema_at) else None
    state = structure_state_from_facts(facts)
    return TimeframeView(
        interval=frame.interval,
        as_of_index=as_of_index,
        as_of_time=int(_times(frame)[as_of_index]),
        close=close,
        atr=atr_at,
        ema=ema,
        ema_side=_ema_side(close, ema),
        state=state,
        range=None if context is None else _range_view(context),
        pivots=tuple(_pivot_from_fact(fact, as_of_index) for fact in facts[-4:]),
        follow=follow,
        stop_distance_atr=stop_distance_atr,
    )


def _range_view(context: RangeContext) -> RangeView:
    return RangeView(
        shape=context.shape,
        location=context.location,
        high=context.high,
        low=context.low,
        width_atr=context.width_atr,
        upper_touches=context.upper_touches,
        lower_touches=context.lower_touches,
        label_sequence=tuple(label.value for label in context.label_sequence),
    )


def _pivot_from_fact(fact: PivotFact, entry_index: int) -> PivotView:
    return PivotView(
        index=fact.index,
        time=fact.time,
        price=fact.price,
        kind=fact.kind,
        label=fact.label,
        confirm_index=fact.confirm_index,
        known_at_entry=(
            fact.confirm_index is not None and fact.confirm_index <= entry_index
        ),
        amplitude_atr=fact.amplitude_atr,
    )


def _pivot_views(
    frame: ReviewFrame,
    as_of_index: int,
    entry_index: int,
    spec: ReviewSpec,
) -> list[PivotView]:
    facts = _facts(frame, as_of_index)
    start = entry_index - spec.before_bars
    end = entry_index + spec.after_bars
    selected = [fact for fact in facts if start <= fact.index <= end]
    if len(selected) < 4:
        earlier = [fact for fact in facts if fact.index < start]
        selected = earlier[-(4 - len(selected)) :] + selected
    return [_pivot_from_fact(fact, entry_index) for fact in selected]


def _breakout_facts(
    record: SampleRecord,
    frame: ReviewFrame,
    facts: Sequence[PivotFact],
    entry_index: int,
    context: RangeContext | None,
    atr_at: float,
) -> BreakoutFacts:
    if context is None or context.high is None or context.low is None:
        return BreakoutFacts(
            boundary=None,
            extension_atr=None,
            stop_vs_boundary_atr=None,
            target_vs_boundary_atr=None,
            measured_move_atr=None,
            target_vs_measured=None,
            first_breakout_index=None,
            bars_since_breakout=None,
            range_age_bars=None,
        )

    direction = record.direction
    boundary = context.high if direction > 0 else context.low
    close = float(_column(frame.bars, "close")[entry_index])
    extension = (
        (close - boundary) / atr_at
        if direction > 0
        else (boundary - close) / atr_at
    )
    stop_vs = (
        None
        if record.stop is None
        else (
            (record.stop - boundary) / atr_at
            if direction > 0
            else (boundary - record.stop) / atr_at
        )
    )
    target_vs = (
        None
        if record.target is None
        else (
            (record.target - boundary) / atr_at
            if direction > 0
            else (boundary - record.target) / atr_at
        )
    )
    width = context.width_atr
    target_ratio = (
        None
        if target_vs is None or width is None or width <= 0.0
        else target_vs / width
    )
    high_fact = _matching(facts, PivotKind.HIGH, context.high)
    low_fact = _matching(facts, PivotKind.LOW, context.low)
    age = (
        None
        if high_fact is None or low_fact is None
        else entry_index - min(high_fact.index, low_fact.index)
    )
    first, since = _first_breakout(
        frame,
        entry_index,
        direction=direction,
        boundary=boundary,
        buffer=DEFAULT_SETUP_SPEC.range_spec.breakout_buffer_atr * atr_at,
        known_index=_known_index(high_fact, low_fact, entry_index),
    )
    return BreakoutFacts(
        boundary=boundary,
        extension_atr=extension,
        stop_vs_boundary_atr=stop_vs,
        target_vs_boundary_atr=target_vs,
        measured_move_atr=width,
        target_vs_measured=target_ratio,
        first_breakout_index=first,
        bars_since_breakout=since,
        range_age_bars=age,
    )


def _matching(
    facts: Sequence[PivotFact],
    kind: PivotKind,
    price: float,
) -> PivotFact | None:
    matches = [
        fact
        for fact in facts
        if fact.kind is kind and _same_price(fact.price, price)
    ]
    return matches[-1] if matches else None


def _same_price(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


def _known_index(
    high_fact: PivotFact | None,
    low_fact: PivotFact | None,
    fallback: int,
) -> int:
    indexes = [
        fact.confirm_index
        for fact in (high_fact, low_fact)
        if fact is not None and fact.confirm_index is not None
    ]
    return min(max(indexes), fallback) if indexes else fallback


def _first_breakout(
    frame: ReviewFrame,
    entry_index: int,
    *,
    direction: int,
    boundary: float,
    buffer: float,
    known_index: int,
) -> tuple[int | None, int | None]:
    close = _column(frame.bars, "close")
    start = min(max(known_index, 0), entry_index)
    for j in range(start, entry_index + 1):
        if direction > 0 and float(close[j]) > boundary + buffer:
            return j, entry_index - j
        if direction < 0 and float(close[j]) < boundary - buffer:
            return j, entry_index - j
    return None, None


def _window_end(
    frame: ReviewFrame,
    record: SampleRecord,
    entry_index: int,
    spec: ReviewSpec,
) -> int:
    end = entry_index + spec.after_bars
    if record.exit_index is not None:
        end = max(end, record.exit_index + 2)
    return min(end, len(frame.bars) - 1)


def _window(
    frame: ReviewFrame,
    record: SampleRecord,
    entry_index: int,
    end_index: int,
    spec: ReviewSpec,
    context: RangeContext | None,
    follow: FollowThrough,
) -> tuple[BarView, ...]:
    opens = _column(frame.bars, "open")
    highs = _column(frame.bars, "high")
    lows = _column(frame.bars, "low")
    closes = _column(frame.bars, "close")
    times = _times(frame)
    start = max(0, entry_index - spec.table_before)
    end = min(end_index, entry_index + spec.table_after)
    boundary = (
        None
        if context is None
        else (context.high if record.direction > 0 else context.low)
    )
    markers = _markers(
        entry_index,
        follow,
        closes,
        boundary,
        record.direction,
        start,
        end,
    )
    return tuple(
        BarView(
            index=j,
            time=int(times[j]),
            open=float(opens[j]),
            high=float(highs[j]),
            low=float(lows[j]),
            close=float(closes[j]),
            atr=float(frame.atr[j]),
            marker=markers.get(j),
        )
        for j in range(start, end + 1)
    )


def _markers(
    entry_index: int,
    follow: FollowThrough,
    close: NDArray[np.float64],
    boundary: float | None,
    direction: int,
    start: int,
    end: int,
) -> dict[int, str]:
    """K 线标记；同一根只显示优先级最高的一项。"""
    markers: dict[int, str] = {}
    if boundary is not None:
        for j in range(start, end + 1):
            beyond = (
                float(close[j]) > boundary
                if direction > 0
                else float(close[j]) < boundary
            )
            if beyond:
                markers[j] = "越界"
                break
    for offset, label in (
        (follow.bars_to_reentry, "收回"),
        (follow.bars_to_target_wick, "目标"),
        (follow.bars_to_stop_wick, "止损"),
        (0, "入场"),
    ):
        if offset is not None and start <= entry_index + offset <= end:
            markers[entry_index + offset] = label
    return markers


def _lower_view(
    record: SampleRecord,
    lower: ReviewFrame | None,
    spec: ReviewSpec,
    *,
    range_high: float | None,
    range_low: float | None,
) -> TimeframeView | None:
    if lower is None:
        return None
    entry_seconds = _INTERVAL_SECONDS.get(record.interval)
    lower_seconds = _INTERVAL_SECONDS.get(lower.interval)
    if entry_seconds is None or lower_seconds is None:
        return None
    as_of = last_closed_at(
        lower, record.trigger_time + entry_seconds - lower_seconds
    )
    if as_of is None:
        return None
    facts = _facts(lower, as_of)
    state = structure_state_from_facts(facts)
    close = float(_column(lower.bars, "close")[as_of])
    atr_at = float(lower.atr[as_of])
    context = (
        range_context(facts, atr_at, close, DEFAULT_SETUP_SPEC.range_spec)
        if state is StructureState.RANGE
        else None
    )
    end = as_of + spec.lower_bars
    if record.exit_time is not None:
        exit_as_of = last_closed_at(
            lower, record.exit_time + entry_seconds - lower_seconds
        )
        if exit_as_of is not None:
            end = min(end, exit_as_of)
    follow = follow_through(
        lower,
        start_index=as_of,
        end_index=min(len(lower.bars) - 1, end),
        direction=record.direction,
        stop=record.stop,
        target=record.target,
        range_high=range_high,
        range_low=range_low,
    )
    stop_distance = (
        None
        if record.stop is None or not isfinite(atr_at) or atr_at <= 0.0
        else abs(record.entry - record.stop) / atr_at
    )
    return _view(
        lower,
        as_of,
        context,
        follow=follow,
        stop_distance_atr=stop_distance,
    )


def _higher_view(
    record: SampleRecord,
    higher: ReviewFrame | None,
) -> TimeframeView | None:
    if higher is None:
        return None
    higher_seconds = _INTERVAL_SECONDS.get(higher.interval)
    if higher_seconds is None:
        return None
    as_of = last_closed_at(higher, record.trigger_time - higher_seconds)
    if as_of is None:
        return None
    facts = _facts(higher, as_of)
    state = structure_state_from_facts(facts)
    close = float(_column(higher.bars, "close")[as_of])
    context = (
        range_context(
            facts,
            float(higher.atr[as_of]),
            close,
            DEFAULT_SETUP_SPEC.range_spec,
        )
        if state is StructureState.RANGE
        else None
    )
    return _view(higher, as_of, context)


def _checks(
    record: SampleRecord,
    frame: ReviewFrame,
    entry_index: int,
    entry: TimeframeView,
    breakout: BreakoutFacts,
    context: RangeContext | None,
    atr_at: float,
    triggers: Sequence[SetupTrigger],
) -> tuple[RuleCheck, ...]:
    range_spec = DEFAULT_SETUP_SPEC.range_spec
    episode = DEFAULT_EPISODE_CONFIG
    width = None if context is None else context.width_atr
    trigger = next(
        (
            item
            for item in triggers
            if item.setup_id is SetupId.RANGE_BREAKOUT
            and item.direction == record.direction
        ),
        None,
    )
    expected_location = (
        RangeLocation.BREAKOUT_UP
        if record.direction > 0
        else RangeLocation.BREAKOUT_DOWN
    )
    location_ok = context is not None and context.location is expected_location
    entry_close = (entry.close - record.entry) / max(abs(record.entry), 1e-12)
    expected_stop = record.entry - record.direction * episode.sl_atr * atr_at
    expected_target = record.entry + record.direction * episode.tp_atr * atr_at
    stop_ok = (
        record.stop is not None
        and abs(record.stop - expected_stop) <= 1e-6 * max(abs(record.entry), 1.0)
    )
    target_ok = (
        record.target is not None
        and abs(record.target - expected_target)
        <= 1e-6 * max(abs(record.entry), 1.0)
    )
    anchor_ok = any(
        pivot.confirm_index == entry_index for pivot in frame.pivots
    )
    extras_high = _as_float(record.extras.get("range_high"))
    extras_low = _as_float(record.extras.get("range_low"))
    if context is None or context.high is None or context.low is None:
        extras_ok = extras_high is None and extras_low is None
    elif extras_high is None or extras_low is None:
        extras_ok = True
    else:
        extras_ok = _close_enough(extras_high, context.high) and _close_enough(
            extras_low, context.low
        )
    extension_ok = (
        breakout.extension_atr is not None
        and breakout.extension_atr >= range_spec.breakout_buffer_atr
    )
    return (
        RuleCheck(
            name="s3_trigger",
            passed=trigger is not None,
            detail=(
                "detect_setups 在该根复现 S3 / 同方向"
                if trigger is not None
                else "detect_setups 未在该根复现 S3 / 同方向"
            ),
        ),
        RuleCheck(
            name="state_range",
            passed=entry.state is StructureState.RANGE,
            detail=f"state={entry.state.value}",
        ),
        RuleCheck(
            name="range_width",
            passed=width is not None and width >= range_spec.min_width_atr,
            detail=(
                f"width_atr={_atr(width)}（要求 ≥ {range_spec.min_width_atr:.1f}）"
            ),
        ),
        RuleCheck(
            name="breakout_location",
            passed=location_ok,
            detail=(
                "—" if context is None else f"location={context.location.value}"
            ),
        ),
        RuleCheck(
            name="breakout_buffer",
            passed=extension_ok,
            detail=(
                f"边界外 {_atr(breakout.extension_atr)} ATR"
                f"（要求 ≥ {range_spec.breakout_buffer_atr:.2f}）"
            ),
        ),
        RuleCheck(
            name="entry_is_close",
            passed=abs(entry_close) <= 1e-9,
            detail=(
                f"样本 entry={_px(record.entry)}，该根 close={_px(entry.close)}"
            ),
        ),
        RuleCheck(
            name="barrier_geometry",
            passed=stop_ok and target_ok,
            detail=(
                f"stop={_px(record.stop)}（1 ATR）/ "
                f"target={_px(record.target)}（2 ATR）"
            ),
        ),
        RuleCheck(
            name="trigger_anchor",
            passed=anchor_ok,
            detail=(
                "触发根是某个已确认折点的可知根"
                if anchor_ok
                else "触发根不是任何折点的 confirm_index，时点无法追溯"
            ),
        ),
        RuleCheck(
            name="sample_range_consistency",
            passed=extras_ok,
            detail=(
                "样本 extras 与重算区间一致"
                if extras_ok
                else "样本 extras 记录的区间边界与重算不一致"
            ),
        ),
    )


def _reasons(
    record: SampleRecord,
    entry: TimeframeView,
    breakout: BreakoutFacts,
    lower: TimeframeView | None,
    higher: TimeframeView | None,
) -> tuple[Reason, ...]:
    reasons: list[Reason] = []
    follow = entry.follow
    r_net = record.r_net
    profit = r_net is not None and r_net > 0.0
    loss = r_net is not None and r_net <= 0.0

    if profit:
        if (
            record.outcome is SampleOutcome.TARGET
            and record.bars_held is not None
            and record.bars_held <= _FAST_TARGET_BARS
        ):
            reasons.append(
                Reason(
                    code="fast_target",
                    kind=ReasonKind.PROFIT,
                    detail=(
                        f"{record.bars_held} 根内触及 2 ATR 目标，"
                        "突破后立即跟随"
                    ),
                )
            )
        if lower is not None and _same_trend(lower.state, record.direction):
            reasons.append(
                Reason(
                    code="lower_tf_aligned",
                    kind=ReasonKind.PROFIT,
                    detail=(
                        f"低周期（{lower.interval}）结构为 "
                        f"{lower.state.value}，与入场方向一致"
                    ),
                )
            )
        if follow is not None and follow.bars_to_reentry is None:
            reasons.append(
                Reason(
                    code="clean_breakout",
                    kind=ReasonKind.PROFIT,
                    detail="入场后收盘从未回到区间内，突破保持",
                )
            )
        if (
            record.mfe_atr is not None
            and record.mfe_atr >= DEFAULT_EPISODE_CONFIG.tp_atr + 0.5
        ):
            reasons.append(
                Reason(
                    code="mfe_beyond_target",
                    kind=ReasonKind.PROFIT,
                    detail=(
                        f"MFE {_atr(record.mfe_atr)} ATR，"
                        f"超出 2 ATR 目标 {_atr(record.mfe_atr - 2.0)} ATR"
                    ),
                )
            )
        if record.label_atr is not None and record.label_atr < 0.0:
            reasons.append(
                Reason(
                    code="target_then_adverse",
                    kind=ReasonKind.CAUTION,
                    detail=(
                        f"目标先到，但段末相对入场不利 "
                        f"{_atr(abs(record.label_atr))} ATR，"
                        "固定目标之外的行情已经反向"
                    ),
                )
            )
    if loss:
        if follow is not None and follow.bars_to_stop_wick is not None:
            if follow.bars_to_stop_close is None:
                reasons.append(
                    Reason(
                        code="wick_stop",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"止损由影线触发（{follow.bars_to_stop_wick} 根），"
                            "1h 收盘从未越过止损"
                        ),
                    )
                )
            if (
                follow.bars_to_reentry is not None
                and follow.bars_to_reentry <= follow.bars_to_stop_wick
            ):
                reasons.append(
                    Reason(
                        code="reentry_invalidation",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"入场后 {follow.bars_to_reentry} 根收盘收回区间内，"
                            f"{follow.bars_to_stop_wick} 根触发止损；"
                            "规则没有“收回区间即离场”"
                        ),
                    )
                )
            if record.mfe_atr is not None and record.mfe_atr >= _GIVE_BACK_MFE_ATR:
                reasons.append(
                    Reason(
                        code="gave_back_mfe",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"曾浮盈 {_atr(record.mfe_atr)} ATR，"
                            "全部回吐后止损；无保本 / 跟踪规则"
                        ),
                    )
                )
            elif record.mfe_atr is not None:
                reasons.append(
                    Reason(
                        code="no_follow_through",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"入场后最大有利偏移仅 {_atr(record.mfe_atr)} ATR，"
                            "没有延续"
                        ),
                    )
                )
            if record.label_atr is not None and record.label_atr < 0.0:
                reasons.append(
                    Reason(
                        code="segment_adverse",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"到下一个折点确认时，价格相对入场不利 "
                            f"{_atr(abs(record.label_atr))} ATR，"
                            "突破被结构否定"
                        ),
                    )
                )
            elif record.label_atr is not None:
                reasons.append(
                    Reason(
                        code="segment_favorable_but_stopped",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"段末方向仍有利 +{_atr(record.label_atr)} ATR，"
                            "但 1 ATR 止损先被触发"
                        ),
                    )
                )
            if (
                lower is not None
                and lower.follow is not None
                and lower.follow.bars_to_stop_wick is not None
            ):
                close_text = (
                    "从未越过"
                    if lower.follow.bars_to_stop_close is None
                    else f"{lower.follow.bars_to_stop_close} 根后越过"
                )
                reasons.append(
                    Reason(
                        code="lower_tf_wick_stop",
                        kind=ReasonKind.LOSS,
                        detail=(
                            f"低周期（{lower.interval}）"
                            f"{lower.follow.bars_to_stop_wick} 根触及止损；"
                            f"至 {record.interval} 出场，收盘{close_text}止损"
                        ),
                    )
                )
        elif record.label_atr is not None and record.label_atr < 0.0:
            reasons.append(
                Reason(
                    code="segment_adverse_timeout",
                    kind=ReasonKind.LOSS,
                    detail=(
                        f"未触及屏障，段末不利 "
                        f"{_atr(abs(record.label_atr))} ATR 后时间出场"
                    ),
                )
            )

    if profit and not any(
        reason.kind is ReasonKind.PROFIT for reason in reasons
    ):
        reasons.append(
            Reason(
                code="profitable",
                kind=ReasonKind.PROFIT,
                detail=(
                    f"{record.outcome.value} 出场，R={_signed(record.r_net)}；"
                    "没有更细的跟随信号"
                ),
            )
        )
    if loss and not any(reason.kind is ReasonKind.LOSS for reason in reasons):
        reasons.append(
            Reason(
                code="unclassified_loss",
                kind=ReasonKind.LOSS,
                detail=(
                    f"outcome={record.outcome.value}，"
                    f"R={_signed(record.r_net)}，"
                    f"段末 {_label_text(record)}"
                ),
            )
        )

    if (
        breakout.extension_atr is not None
        and breakout.extension_atr > _LATE_ENTRY_ATR
    ):
        reasons.append(
            Reason(
                code="late_entry",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"入场已在边界外 {_atr(breakout.extension_atr)} ATR，"
                    f"超过 {_LATE_ENTRY_ATR:.1f} ATR；剩余空间被压缩"
                ),
            )
        )
    if (
        breakout.stop_vs_boundary_atr is not None
        and breakout.stop_vs_boundary_atr < 0.0
    ):
        reasons.append(
            Reason(
                code="stop_inside_range",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"1 ATR 止损整体落在区间内部"
                    f"（距边界 {_atr(abs(breakout.stop_vs_boundary_atr))} ATR），"
                    "结构上不是有效失效位"
                ),
            )
        )
    if (
        breakout.range_age_bars is not None
        and breakout.range_age_bars > _STALE_RANGE_BARS
    ):
        reasons.append(
            Reason(
                code="stale_range",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"区间极值距入场 {breakout.range_age_bars} 根，"
                    f"超过 {_STALE_RANGE_BARS} 根；边界由较久远的折点定义"
                ),
            )
        )
    if (
        entry.range is not None
        and entry.range.width_atr is not None
        and entry.range.width_atr >= _WIDE_RANGE_ATR
    ):
        reasons.append(
            Reason(
                code="wide_range",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"区间宽 {_atr(entry.range.width_atr)} ATR，"
                    "而止损 1 ATR、目标 2 ATR，括号相对区间过窄"
                ),
            )
        )
    if (
        breakout.target_vs_measured is not None
        and breakout.target_vs_measured < _SHORT_OF_MEASURED
    ):
        reasons.append(
            Reason(
                code="target_short_of_measured",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"2 ATR 目标只覆盖测量幅度的 "
                    f"{breakout.target_vs_measured:.0%}，"
                    "未按区间宽度设目标"
                ),
            )
        )
    if lower is not None and _opposite_trend(lower.state, record.direction):
        reasons.append(
            Reason(
                code="lower_tf_conflict",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"低周期（{lower.interval}）结构为 {lower.state.value}，"
                    "与入场方向相反"
                ),
            )
        )
    if higher is not None and (
        _opposite_trend(higher.state, record.direction)
        or _opposite_ema(higher.ema_side, record.direction)
    ):
        conflict = (
            "结构与入场方向相反"
            if _opposite_trend(higher.state, record.direction)
            else "EMA 位于入场方向的反侧"
        )
        reasons.append(
            Reason(
                code="htf_counter",
                kind=ReasonKind.CAUTION,
                detail=(
                    f"高周期（{higher.interval}）结构 {higher.state.value} / "
                    f"{higher.ema_side.value}；{conflict}"
                ),
            )
        )

    unique: dict[str, Reason] = {}
    for reason in reasons:
        unique.setdefault(reason.code, reason)
    return tuple(unique.values())


def _same_trend(state: StructureState, direction: int) -> bool:
    return (
        direction > 0
        and state is StructureState.UPTREND
        or direction < 0
        and state is StructureState.DOWNTREND
    )


def _opposite_trend(state: StructureState, direction: int) -> bool:
    return (
        direction > 0
        and state is StructureState.DOWNTREND
        or direction < 0
        and state is StructureState.UPTREND
    )


def _opposite_ema(side: TrendSide, direction: int) -> bool:
    return (
        direction > 0
        and side is TrendSide.BELOW
        or direction < 0
        and side is TrendSide.ABOVE
    )


def _ema_side(close: float, ema: float | None) -> TrendSide:
    if ema is None or not isfinite(ema):
        return TrendSide.NA
    return TrendSide.ABOVE if close > ema else TrendSide.BELOW


def _summary_bullets(
    summary: ReviewSummary,
    reviews: Sequence[SampleReview],
) -> list[str]:
    if summary.count == 0:
        return ["没有样本。"]

    bullets: list[str] = []
    if summary.failed_checks == 0:
        bullets.append(
            f"规则：{summary.reproduced}/{summary.count} 笔复现 S3，"
            "state / 宽度 / 突破缓冲 / 方向 / 入场价 / 屏障几何全部通过；"
            "没有规则误触发。"
        )
    else:
        violations = [
            f"{review.record.symbol} {check.name}"
            for review in reviews
            for check in review.checks
            if not check.passed
        ]
        bullets.append(
            f"规则：{summary.failed_checks} 项核对失败（" + "、".join(violations) + "）。"
        )

    bullets.append(
        f"入场位置：边界外 {_atr(summary.extension_min)}–"
        f"{_atr(summary.extension_max)} ATR（中位 {_atr(summary.extension_median)}）；"
        f"{summary.late_entries} 笔超过 {_LATE_ENTRY_ATR:.1f} ATR。"
    )
    bullets.append(
        f"止损结构：{summary.stop_inside_range}/{summary.count} 笔的 1 ATR 止损"
        "整体落在区间内部，止损距离没有锚定区间边界。"
    )
    bullets.append(
        f"亏损：{summary.wick_stops}/{summary.losses} 笔影线止损，"
        f"{summary.reentry_losses}/{summary.losses} 笔先收回区间，"
        f"{summary.segment_adverse_losses}/{summary.losses} 笔段末方向不利。"
    )
    bullets.append(
        f"跟随：盈利 MFE 下限 {_atr(summary.winner_mfe_min)} ATR，"
        f"亏损 MFE 上限 {_atr(summary.loser_mfe_max)} ATR；"
        "结果几乎由入场后是否立即跟随决定。"
    )
    bullets.append(
        f"区间：{summary.stale_ranges}/{summary.count} 笔的极值年龄超过 "
        f"{_STALE_RANGE_BARS} 根，{summary.wide_ranges}/{summary.count} 笔宽度 ≥ "
        f"{_WIDE_RANGE_ATR:.0f} ATR；而止损固定 1 ATR、目标固定 2 ATR。"
    )
    bullets.append(
        "结论：触发规则没有失效；问题集中在固定 1/2 ATR 括号与宽区间不匹配。"
        "这是出场与仓位设计问题，不是继续放宽 S3 触发条件能修的；"
        "任何改法必须作为新 spec 重新走证据流程。"
    )
    return bullets


def _render_sample(number: int, review: SampleReview) -> list[str]:
    record = review.record
    outcome = {
        SampleOutcome.TARGET: "目标",
        SampleOutcome.STOP: "止损",
        SampleOutcome.TIMEOUT: "时间",
        SampleOutcome.OPEN: "未平",
        SampleOutcome.UNRESOLVED: "未判定",
    }[record.outcome]
    lines: list[str] = [
        "",
        (
            f"## {number:02d} · {record.symbol} {record.interval} · "
            f"{_direction(record.direction)} · {outcome} {_signed(record.r_net)}R"
        ),
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        f"| 样本 | `{record.sample_id}` |",
        f"| 触发 | {_utc(record.trigger_time)}（idx {record.trigger_index}） |",
        f"| 入场 | {_px(record.entry)}（{record.interval} 收盘） |",
        f"| 止损 / 目标 | {_px(record.stop)}（1 ATR）/ {_px(record.target)}（2 ATR） |",
        f"| ATR | {_px(review.entry.atr)} |",
        f"| 出场 | {_exit_text(record)} |",
        f"| MFE / MAE | {_atr(record.mfe_atr)} / {_atr(record.mae_atr)} ATR |",
        f"| 段末（至下一折点） | {_label_text(record)} |",
        f"| regime | {record.regime} |",
        "",
        "### 入场结构（as-of）",
        "",
    ]
    lines.extend(_render_structure(review))
    lines.extend(["", "### 入场几何", ""])
    lines.extend(_render_geometry(review))
    lines.extend(["", "### 规则核对", "", "| 规则 | 结果 | 实测 |", "| --- | --- | --- |"])
    for check in review.checks:
        lines.append(
            f"| {check.name} | {'通过' if check.passed else '失败'} | {check.detail} |"
        )
    lines.extend(["", "### 前后 K 线", "", "| idx | 时间 | O | H | L | C | 标记 |", "| --- | --- | --- | --- | --- | --- | --- |"])
    for bar in review.window:
        lines.append(
            f"| {bar.index} | {_utc_short(bar.time)} | {_px(bar.open)} | "
            f"{_px(bar.high)} | {_px(bar.low)} | {_px(bar.close)} | "
            f"{bar.marker or ''} |"
        )
    if review.pivots_around:
        lines.extend(["", "### 前后折点", "", "| idx | 时间 | 类型 | 价格 | 标签 | 确认于 | 入场时已知 |", "| --- | --- | --- | --- | --- | --- | --- |"])
        for pivot in review.pivots_around:
            lines.append(
                f"| {pivot.index} | {_utc_short(pivot.time)} | "
                f"{'高' if pivot.kind is PivotKind.HIGH else '低'} | "
                f"{_px(pivot.price)} | {pivot.label.value} | "
                f"{pivot.confirm_index if pivot.confirm_index is not None else '—'} | "
                f"{'✓' if pivot.known_at_entry else '—'} |"
            )
    if review.lower is not None:
        lines.extend(["", f"### 低周期（{review.lower.interval}）", ""])
        lines.extend(_render_timeframe(review.lower, with_follow=True))
    if review.higher is not None:
        lines.extend(["", f"### 高周期（{review.higher.interval}）", ""])
        lines.extend(_render_timeframe(review.higher, with_follow=False))
    lines.extend(["", "### 原因", ""])
    lines.extend(_render_reasons(review.reasons))
    return lines


def _render_structure(review: SampleReview) -> list[str]:
    entry = review.entry
    lines = [
        (
            f"- 状态：{_STATE_LABEL[entry.state]}（{entry.state.value}） · "
            f"{_EMA_LABEL[entry.ema_side]} · regime {review.record.regime}"
        ),
        f"- 收盘 / ATR：{_px(entry.close)} / {_px(entry.atr)}",
    ]
    context = entry.range
    if context is None:
        lines.append("- 区间：无（state 不是 range，S3 不应触发）")
    else:
        lines.append(
            f"- 区间：{_px(context.low)} – {_px(context.high)}，"
            f"宽 {_atr(context.width_atr)} ATR · {context.shape.value} · "
            f"{context.location.value} · 触碰 上{context.upper_touches}/下{context.lower_touches}"
        )
        lines.append(
            f"- 区间标签序列：{' → '.join(context.label_sequence) or '—'}"
        )
    breakout = review.breakout
    if breakout.range_age_bars is not None:
        lines.append(f"- 区间极值年龄：{breakout.range_age_bars} 根")
    lines.append(
        "- as-of 最近折点："
        + (
            "、".join(
                f"{pivot.label.value}({_px(pivot.price)})" for pivot in entry.pivots
            )
            or "—"
        )
    )
    return lines


def _render_geometry(review: SampleReview) -> list[str]:
    record = review.record
    breakout = review.breakout
    direction = record.direction
    side = "上轨" if direction > 0 else "下轨"
    if breakout.boundary is None or breakout.extension_atr is None:
        return ["- 无法计算突破几何（入场时没有可用区间）。"]

    lines = [
        (
            f"- 收盘 {_px(review.entry.close)} 位于{side} {_px(breakout.boundary)} "
            f"外侧 {_atr(breakout.extension_atr)} ATR"
            f"（规则要求 ≥ {DEFAULT_SETUP_SPEC.range_spec.breakout_buffer_atr:.2f}）"
        ),
    ]
    if breakout.first_breakout_index is not None:
        lines.append(
            f"- 首个越界收盘：idx {breakout.first_breakout_index}，"
            f"入场滞后 {breakout.bars_since_breakout} 根"
        )
    else:
        lines.append("- 首个越界收盘：未在区间可知后找到（入场根之前没有同向越界收盘）")
    if breakout.stop_vs_boundary_atr is not None:
        position = "外侧" if breakout.stop_vs_boundary_atr >= 0 else "内侧"
        lines.append(
            f"- 止损 {_px(record.stop)} 位于{side}{position} "
            f"{_atr(abs(breakout.stop_vs_boundary_atr))} ATR"
        )
    if breakout.target_vs_boundary_atr is not None:
        ratio = (
            ""
            if breakout.target_vs_measured is None
            else f"（测量幅度 {_atr(breakout.measured_move_atr)} ATR 的 "
            f"{breakout.target_vs_measured:.0%}）"
        )
        lines.append(
            f"- 目标 {_px(record.target)} 位于{side}外侧 "
            f"{_atr(breakout.target_vs_boundary_atr)} ATR{ratio}"
        )
    if record.distance_to_boundary_atr is not None:
        lines.append(
            f"- 样本字段 `distance_to_boundary_atr={_atr(record.distance_to_boundary_atr)}` "
            "记录的是入场到区间另一侧的距离（≈区间宽度 + 突破幅度），"
            "不是到突破边界的距离；上文的边界外距离为 `extension_atr`。"
        )
    return lines


def _render_timeframe(view: TimeframeView, *, with_follow: bool) -> list[str]:
    lines = [
        (
            f"- as-of {_utc(view.as_of_time)}（idx {view.as_of_index}）· "
            f"状态 {_STATE_LABEL[view.state]}（{view.state.value}）· "
            f"{_EMA_LABEL[view.ema_side]} · 收盘 {_px(view.close)} · "
            f"ATR {_px(view.atr)}"
        ),
    ]
    if view.range is not None:
        lines.append(
            f"- 区间：{_px(view.range.low)} – {_px(view.range.high)}，"
            f"宽 {_atr(view.range.width_atr)} ATR · {view.range.location.value}"
        )
    if view.pivots:
        lines.append(
            "- 最近折点："
            + "、".join(
                f"{pivot.label.value}({_px(pivot.price)})" for pivot in view.pivots
            )
        )
    follow = view.follow
    if with_follow and follow is not None:
        parts: list[str] = []
        if follow.bars_to_stop_wick is not None:
            close_text = (
                "从未"
                if follow.bars_to_stop_close is None
                else f"{follow.bars_to_stop_close} 根后"
            )
            parts.append(
                f"{follow.bars_to_stop_wick} 根触及止损（收盘{close_text}越过）"
            )
        if follow.bars_to_reentry is not None:
            parts.append(f"{follow.bars_to_reentry} 根收盘收回区间内")
        if follow.bars_to_target_wick is not None:
            parts.append(f"{follow.bars_to_target_wick} 根触及目标")
        if view.stop_distance_atr is not None:
            parts.append(
                f"止损 = {_atr(view.stop_distance_atr)} × {view.interval} ATR"
            )
        if parts:
            lines.append("- 入场后：" + "；".join(parts))
        else:
            lines.append("- 入场后：观察窗口内未触及屏障，也未收回区间")
    return lines


def _render_reasons(reasons: Sequence[Reason]) -> list[str]:
    if not reasons:
        return ["- 无。"]
    groups: list[tuple[ReasonKind, str]] = [
        (ReasonKind.PROFIT, "**盈利原因**"),
        (ReasonKind.LOSS, "**亏损原因**"),
        (ReasonKind.CAUTION, "**结构观察**"),
    ]
    lines: list[str] = []
    for kind, title in groups:
        items = [reason for reason in reasons if reason.kind is kind]
        if not items:
            continue
        if lines:
            lines.append("")
        lines.append(title)
        lines.append("")
        for reason in items:
            lines.append(f"- `{reason.code}`：{reason.detail}")
    return lines


def _exit_text(record: SampleRecord) -> str:
    if record.exit_time is None:
        return "未出场"
    parts = [_utc(record.exit_time), _px(record.exit_price)]
    if record.bars_held is not None:
        parts.append(f"{record.bars_held} 根")
    return " · ".join(parts)


def _label_text(record: SampleRecord) -> str:
    if record.label_atr is None:
        return "—"
    sign = "有利" if record.label_atr > 0 else "不利"
    return f"{_signed(record.label_atr)} ATR（{sign}）"


def _direction(direction: int) -> str:
    return "做多" if direction > 0 else "做空"


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _atr(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _px(value: float | None) -> str:
    return "—" if value is None else f"{value:.8g}"


def _utc(timestamp: int | None) -> str:
    if timestamp is None:
        return "—"
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _utc_short(timestamp: int | None) -> str:
    if timestamp is None:
        return "—"
    return datetime.fromtimestamp(timestamp, UTC).strftime("%m-%d %H:%M")


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _close_enough(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


def _view_to_dict(view: TimeframeView) -> dict[str, object]:
    return {
        "interval": view.interval,
        "as_of_index": view.as_of_index,
        "as_of_time": view.as_of_time,
        "close": view.close,
        "atr": view.atr,
        "ema": view.ema,
        "ema_side": view.ema_side.value,
        "state": view.state.value,
        "range": (
            None
            if view.range is None
            else {
                "shape": view.range.shape.value,
                "location": view.range.location.value,
                "high": view.range.high,
                "low": view.range.low,
                "width_atr": view.range.width_atr,
                "upper_touches": view.range.upper_touches,
                "lower_touches": view.range.lower_touches,
                "label_sequence": list(view.range.label_sequence),
            }
        ),
        "pivots": [_pivot_to_dict(pivot) for pivot in view.pivots],
        "follow": (
            None
            if view.follow is None
            else {
                "interval": view.follow.interval,
                "atr": view.follow.atr,
                "bars_to_stop_wick": view.follow.bars_to_stop_wick,
                "bars_to_stop_close": view.follow.bars_to_stop_close,
                "bars_to_reentry": view.follow.bars_to_reentry,
                "bars_to_target_wick": view.follow.bars_to_target_wick,
                "mfe_atr": view.follow.mfe_atr,
                "mae_atr": view.follow.mae_atr,
            }
        ),
        "stop_distance_atr": view.stop_distance_atr,
    }


def _pivot_to_dict(pivot: PivotView) -> dict[str, object]:
    return {
        "index": pivot.index,
        "time": pivot.time,
        "price": pivot.price,
        "kind": "high" if pivot.kind is PivotKind.HIGH else "low",
        "label": pivot.label.value,
        "confirm_index": pivot.confirm_index,
        "known_at_entry": pivot.known_at_entry,
        "amplitude_atr": pivot.amplitude_atr,
    }


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def _read_frame(data_dir: Path, symbol: str, interval: str) -> ReviewFrame:
    path = spot_path(symbol, interval, data_dir=data_dir)
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存：{path}")
    raw = pd.read_parquet(path).reset_index(drop=True)
    return prepare_frame(raw, interval)


def _read_optional_frame(
    data_dir: Path,
    symbol: str,
    interval: str,
) -> ReviewFrame | None:
    path = spot_path(symbol, interval, data_dir=data_dir)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    return prepare_frame(raw, interval)


if __name__ == "__main__":
    main()
