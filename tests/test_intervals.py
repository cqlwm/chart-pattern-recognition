"""L0 `intervals` 模块：周期清单、固定秒数与日历月边界。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from chart_pattern_recognition.core.intervals import (
    SUPPORTED_INTERVALS,
    bar_close,
    bar_open,
    bars_between,
    interval_approx_seconds,
    interval_seconds,
    next_open,
    shift_open,
)

_JAN_2025 = int(datetime(2025, 1, 1, tzinfo=UTC).timestamp())
_FEB_2025 = int(datetime(2025, 2, 1, tzinfo=UTC).timestamp())
_MAR_2025 = int(datetime(2025, 3, 1, tzinfo=UTC).timestamp())
_JAN_2024 = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())
_FEB_2024 = int(datetime(2024, 2, 1, tzinfo=UTC).timestamp())
_MAR_2024 = int(datetime(2024, 3, 1, tzinfo=UTC).timestamp())


def test_supported_intervals_cover_platform_timeframes_in_order() -> None:
    assert SUPPORTED_INTERVALS == (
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
    ), "周期顺序即前端菜单顺序，改动需同步 web/src/timeframes.ts"


def test_every_fixed_interval_has_positive_seconds() -> None:
    seconds = [
        interval_seconds(interval)
        for interval in SUPPORTED_INTERVALS
        if interval != "1M"
    ]

    assert all(s > 0 for s in seconds), "每个固定周期都必须有正的秒数"
    assert sorted(seconds) == seconds, "固定周期必须按长度递增排列"


def test_interval_seconds_rejects_unknown_interval() -> None:
    with pytest.raises(ValueError, match="未知 interval: 7h"):
        interval_seconds("7h")


def test_interval_seconds_rejects_calendar_month() -> None:
    with pytest.raises(ValueError, match="非固定周期: 1M"):
        interval_seconds("1M")
    assert interval_approx_seconds("1M") == 31 * 86_400


def test_month_boundaries_follow_calendar() -> None:
    assert next_open("1M", _JAN_2025) == _FEB_2025
    assert next_open("1M", _FEB_2025) == _MAR_2025
    assert bar_close("1M", _JAN_2025) == _FEB_2025
    assert bar_open("1M", _JAN_2025 + 12 * 86_400) == _JAN_2025


def test_month_boundaries_handle_leap_year() -> None:
    assert next_open("1M", _JAN_2024) == _FEB_2024
    assert next_open("1M", _FEB_2024) == _MAR_2024
    assert bars_between("1M", _JAN_2024, _MAR_2024) == 3


def test_shift_open_moves_across_year_boundary() -> None:
    dec_2025 = int(datetime(2025, 12, 1, tzinfo=UTC).timestamp())
    jan_2026 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
    assert shift_open("1M", dec_2025, 1) == jan_2026
    assert shift_open("1M", jan_2026, -1) == dec_2025
    assert shift_open("1h", 0, 3) == 3 * 3600
