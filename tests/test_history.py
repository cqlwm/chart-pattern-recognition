"""L4.0 历史语料库测试：分页拉取、parquet 缓存、增量补齐。

全部使用注入的假行情源，不触网；缓存写入 tmp_path。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.intervals import interval_seconds
from chart_pattern_recognition.evaluation.history import load_history

KlineRow = Sequence[str | int | float]
PageFetcher = Callable[[Instrument, str, int, int, int], list[KlineRow]]

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_ETH = Instrument(Market.SPOT, "ETHUSDT")

_BASE_MS = 1_700_000_000_000
_HOUR_MS = 3_600_000


def _rows(count: int, step_ms: int = _HOUR_MS) -> list[KlineRow]:
    out: list[KlineRow] = []
    for i in range(count):
        out.append([_BASE_MS + i * step_ms, 1.0, 2.0, 0.5, 1.5, 100.0])
    return out


def _feed(rows: list[KlineRow], calls: list[tuple[int, int, int]]) -> PageFetcher:
    def fetch_page(
        instrument: Instrument, interval: str, start_ms: int, end_ms: int, limit: int
    ) -> list[KlineRow]:
        calls.append((start_ms, end_ms, limit))
        window: list[KlineRow] = [
            row for row in rows if start_ms <= int(row[0]) <= end_ms
        ]
        return window[:limit]

    return fetch_page


def _ts(index: int) -> pd.Timestamp:
    return pd.Timestamp(_BASE_MS + index * _HOUR_MS, unit="ms", tz="UTC")


def test_interval_seconds_covers_supported_intervals() -> None:
    assert interval_seconds("1h") == 3600
    assert interval_seconds("4h") == 14400


def test_unknown_interval_raises() -> None:
    with pytest.raises(ValueError, match="interval"):
        interval_seconds("7h")


def test_pagination_walks_forward_until_range_is_covered(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []
    feed = _feed(_rows(5), calls)

    frame = load_history(
        _SPOT,
        "1h",
        _ts(0),
        _ts(4),
        cache_dir=tmp_path,
        fetch_page=feed,
        page_limit=2,
    )

    assert len(frame) == 5
    assert [c[0] for c in calls] == [
        _BASE_MS,
        _BASE_MS + 2 * _HOUR_MS,
        _BASE_MS + 4 * _HOUR_MS,
    ], "游标必须按最后一根的时间前进，不能重复请求"


def test_second_call_hits_cache_and_skips_network(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []
    feed = _feed(_rows(5), calls)

    load_history(_SPOT, "1h", _ts(0), _ts(4), cache_dir=tmp_path, fetch_page=feed)
    first_count = len(calls)
    load_history(_SPOT, "1h", _ts(0), _ts(4), cache_dir=tmp_path, fetch_page=feed)

    assert len(calls) == first_count, "缓存命中时不得再请求"


def test_extension_fetches_only_the_missing_tail(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []
    feed = _feed(_rows(8), calls)

    load_history(_SPOT, "1h", _ts(0), _ts(2), cache_dir=tmp_path, fetch_page=feed)
    calls.clear()
    frame = load_history(
        _SPOT, "1h", _ts(0), _ts(5), cache_dir=tmp_path, fetch_page=feed
    )

    assert len(frame) == 6
    assert [c[0] for c in calls] == [_BASE_MS + 3 * _HOUR_MS], "只补缺口，不重拉已缓存区间"


def test_extension_fetches_only_the_missing_head(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []
    feed = _feed(_rows(8), calls)

    load_history(_SPOT, "1h", _ts(3), _ts(5), cache_dir=tmp_path, fetch_page=feed)
    calls.clear()
    frame = load_history(
        _SPOT, "1h", _ts(0), _ts(5), cache_dir=tmp_path, fetch_page=feed
    )

    assert len(frame) == 6
    assert [c[0] for c in calls] == [_BASE_MS]
    assert calls[0][1] == _BASE_MS + 2 * _HOUR_MS, "向前补时不得重复请求已缓存区间"


def test_result_is_clipped_to_requested_window(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []
    feed = _feed(_rows(10), calls)

    load_history(_SPOT, "1h", _ts(0), _ts(9), cache_dir=tmp_path, fetch_page=feed)
    calls.clear()
    frame = load_history(
        _SPOT, "1h", _ts(3), _ts(5), cache_dir=tmp_path, fetch_page=feed
    )

    assert frame["time"].tolist() == [
        int(_ts(3).timestamp()),
        int(_ts(4).timestamp()),
        int(_ts(5).timestamp()),
    ]
    assert not calls


def test_duplicate_timestamps_are_collapsed(tmp_path: Path) -> None:
    rows = _rows(3) + _rows(3)  # 完全重复的三根，模拟重复拉取
    calls: list[tuple[int, int, int]] = []

    frame = load_history(
        _SPOT,
        "1h",
        _ts(0),
        _ts(2),
        cache_dir=tmp_path,
        fetch_page=_feed(rows, calls),
    )

    assert len(frame) == 3
    assert frame["time"].is_monotonic_increasing


def test_empty_source_returns_empty_frame_without_raising(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []

    frame = load_history(
        _SPOT,
        "1h",
        _ts(0),
        _ts(2),
        cache_dir=tmp_path,
        fetch_page=_feed([], calls),
    )

    assert frame.empty
    assert list(frame.columns) == ["time", "open", "high", "low", "close", "volume"]


def test_cache_file_is_written_per_instrument_and_interval(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []

    load_history(
        _ETH,
        "4h",
        _ts(0),
        _ts(1),
        cache_dir=tmp_path,
        fetch_page=_feed(_rows(2, 4 * _HOUR_MS), calls),
    )

    assert (tmp_path / "spot" / "ETHUSDT_4h.parquet").exists()


def test_start_after_end_raises(tmp_path: Path) -> None:
    calls: list[tuple[int, int, int]] = []

    with pytest.raises(ValueError, match="start"):
        load_history(
            _SPOT,
            "1h",
            _ts(5),
            _ts(1),
            cache_dir=tmp_path,
            fetch_page=_feed(_rows(6), calls),
        )
