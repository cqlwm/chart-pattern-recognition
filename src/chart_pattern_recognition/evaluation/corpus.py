"""评估脚本的行情路径助手：统一到 `.data/klines/{market}/`。

旧脚本的 `data_dir` 参数仍表示项目数据根目录（默认 `.data`），
路径助手负责追加 `klines/{market}/`，避免每个脚本各拼一套。
"""

from __future__ import annotations

from pathlib import Path

from ..core.instruments import Instrument, Market, interval_slug, kline_cache_path

DEFAULT_DATA_DIR = Path(".data")


def spot_path(
    symbol: str,
    interval: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    return kline_cache_path(data_dir / "klines", Instrument.spot(symbol), interval)


def usdm_path(
    symbol: str,
    interval: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    return kline_cache_path(data_dir / "klines", Instrument.usdm(symbol), interval)


def market_path(
    symbol: str,
    interval: str,
    market: Market,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    return kline_cache_path(data_dir / "klines", Instrument(market, symbol), interval)


def spot_files(
    interval: str | None = None,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[Path]:
    directory = data_dir / "klines" / Market.SPOT.value
    pattern = (
        f"*_{interval_slug(interval)}.parquet"
        if interval is not None
        else "*.parquet"
    )
    return sorted(directory.glob(pattern))


def usdm_files(
    interval: str | None = None,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[Path]:
    directory = data_dir / "klines" / Market.USDM.value
    pattern = (
        f"*_{interval_slug(interval)}.parquet"
        if interval is not None
        else "*.parquet"
    )
    return sorted(directory.glob(pattern))
