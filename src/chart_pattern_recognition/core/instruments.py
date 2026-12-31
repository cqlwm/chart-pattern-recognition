"""Binance 行情身份：市场枚举、官方 symbol 与展示别名的唯一来源。

本模块是叶子层，不 import 任何项目模块。内部缓存、API、回测 spec、台账和证据
一律使用 `Instrument(market, symbol)`；`.P` 只是输入/展示别名，不得进入后端契约。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Market(StrEnum):
    """Binance 行情市场。"""

    SPOT = "spot"
    USDM = "usdm"
    COINM = "coinm"


SUPPORTED_MARKETS: tuple[Market, ...] = (Market.SPOT, Market.USDM)


class InstrumentError(ValueError):
    """行情身份非法。"""


class InstrumentParseError(InstrumentError):
    """symbol 或别名无法解析。"""


class UnsupportedMarketError(InstrumentError):
    """市场尚未接入（COIN-M / 交割合约）。"""


_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]{5,20}")
_COINM_SYMBOL_PATTERN = re.compile(r"[A-Z0-9]{2,20}USD_(?:PERP|\d{6})")
_COINM_BASE_PATTERN = re.compile(r"[A-Z0-9]{2,20}USD")


@dataclass(frozen=True, slots=True)
class Instrument:
    """一个可交易的 Binance 合约：市场 + 官方 symbol。"""

    market: Market
    symbol: str

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if symbol != self.symbol:
            object.__setattr__(self, "symbol", symbol)
        if not symbol:
            raise InstrumentParseError("symbol 不能为空")

        if self.market is Market.COINM:
            if _COINM_SYMBOL_PATTERN.fullmatch(symbol) is None:
                raise InstrumentParseError(
                    f"非法的币本位 symbol：{symbol}；应为 BTCUSD_PERP 或 BTCUSD_261225"
                )
            return

        if self.market is Market.USDM and "_" in symbol:
            raise UnsupportedMarketError(
                f"本版本仅支持 U 本位永续，暂不支持交割合约：{symbol}"
            )
        if _SYMBOL_PATTERN.fullmatch(symbol) is None:
            raise InstrumentParseError(
                f"非法的 Binance symbol：{symbol}；只能包含大写字母和数字，长度 5-20"
            )

    @classmethod
    def spot(cls, symbol: str) -> Instrument:
        return cls(Market.SPOT, symbol)

    @classmethod
    def usdm(cls, symbol: str) -> Instrument:
        return cls(Market.USDM, symbol)

    @property
    def key(self) -> str:
        """跨缓存、spec、台账使用的规范键。"""
        return f"binance:{self.market.value}:{self.symbol}"

    @property
    def display_alias(self) -> str:
        """给用户看的 TradingView 风格别名。"""
        if self.market is Market.SPOT:
            return self.symbol
        if self.market is Market.USDM:
            return f"{self.symbol}.P"
        if self.symbol.endswith("_PERP"):
            return f"{self.symbol.removesuffix('_PERP')}.P"
        return self.symbol

    def require_supported(self) -> None:
        """确认市场已接入；COIN-M 在解析后可调用本方法给出统一错误。"""
        if self.market not in SUPPORTED_MARKETS:
            raise UnsupportedMarketError(
                "币本位合约暂不支持，请使用 spot 或 usdm"
            )


def parse_alias(text: str) -> Instrument:
    """把用户输入解析为 Instrument；不接受带空格的 symbol。

    支持：
    - `BTCUSDT` → spot
    - `BTCUSDT.P` → usdm 永续
    - `BTCUSD.P` / `BTCUSD_PERP` → coinm `BTCUSD_PERP`（调用方需再 require_supported）
    - `BTCUSDT_261225` → 交割合约，本版本直接拒绝
    """
    normalized = text.strip().upper()
    if not normalized:
        raise InstrumentParseError("symbol 不能为空")

    if normalized.endswith(".P"):
        base = normalized[:-2]
        if _COINM_BASE_PATTERN.fullmatch(base) is not None:
            return Instrument(Market.COINM, f"{base}_PERP")
        return Instrument(Market.USDM, base)

    if normalized.endswith("_PERP"):
        base = normalized.removesuffix("_PERP")
        if _COINM_BASE_PATTERN.fullmatch(base) is not None:
            return Instrument(Market.COINM, normalized)

    if "_" in normalized:
        raise UnsupportedMarketError(
            f"本版本仅支持现货与 U 本位永续，暂不支持交割合约：{normalized}"
        )

    return Instrument(Market.SPOT, normalized)


def interval_slug(interval: str) -> str:
    """缓存文件名使用的周期 slug。

    macOS 默认大小写不敏感，`1M` 与 `1m` 会落到同一个文件；月线固定写成
    `1month`，确保缓存文件不互相覆盖。其余周期保持原样。
    """
    return "1month" if interval == "1M" else interval


def interval_from_slug(slug: str) -> str | None:
    """把缓存文件名中的 slug 还原为周期；未知 slug 返回 None。"""
    if slug == "1month":
        return "1M"
    return slug


def kline_cache_path(cache_dir: Path, instrument: Instrument, interval: str) -> Path:
    """`{cache_dir}/{market}/{symbol}_{interval_slug}.parquet` 的唯一拼接入口。"""
    return (
        cache_dir
        / instrument.market.value
        / f"{instrument.symbol}_{interval_slug(interval)}.parquet"
    )
