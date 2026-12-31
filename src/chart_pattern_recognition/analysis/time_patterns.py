"""短时段规律：北京时间小时桶、5 日同向候选、年龄与成本结算。

口径（`transient-time-pattern-v1`）：

- 只使用 1h K 线；每个北京时间小时为一个桶，桶收益 = `close / open - 1`。
- 对每个品种 × 北京时间小时，回看过去 `lookback_days` 个完整日期；
  至少 `min_same_days` 天同向，且方向均值 ≥ `min_edge_multiple × 往返成本`，
  才在次日同一小时生成候选。
- 候选方向 = 多数方向；候选只用于次日，生成时不得使用次日数据。
- 年龄 = 同品种 × 小时 × 方向的候选连续出现天数；中断或反向即重置。
- 结算：入场 = 桶开盘，出场 = 桶收盘；毛收益 = `direction × 桶收益`，
  净收益 = 毛收益 − 往返成本；`net > 0` 才算命中。

本模块只做结构事实与统计输入，不产生交易信号、不计算组合收益、不写 evidence。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

__all__ = [
    "DEFAULT_TIME_PATTERN_SPEC",
    "SettledCandidate",
    "SettlementStatus",
    "TimeBucket",
    "TimePatternCandidate",
    "TimePatternSettlement",
    "TimePatternSpec",
    "build_buckets",
    "generate_candidates",
    "settle_candidate",
    "settle_candidates",
]


class SettlementStatus(StrEnum):
    """候选结算状态。"""

    SETTLED = "settled"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class TimePatternSpec:
    """短时段规律参数；`transient-time-pattern-v1` 之后不得原地调参。"""

    version: str = "transient-time-pattern-v1"
    lookback_days: int = 5
    min_same_days: int = 4
    min_edge_multiple: float = 2.0
    fee: float = 0.0005
    slippage: float = 0.0002
    timezone_offset_hours: int = 8
    buckets_per_day: int = 24

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.lookback_days < 2:
            raise ValueError("lookback_days 必须至少为 2")
        if not 1 <= self.min_same_days <= self.lookback_days:
            raise ValueError("min_same_days 必须在 [1, lookback_days] 内")
        if self.min_edge_multiple <= 0.0:
            raise ValueError("min_edge_multiple 必须为正")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")
        if not -12 <= self.timezone_offset_hours <= 14:
            raise ValueError("timezone_offset_hours 必须在 [-12, 14] 内")
        if self.buckets_per_day != 24:
            raise ValueError("v1 只支持 24 个小时桶")

    @property
    def round_trip_cost(self) -> float:
        """往返成本：单边手续费 + 滑点各计两次。"""
        return 2.0 * (self.fee + self.slippage)

    @property
    def min_directional_mean(self) -> float:
        """生成候选所需的方向均值下限。"""
        return self.min_edge_multiple * self.round_trip_cost


DEFAULT_TIME_PATTERN_SPEC = TimePatternSpec()


@dataclass(frozen=True, slots=True)
class TimeBucket:
    """一个北京时间小时桶。"""

    symbol: str
    bucket_date: date
    beijing_hour: int
    entry_time: int
    exit_time: int
    open: float
    close: float
    bucket_return: float


@dataclass(frozen=True, slots=True)
class TimePatternCandidate:
    """一次次日同小时的方向候选。"""

    symbol: str
    bucket_date: date
    beijing_hour: int
    entry_time: int
    exit_time: int
    direction: int
    up_days: int
    down_days: int
    mean_return: float
    directional_mean: float
    age_days: int
    cost: float

    @property
    def key(self) -> str:
        """台账键：`{symbol}:{bucket_date}:{hour}`，市场前缀由报告层添加。"""
        return (
            f"{self.symbol}:{self.bucket_date.isoformat()}:"
            f"{self.beijing_hour:02d}"
        )


@dataclass(frozen=True, slots=True)
class TimePatternSettlement:
    """候选结算结果。"""

    status: SettlementStatus
    gross_return: float | None
    net_return: float | None
    hit: bool | None


@dataclass(frozen=True, slots=True)
class SettledCandidate:
    """候选 + 结算的配对。"""

    candidate: TimePatternCandidate
    settlement: TimePatternSettlement


def build_buckets(
    symbol: str,
    time: ArrayLike,
    open_price: ArrayLike,
    close_price: ArrayLike,
    spec: TimePatternSpec = DEFAULT_TIME_PATTERN_SPEC,
) -> list[TimeBucket]:
    """把 1h K 线映射为北京时间小时桶。

    同一 (北京日期, 小时) 只保留输入中最后一根；无效价格跳过。
    """
    times = np.asarray(time, dtype=np.int64).reshape(-1)
    opens = np.asarray(open_price, dtype=np.float64).reshape(-1)
    closes = np.asarray(close_price, dtype=np.float64).reshape(-1)
    if not (times.size == opens.size == closes.size):
        raise ValueError("time / open / close 长度必须一致")

    by_bucket: dict[tuple[date, int], TimeBucket] = {}
    for raw_time, open_value, close_value in zip(
        times, opens, closes, strict=True
    ):
        entry_time = int(raw_time)
        open_float = float(open_value)
        close_float = float(close_value)
        if (
            not isfinite(open_float)
            or not isfinite(close_float)
            or open_float <= 0.0
            or close_float <= 0.0
        ):
            continue
        beijing = datetime.fromtimestamp(entry_time, tz=UTC) + timedelta(
            hours=spec.timezone_offset_hours
        )
        bucket = TimeBucket(
            symbol=symbol,
            bucket_date=beijing.date(),
            beijing_hour=beijing.hour,
            entry_time=entry_time,
            exit_time=entry_time + 3_600,
            open=open_float,
            close=close_float,
            bucket_return=close_float / open_float - 1.0,
        )
        by_bucket[(bucket.bucket_date, bucket.beijing_hour)] = bucket

    return sorted(by_bucket.values(), key=lambda item: item.entry_time)


def generate_candidates(
    buckets: Sequence[TimeBucket],
    spec: TimePatternSpec = DEFAULT_TIME_PATTERN_SPEC,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[TimePatternCandidate]:
    """按冻结规则生成次日候选。

    `start_date` / `end_date` 只裁剪输出；年龄上下文仍使用完整输入，
    因此窗口首日也能得到正确的连续天数。
    """
    by_symbol: dict[str, list[TimeBucket]] = {}
    for bucket in buckets:
        by_symbol.setdefault(bucket.symbol, []).append(bucket)

    candidates: list[TimePatternCandidate] = []
    for symbol, items in by_symbol.items():
        candidates.extend(
            _generate_symbol_candidates(symbol, items, spec)
        )

    if start_date is not None:
        candidates = [
            item for item in candidates if item.bucket_date >= start_date
        ]
    if end_date is not None:
        candidates = [
            item for item in candidates if item.bucket_date <= end_date
        ]
    return sorted(
        candidates,
        key=lambda item: (item.entry_time, item.symbol, item.beijing_hour),
    )


def settle_candidate(
    candidate: TimePatternCandidate,
    bucket: TimeBucket | None,
) -> TimePatternSettlement:
    """按桶开收盘结算候选；缺桶记为 missing。"""
    if (
        bucket is None
        or bucket.symbol != candidate.symbol
        or bucket.bucket_date != candidate.bucket_date
        or bucket.beijing_hour != candidate.beijing_hour
        or bucket.entry_time != candidate.entry_time
    ):
        return TimePatternSettlement(
            status=SettlementStatus.MISSING,
            gross_return=None,
            net_return=None,
            hit=None,
        )
    gross = candidate.direction * bucket.bucket_return
    net = gross - candidate.cost
    return TimePatternSettlement(
        status=SettlementStatus.SETTLED,
        gross_return=gross,
        net_return=net,
        hit=net > 0.0,
    )


def settle_candidates(
    candidates: Sequence[TimePatternCandidate],
    buckets: Sequence[TimeBucket],
) -> list[SettledCandidate]:
    """按 (symbol, 北京日期, 小时) 配对结算。"""
    index = {
        (bucket.symbol, bucket.bucket_date, bucket.beijing_hour): bucket
        for bucket in buckets
    }
    return [
        SettledCandidate(
            candidate=candidate,
            settlement=settle_candidate(
                candidate,
                index.get(
                    (
                        candidate.symbol,
                        candidate.bucket_date,
                        candidate.beijing_hour,
                    )
                ),
            ),
        )
        for candidate in candidates
    ]


def _generate_symbol_candidates(
    symbol: str,
    buckets: Sequence[TimeBucket],
    spec: TimePatternSpec,
) -> list[TimePatternCandidate]:
    index = {
        (bucket.bucket_date, bucket.beijing_hour): bucket for bucket in buckets
    }
    dates = sorted({bucket.bucket_date for bucket in buckets})
    last_direction: dict[int, int] = {}
    last_age: dict[int, int] = {}
    candidates: list[TimePatternCandidate] = []

    for day in dates:
        for hour in range(spec.buckets_per_day):
            current = index.get((day, hour))
            if current is None:
                last_direction.pop(hour, None)
                last_age.pop(hour, None)
                continue

            lookback: list[TimeBucket] = []
            complete = True
            for offset in range(1, spec.lookback_days + 1):
                item = index.get((day - timedelta(days=offset), hour))
                if item is None:
                    complete = False
                    break
                lookback.append(item)
            if not complete:
                last_direction.pop(hour, None)
                last_age.pop(hour, None)
                continue

            up_days = sum(
                1 for item in lookback if item.bucket_return > 0.0
            )
            down_days = sum(
                1 for item in lookback if item.bucket_return < 0.0
            )
            if up_days == down_days:
                last_direction.pop(hour, None)
                last_age.pop(hour, None)
                continue
            direction = 1 if up_days > down_days else -1
            same_days = max(up_days, down_days)
            if same_days < spec.min_same_days:
                last_direction.pop(hour, None)
                last_age.pop(hour, None)
                continue

            mean_return = (
                sum(item.bucket_return for item in lookback)
                / spec.lookback_days
            )
            directional_mean = direction * mean_return
            if directional_mean < spec.min_directional_mean:
                last_direction.pop(hour, None)
                last_age.pop(hour, None)
                continue

            age = (
                last_age.get(hour, 0) + 1
                if last_direction.get(hour) == direction
                else 1
            )
            last_direction[hour] = direction
            last_age[hour] = age
            candidates.append(
                TimePatternCandidate(
                    symbol=symbol,
                    bucket_date=day,
                    beijing_hour=hour,
                    entry_time=current.entry_time,
                    exit_time=current.exit_time,
                    direction=direction,
                    up_days=up_days,
                    down_days=down_days,
                    mean_return=mean_return,
                    directional_mean=directional_mean,
                    age_days=age,
                    cost=spec.round_trip_cost,
                )
            )

    return candidates
