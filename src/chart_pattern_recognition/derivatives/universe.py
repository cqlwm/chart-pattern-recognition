"""宇宙快照：解析 Binance `/fapi/v1/exchangeInfo` 与 `/fapi/v1/ticker/24hr`。

只描述“有什么合约、属于什么类别、何时上市、现在什么状态、当前流动性”，
不做收益、不选币、不写台账。口径见 `.memory/43-universe-census.md`。

任何网络/协议错误统一收敛为 `UniverseError`；测试通过 `httpx.MockTransport` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import cast

import httpx

from .contracts import BASE_URL

__all__ = [
    "BASE_URL",
    "BookTicker",
    "ContractInfo",
    "ContractStatus",
    "ContractType",
    "Ticker24h",
    "UnderlyingType",
    "UniverseError",
    "UniverseSnapshot",
    "fetch_book_tickers",
    "fetch_snapshot",
    "parse_book_tickers",
    "parse_exchange_info",
    "parse_tickers",
    "spread_bp",
]

_EXCHANGE_INFO_PATH = "/fapi/v1/exchangeInfo"
_TICKER_PATH = "/fapi/v1/ticker/24hr"
_BOOK_TICKER_PATH = "/fapi/v1/ticker/bookTicker"


class UniverseError(RuntimeError):
    """宇宙快照拉取或解析失败。"""


class UnderlyingType(StrEnum):
    """交易所给出的标的大类；未知值保留为 `UNKNOWN`。"""

    COIN = "COIN"
    EQUITY = "EQUITY"
    HK_EQUITY = "HK_EQUITY"
    KR_EQUITY = "KR_EQUITY"
    TW_EQUITY = "TW_EQUITY"
    CN_EQUITY = "CN_EQUITY"
    COMMODITY = "COMMODITY"
    PREMARKET = "PREMARKET"
    INDEX = "INDEX"
    FX = "FX"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_raw(cls, value: object) -> UnderlyingType:
        if isinstance(value, str):
            try:
                return cls(value.upper())
            except ValueError:
                return cls.UNKNOWN
        return cls.UNKNOWN


class ContractType(StrEnum):
    """合约类型；季度合约不并入永续。"""

    PERPETUAL = "PERPETUAL"
    TRADIFI_PERPETUAL = "TRADIFI_PERPETUAL"
    CURRENT_QUARTER = "CURRENT_QUARTER"
    NEXT_QUARTER = "NEXT_QUARTER"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_raw(cls, value: object) -> ContractType:
        if isinstance(value, str):
            try:
                return cls(value.upper())
            except ValueError:
                return cls.UNKNOWN
        return cls.UNKNOWN


class ContractStatus(StrEnum):
    """合约状态；只有 TRADING 进入可交易池。"""

    TRADING = "TRADING"
    SETTLING = "SETTLING"
    PENDING_TRADING = "PENDING_TRADING"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_raw(cls, value: object) -> ContractStatus:
        if isinstance(value, str):
            try:
                return cls(value.upper())
            except ValueError:
                return cls.UNKNOWN
        return cls.UNKNOWN


@dataclass(frozen=True, slots=True)
class ContractInfo:
    """一条合约目录；只描述身份与规格，不描述收益。"""

    symbol: str
    base_asset: str
    quote_asset: str
    margin_asset: str
    underlying_type: UnderlyingType
    underlying_sub_type: str
    contract_type: ContractType
    status: ContractStatus
    onboard_ms: int | None
    delivery_ms: int | None
    tick_size: float | None
    step_size: float | None
    min_notional: float | None

    @property
    def is_trading(self) -> bool:
        return self.status is ContractStatus.TRADING

    def age_days(self, now_ms: int) -> float | None:
        """上市至 `now_ms` 的天数；未来上市返回 0，缺失返回 None。"""
        if self.onboard_ms is None:
            return None
        return max(0.0, (now_ms - self.onboard_ms) / 86_400_000.0)


@dataclass(frozen=True, slots=True)
class Ticker24h:
    """当前 24h 摘要；端点不返回 bid/ask，因此没有 spread 定义。"""

    symbol: str
    last_price: float
    change_pct: float
    quote_volume: float
    count: int
    high: float
    low: float

    @property
    def range_bps(self) -> float | None:
        """24h 高低振幅（bp）；只作波动代理，不是点差。"""
        if self.last_price <= 0.0:
            return None
        return (self.high - self.low) / self.last_price * 10_000.0


@dataclass(frozen=True, slots=True)
class BookTicker:
    """一次盘口快照；点差用于竞争密度判定，不是历史平均。"""

    symbol: str
    bid: float
    ask: float
    time: int

    @property
    def spread_bp(self) -> float | None:
        """买卖价差（bp）；盘口缺失或倒挂时返回 None。"""
        try:
            return spread_bp(bid=self.bid, ask=self.ask)
        except ValueError:
            return None


def spread_bp(*, bid: float, ask: float) -> float:
    """买卖价差（bp，按中间价）。

    盘口缺失（任一价格为 0）或倒挂时抛 `ValueError`：这类快照不能参与
    竞争密度判定，调用方应把它当作“没有报价”。
    """
    if not (bid > 0.0 and ask > 0.0):
        raise ValueError(f"bid/ask 必须为正：{bid}/{ask}")
    if ask < bid:
        raise ValueError(f"盘口倒挂：bid={bid} > ask={ask}")
    mid = (bid + ask) / 2.0
    return (ask - bid) / mid * 10_000.0


@dataclass(frozen=True, slots=True)
class UniverseSnapshot:
    """一次抓取的完整快照：解析结果 + 原始响应，便于审计与重放。"""

    fetched_at: str
    contracts: tuple[ContractInfo, ...]
    tickers: tuple[Ticker24h, ...]
    raw_exchange_info: object
    raw_tickers: object


def parse_exchange_info(payload: object) -> tuple[ContractInfo, ...]:
    """解析 exchangeInfo；未知枚举不丢弃，缺必填字段才报错。"""
    record = _mapping(payload, "exchangeInfo")
    symbols = _sequence(record.get("symbols"), "exchangeInfo.symbols")
    contracts: list[ContractInfo] = []
    for index, item in enumerate(symbols):
        row = _mapping(item, f"symbols[{index}]")
        filters = _optional_sequence(row.get("filters"))
        contracts.append(
            ContractInfo(
                symbol=_required_str(row, "symbol", index),
                base_asset=_required_str(row, "baseAsset", index),
                quote_asset=_required_str(row, "quoteAsset", index),
                margin_asset=_optional_str(row.get("marginAsset"), ""),
                underlying_type=UnderlyingType.from_raw(
                    row.get("underlyingType")
                ),
                underlying_sub_type=",".join(
                    _string_list(row.get("underlyingSubType"))
                ),
                contract_type=ContractType.from_raw(row.get("contractType")),
                status=ContractStatus.from_raw(row.get("status")),
                onboard_ms=_optional_int(row.get("onboardDate")),
                delivery_ms=_optional_int(row.get("deliveryDate")),
                tick_size=_filter_float(filters, "PRICE_FILTER", "tickSize"),
                step_size=_filter_float(filters, "LOT_SIZE", "stepSize"),
                min_notional=_filter_float(
                    filters, "MIN_NOTIONAL", "notional"
                )
                or _filter_float(filters, "MIN_NOTIONAL", "minNotional"),
            )
        )
    return tuple(contracts)


def parse_tickers(payload: object) -> tuple[Ticker24h, ...]:
    """解析 24hr ticker；缺失数值字段直接报错，不补 0。"""
    rows = _sequence(payload, "ticker/24hr")
    tickers: list[Ticker24h] = []
    for index, item in enumerate(rows):
        row = _mapping(item, f"tickers[{index}]")
        tickers.append(
            Ticker24h(
                symbol=_required_str(row, "symbol", index),
                last_price=_required_float(row, "lastPrice", index),
                change_pct=_optional_float(
                    row.get("priceChangePercent"), 0.0
                ),
                quote_volume=_required_float(row, "quoteVolume", index),
                count=int(_required_float(row, "count", index)),
                high=_required_float(row, "highPrice", index),
                low=_required_float(row, "lowPrice", index),
            )
        )
    return tuple(tickers)


def parse_book_tickers(payload: object) -> tuple[BookTicker, ...]:
    """解析 bookTicker 数组；缺 symbol 的行跳过，价格缺失记 0。"""
    rows = _sequence(payload, "bookTicker")
    tickers: list[BookTicker] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        row = {str(key): value for key, value in cast(dict[object, object], item).items()}
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            continue
        tickers.append(
            BookTicker(
                symbol=symbol,
                bid=_optional_float(row.get("bidPrice"), 0.0),
                ask=_optional_float(row.get("askPrice"), 0.0),
                time=_optional_int(row.get("time")) or 0,
            )
        )
    return tuple(tickers)


def fetch_book_tickers(client: httpx.Client) -> tuple[BookTicker, ...]:
    """抓取全市场盘口快照；失败抛 `UniverseError`。"""
    return parse_book_tickers(_get_json(client, _BOOK_TICKER_PATH))


def fetch_snapshot(client: httpx.Client) -> UniverseSnapshot:
    """抓取两个公开端点并解析；任一失败抛 `UniverseError`。"""
    raw_info = _get_json(client, _EXCHANGE_INFO_PATH)
    raw_tickers = _get_json(client, _TICKER_PATH)
    return UniverseSnapshot(
        fetched_at=datetime.now(UTC).isoformat(),
        contracts=parse_exchange_info(raw_info),
        tickers=parse_tickers(raw_tickers),
        raw_exchange_info=raw_info,
        raw_tickers=raw_tickers,
    )


def _get_json(client: httpx.Client, path: str) -> object:
    try:
        response = client.get(BASE_URL + path)
    except httpx.HTTPError as exc:
        raise UniverseError(f"{path} 网络错误：{exc}") from exc
    if response.status_code != 200:
        raise UniverseError(f"{path} HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise UniverseError(f"{path} 响应不是合法 JSON") from exc


def _mapping(payload: object, what: str) -> Mapping[str, object]:
    if not isinstance(payload, dict):
        raise UniverseError(f"{what} 必须是 JSON 对象")
    raw = cast(dict[object, object], payload)
    return {str(key): value for key, value in raw.items()}


def _sequence(payload: object, what: str) -> Sequence[object]:
    if not isinstance(payload, list):
        raise UniverseError(f"{what} 必须是 JSON 数组")
    return cast(list[object], payload)


def _optional_sequence(payload: object) -> Sequence[object]:
    return cast(list[object], payload) if isinstance(payload, list) else []


def _required_str(
    row: Mapping[str, object], key: str, index: int
) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value:
        raise UniverseError(f"symbols[{index}].{key} 缺失或不是字符串")
    return value


def _optional_str(value: object, default: str) -> str:
    return value if isinstance(value, str) else default


def _required_float(
    row: Mapping[str, object], key: str, index: int
) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise UniverseError(f"tickers[{index}].{key} 缺失")
    try:
        return float(value)
    except ValueError as exc:
        raise UniverseError(f"tickers[{index}].{key} 不是数值") from exc


def _optional_float(value: object, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, str)]


def _filter_float(
    filters: Sequence[object], filter_type: str, field: str
) -> float | None:
    for item in filters:
        if not isinstance(item, dict):
            continue
        record = cast(dict[object, object], item)
        if record.get("filterType") != filter_type:
            continue
        return _optional_float(record.get(field), 0.0) or None
    return None
