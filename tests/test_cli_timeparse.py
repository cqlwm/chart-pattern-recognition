from __future__ import annotations

from datetime import UTC, datetime

import pytest

from chart_pattern_recognition.cli.errors import CliError, ExitCode
from chart_pattern_recognition.cli.timeparse import (
    EpisodeRange,
    TimeRange,
    align_floor,
    as_of_index,
    format_time,
    parse_utc,
    resolve_episode,
    resolve_range,
)


def _ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp())


def test_parse_naive_time_is_utc() -> None:
    assert parse_utc("2026-11-02 15:55") == _ts(2026, 11, 2, 15, 55)
    assert parse_utc("2026-11-02T15:55:00Z") == _ts(2026, 11, 2, 15, 55)


def test_parse_with_offset_is_converted_to_epoch() -> None:
    assert parse_utc("2026-11-02T23:55:00+08:00") == _ts(2026, 11, 2, 15, 55)


def test_parse_rejects_invalid_time() -> None:
    with pytest.raises(CliError) as error:
        parse_utc("not-a-time")
    assert error.value.code is ExitCode.USAGE


def test_align_floor_to_interval() -> None:
    assert align_floor(_ts(2026, 11, 3, 7, 42), 300) == _ts(2026, 11, 3, 7, 40)


def test_resolve_last_bars_uses_latest_closed_bar() -> None:
    now = _ts(2026, 11, 3, 7, 42)
    window = resolve_range(start=None, end=None, last=5, now=now, interval="5m")
    assert window.end == _ts(2026, 11, 3, 7, 35)
    assert window.start == _ts(2026, 11, 3, 7, 15)
    assert window.bars == 5


def test_resolve_date_only_end_includes_full_day() -> None:
    now = _ts(2026, 11, 4, 0, 0)
    window = resolve_range(
        start="2026-11-02",
        end="2026-11-02",
        last=None,
        now=now,
        interval="5m",
    )
    assert window.start == _ts(2026, 11, 2, 0, 0)
    assert window.end == _ts(2026, 11, 2, 23, 55)
    assert window.bars == 288


def test_resolve_rejects_last_with_start() -> None:
    with pytest.raises(CliError) as error:
        resolve_range(
            start="2026-11-02",
            end=None,
            last=10,
            now=_ts(2026, 11, 3),
            interval="5m",
        )
    assert error.value.code is ExitCode.USAGE


def test_resolve_rejects_reversed_window() -> None:
    with pytest.raises(CliError) as error:
        resolve_range(
            start="2026-11-03",
            end="2026-11-02",
            last=None,
            now=_ts(2026, 11, 3),
            interval="5m",
        )
    assert error.value.code is ExitCode.USAGE


def test_resolve_episode_keeps_context() -> None:
    episode = resolve_episode(
        at="2026-11-02 15:55",
        before=300,
        after=120,
        interval="5m",
    )
    assert isinstance(episode, EpisodeRange)
    assert episode.as_of == _ts(2026, 11, 2, 15, 55)
    assert episode.start == _ts(2026, 11, 1, 14, 55)
    assert episode.end == _ts(2026, 11, 3, 1, 55)
    assert episode.before == 300
    assert episode.after == 120


def test_as_of_index_uses_last_time_not_after_at() -> None:
    times = [_ts(2026, 11, 2, 15, 50), _ts(2026, 11, 2, 15, 55), _ts(2026, 11, 2, 16, 0)]
    assert as_of_index(times, _ts(2026, 11, 2, 15, 55)) == 1
    assert as_of_index(times, _ts(2026, 11, 2, 16, 1)) == 2
    with pytest.raises(CliError):
        as_of_index(times, _ts(2026, 11, 2, 15, 0))


def test_format_time_respects_display_timezone() -> None:
    assert format_time(_ts(2026, 11, 2, 15, 55), "UTC") == "2026-11-02 15:55"
    assert format_time(_ts(2026, 11, 2, 15, 55), "Asia/Shanghai") == "2026-11-02 23:55"


def test_time_range_bars_property() -> None:
    window = TimeRange(start=0, end=1200, step=300)
    assert window.bars == 5
