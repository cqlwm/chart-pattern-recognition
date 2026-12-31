"""L4.0 历史语料库：分页拉取 + parquet 缓存。

评估层唯一有 IO 的模块：网络交给注入的 `fetch_page`，磁盘只写 `cache_dir`。

缓存按 `.data/klines/{market}/{symbol}_{interval}.parquet` 一个文件，`time` 为 UTC 秒，
与全项目口径一致。缓存被当作"已覆盖区间" `[min_time, max_time]`；请求区间超出两端时只补缺口，
不重复拉取。本模块不扫描内部空洞；需要连续序列与空洞自动后移起点时，走
`market.quotes.load_ohlcv_range` 或 `strategy.data.load_corpus`。

行情客户端统一从 `market.binance` 引入（基础设施层，见 `01-system-architecture.md`）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd
from pandas import DataFrame

from ..core.instruments import Instrument, kline_cache_path
from ..core.intervals import next_open, shift_open
from ..market.binance import KlineRow, fetch_klines

DEFAULT_CACHE_DIR = Path(".data/klines")
_MAX_PAGE_LIMIT = 1000

PageFetcher = Callable[[Instrument, str, int, int, int], list[KlineRow]]

_COLUMNS = ("time", "open", "high", "low", "close", "volume")


def load_cached_frame(
    instrument: Instrument,
    interval: str,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> DataFrame:
    """读取已经落盘的语料；不触网、不补缺口。"""
    path = kline_cache_path(cache_dir, instrument, interval)
    if not path.exists():
        raise FileNotFoundError(
            f"本地没有 {instrument.key} {interval} 的行情缓存：{path}"
        )
    return pd.read_parquet(path).reset_index(drop=True)


def load_history(
    instrument: Instrument,
    interval: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    fetch_page: PageFetcher | None = None,
    page_limit: int = _MAX_PAGE_LIMIT,
) -> DataFrame:
    """取 `[start, end]` 的 OHLCV，先用缓存，缺什么补什么。

    Parameters
    ----------
    instrument : Instrument
        市场 + 官方 symbol；市场不会被自动猜测。
    interval : str
        周期。
    start, end : pd.Timestamp
        闭区间；tz-naive 按 UTC 解释。
    cache_dir : Path, optional
        缓存根目录，按 `{market}/{symbol}_{interval}.parquet` 存文件。
    fetch_page : PageFetcher, optional
        单页拉取函数，测试注入；默认走 Binance。
    page_limit : int, optional
        单页条数，上限 1000。

    Returns
    -------
    DataFrame
        `time/open/high/low/close/volume`，按 `time` 升序，只含请求区间。

    Raises
    ------
    ValueError
        `start > end`、未知周期、或 `page_limit` 越界。
    """
    if page_limit < 1 or page_limit > _MAX_PAGE_LIMIT:
        raise ValueError(f"page_limit 必须在 1~{_MAX_PAGE_LIMIT}，实际 {page_limit}")

    start_sec = _to_seconds(start)
    end_sec = _to_seconds(end)
    if start_sec > end_sec:
        raise ValueError(f"start 不能晚于 end：{start_sec} > {end_sec}")

    fetcher = fetch_page or _default_fetch_page
    cache_path = kline_cache_path(cache_dir, instrument, interval)
    cached = _read_cache(cache_path)

    fetched: list[KlineRow] = []
    for range_start, range_end in _missing_ranges(
        cached, start_sec, end_sec, interval
    ):
        fetched.extend(
            _fetch_range(
                fetcher,
                instrument,
                interval,
                range_start,
                range_end,
                page_limit,
            )
        )

    combined = _merge(cached, fetched)

    if fetched and not combined.empty:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        _write_cache(cache_path, combined)

    return _clip(combined, start_sec, end_sec)


def _to_seconds(value: pd.Timestamp) -> int:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return int(stamp.timestamp())


def _empty_frame() -> DataFrame:
    return pd.DataFrame(
        {
            "time": pd.Series(dtype="int64"),
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
            "volume": pd.Series(dtype="float64"),
        }
    )


def _read_cache(path: Path) -> DataFrame:
    if not path.exists():
        return _empty_frame()
    frame = pd.read_parquet(path)
    return frame.loc[:, list(_COLUMNS)]


def _write_cache(path: Path, frame: DataFrame) -> None:
    temp = path.with_suffix(".parquet.tmp")
    frame.to_parquet(temp, index=False)
    temp.replace(path)


def _missing_ranges(
    cached: DataFrame,
    start_sec: int,
    end_sec: int,
    interval: str,
) -> list[tuple[int, int]]:
    """返回需要补拉的闭区间列表。"""
    if cached.empty:
        return [(start_sec, end_sec)]

    covered_start = int(cached["time"].min())
    covered_end = int(cached["time"].max())

    ranges: list[tuple[int, int]] = []
    if start_sec < covered_start:
        ranges.append(
            (start_sec, min(shift_open(interval, covered_start, -1), end_sec))
        )
    if end_sec > covered_end:
        ranges.append(
            (max(next_open(interval, covered_end), start_sec), end_sec)
        )
    return [(lo, hi) for lo, hi in ranges if lo <= hi]


def _fetch_range(
    fetch_page: PageFetcher,
    instrument: Instrument,
    interval: str,
    start_sec: int,
    end_sec: int,
    page_limit: int,
) -> list[KlineRow]:
    rows: list[KlineRow] = []
    cursor_ms = start_sec * 1000
    end_ms = end_sec * 1000

    while cursor_ms <= end_ms:
        page = fetch_page(instrument, interval, cursor_ms, end_ms, page_limit)
        if not page:
            break
        rows.extend(page)

        last_ms = int(page[-1][0])
        if last_ms < cursor_ms:
            break
        if len(page) < page_limit:
            break
        cursor_ms = next_open(interval, last_ms // 1000) * 1000

    return rows


def _merge(cached: DataFrame, fetched: Sequence[KlineRow]) -> DataFrame:
    if not fetched:
        return cached
    if cached.empty:
        new = _frame_from_rows(fetched)
    else:
        new = pd.concat([cached, _frame_from_rows(fetched)], ignore_index=True)

    return (
        new.drop_duplicates(subset="time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )


def _frame_from_rows(rows: Sequence[KlineRow]) -> DataFrame:
    return pd.DataFrame.from_records(
        [
            {
                "time": int(row[0]) // 1000,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            }
            for row in rows
        ],
        columns=list(_COLUMNS),
    )


def _clip(frame: DataFrame, start_sec: int, end_sec: int) -> DataFrame:
    if frame.empty:
        return frame.reset_index(drop=True)
    mask = (frame["time"] >= start_sec) & (frame["time"] <= end_sec)
    return frame.loc[mask].reset_index(drop=True)


def _default_fetch_page(
    instrument: Instrument,
    interval: str,
    start_ms: int,
    end_ms: int,
    limit: int,
) -> list[KlineRow]:
    return fetch_klines(
        instrument, interval, limit, start_time=start_ms, end_time=end_ms
    )
