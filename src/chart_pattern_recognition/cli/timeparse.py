"""CLI 时间窗口：UTC 解析、周期对齐、as-of 定位。

内部一律使用 epoch 秒；输入无时区后缀时按 UTC 解释，`--tz` 只影响展示。
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..core.intervals import bar_open, bars_between, shift_open, validate_interval
from .errors import CliError, ExitCode

DEFAULT_BARS = 500
DEFAULT_BEFORE = 300
DEFAULT_AFTER = 120


@dataclass(frozen=True, slots=True)
class TimeRange:
    """闭区间 `[start, end]`，两端都已对齐到 K 线周期。"""

    start: int
    end: int
    interval: str

    @property
    def bars(self) -> int:
        """区间内按周期计算的 K 线根数（至少 1）。"""
        return max(1, bars_between(self.interval, self.start, self.end))


@dataclass(frozen=True, slots=True)
class EpisodeRange:
    """回放窗口：`as_of` 是决策根，前后各保留一段上下文。"""

    start: int
    end: int
    as_of: int
    interval: str

    @property
    def before(self) -> int:
        return max(0, bars_between(self.interval, self.start, self.as_of) - 1)

    @property
    def after(self) -> int:
        return max(0, bars_between(self.interval, self.as_of, self.end) - 1)


def parse_utc(value: str) -> int:
    """把 ISO 风格时间解析为 epoch 秒；无时区时按 UTC。

    Raises
    ------
    CliError
        空字符串或无法解析。
    """
    text = value.strip()
    if not text:
        raise CliError("时间不能为空", ExitCode.USAGE)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise CliError(f"无法解析时间：{value!r}", ExitCode.USAGE) from exc
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return int(stamp.timestamp())


def is_date_only(value: str) -> bool:
    """`YYYY-MM-DD` 形式（不含时间）。"""
    text = value.strip()
    return len(text) == 10 and text[4] == "-" and text[7] == "-"


def _require_interval(interval: str) -> None:
    """CLI 周期校验；未知周期转为参数错误。"""
    try:
        validate_interval(interval)
    except ValueError as exc:
        raise CliError(f"不支持的周期：{interval}", ExitCode.USAGE) from exc


def _last_closed_open(interval: str, now: int) -> int:
    """最新一根已收盘 K 线的 open_time；月线按日历月回退。"""
    return shift_open(interval, bar_open(interval, now), -1)


def _aligned_end(interval: str, text: str) -> int:
    """`--end` 对齐：只给日期时取当天最后一根，否则取包含该时刻的 K 线。"""
    stamp = parse_utc(text)
    if is_date_only(text):
        stamp += 86_399
    return bar_open(interval, stamp)


def resolve_range(
    *,
    start: str | None,
    end: str | None,
    last: int | None,
    now: int,
    interval: str,
    default_bars: int = DEFAULT_BARS,
) -> TimeRange:
    """解析 `--start/--end/--last`，返回对齐后的闭区间。

    `--last N` 取最近 N 根已收盘 K 线；`--end` 只给日期时取到当天最后一根。
    """
    _require_interval(interval)
    if last is not None and last <= 0:
        raise CliError("--last 必须为正整数", ExitCode.USAGE)
    if last is not None and (start is not None or end is not None):
        raise CliError("--last 不能与 --start/--end 同时使用", ExitCode.USAGE)

    latest_closed = _last_closed_open(interval, now)
    if last is not None:
        return TimeRange(
            max(0, shift_open(interval, latest_closed, -(last - 1))),
            latest_closed,
            interval,
        )

    if start is None and end is None:
        return TimeRange(
            max(0, shift_open(interval, latest_closed, -(default_bars - 1))),
            latest_closed,
            interval,
        )

    if end is None:
        assert start is not None
        start_sec = bar_open(interval, parse_utc(start))
        end_sec = latest_closed
    elif start is None:
        end_sec = _aligned_end(interval, end)
        start_sec = max(0, shift_open(interval, end_sec, -(default_bars - 1)))
    else:
        start_sec = bar_open(interval, parse_utc(start))
        end_sec = _aligned_end(interval, end)

    if start_sec > end_sec:
        raise CliError(
            f"起始时间晚于结束时间：{start_sec} > {end_sec}",
            ExitCode.USAGE,
        )
    return TimeRange(start_sec, end_sec, interval)


def resolve_episode(
    *,
    at: str,
    before: int,
    after: int,
    interval: str,
) -> EpisodeRange:
    """回放窗口：`at` 所在 K 线为决策根，前后各取 N 根上下文。

    `--at` 表示“看这一根 K 线的收盘”，因此该根的 close 视为已知；这是回放语义，
    与严格 as-of（`time + step <= at`）不同，帮助文本中必须写明。
    """
    if before < 0 or after < 0:
        raise CliError("--before/--after 不能为负", ExitCode.USAGE)
    _require_interval(interval)
    as_of = bar_open(interval, parse_utc(at))
    return EpisodeRange(
        start=max(0, shift_open(interval, as_of, -before)),
        end=shift_open(interval, as_of, after),
        as_of=as_of,
        interval=interval,
    )


def as_of_index(times: Sequence[int], at: int) -> int:
    """最后一个 `time <= at` 的下标；没有则抛数据错误。"""
    index = bisect_right(times, at) - 1
    if index < 0:
        raise CliError("窗口内没有 <= --at 的 K 线", ExitCode.DATA)
    return index


def format_time(seconds: int, tz: str = "UTC", pattern: str = "%Y-%m-%d %H:%M") -> str:
    """按展示时区格式化 epoch 秒。"""
    try:
        zone = ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise CliError(f"未知时区：{tz}", ExitCode.USAGE) from exc
    return datetime.fromtimestamp(seconds, tz=UTC).astimezone(zone).strftime(pattern)


def format_iso(seconds: int) -> str:
    """UTC ISO 时间，用于 JSON。"""
    return datetime.fromtimestamp(seconds, tz=UTC).isoformat()


def format_span(start: int, end: int, tz: str = "UTC") -> str:
    """展示区间：`YYYY-MM-DD HH:MM → YYYY-MM-DD HH:MM TZ`。"""
    return f"{format_time(start, tz)} → {format_time(end, tz)} {tz}"


def format_duration(seconds: int) -> str:
    """把秒数格式化为 `2d 3h` / `1h 05m`。"""
    seconds = max(0, seconds)
    days, rest = divmod(seconds, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"
