"""K 线周期：唯一的周期清单与秒数映射。

`server/`、`cli/`、`strategy/` 共用；只依赖标准库，避免反向依赖与多处重复定义。

`1M` 是日历月，不是固定秒数：月长会变化，所有未收盘过滤、缺口检测、
分页与运行时推进都必须使用 `bar_open` / `next_open` / `bar_close` /
`shift_open` / `bars_between`，不能使用 `interval_seconds`。
"""

from __future__ import annotations

from datetime import UTC, datetime

SUPPORTED_INTERVALS: tuple[str, ...] = (
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
    "1M",
)
_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14_400,
    "6h": 21_600,
    "8h": 28_800,
    "12h": 43_200,
    "1d": 86_400,
    "3d": 259_200,
    "1w": 604_800,
}
_CALENDAR_INTERVALS = frozenset({"1M"})
_APPROX_SECONDS = 31 * 86_400


def validate_interval(interval: str) -> None:
    """校验周期是否在支持清单内。"""
    if interval not in SUPPORTED_INTERVALS:
        raise ValueError(f"未知 interval: {interval}")


def is_calendar_interval(interval: str) -> bool:
    """是否为日历周期（目前只有 1M）。"""
    return interval in _CALENDAR_INTERVALS


def interval_seconds(interval: str) -> int:
    """固定周期对应的秒数。

    Raises
    ------
    ValueError
        未知周期，或 `1M` 这类日历周期。日历周期请用 `bar_close` 等函数。
    """
    try:
        return _INTERVAL_SECONDS[interval]
    except KeyError:
        if interval in _CALENDAR_INTERVALS:
            raise ValueError(f"非固定周期: {interval}") from None
        raise ValueError(f"未知 interval: {interval}") from None


def interval_approx_seconds(interval: str) -> int:
    """用于展示估算/陈旧阈值的近似秒数；月线取 31 天。"""
    if interval in _CALENDAR_INTERVALS:
        return _APPROX_SECONDS
    return interval_seconds(interval)


def _month_start(timestamp: int) -> int:
    moment = datetime.fromtimestamp(timestamp, tz=UTC)
    return int(
        datetime(moment.year, moment.month, 1, tzinfo=UTC).timestamp()
    )


def bar_open(interval: str, timestamp: int) -> int:
    """把时间戳向下对齐到 bar 的 open_time。"""
    if interval in _CALENDAR_INTERVALS:
        return _month_start(timestamp)
    step = interval_seconds(interval)
    return timestamp - timestamp % step


def next_open(interval: str, open_time: int) -> int:
    """下一根 bar 的 open_time，等价于当前 bar 的收盘时刻。"""
    if interval in _CALENDAR_INTERVALS:
        moment = datetime.fromtimestamp(open_time, tz=UTC)
        year = moment.year + (1 if moment.month == 12 else 0)
        month = 1 if moment.month == 12 else moment.month + 1
        return int(datetime(year, month, 1, tzinfo=UTC).timestamp())
    return open_time + interval_seconds(interval)


def bar_close(interval: str, open_time: int) -> int:
    """bar 的收盘时刻（下一根 open_time）。"""
    return next_open(interval, open_time)


def shift_open(interval: str, open_time: int, count: int) -> int:
    """按 bar 数平移 open_time；月线按日历月平移。"""
    if interval in _CALENDAR_INTERVALS:
        moment = datetime.fromtimestamp(open_time, tz=UTC)
        total = moment.year * 12 + moment.month - 1 + count
        year, month_index = divmod(total, 12)
        return int(datetime(year, month_index + 1, 1, tzinfo=UTC).timestamp())
    return open_time + count * interval_seconds(interval)


def bars_between(interval: str, start: int, end: int) -> int:
    """闭区间 `[start, end]` 覆盖的 bar 数。"""
    if end < start:
        return 0
    if interval in _CALENDAR_INTERVALS:
        first = datetime.fromtimestamp(_month_start(start), tz=UTC)
        last = datetime.fromtimestamp(_month_start(end), tz=UTC)
        return (last.year - first.year) * 12 + (last.month - first.month) + 1
    step = interval_seconds(interval)
    return (end - start) // step + 1
