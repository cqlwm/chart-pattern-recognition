"""纽约开盘区间突破（ORB-NY）：会话区间、首笔收盘突破与屏障成交。

预注册见 `.memory/54-preregistration-orb-ny.md`。

- 时间戳是 UTC epoch 秒；会话时钟用 `zoneinfo` 的 `America/New_York`，自动处理 DST。
- 区间 = `[start_minute, start_minute + range_minutes)` 的本地 5m K 线；
  根数不足或区间内有缺口时整天跳过。
- 入场窗口 = 区间结束后 `entry_minutes`；只做当日第一笔收盘突破。
- 止损 = 对侧区间边界；风险必须在 `[min_risk_atr, max_risk_atr]`。
- 时间屏障 = `max_hold_bars` 或当日 `session_close_minute` 取早；
  同根双触按止损；成本单边 5bp + 2bp 滑点。
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from .barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays

__all__ = [
    "DEFAULT_ORB_SPEC",
    "OrbBreakout",
    "OrbTrade",
    "SessionRange",
    "SessionRangeSpec",
    "bars_to_session_close",
    "detect_session_ranges",
    "find_breakout",
    "local_session",
    "scan_breakouts",
    "simulate_orb_trade",
]


@dataclass(frozen=True, slots=True)
class SessionRangeSpec:
    """冻结的 ORB 规则；任何字段改动都视为新 spec。"""

    version: str = "orb-ny-v1"
    label: str = "ny"
    timezone: str = "America/New_York"
    start_minute: int = 570
    range_minutes: int = 60
    entry_minutes: int = 90
    min_range_bars: int = 12
    bar_minutes: int = 5
    session_close_minute: int = 960
    max_hold_bars: int = 60
    min_risk_atr: float = 0.5
    max_risk_atr: float = 3.0
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not self.label:
            raise ValueError("label 不能为空")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"未知时区：{self.timezone}") from exc
        if not 0 <= self.start_minute < 1440:
            raise ValueError("start_minute 必须在 [0, 1440)")
        if self.bar_minutes <= 0:
            raise ValueError("bar_minutes 必须 > 0")
        if self.range_minutes <= 0 or self.range_minutes % self.bar_minutes != 0:
            raise ValueError("range_minutes 必须为正且是 bar_minutes 的整数倍")
        if self.entry_minutes <= 0 or self.entry_minutes % self.bar_minutes != 0:
            raise ValueError("entry_minutes 必须为正且是 bar_minutes 的整数倍")
        slots = self.range_minutes // self.bar_minutes
        if not 1 <= self.min_range_bars <= slots:
            raise ValueError("min_range_bars 必须在 [1, 区间根数] 内")
        if not 0 < self.session_close_minute < 1440:
            raise ValueError("session_close_minute 必须在 (0, 1440)")
        if self.start_minute + self.range_minutes + self.entry_minutes > 1440:
            raise ValueError("区间与入场窗口不得跨过本地午夜")
        if self.session_close_minute < self.start_minute + self.range_minutes:
            raise ValueError("session_close_minute 不能早于区间结束")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")
        if not 0.0 <= self.min_risk_atr < self.max_risk_atr:
            raise ValueError("风险区间非法")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("成本不能为负")


DEFAULT_ORB_SPEC = SessionRangeSpec()


@dataclass(frozen=True, slots=True)
class SessionRange:
    """一个交易日的开盘区间。"""

    session_date: date
    upper: float
    lower: float
    start_index: int
    end_index: int
    bars: int


@dataclass(frozen=True, slots=True)
class OrbBreakout:
    """当日第一笔收盘突破。"""

    range: SessionRange
    direction: int
    entry_index: int
    entry_time: int
    entry_price: float
    stop_price: float
    risk: float
    risk_atr: float


@dataclass(frozen=True, slots=True)
class OrbTrade:
    """一次 ORB 成交与屏障结果。"""

    symbol: str
    session: str
    breakout: OrbBreakout
    reward_r: float
    outcome: BarrierKind
    exit_index: int
    exit_time: int
    exit_price: float
    r_gross: float | None
    r_net: float | None
    cost_r: float
    bars_held: int


def local_session(
    times: ArrayLike,
    *,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> tuple[np.ndarray, np.ndarray]:
    """把 UTC epoch 秒映射成本地会话日期与日内分钟数。"""
    stamps = _stamps(times)
    if stamps.size == 0:
        return np.asarray([], dtype=object), np.asarray([], dtype=np.int64)
    index = pd.to_datetime(stamps, unit="s", utc=True).tz_convert(spec.timezone)
    minutes = np.asarray(index.hour, dtype=np.int64) * 60 + np.asarray(
        index.minute,
        dtype=np.int64,
    )
    return np.asarray(index.date, dtype=object), minutes


def detect_session_ranges(
    times: ArrayLike,
    high: ArrayLike,
    low: ArrayLike,
    *,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> tuple[SessionRange, ...]:
    """按本地交易日构造区间；根数不足或区间有缺口时跳过。"""
    stamps = _stamps(times)
    highs = _floats(high, "high")
    lows = _floats(low, "low")
    if not (stamps.shape == highs.shape == lows.shape):
        raise ValueError("times/high/low 长度必须一致")
    if stamps.size == 0:
        return ()

    dates, minutes = local_session(stamps, spec=spec)
    ranges: list[SessionRange] = []
    for start, end in _day_spans(dates):
        in_window = (minutes[start:end] >= spec.start_minute) & (
            minutes[start:end] < spec.start_minute + spec.range_minutes
        )
        offsets = np.flatnonzero(in_window)
        if offsets.size < spec.min_range_bars:
            continue
        first = start + int(offsets[0])
        last = start + int(offsets[-1])
        if last - first + 1 != offsets.size:
            continue
        ranges.append(
            SessionRange(
                session_date=cast(date, dates[start]),
                upper=float(np.max(highs[first : last + 1])),
                lower=float(np.min(lows[first : last + 1])),
                start_index=first,
                end_index=last,
                bars=int(offsets.size),
            )
        )
    return tuple(ranges)


def find_breakout(
    session_range: SessionRange,
    times: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> OrbBreakout | None:
    """入场窗口内首个收盘突破；首笔不满足风险区间则当日放弃。"""
    stamps = _stamps(times)
    closes = _floats(close, "close")
    atr_values = _floats(atr, "atr")
    if not (stamps.shape == closes.shape == atr_values.shape):
        raise ValueError("times/close/atr 长度必须一致")

    entry_end = _local_epoch(
        session_range.session_date,
        spec.start_minute + spec.range_minutes + spec.entry_minutes,
        spec,
    )
    start = session_range.end_index + 1
    end = int(bisect_left(stamps, entry_end)) - 1
    if start < 0 or start > end:
        return None

    for index in range(start, end + 1):
        value = float(closes[index])
        if value > session_range.upper:
            direction = 1
            stop = session_range.lower
        elif value < session_range.lower:
            direction = -1
            stop = session_range.upper
        else:
            continue

        scale = float(atr_values[index])
        if not isfinite(scale) or scale <= 0.0:
            return None
        risk = direction * (value - stop)
        risk_atr = risk / scale
        if risk <= 0.0 or not (
            spec.min_risk_atr <= risk_atr <= spec.max_risk_atr
        ):
            return None
        return OrbBreakout(
            range=session_range,
            direction=direction,
            entry_index=index,
            entry_time=int(stamps[index]),
            entry_price=value,
            stop_price=stop,
            risk=risk,
            risk_atr=risk_atr,
        )
    return None


def scan_breakouts(
    times: ArrayLike,
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    atr: ArrayLike,
    *,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> tuple[OrbBreakout, ...]:
    """逐日构造区间并取当日首笔突破。"""
    breakouts: list[OrbBreakout] = []
    for session_range in detect_session_ranges(times, high, low, spec=spec):
        breakout = find_breakout(session_range, times, close, atr, spec=spec)
        if breakout is not None:
            breakouts.append(breakout)
    return tuple(breakouts)


def bars_to_session_close(
    entry_time: int,
    *,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> int:
    """入场根之后、当地 `session_close_minute` 之前还剩几根 5m。"""
    zone = ZoneInfo(spec.timezone)
    moment = datetime.fromtimestamp(entry_time, tz=zone)
    close_moment = _local_moment(moment.date(), spec.session_close_minute, zone)
    bar_seconds = spec.bar_minutes * 60
    remaining = int(close_moment.timestamp()) - entry_time
    return remaining // bar_seconds - 1


def simulate_orb_trade(
    symbol: str,
    breakout: OrbBreakout,
    times: ArrayLike,
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    *,
    reward_r: float = 2.0,
    spec: SessionRangeSpec = DEFAULT_ORB_SPEC,
) -> OrbTrade:
    """按冻结规则模拟成交；时间屏障取 60 根与当日收盘的较早者。"""
    if not isfinite(reward_r) or reward_r <= 0.0:
        raise ValueError("reward_r 必须 > 0")
    stamps = _stamps(times)
    highs = _floats(high, "high")
    lows = _floats(low, "low")
    closes = _floats(close, "close")
    if not (stamps.shape == highs.shape == lows.shape == closes.shape):
        raise ValueError("times/high/low/close 长度必须一致")
    if breakout.entry_index < 0 or breakout.entry_index >= stamps.size:
        raise ValueError("entry_index 越界")
    if breakout.direction not in (-1, 1):
        raise ValueError("direction 必须是 1 或 -1")
    if breakout.risk <= 0.0:
        raise ValueError("risk 必须为正")

    cost_r = (
        breakout.entry_price
        * (2.0 * spec.fee + 2.0 * spec.slippage)
        / breakout.risk
    )
    max_hold = min(
        spec.max_hold_bars,
        bars_to_session_close(breakout.entry_time, spec=spec),
    )
    if max_hold < 1:
        return OrbTrade(
            symbol=symbol,
            session=spec.label,
            breakout=breakout,
            reward_r=reward_r,
            outcome=BarrierKind.TIMEOUT,
            exit_index=breakout.entry_index,
            exit_time=breakout.entry_time,
            exit_price=breakout.entry_price,
            r_gross=0.0,
            r_net=-cost_r,
            cost_r=cost_r,
            bars_held=0,
        )

    target = breakout.entry_price + breakout.direction * reward_r * breakout.risk
    outcome = simulate_barrier_arrays(
        highs,
        lows,
        closes,
        trigger_index=breakout.entry_index,
        direction=breakout.direction,
        entry=breakout.entry_price,
        stop=breakout.stop_price,
        target=target,
        spec=BarrierSpec(
            max_hold_bars=max_hold,
            fee=spec.fee,
            slippage=spec.slippage,
        ),
    )
    return OrbTrade(
        symbol=symbol,
        session=spec.label,
        breakout=breakout,
        reward_r=reward_r,
        outcome=outcome.kind,
        exit_index=outcome.exit_index,
        exit_time=int(stamps[outcome.exit_index]),
        exit_price=outcome.exit_price,
        r_gross=outcome.r_gross,
        r_net=outcome.r_net,
        cost_r=outcome.cost_r,
        bars_held=outcome.bars_held,
    )


def _stamps(values: ArrayLike) -> np.ndarray:
    array = np.asarray(values, dtype=np.int64)
    if array.ndim != 1:
        raise ValueError("times 必须是一维序列")
    if array.size > 1 and bool(np.any(np.diff(array) <= 0)):
        raise ValueError("times 必须严格递增")
    return array


def _floats(values: ArrayLike, name: str) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列")
    return array


def _day_spans(dates: np.ndarray) -> tuple[tuple[int, int], ...]:
    codes, _ = pd.factorize(dates)
    boundaries = np.flatnonzero(codes[1:] != codes[:-1]) + 1
    starts = np.concatenate((np.zeros(1, dtype=np.int64), boundaries))
    ends = np.concatenate(
        (boundaries, np.asarray([codes.size], dtype=np.int64))
    )
    return tuple((int(start), int(end)) for start, end in zip(starts, ends))


def _local_moment(
    session_date: date,
    minute_of_day: int,
    zone: ZoneInfo,
) -> datetime:
    hour, minute = divmod(minute_of_day, 60)
    return datetime(
        session_date.year,
        session_date.month,
        session_date.day,
        hour,
        minute,
        tzinfo=zone,
    )


def _local_epoch(
    session_date: date,
    minute_of_day: int,
    spec: SessionRangeSpec,
) -> int:
    moment = _local_moment(session_date, minute_of_day, ZoneInfo(spec.timezone))
    return int(moment.timestamp())
