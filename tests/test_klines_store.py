"""K 线磁盘缓存测试：覆盖判断、已收盘过滤、原子写、元数据与容量上限。

全部落在 `tmp_path`，使用假时钟，不触网、不写仓库。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.market.klines_store import (
    KlineKey,
    KlineStore,
    StoredKlines,
    continuous_start,
    drop_forming,
    missing_ranges,
)

_NOW = 10_800  # 3 根 1h K 线的收盘时刻：0 / 3600 / 7200 已收盘
_STEP = 3600


def _bar(time: int, close: float = 1.0) -> dict[str, float | int]:
    return {
        "time": time,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1.0,
    }


def _frame(times: list[int], closes: list[float] | None = None) -> pd.DataFrame:
    values = closes if closes is not None else [1.0] * len(times)
    return pd.DataFrame.from_records(
        [_bar(time, close) for time, close in zip(times, values)]
    )


@pytest.fixture
def store(tmp_path: Path) -> KlineStore:
    return KlineStore(cache_dir=tmp_path, clock=lambda: float(_NOW))


@pytest.fixture
def key() -> KlineKey:
    return KlineKey(Market.SPOT, "BTCUSDT", "1h")


# ---------------------------------------------------------------------------
# 覆盖判断：按相邻时间差扫描
# ---------------------------------------------------------------------------


def test_missing_ranges_empty_cache_returns_whole_window() -> None:
    assert missing_ranges(np.array([], dtype=np.int64), 0, 7200, "1h") == [(0, 7200)]


def test_missing_ranges_returns_empty_when_contiguous() -> None:
    times = np.arange(0, 10_800, _STEP, dtype=np.int64)
    assert missing_ranges(times, 0, 7200, "1h") == []


def test_missing_ranges_detects_single_interior_gap() -> None:
    times = np.array([0, 3600, 10_800], dtype=np.int64)

    assert missing_ranges(times, 0, 10_800, "1h") == [(7200, 7200)], (
        "中间缺一根必须只报那一根，不能用 min/max 当成已覆盖"
    )


def test_missing_ranges_detects_multiple_interior_gaps_in_order() -> None:
    times = np.array([0, 10_800, 21_600, 28_800], dtype=np.int64)

    assert missing_ranges(times, 0, 28_800, "1h") == [
        (3600, 7200),
        (14_400, 18_000),
        (25_200, 25_200),
    ]


def test_missing_ranges_covers_head_gap() -> None:
    times = np.array([7200, 10_800], dtype=np.int64)

    assert missing_ranges(times, 0, 10_800, "1h") == [(0, 3600)]


def test_missing_ranges_covers_tail_gap() -> None:
    times = np.array([0, 3600], dtype=np.int64)

    assert missing_ranges(times, 0, 10_800, "1h") == [(7200, 10_800)]


def test_missing_ranges_ignores_gaps_outside_window() -> None:
    times = np.array([0, 3600, 14_400], dtype=np.int64)

    assert missing_ranges(times, 3600, 3600, "1h") == [], (
        "窗口外的中间缺口不得触发补拉"
    )


def test_missing_ranges_clips_gap_to_window() -> None:
    times = np.array([0, 21_600], dtype=np.int64)

    assert missing_ranges(times, 3600, 10_800, "1h") == [(3600, 10_800)]


def test_missing_ranges_returns_none_for_inverted_window() -> None:
    assert missing_ranges(np.array([], dtype=np.int64), 7200, 0, "1h") == []


def test_missing_ranges_handles_month_lengths() -> None:
    january = int(datetime(2025, 1, 1, tzinfo=UTC).timestamp())
    february = int(datetime(2025, 2, 1, tzinfo=UTC).timestamp())
    march = int(datetime(2025, 3, 1, tzinfo=UTC).timestamp())

    assert missing_ranges(
        np.array([january, february, march], dtype=np.int64),
        january,
        march,
        "1M",
    ) == [], "28 天的 2 月不能被误判成缺口"
    assert missing_ranges(
        np.array([january, march], dtype=np.int64),
        january,
        march,
        "1M",
    ) == [(february, february)]


def test_drop_forming_month_uses_calendar_close() -> None:
    january = int(datetime(2025, 1, 1, tzinfo=UTC).timestamp())
    february = int(datetime(2025, 2, 1, tzinfo=UTC).timestamp())
    march = int(datetime(2025, 3, 1, tzinfo=UTC).timestamp())
    frame = _frame([january, february])

    assert len(drop_forming(frame, "1M", march - 1)) == 1, "2 月未收盘"
    assert len(drop_forming(frame, "1M", march)) == 2, "3 月开盘后 2 月已收盘"


def test_month_cache_path_does_not_collide_with_minute(tmp_path: Path) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 1_800_000_000.0)
    minute = KlineKey(Market.USDM, "BTCUSDT", "1m")
    month = KlineKey(Market.USDM, "BTCUSDT", "1M")
    january = int(datetime(2025, 1, 1, tzinfo=UTC).timestamp())

    store.write(minute, _frame([0, 60, 120]), earliest_verified=None)
    store.write(month, _frame([january]), earliest_verified=None)

    assert len(store.read(minute).frame) == 3, "1m 缓存不应被 1M 覆盖"
    assert len(store.read(month).frame) == 1, "1M 缓存应独立存在"
    assert (
        tmp_path / "usdm" / "BTCUSDT_1m.parquet"
    ).exists()
    assert (
        tmp_path / "usdm" / "BTCUSDT_1month.parquet"
    ).exists()


# ---------------------------------------------------------------------------
# 无法补齐时自动后移起点
# ---------------------------------------------------------------------------


def test_continuous_start_without_gap_returns_start() -> None:
    times = np.arange(0, 10_800, _STEP, dtype=np.int64)

    assert continuous_start(times, 0, 7200, "1h") == 0


def test_continuous_start_moves_after_single_gap() -> None:
    times = np.array([0, 7200], dtype=np.int64)

    assert continuous_start(times, 0, 7200, "1h") == 7200


def test_continuous_start_moves_after_last_gap() -> None:
    times = np.array([0, 3600, 10_800, 14_400, 21_600], dtype=np.int64)

    assert continuous_start(times, 0, 21_600, "1h") == 21_600, (
        "多个空洞时只保留最后一个空洞之后的部分"
    )


def test_continuous_start_moves_to_first_bar_for_head_gap() -> None:
    times = np.array([7200, 10_800], dtype=np.int64)

    assert continuous_start(times, 0, 10_800, "1h") == 7200


def test_continuous_start_keeps_prefix_when_end_inside_gap() -> None:
    times = np.array([0, 14_400], dtype=np.int64)

    assert continuous_start(times, 0, 7200, "1h") == 0, (
        "窗口结束落在空洞内部时，前缀本身连续，不应整段丢弃"
    )


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------


def test_read_missing_file_returns_empty(store: KlineStore, key: KlineKey) -> None:
    stored = store.read(key)

    assert isinstance(stored, StoredKlines)
    assert stored.frame.empty
    assert stored.earliest_verified is None


def test_write_then_read_roundtrip(store: KlineStore, key: KlineKey) -> None:
    store.write(key, _frame([0, 3600, 7200]), earliest_verified=None)

    stored = store.read(key)

    assert list(stored.frame.columns) == [
        "time",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]
    assert stored.frame["time"].tolist() == [0, 3600, 7200]
    assert stored.frame["time"].dtype == np.int64


def test_write_drops_forming_bar(store: KlineStore, key: KlineKey) -> None:
    store.write(key, _frame([0, 3600, 7200, 10_800]), earliest_verified=None)

    stored = store.read(key)

    assert stored.frame["time"].tolist() == [0, 3600, 7200], (
        "未收盘 K 线不得落盘，否则半根数据会被永久固化"
    )


def test_write_keeps_newest_value_on_duplicate_time(
    store: KlineStore,
    key: KlineKey,
) -> None:
    store.write(key, _frame([0, 3600], [1.0, 2.0]), earliest_verified=None)
    store.write(key, _frame([0, 3600], [9.0, 8.0]), earliest_verified=None)

    stored = store.read(key)

    assert stored.frame["close"].tolist() == [9.0, 8.0]


def test_read_sorts_and_filters_forming_rows(tmp_path: Path, key: KlineKey) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: float(_NOW))
    path = tmp_path / "spot" / "BTCUSDT_1h.parquet"
    path.parent.mkdir(parents=True)
    _frame([7200, 0, 10_800]).to_parquet(path, index=False)

    stored = store.read(key)

    assert stored.frame["time"].tolist() == [0, 7200], "读取也必须过滤未收盘行"


def test_corrupt_cache_treated_as_empty(tmp_path: Path, key: KlineKey) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: float(_NOW))
    path = tmp_path / "spot" / "BTCUSDT_1h.parquet"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a parquet file")

    stored = store.read(key)

    assert stored.frame.empty, "坏缓存按空覆盖处理，由上游补拉修复"


def test_write_keeps_only_newest_bars(tmp_path: Path, key: KlineKey) -> None:
    store = KlineStore(
        cache_dir=tmp_path,
        max_bars=2,
        clock=lambda: float(_NOW),
    )
    store.write(key, _frame([0, 3600, 7200]), earliest_verified=None)

    stored = store.read(key)

    assert stored.frame["time"].tolist() == [3600, 7200], (
        "超过容量上限时裁掉最旧的 K 线"
    )


def test_markets_use_separate_files(store: KlineStore) -> None:
    spot = KlineKey(Market.SPOT, "BTCUSDT", "1h")
    futures = KlineKey(Market.USDM, "BTCUSDT", "1h")

    store.write(spot, _frame([0]), earliest_verified=None)
    store.write(futures, _frame([0], [2.0]), earliest_verified=None)

    assert store.read(spot).frame["close"].tolist() == [1.0]
    assert store.read(futures).frame["close"].tolist() == [2.0]


def test_earliest_verified_roundtrip(store: KlineStore, key: KlineKey) -> None:
    store.write(key, _frame([3600]), earliest_verified=0)

    assert store.read(key).earliest_verified == 0


def test_corrupt_meta_treated_as_missing(store: KlineStore, key: KlineKey) -> None:
    store.write(key, _frame([3600]), earliest_verified=0)
    meta = store.cache_dir / "spot" / "BTCUSDT_1h.meta.json"
    meta.write_text("{not json", encoding="utf-8")

    assert store.read(key).earliest_verified is None


def test_rejects_symbol_with_path_characters(store: KlineStore) -> None:
    with pytest.raises(ValueError, match="symbol"):
        store.read(KlineKey(Market.SPOT, "../etc", "1h"))


def test_rejects_unknown_interval(store: KlineStore) -> None:
    with pytest.raises(ValueError, match="interval"):
        store.read(KlineKey(Market.SPOT, "BTCUSDT", "7h"))
