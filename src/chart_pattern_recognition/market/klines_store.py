"""K 线磁盘缓存：已收盘 K 线的 parquet 存储与覆盖判断。

只存已收盘 K 线（`open_time + interval_sec <= now`），未收盘的半根数据绝不落盘。
覆盖不是简单的 `[min_time, max_time]`：按相邻 `time` 的间距扫描，中间缺失同样算缺口。
头部缺口可能是交易对上市前本就没有数据，因此额外记录 `earliest_verified`
（已确认"到此为止无数据"的最早点），避免每次请求都白发一次空页。

本模块只管 IO 与判断，不做网络请求；并发的读-补-写由调用方用 `session()` 串行化。
"""

from __future__ import annotations

import itertools
import json
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Instrument, Market, interval_slug
from ..core.intervals import (
    bar_close,
    interval_seconds,
    is_calendar_interval,
    next_open,
    shift_open,
    validate_interval,
)

DEFAULT_CACHE_DIR = Path(".data/klines")
_DEFAULT_MAX_BARS = 200_000
_COLUMNS = ("time", "open", "high", "low", "close", "volume")

# 闭区间 [low, high]，两端都是 bar 的 open_time（UTC 秒）。
GapRange = tuple[int, int]


@dataclass(frozen=True, slots=True)
class KlineKey:
    """一个缓存文件对应一个 `(market, symbol, interval)`。"""

    market: Market
    symbol: str
    interval: str

    @classmethod
    def from_instrument(cls, instrument: Instrument, interval: str) -> KlineKey:
        return cls(instrument.market, instrument.symbol, interval)


@dataclass(frozen=True, slots=True)
class StoredKlines:
    """磁盘读出的已收盘 K 线与头部核实下界。"""

    frame: DataFrame
    earliest_verified: int | None


@dataclass(slots=True)
class _LockSlot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


class KlineStore:
    """`{cache_dir}/{market}/{symbol}_{interval}.parquet` 的读写与覆盖判断。"""

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        *,
        max_bars: int = _DEFAULT_MAX_BARS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if max_bars <= 0:
            raise ValueError(f"max_bars 必须大于 0，实际 {max_bars}")
        self.cache_dir = cache_dir
        self._max_bars = max_bars
        self._clock = clock
        self._locks_guard = threading.Lock()
        self._locks: dict[KlineKey, _LockSlot] = {}

    def now(self) -> float:
        """当前时间（秒），与 `clock` 注入保持一致。"""
        return self._clock()

    @contextmanager
    def session(self, key: KlineKey) -> Generator[None]:
        """按 key 串行化"读覆盖 → 补拉 → 写回"，避免并发重复补拉与互相覆盖。"""
        with self._locks_guard:
            slot = self._locks.get(key)
            if slot is None:
                slot = _LockSlot()
                self._locks[key] = slot
            slot.users += 1
        slot.lock.acquire()
        try:
            yield
        finally:
            slot.lock.release()
            with self._locks_guard:
                slot.users -= 1
                if slot.users == 0:
                    del self._locks[key]

    def read(self, key: KlineKey) -> StoredKlines:
        """读取已收盘 K 线；文件缺失或损坏时按空覆盖处理。"""
        path = self._path(key)
        earliest_verified = self._read_meta(key)
        if not path.exists():
            return StoredKlines(empty_frame(), earliest_verified)

        try:
            frame = pd.read_parquet(path)
        except (OSError, ValueError):
            return StoredKlines(empty_frame(), earliest_verified)
        return StoredKlines(
            _clean(frame, key.interval, int(self._clock())),
            earliest_verified,
        )

    def write(
        self,
        key: KlineKey,
        frame: DataFrame,
        *,
        earliest_verified: int | None,
    ) -> None:
        """写入已收盘 K 线；未收盘行被丢弃，超出容量时保留最新 `max_bars` 根。"""
        cleaned = _clean(
            frame, key.interval, int(self._clock())
        ).tail(self._max_bars).reset_index(drop=True)

        if not cleaned.empty:
            path = self._path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".parquet.tmp")
            cleaned.to_parquet(temp, index=False)
            temp.replace(path)

        if earliest_verified is not None or not cleaned.empty:
            self._write_meta(key, earliest_verified)

    def _path(self, key: KlineKey) -> Path:
        if not key.symbol.isalnum():
            raise ValueError(f"symbol 只能包含字母和数字：{key.symbol!r}")
        validate_interval(key.interval)
        return (
            self.cache_dir
            / key.market.value
            / f"{key.symbol}_{interval_slug(key.interval)}.parquet"
        )

    def _meta_path(self, key: KlineKey) -> Path:
        return self._path(key).with_suffix(".meta.json")

    def _read_meta(self, key: KlineKey) -> int | None:
        path = self._meta_path(key)
        if not path.exists():
            return None
        try:
            payload: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        value = cast("dict[str, object]", payload).get("earliest_verified")
        return value if isinstance(value, int) else None

    def _write_meta(self, key: KlineKey, earliest_verified: int | None) -> None:
        path = self._meta_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps({"earliest_verified": earliest_verified}),
            encoding="utf-8",
        )
        temp.replace(path)


