"""L0 `intervals` 模块：周期清单与秒数换算的唯一来源。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.intervals import SUPPORTED_INTERVALS, interval_seconds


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
    ), "周期顺序即前端菜单顺序，改动需同步 web/src/timeframes.ts"


def test_every_supported_interval_has_positive_seconds() -> None:
    seconds = [interval_seconds(interval) for interval in SUPPORTED_INTERVALS]

    assert all(s > 0 for s in seconds), "每个周期都必须有正的秒数"
    assert sorted(seconds) == seconds, "周期必须按长度递增排列"


def test_interval_seconds_rejects_unknown_interval() -> None:
    with pytest.raises(ValueError, match="未知 interval: 7h"):
        interval_seconds("7h")
