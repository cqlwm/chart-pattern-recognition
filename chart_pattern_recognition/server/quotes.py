"""带内存 + 磁盘缓存的行情读取。

读取顺序：内存 TTL → 磁盘已收盘 K 线 → Binance 缺口补拉。
磁盘只存已收盘 K 线；缺口按相邻 `time` 的间距定位，中间缺失同样补齐；
头部缺口核实一次后记录下界，不再重复请求。稳态下每次请求只拉 2 根尾部 K 线。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from pandas import DataFrame

from .binance import (
    BinanceError,
    KlineRow,
    Market,
    OhlcvResult,
    fetch_klines_range,
    fetch_ohlcv,
    interval_seconds,
    klines_to_frame,
)
from .cache import TtlCache
from .klines_store import (
    DEFAULT_CACHE_DIR,
    KlineKey,
    KlineStore,
    drop_forming,
    empty_frame,
    merge_frames,
    missing_ranges,
)

OHLCV_CACHE_TTL_SECONDS = 10.0
_OHLCV_CACHE_MAX_ENTRIES = 256
# 最后一根已收盘 + 当前未收盘；足够刷新尾部，又不重复拉整窗历史。
_TAIL_BARS = 2

OhlcvKey = tuple[str, str, int, Market | None]

_cache: TtlCache[OhlcvKey, OhlcvResult] = TtlCache(
    ttl=OHLCV_CACHE_TTL_SECONDS,
    max_entries=_OHLCV_CACHE_MAX_ENTRIES,
)
_store = KlineStore(cache_dir=DEFAULT_CACHE_DIR)


def load_ohlcv(
    symbol: str,
    interval: str,
    limit: int,
    *,
    market: Market | None = None,
) -> OhlcvResult:
    """读取最近 `limit` 根 K 线，优先内存、其次磁盘，缺什么补什么。

    `market` 为 None 时用一次 2 根的小请求解析市场（先现货后合约）。
    返回的 `frame` 可能来自缓存，调用方不得原地修改。
    """
    return _cache.get_or_create(
        (symbol, interval, limit, market),
        lambda: _load(symbol, interval, limit, market),
    )


def load_ohlcv_range(
    symbol: str,
    interval: str,
    start_ts: int,
    end_ts: int,
    *,
    market: Market | None = None,
    cache_dir: Path | None = None,
) -> OhlcvResult:
    """读取 `[start_ts, end_ts]` 闭区间的已收盘 K 线，缺什么补什么。

    与 `load_ohlcv` 共用 `.data/klines/{market}/` 磁盘缓存与缺口补齐逻辑；
    返回的窗口只含已收盘 K 线，按时间升序。``cache_dir`` 仅用于 CLI/测试注入，
    缺省仍使用进程级 `.data/klines` 缓存。
    """
    store = _store if cache_dir is None else KlineStore(cache_dir=cache_dir)
    step = interval_seconds(interval)
    now = int(store.now())
    end = min(int(end_ts), now)
    end -= end % step
    start = int(start_ts) - int(start_ts) % step
    if start > end:
        raise BinanceError("回测区间为空：起始时间晚于结束时间")

    tail = _fetch_tail(symbol, interval, market)
    resolved = tail.market if tail is not None else market
    if resolved is None:
        raise BinanceError(f"无法确定 {symbol} 的行情市场")

    key = KlineKey(resolved, symbol, interval)
    with store.session(key):
        stored = store.read(key)
        merged = merge_frames(stored.frame, _closed_rows(tail, step, now))
        # 结束时间可能落在未收盘的那根上，裁到最后一根已收盘 K 线
        end = min(end, _window_end(merged, tail, step, now))
        if start > end:
            raise BinanceError("所选区间内没有已收盘 K 线")
        gaps = _pending_gaps(merged, start, end, step, stored.earliest_verified)
        earliest_verified = stored.earliest_verified
        if gaps:
            head_pending = (
                gaps[0][0] == start and _is_listing_head(merged, start)
            )
            merged = merge_frames(
                merged,
                _fetch_gaps(symbol, interval, resolved, gaps, step, now),
            )
            if head_pending:
                earliest_verified = start

        remaining = _pending_gaps(merged, start, end, step, earliest_verified)
        if remaining:
            raise BinanceError(f"{symbol} {interval} 行情缺口无法补齐：{remaining}")

        if len(merged) > len(stored.frame) or earliest_verified != stored.earliest_verified:
            store.write(key, merged, earliest_verified=earliest_verified)

        window = merged.loc[merged["time"].between(start, end)]
        if window.empty:
            raise BinanceError(f"{symbol} {interval} 在所选区间内没有已收盘 K 线")
        return OhlcvResult(resolved, window.reset_index(drop=True))


def clear_cache() -> None:
    """清空内存行情缓存（测试与手动刷新用）；磁盘缓存不在此列。"""
    _cache.clear()


def _load(
    symbol: str,
    interval: str,
    limit: int,
    market: Market | None,
) -> OhlcvResult:
    step = interval_seconds(interval)
    now = int(_store.now())
    tail = _fetch_tail(symbol, interval, market)
    resolved = tail.market if tail is not None else market
    if resolved is None:
        raise BinanceError(f"无法确定 {symbol} 的行情市场")

    key = KlineKey(resolved, symbol, interval)
    with _store.session(key):
        stored = _store.read(key)
        merged = merge_frames(stored.frame, _closed_rows(tail, step, now))
        end = _window_end(merged, tail, step, now)
        start = end - (limit - 1) * step

        gaps = _pending_gaps(merged, start, end, step, stored.earliest_verified)
        earliest_verified = stored.earliest_verified
        if gaps:
            head_pending = (
                gaps[0][0] == start and _is_listing_head(merged, start)
            )
            merged = merge_frames(
                merged,
                _fetch_gaps(symbol, interval, resolved, gaps, step, now),
            )
            if head_pending:
                earliest_verified = start

        remaining = _pending_gaps(merged, start, end, step, earliest_verified)
        if remaining:
            raise BinanceError(
                f"{symbol} {interval} 行情缺口无法补齐：{remaining}"
            )

        if len(merged) > len(stored.frame) or earliest_verified != stored.earliest_verified:
            _store.write(key, merged, earliest_verified=earliest_verified)

        return OhlcvResult(resolved, _assemble(merged, tail, start, limit))


def _fetch_tail(
    symbol: str,
    interval: str,
    market: Market | None,
) -> OhlcvResult | None:
    """拉取尾部 K 线；显式 market 失败时降级为纯磁盘读取，自动解析时必须成功。"""
    if market is None:
        return fetch_ohlcv(symbol, interval, _TAIL_BARS)
    try:
        return fetch_ohlcv(symbol, interval, _TAIL_BARS, market=market)
    except BinanceError:
        return None


def _closed_rows(tail: OhlcvResult | None, step: int, now: int) -> DataFrame:
    if tail is None:
        return empty_frame()
    return drop_forming(tail.frame, step, now)


def _window_end(
    merged: DataFrame,
    tail: OhlcvResult | None,
    step: int,
    now: int,
) -> int:
    """窗口上界取实际已收盘 bar 的时间，避免依赖周期对齐假设。"""
    if not merged.empty:
        return int(merged["time"].max())
    if tail is not None:
        last = int(tail.frame["time"].max())
        return last if last + step <= now else last - step
    raise BinanceError("没有可用的已收盘 K 线")


def _pending_gaps(
    frame: DataFrame,
    start: int,
    end: int,
    step: int,
    earliest_verified: int | None,
) -> list[tuple[int, int]]:
    times = (
        frame["time"].to_numpy(dtype=np.int64)
        if not frame.empty
        else np.array([], dtype=np.int64)
    )
    gaps = missing_ranges(times, start, end, step)
    if not gaps or gaps[0][0] != start or not _is_listing_head(frame, start):
        return gaps
    if earliest_verified is not None and start >= earliest_verified:
        return gaps[1:]
    return gaps


def _is_listing_head(frame: DataFrame, start: int) -> bool:
    """窗口起点是否早于已知最早 K 线。

    只有这种头部缺口才可能是上市前本来就没有数据；窗口起点落在已有数据区间内时，
    起点处的缺口是缓存漏拉的真实空洞，跳过它会返回残缺窗口。
    """
    return frame.empty or start < int(frame["time"].iloc[0])


def _fetch_gaps(
    symbol: str,
    interval: str,
    market: Market,
    gaps: list[tuple[int, int]],
    step: int,
    now: int,
) -> DataFrame:
    rows: list[KlineRow] = []
    for low, high in gaps:
        rows.extend(fetch_klines_range(symbol, interval, low, high, market=market))
    if not rows:
        return empty_frame()
    return drop_forming(klines_to_frame(rows), step, now)


def _assemble(
    merged: DataFrame,
    tail: OhlcvResult | None,
    start: int,
    limit: int,
) -> DataFrame:
    frames = [merged] if tail is None else [merged, tail.frame]
    combined = merge_frames(*frames)
    window = combined.loc[combined["time"] >= start]
    return window.tail(limit).reset_index(drop=True)