def missing_ranges(
    times: NDArray[np.int64],
    start: int,
    end: int,
    interval: str,
) -> list[GapRange]:
    """返回 `[start, end]` 内未覆盖的闭区间，按时间升序。

    `times` 必须是升序去重的已收盘 open_time；相邻值不等于
    `next_open(interval, prev)` 即中间缺 K 线。该规则对固定周期与
    `1M` 日历月都成立，不会把 28/30/31 天的月份误判成缺口。
    """
    if start > end:
        return []
    if times.size == 0:
        return [(start, end)]

    gaps: list[GapRange] = []
    first = int(times[0])
    if start < first:
        head_end = min(shift_open(interval, first, -1), end)
        if start <= head_end:
            gaps.append((start, head_end))

    if is_calendar_interval(interval):
        for previous, current in itertools.pairwise(times):
            expected = next_open(interval, int(previous))
            current_time = int(current)
            if current_time <= expected:
                continue
            low = max(expected, start)
            high = min(shift_open(interval, current_time, -1), end)
            if low <= high:
                gaps.append((low, high))
    elif times.size > 1:
        # 固定周期用向量化相邻比较，避免长缓存逐对 Python 循环拖慢缓存命中路径。
        step = interval_seconds(interval)
        previous = times[:-1]
        current = times[1:]
        expected = previous + step
        gap_mask = current > expected
        if bool(np.any(gap_mask)):
            for expected_value, current_value in zip(
                expected[gap_mask], current[gap_mask], strict=True
            ):
                low = max(int(expected_value), start)
                high = min(int(current_value) - step, end)
                if low <= high:
                    gaps.append((low, high))

    last = int(times[-1])
    if end > last:
        low = max(next_open(interval, last), start)
        if low <= end:
            gaps.append((low, end))

    return gaps


def continuous_start(
    times: NDArray[np.int64],
    start: int,
    end: int,
    interval: str,
) -> int:
    """返回窗口内最后一个空洞之后的第一根 K 线时间。

    缺口无法补齐时，读取层从该时间开始返回，丢弃更早的 K 线，保证序列连续。
    没有缺口时返回 `start`；`end` 落在空洞内部（尾部不完整）时不后移，因为
    窗口内的前缀本身连续。
    """
    resume = start
    for _low, high in missing_ranges(times, start, end, interval):
        following = next_open(interval, high)
        if following <= end:
            resume = max(resume, following)
    return resume


def empty_frame() -> DataFrame:
    """带固定列与 dtype 的空 OHLCV 表。"""
    return DataFrame(
        {
            "time": pd.Series(dtype="int64"),
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
            "volume": pd.Series(dtype="float64"),
        }
    )


def drop_forming(frame: DataFrame, interval: str, now: int) -> DataFrame:
    """丢弃未收盘行；月线按真实月末收盘时刻判断。"""
    if frame.empty:
        return empty_frame()
    times = frame["time"].to_numpy(dtype=np.int64)
    if is_calendar_interval(interval):
        mask = np.array(
            [bar_close(interval, int(value)) <= now for value in times],
            dtype=bool,
        )
    else:
        mask = times + interval_seconds(interval) <= now
    return frame.loc[mask].reset_index(drop=True)


def merge_frames(*frames: DataFrame) -> DataFrame:
    """按 `time` 合并去重（后者覆盖前者），升序返回。"""
    non_empty = [frame for frame in frames if not frame.empty]
    if not non_empty:
        return empty_frame()

    merged = pd.concat(non_empty, ignore_index=True).loc[:, list(_COLUMNS)]
    merged["time"] = merged["time"].astype("int64")
    return (
        merged.drop_duplicates("time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )


def _clean(frame: DataFrame, interval: str, now: int) -> DataFrame:
    closed = drop_forming(frame, interval, now)
    if closed.empty:
        return empty_frame()
    return merge_frames(closed)
