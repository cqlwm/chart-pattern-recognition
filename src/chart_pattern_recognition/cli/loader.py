"""缓存优先的行情加载与只读缓存盘点。

在线路径完全复用 `market.quotes.load_ohlcv_range`；离线路径只读
`.data/klines/{market}/{symbol}_{interval}.parquet`。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pandas import DataFrame

from ..core.instruments import (
    Instrument,
    InstrumentError,
    Market,
    interval_from_slug,
    kline_cache_path,
    parse_alias,
)
from ..core.intervals import SUPPORTED_INTERVALS, bars_between
from ..market.binance import (
    BinanceError,
    OhlcvResult,
)
from ..market.klines_store import (
    DEFAULT_CACHE_DIR,
    KlineKey,
    KlineStore,
    continuous_start,
    missing_ranges,
)
from .errors import CliError, ExitCode
from .timeparse import TimeRange

_COLUMNS = ("time", "open", "high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class DataRequest:
    """一次行情读取请求；instrument 已在 CLI 输入边界解析完成。"""

    instrument: Instrument
    interval: str
    window: TimeRange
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


def resolve_instrument(symbol: str, market: Market | None) -> Instrument:
    """CLI 输入边界：别名 → Instrument。

    `--market` 显式给出时，别名中的市场必须与之一致；裸 symbol 默认现货。
    """
    try:
        parsed = parse_alias(symbol)
        if market is None:
            parsed.require_supported()
            return parsed
        if parsed.market is not market and parsed.market is not Market.SPOT:
            raise CliError(
                f"symbol {symbol!r} 暗示 {parsed.market.value}，与 --market {market.value} 冲突",
                ExitCode.USAGE,
            )
        instrument = Instrument(market, parsed.symbol)
        instrument.require_supported()
        return instrument
    except InstrumentError as exc:
        raise CliError(str(exc), ExitCode.USAGE) from exc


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
    instrument = request.instrument
    try:
        instrument.require_supported()
    except InstrumentError as exc:
        raise CliError(str(exc), ExitCode.USAGE) from exc
    interval = validate_interval(request.interval)
    if request.window.start > request.window.end:
        raise CliError("行情区间为空：起始时间晚于结束时间", ExitCode.USAGE)

    if request.offline:
        frame = _read_cache(
            instrument,
            interval,
            request.window,
            request.cache_dir,
        )
        return DataWindow(
            symbol=instrument.symbol,
            interval=interval,
            market=instrument.market,
            frame=frame,
            requested_start=request.window.start,
            requested_end=request.window.end,
            source="cache",
        )

    try:
        result = _load_online(
            instrument,
            interval,
            request.window,
            request.cache_dir,
        )
    except BinanceError as exc:
        raise CliError(f"行情读取失败：{exc}", ExitCode.DATA) from exc
    frame = _clean_window(result.frame)
    if frame.empty:
        raise CliError(
            f"{instrument.key} {interval} 在所选区间内没有已收盘 K 线",
            ExitCode.DATA,
        )
    return DataWindow(
        symbol=instrument.symbol,
        interval=interval,
        market=instrument.market,
        frame=frame,
        requested_start=request.window.start,
        requested_end=request.window.end,
        source="online",
    )


def _load_online(
    instrument: Instrument,
    interval: str,
    window: TimeRange,
    cache_dir: Path,
) -> OhlcvResult:
    from ..market.quotes import load_ohlcv_range

    return load_ohlcv_range(
        instrument,
        interval,
        window.start,
        window.end,
        cache_dir=cache_dir,
    )


def _read_cache(
    instrument: Instrument,
    interval: str,
    window: TimeRange,
    cache_dir: Path,
) -> DataFrame:
    """只读显式市场的缓存，不做跨市场回退。"""
    store = KlineStore(cache_dir=cache_dir)
    stored = store.read(KlineKey.from_instrument(instrument, interval))
    frame = _clean_window(stored.frame)
    if not frame.empty:
        resume = continuous_start(
            frame["time"].to_numpy(dtype=np.int64),
            window.start,
            window.end,
            interval,
        )
        clipped = frame.loc[
            frame["time"].between(resume, window.end)
        ].reset_index(drop=True)
        if not clipped.empty:
            return clipped
    path = kline_cache_path(cache_dir, instrument, interval)
    raise CliError(
        f"缓存中没有 {instrument.key} {interval} 的可用 K 线：{path}；"
        "去掉 --offline 可在线补齐",
        ExitCode.DATA,
    )


def cache_inventory(
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    instrument: Instrument | None = None,
    interval: str | None = None,
) -> list[CacheEntry]:
    """扫描缓存目录，返回每个文件的覆盖摘要。

    只读；不触发任何网络请求。损坏文件按 0 根处理并被跳过。
    `instrument` 同时过滤 market 与 symbol，避免同名交易对混在一起。
    """
    if not cache_dir.exists():
        return []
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
        file_symbol, file_slug = parts
        file_interval = interval_from_slug(file_slug)
        if (
            file_interval is None
            or not file_symbol.isalnum()
            or file_interval not in SUPPORTED_INTERVALS
        ):
            continue
        if instrument is not None and (
            market is not instrument.market or file_symbol != instrument.symbol
        ):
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
        gaps = missing_ranges(
            frame["time"].to_numpy(dtype="int64"),
            first,
            last,
            file_interval,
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
                missing_bars=sum(
                    bars_between(file_interval, low, high)
                    for low, high in gaps
                ),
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
