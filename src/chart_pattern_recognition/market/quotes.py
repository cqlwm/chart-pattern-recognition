"""带内存 + 磁盘缓存的行情读取。

读取顺序：内存 TTL → 磁盘已收盘 K 线 → Binance 缺口补拉。
磁盘只存已收盘 K 线；缺口按相邻 `time` 的间距定位，中间缺失同样补齐；
头部缺口核实一次后记录下界，不再重复请求。默认稳态下每次请求只拉 2 根尾部 K 线；
`include_forming=False` 时只返回已收盘 K 线，按当前时间计算最新应收盘 bar，
磁盘已覆盖时完全不触网，仅在收盘边界且缓存缺失时补拉。

交易所自身的历史空洞（Binance 2018–2020 多次全站停机）补拉必然为空。此时不报错、
也不合成数据：窗口起点自动后移到最后一个空洞之后，更早的 K 线不再返回，保证序列
连续。原始缓存仍保留全部真实数据，不做删除。

市场由 `Instrument` 显式指定，不做“先现货后合约”的自动回退。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from pandas import DataFrame

from ..core.instruments import Instrument
from ..core.intervals import (
    bar_close,
    bar_open,
    interval_approx_seconds,
    shift_open,
)
from .binance import (
    BinanceError,
    KlineRow,
    OhlcvResult,
    fetch_klines_range,
    fetch_ohlcv,
    klines_to_frame,
)
from .cache import TtlCache
from .klines_store import (
    DEFAULT_CACHE_DIR,
    KlineKey,
    KlineStore,
    continuous_start,
    drop_forming,
    empty_frame,
    merge_frames,
    missing_ranges,
)

OHLCV_CACHE_TTL_SECONDS = 10.0
_OHLCV_CACHE_MAX_ENTRIES = 256
# 最后一根已收盘 + 当前未收盘；足够刷新尾部，又不重复拉整窗历史。
_TAIL_BARS = 2

OhlcvKey = tuple[Instrument, str, int, bool]

_cache: TtlCache[OhlcvKey, OhlcvResult] = TtlCache(
    ttl=OHLCV_CACHE_TTL_SECONDS,
    max_entries=_OHLCV_CACHE_MAX_ENTRIES,
)
_store = KlineStore(cache_dir=DEFAULT_CACHE_DIR)


def load_ohlcv(
    instrument: Instrument,
    interval: str,
    limit: int,
    *,
    include_forming: bool = True,
) -> OhlcvResult:
    """读取最近 `limit` 根 K 线，优先内存、其次磁盘，缺什么补什么。

    ``include_forming=True``（默认）在窗口末尾附带当前未收盘 K 线；
    ``include_forming=False`` 只返回已收盘 K 线，并按当前时间判断最新应收盘 bar：
    磁盘已覆盖时不触网，只有新 bar 已收盘且缓存缺失时才调用网络补齐。

    返回的 `frame` 可能来自缓存，调用方不得原地修改。
    """

    def load() -> OhlcvResult:
        if include_forming:
            return _load(instrument, interval, limit)
        return _load_closed(instrument, interval, limit)

    return _cache.get_or_create(
        (instrument, interval, limit, include_forming),
        load,
    )


def load_ohlcv_range(
    instrument: Instrument,
    interval: str,
    start_ts: int,
    end_ts: int,
    *,
    cache_dir: Path | None = None,
) -> OhlcvResult:
    """读取 `[start_ts, end_ts]` 闭区间的已收盘 K 线，缺什么补什么。

    与 `load_ohlcv` 共用 `.data/klines/{market}/` 磁盘缓存与缺口补齐逻辑；
    返回的窗口只含已收盘 K 线，按时间升序。补拉仍为空的历史空洞不报错：
    起点自动后移到最后一个空洞之后，更早的 K 线被丢弃（实际起点见
    `trimmed_start`）。``cache_dir`` 仅用于 CLI/测试注入，缺省仍使用进程级缓存。
    """
    store = _store if cache_dir is None else KlineStore(cache_dir=cache_dir)
    now = int(store.now())
    end = bar_open(interval, min(int(end_ts), now))
    # 月线等长窗口的起点可能早于 1970 年；Binance 拒绝负 startTime。
    start = max(0, bar_open(interval, int(start_ts)))
    if start > end:
        raise BinanceError("回测区间为空：起始时间晚于结束时间")

    tail = _fetch_tail(instrument, interval)
    key = KlineKey.from_instrument(instrument, interval)
    with store.session(key):
        stored = store.read(key)
        merged = merge_frames(stored.frame, _closed_rows(tail, interval, now))
        # 结束时间可能落在未收盘的那根上，裁到最后一根已收盘 K 线
        end = min(end, _window_end(merged, tail, interval, now))
        if start > end:
            raise BinanceError("所选区间内没有已收盘 K 线")
        coverage = _ensure_coverage(
            instrument,
            interval,
            merged,
            start,
            end,
            now,
            earliest_verified=stored.earliest_verified,
        )
        if (
            len(coverage.raw) > len(stored.frame)
            or coverage.earliest_verified != stored.earliest_verified
        ):
            store.write(
                key,
                coverage.raw,
                earliest_verified=coverage.earliest_verified,
            )

        window = coverage.view.loc[
            coverage.view["time"].between(start, end)
        ]
        if window.empty:
            raise BinanceError(
                f"{instrument.key} {interval} 在所选区间内没有已收盘 K 线"
            )
        return OhlcvResult(
            instrument,
            window.reset_index(drop=True),
            trimmed_start=coverage.trimmed_start,
        )


def load_cached_ohlcv(instrument: Instrument, interval: str) -> DataFrame:
    """只读磁盘缓存、不触网：返回该 (instrument, interval) 全部连续已收盘 K 线。

    头部无法补齐的缺口按 `continuous_start` 裁掉；缓存为空时返回空表。
    """
    key = KlineKey.from_instrument(instrument, interval)
    with _store.session(key):
        stored = _store.read(key)
    frame = stored.frame
    if frame.empty:
        return frame
    times = frame["time"].to_numpy(dtype=np.int64)
    resume = continuous_start(times, int(times[0]), int(times[-1]), interval)
    if resume > int(times[0]):
        frame = frame.loc[frame["time"] >= resume].reset_index(drop=True)
    return frame


def clear_cache() -> None:
    """清空内存行情缓存（测试与手动刷新用）；磁盘缓存不在此列。"""
    _cache.clear()


def _load(
    instrument: Instrument,
    interval: str,
    limit: int,
) -> OhlcvResult:
    step = interval_approx_seconds(interval)
    now = int(_store.now())
    tail = _fetch_tail(instrument, interval)

    key = KlineKey.from_instrument(instrument, interval)
    with _store.session(key):
        stored = _store.read(key)
        merged = merge_frames(stored.frame, _closed_rows(tail, interval, now))
        end = _window_end(merged, tail, interval, now)
        # 月线等周期历史不足 limit 根时，往前推会落到 1970 年前；
        # Binance 只接受非负时间戳，负值请求会直接 HTTP 400。
        start = max(0, shift_open(interval, end, -(limit - 1)))

        coverage = _ensure_coverage(
            instrument,
            interval,
            merged,
            start,
            end,
            now,
            earliest_verified=stored.earliest_verified,
        )
        if (
            len(coverage.raw) > len(stored.frame)
            or coverage.earliest_verified != stored.earliest_verified
        ):
            _store.write(
                key,
                coverage.raw,
                earliest_verified=coverage.earliest_verified,
            )

        last_bar_time = (
            int(coverage.raw["time"].max()) if not coverage.raw.empty else None
        )
        age_seconds = (
            None if last_bar_time is None else max(now - last_bar_time, 0)
        )
        stale = age_seconds is not None and age_seconds > 2 * step
        return OhlcvResult(
            instrument,
            _assemble(coverage.view, tail, start, limit),
            stale=stale,
            last_bar_time=last_bar_time,
            age_seconds=age_seconds,
            warning=_stale_warning(tail, last_bar_time, age_seconds, stale),
            trimmed_start=coverage.trimmed_start,
        )


def _fetch_tail(
    instrument: Instrument,
    interval: str,
) -> OhlcvResult | None:
    """拉取尾部 K 线；失败时降级为纯磁盘读取，市场不会被重新猜测。"""
    try:
        return fetch_ohlcv(instrument, interval, _TAIL_BARS)
    except BinanceError:
        return None


def _load_closed(
    instrument: Instrument,
    interval: str,
    limit: int,
) -> OhlcvResult:
    """只读取已收盘 K 线；缓存已覆盖最新应收盘 bar 时不触网。"""
    step = interval_approx_seconds(interval)
    now = int(_store.now())
    expected_end = _latest_closed_open(interval, now)
    if expected_end < 0:
        raise BinanceError("没有可用的已收盘 K 线")
    key = KlineKey.from_instrument(instrument, interval)
    start = max(0, shift_open(interval, expected_end, -(limit - 1)))
    with _store.session(key):
        stored = _store.read(key)
        try:
            coverage = _ensure_coverage(
                instrument,
                interval,
                stored.frame,
                start,
                expected_end,
                now,
                earliest_verified=stored.earliest_verified,
            )
        except BinanceError as exc:
            if stored.frame.empty:
                raise BinanceError("没有可用的已收盘 K 线") from exc
            return _closed_degraded_result(
                instrument,
                interval,
                stored.frame,
                now=now,
                step=step,
                limit=limit,
            )
        if coverage.raw.empty:
            raise BinanceError("没有可用的已收盘 K 线")
        if (
            len(coverage.raw) > len(stored.frame)
            or coverage.earliest_verified != stored.earliest_verified
        ):
            _store.write(
                key,
                coverage.raw,
                earliest_verified=coverage.earliest_verified,
            )
        last_bar_time = int(coverage.raw["time"].max())
        age_seconds = max(now - last_bar_time, 0)
        stale = age_seconds > 2 * step
        return OhlcvResult(
            instrument,
            _assemble(coverage.view, None, start, limit),
            stale=stale,
            last_bar_time=last_bar_time,
            age_seconds=age_seconds,
            warning=_stale_warning(
                None,
                last_bar_time,
                age_seconds,
                stale,
                source_unavailable=False,
            ),
            trimmed_start=coverage.trimmed_start,
        )


def _latest_closed_open(interval: str, now: int) -> int:
    """当前时间下最新一根已收盘 K 线的 open_time。"""
    current_open = bar_open(interval, now)
    return shift_open(interval, current_open, -1)


def _closed_degraded_result(
    instrument: Instrument,
    interval: str,
    frame: DataFrame,
    *,
    now: int,
    step: int,
    limit: int,
) -> OhlcvResult:
    """补拉失败时降级返回本地已收盘缓存。"""
    last_bar_time = int(frame["time"].max())
    age_seconds = max(now - last_bar_time, 0)
    stale = age_seconds > 2 * step
    start = max(0, shift_open(interval, last_bar_time, -(limit - 1)))
    times = frame["time"].to_numpy(dtype=np.int64)
    resume = continuous_start(times, start, last_bar_time, interval)
    view = frame.loc[frame["time"] >= resume] if resume > start else frame
    return OhlcvResult(
        instrument,
        _assemble(view, None, start, limit),
        stale=stale,
        last_bar_time=last_bar_time,
        age_seconds=age_seconds,
        warning=_stale_warning(
            None,
            last_bar_time,
            age_seconds,
            stale,
        ),
        trimmed_start=resume if resume > start else None,
    )


def _closed_rows(
    tail: OhlcvResult | None, interval: str, now: int
) -> DataFrame:
    if tail is None:
        return empty_frame()
    return drop_forming(tail.frame, interval, now)


def _stale_warning(
    tail: OhlcvResult | None,
    last_bar_time: int | None,
    age_seconds: int | None,
    stale: bool,
    *,
    source_unavailable: bool | None = None,
) -> str | None:
    """缓存超出容忍窗口时给出可展示的告警。"""
    if not stale or last_bar_time is None or age_seconds is None:
        return None
    stamp = datetime.fromtimestamp(last_bar_time, tz=UTC).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    unavailable = (tail is None) if source_unavailable is None else source_unavailable
    reason = "行情源不可用" if unavailable else "行情数据滞后"
    return (
        f"{reason}，当前显示缓存数据；最后一根已收盘 K 线 {stamp}，"
        f"滞后 {_format_age(age_seconds)}。请检查网络或代理。"
    )


def _format_age(seconds: int) -> str:
    if seconds >= 86_400:
        days, remainder = divmod(seconds, 86_400)
        return f"{days} 天 {remainder // 3_600} 小时"
    if seconds >= 3_600:
        hours, remainder = divmod(seconds, 3_600)
        return f"{hours} 小时 {remainder // 60} 分钟"
    return f"{max(seconds, 0) // 60} 分钟"


def _window_end(
    merged: DataFrame,
    tail: OhlcvResult | None,
    interval: str,
    now: int,
) -> int:
    """窗口上界取实际已收盘 bar 的时间，避免依赖周期对齐假设。"""
    if not merged.empty:
        return int(merged["time"].max())
    if tail is not None:
        last = int(tail.frame["time"].max())
        return (
            last
            if bar_close(interval, last) <= now
            else shift_open(interval, last, -1)
        )
    raise BinanceError("没有可用的已收盘 K 线")


@dataclass(frozen=True, slots=True)
class _Coverage:
    """补拉后的覆盖结果：`raw` 落盘，`view` 是从可用起点开始的返回序列。"""

    raw: DataFrame
    view: DataFrame
    earliest_verified: int | None
    trimmed_start: int | None


def _ensure_coverage(
    instrument: Instrument,
    interval: str,
    frame: DataFrame,
    start: int,
    end: int,
    now: int,
    *,
    earliest_verified: int | None,
) -> _Coverage:
    """补拉缺口；仍补不齐时把起点后移到最后一个空洞之后。"""
    gaps = _pending_gaps(frame, start, end, interval, earliest_verified)
    if gaps:
        head_pending = gaps[0][0] == start and _is_listing_head(frame, start)
        frame = merge_frames(
            frame, _fetch_gaps(instrument, interval, gaps, now)
        )
        if head_pending:
            earliest_verified = start

    times = (
        frame["time"].to_numpy(dtype=np.int64)
        if not frame.empty
        else np.array([], dtype=np.int64)
    )
    resume = continuous_start(times, start, end, interval)
    view = frame.loc[frame["time"] >= resume] if resume > start else frame
    return _Coverage(
        raw=frame,
        view=view,
        earliest_verified=earliest_verified,
        trimmed_start=resume if resume > start else None,
    )


def _pending_gaps(
    frame: DataFrame,
    start: int,
    end: int,
    interval: str,
    earliest_verified: int | None,
) -> list[tuple[int, int]]:
    times = (
        frame["time"].to_numpy(dtype=np.int64)
        if not frame.empty
        else np.array([], dtype=np.int64)
    )
    gaps = missing_ranges(times, start, end, interval)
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
    instrument: Instrument,
    interval: str,
    gaps: list[tuple[int, int]],
    now: int,
) -> DataFrame:
    rows: list[KlineRow] = []
    for low, high in gaps:
        rows.extend(
            fetch_klines_range(instrument, interval, low, high)
        )
    if not rows:
        return empty_frame()
    return drop_forming(klines_to_frame(rows), interval, now)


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
