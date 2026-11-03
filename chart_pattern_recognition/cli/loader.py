"""缓存优先的行情加载与只读缓存盘点。

在线路径完全复用 `server.quotes.load_ohlcv_range`；离线路径只读
`.data/klines/{market}/{symbol}_{interval}.parquet`。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pandas import DataFrame

from ..server.binance import (
    SUPPORTED_INTERVALS,
    BinanceError,
    Market,
    OhlcvResult,
    interval_seconds,
)
from ..server.klines_store import (
    DEFAULT_CACHE_DIR,
    KlineKey,
    KlineStore,
    missing_ranges,
)
from .errors import CliError, ExitCode
from .timeparse import TimeRange

_COLUMNS = ("time", "open", "high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class DataRequest:
    """一次行情读取请求。"""

    symbol: str
    interval: str
    window: TimeRange
    market: Market | None = None
    offline: bool = False
    cache_dir: Path = DEFAULT_CACHE_DIR


@dataclass(frozen=True, slots=True)
class DataWindow:
    """读取结果；`source` 只用于展示。"""

    symbol: str
    interval: str
    market: Market
    frame: DataFrame
    requested_start: int
    requested_end: int
    source: str


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """一个缓存文件的覆盖摘要。"""

    market: Market
    symbol: str
    interval: str
    bars: int
    first_time: int | None
    last_time: int | None
    gaps: int
    missing_bars: int
    file_bytes: int
    earliest_verified: int | None
    path: Path


def normalize_symbol(symbol: str) -> str:
    """交易对规范化为大写字母数字。"""
    text = symbol.strip().upper()
    if not text or not text.isalnum():
        raise CliError(f"非法交易对：{symbol!r}", ExitCode.USAGE)
    return text


def validate_interval(interval: str) -> str:
    """周期必须在 Binance 支持列表内。"""
    text = interval.strip()
    if text not in SUPPORTED_INTERVALS:
        raise CliError(
            f"不支持的周期：{interval!r}；可选：{', '.join(SUPPORTED_INTERVALS)}",
            ExitCode.USAGE,
        )
    return text


def load_window(request: DataRequest) -> DataWindow:
    """读取请求区间；离线只读缓存，在线补齐缺口。

    Raises
    ------
    CliError
        数据不可用、区间为空或网络失败。
    """
    symbol = normalize_symbol(request.symbol)
    interval = validate_interval(request.interval)
    if request.window.start > request.window.end:
        raise CliError("行情区间为空：起始时间晚于结束时间", ExitCode.USAGE)

    if request.offline:
        market, frame = _read_cache(
            symbol,
            interval,
            request.window,
            request.market,
            request.cache_dir,
        )
        return DataWindow(
            symbol=symbol,
            interval=interval,
            market=market,
            frame=frame,
            requested_start=request.window.start,
            requested_end=request.window.end,
            source="cache",
        )

    try:
        result = _load_online(
            symbol,
            interval,
            request.window,
            request.market,
            request.cache_dir,
        )
    except BinanceError as exc:
        raise CliError(f"行情读取失败：{exc}", ExitCode.DATA) from exc
    frame = _clean_window(result.frame)
    if frame.empty:
        raise CliError(
            f"{symbol} {interval} 在所选区间内没有已收盘 K 线",
            ExitCode.DATA,
        )
    return DataWindow(
        symbol=symbol,
        interval=interval,
        market=result.market,
        frame=frame,
        requested_start=request.window.start,
        requested_end=request.window.end,
        source="online",
    )


def _load_online(
    symbol: str,
    interval: str,
    window: TimeRange,
    market: Market | None,
    cache_dir: Path,
) -> OhlcvResult:
    from ..server.quotes import load_ohlcv_range

    return load_ohlcv_range(
        symbol,
        interval,
        window.start,
        window.end,
        market=market,
        cache_dir=cache_dir,
    )


def _read_cache(
    symbol: str,
    interval: str,
    window: TimeRange,
    market: Market | None,
    cache_dir: Path,
) -> tuple[Market, DataFrame]:
    """按市场顺序读缓存；显式 market 只读该市场。"""
    markets = [market] if market is not None else [Market.SPOT, Market.FUTURES]
    store = KlineStore(cache_dir=cache_dir)
    for candidate in markets:
        stored = store.read(KlineKey(candidate, symbol, interval))
        frame = _clean_window(stored.frame)
        if frame.empty:
            continue
        clipped = frame.loc[
            frame["time"].between(window.start, window.end)
        ].reset_index(drop=True)
        if not clipped.empty:
            return candidate, clipped
    locations = "、".join(
        str(cache_dir / candidate.value / f"{symbol}_{interval}.parquet")
        for candidate in markets
    )
    raise CliError(
        f"缓存中没有 {symbol} {interval} 的可用 K 线：{locations}；"
        "去掉 --offline 可在线补齐",
        ExitCode.DATA,
    )


def cache_inventory(
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    symbol: str | None = None,
    interval: str | None = None,
) -> list[CacheEntry]:
    """扫描缓存目录，返回每个文件的覆盖摘要。

    只读；不触发任何网络请求。损坏文件按 0 根处理并被跳过。
    """
    if not cache_dir.exists():
        return []
    wanted_symbol = normalize_symbol(symbol) if symbol else None
    wanted_interval = validate_interval(interval) if interval else None
    store = KlineStore(cache_dir=cache_dir)
    entries: list[CacheEntry] = []
    for path in sorted(cache_dir.glob("*/*.parquet")):
        try:
            market = Market(path.parent.name)
        except ValueError:
            continue
        parts = path.stem.rsplit("_", 1)
        if len(parts) != 2:
            continue
        file_symbol, file_interval = parts
        if not file_symbol.isalnum() or file_interval not in SUPPORTED_INTERVALS:
            continue
        if wanted_symbol is not None and file_symbol != wanted_symbol:
            continue
        if wanted_interval is not None and file_interval != wanted_interval:
            continue
        key = KlineKey(market, file_symbol, file_interval)
        stored = store.read(key)
        frame = stored.frame
        if frame.empty:
            continue
        first = int(frame["time"].iloc[0])
        last = int(frame["time"].iloc[-1])
        step = interval_seconds(file_interval)
        gaps = missing_ranges(
            frame["time"].to_numpy(dtype="int64"),
            first,
            last,
            step,
        )
        entries.append(
            CacheEntry(
                market=market,
                symbol=file_symbol,
                interval=file_interval,
                bars=len(frame),
                first_time=first,
                last_time=last,
                gaps=len(gaps),
                missing_bars=sum((high - low) // step + 1 for low, high in gaps),
                file_bytes=path.stat().st_size,
                earliest_verified=stored.earliest_verified,
                path=path,
            )
        )
    return entries


def _clean_window(frame: DataFrame) -> DataFrame:
    """只保留标准列、升序去重，避免缓存文件带多余列或乱序。"""
    if frame.empty:
        return frame.loc[:, list(_COLUMNS)].reset_index(drop=True)
    cleaned = (
        frame.loc[:, list(_COLUMNS)]
        .drop_duplicates("time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )
    return cleaned
