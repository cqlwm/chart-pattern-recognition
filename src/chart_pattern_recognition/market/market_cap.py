"""USDT-M 永续合约对应币种的市值快照。

主源：Binance `/futures/data/openInterestHist` 的 `CMCCirculatingSupply`
（CoinMarketCap 流通量）× 隐含价格（`sumOpenInterestValue / sumOpenInterest`）。
兜底：CoinGecko Demo API `/coins/markets`，API Key 从环境变量
`COINGECKO_DEMO_API_KEY` 读取，缺失时匿名请求（限流更严）。
每个 UTC 日最多保存一行快照到 `.data/market_cap/{symbol}.parquet`，内存 TTL 缓存
避免每个 tick 重复读盘；历史日快照可用 `backfill_market_cap_history` 走 CoinGecko
`market_chart/range` 回补。上游失败返回 None 或抛 `MarketCapError`，不得中断调用方。
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast
from urllib.parse import quote

import httpx
import pandas as pd
from pandas import DataFrame

from .binance import notify_rate_limit, shared_client
from .cache import TtlCache

__all__ = [
    "COINGECKO_API_KEY_ENV",
    "DEFAULT_CACHE_DIR",
    "MarketCap",
    "MarketCapError",
    "MarketCapProvider",
    "MarketCapSource",
    "MarketCapStore",
    "backfill_market_cap_history",
    "base_asset",
    "clear_cache",
    "coingecko_symbol",
    "current_market_cap",
    "fetch_binance_market_cap",
    "fetch_coingecko_history",
    "fetch_coingecko_market_cap",
    "parse_binance_open_interest",
    "parse_coingecko_market",
    "resolve_market_cap",
    "utc_day_start",
]

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = Path(".data/market_cap")
COINGECKO_API_KEY_ENV = "COINGECKO_DEMO_API_KEY"

_BINANCE_OI_HIST_URL = "https://fapi.binance.com/futures/data/openInterestHist"
_COINGECKO_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
_COINGECKO_MARKET_CHART_RANGE_URL = (
    "https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart/range"
)
_COINGECKO_KEY_HEADER = "x-cg-demo-api-key"
_REQUEST_TIMEOUT_SECONDS = 5.0
_MEMORY_TTL_SECONDS = 300.0
_SECONDS_PER_DAY = 86_400
_QUOTE_SUFFIXES: tuple[str, ...] = ("USDT", "USDC", "FDUSD", "BUSD")
_UNIT_MULTIPLIERS: tuple[tuple[str, float], ...] = (
    ("1M", 1_000_000.0),
    ("1000000", 1_000_000.0),
    ("100000", 100_000.0),
    ("10000", 10_000.0),
    ("1000", 1_000.0),
)
_COLUMNS: tuple[str, ...] = (
    "time",
    "symbol",
    "price_usd",
    "circulating_supply",
    "market_cap_usd",
    "source",
    "as_of",
)


class MarketCapSource(StrEnum):
    """市值数据来源。"""

    BINANCE = "binance"
    COINGECKO = "coingecko"


class MarketCapError(RuntimeError):
    """市值拉取或解析失败。"""


@dataclass(frozen=True, slots=True)
class MarketCap:
    """单个 USDT-M 合约对应币种在某个时刻的市值快照（USD）。"""

    symbol: str
    market_cap_usd: float
    price_usd: float
    circulating_supply: float
    source: MarketCapSource
    as_of: int

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("symbol 不能为空")
        for name, value in (
            ("market_cap_usd", self.market_cap_usd),
            ("price_usd", self.price_usd),
            ("circulating_supply", self.circulating_supply),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} 必须是有限正数，实际 {value!r}")
        if self.as_of < 0:
            raise ValueError(f"as_of 不能为负，实际 {self.as_of}")


MarketCapProvider = Callable[[str], MarketCap | None]


# ---------------------------------------------------------------------------
# 标的与时间工具
# ---------------------------------------------------------------------------


def utc_day_start(ts: int) -> int:
    """返回 UTC 日零点（秒）。"""
    if ts < 0:
        raise ValueError(f"时间戳不能为负，实际 {ts}")
    return ts - ts % _SECONDS_PER_DAY


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not normalized or not normalized.isalnum():
        raise ValueError(f"非法的 Binance symbol：{symbol!r}")
    return normalized


def base_asset(symbol: str) -> str:
    """去掉计价货币后缀，如 `BTCUSDT` → `BTC`。"""
    normalized = _normalize_symbol(symbol)
    for suffix in _QUOTE_SUFFIXES:
        if normalized.endswith(suffix) and len(normalized) > len(suffix):
            return normalized[: -len(suffix)]
    return normalized


def coingecko_symbol(symbol: str) -> str:
    """转为 CoinGecko 查询用 ticker，如 `1000PEPEUSDT` → `pepe`。"""
    base = base_asset(symbol)
    for prefix, _ in _UNIT_MULTIPLIERS:
        if base.startswith(prefix) and len(base) > len(prefix):
            return base[len(prefix) :].lower()
    return base.lower()


def _unit_multiplier(symbol: str) -> float:
    """合约面值倍数（如 `1000PEPE` → 1000），普通合约返回 1。"""
    base = base_asset(symbol)
    for prefix, multiplier in _UNIT_MULTIPLIERS:
        if base.startswith(prefix) and len(base) > len(prefix):
            return multiplier
    return 1.0


def _coingecko_candidates(symbol: str) -> tuple[str, ...]:
    base = base_asset(symbol).lower()
    stripped = coingecko_symbol(symbol)
    if stripped == base:
        return (base,)
    return (stripped, base)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def parse_binance_open_interest(payload: object, *, symbol: str) -> MarketCap:
    """把 `openInterestHist` 响应解析为市值快照；取最后一条（最新）。"""
    if not isinstance(payload, list):
        raise MarketCapError("openInterestHist 响应不是数组")
    items = cast(list[object], payload)
    if not items:
        raise MarketCapError("openInterestHist 响应为空")
    last = items[-1]
    if not isinstance(last, dict):
        raise MarketCapError("openInterestHist 行不是对象")
    record = cast(dict[str, object], last)
    raw_supply = _as_positive_float(
        record.get("CMCCirculatingSupply"), field="CMCCirculatingSupply"
    )
    open_interest = _as_positive_float(
        record.get("sumOpenInterest"), field="sumOpenInterest"
    )
    open_interest_value = _as_positive_float(
        record.get("sumOpenInterestValue"), field="sumOpenInterestValue"
    )
    as_of = _as_epoch_seconds(record.get("timestamp"), field="timestamp")
    # 1000PEPE 等乘数合约的 OI 与供应量按合约面值计价，统一换算回基础币单位。
    multiplier = _unit_multiplier(symbol)
    implied_price = open_interest_value / open_interest
    price = implied_price / multiplier
    supply = raw_supply * multiplier
    return MarketCap(
        symbol=_normalize_symbol(symbol),
        market_cap_usd=raw_supply * implied_price,
        price_usd=price,
        circulating_supply=supply,
        source=MarketCapSource.BINANCE,
        as_of=as_of,
    )


def parse_coingecko_market(payload: object, *, symbol: str, as_of: int) -> MarketCap:
    """从 `/coins/markets` 响应中选市值最大的同名条目解析。"""
    entries = _coingecko_entries(
        payload, candidates=_coingecko_candidates(symbol)
    )
    if not entries:
        raise MarketCapError(f"CoinGecko 未返回 {symbol} 的匹配条目")
    entry = _select_largest_cap(entries, symbol=symbol)
    return _cap_from_coingecko_entry(entry, symbol=symbol, as_of=as_of)


def _coingecko_entries(
    payload: object, *, candidates: tuple[str, ...]
) -> list[dict[str, object]]:
    if not isinstance(payload, list):
        raise MarketCapError("CoinGecko 响应不是数组")
    matched: list[dict[str, object]] = []
    for item in cast(list[object], payload):
        if not isinstance(item, dict):
            continue
        record = cast(dict[str, object], item)
        raw_symbol = record.get("symbol")
        if isinstance(raw_symbol, str) and raw_symbol.strip().lower() in candidates:
            matched.append(record)
    return matched


def _select_largest_cap(
    entries: list[dict[str, object]], *, symbol: str
) -> dict[str, object]:
    ranked: list[tuple[float, dict[str, object]]] = []
    for record in entries:
        raw_cap = record.get("market_cap")
        if isinstance(raw_cap, bool) or not isinstance(raw_cap, (int, float)):
            continue
        value = float(raw_cap)
        if math.isfinite(value) and value > 0:
            ranked.append((value, record))
    if not ranked:
        raise MarketCapError(f"CoinGecko {symbol} 缺少有效的 market_cap")
    return max(ranked, key=lambda pair: pair[0])[1]


def _cap_from_coingecko_entry(
    record: Mapping[str, object], *, symbol: str, as_of: int
) -> MarketCap:
    cap_value = _as_positive_float(record.get("market_cap"), field="market_cap")
    price = _as_positive_float(
        record.get("current_price"), field="current_price"
    )
    raw_supply = record.get("circulating_supply")
    if raw_supply is None:
        supply = cap_value / price
    else:
        try:
            supply = _as_positive_float(
                raw_supply, field="circulating_supply"
            )
        except MarketCapError:
            supply = cap_value / price
    return MarketCap(
        symbol=_normalize_symbol(symbol),
        market_cap_usd=cap_value,
        price_usd=price,
        circulating_supply=supply,
        source=MarketCapSource.COINGECKO,
        as_of=as_of,
    )


def _as_positive_float(value: object, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise MarketCapError(f"{field} 不是数值：{value!r}")
    try:
        number = float(value)
    except ValueError as exc:
        raise MarketCapError(f"{field} 不是数值：{value!r}") from exc
    if not math.isfinite(number) or number <= 0:
        raise MarketCapError(f"{field} 必须是有限正数：{value!r}")
    return number


def _as_epoch_seconds(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MarketCapError(f"{field} 不是数值：{value!r}")
    if not math.isfinite(float(value)) or value <= 0:
        raise MarketCapError(f"{field} 必须是正数：{value!r}")
    return int(value) // 1000


# ---------------------------------------------------------------------------
# 网络请求
# ---------------------------------------------------------------------------


def _get_json(
    url: str,
    params: dict[str, str | int],
    *,
    headers: Mapping[str, str] | None = None,
    client: httpx.Client | None,
    report_rate_limit: bool,
) -> object:
    http = client if client is not None else shared_client()
    try:
        response = http.get(
            url,
            params=params,
            headers=headers,
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        raise MarketCapError(f"网络错误：{exc}") from exc
    if report_rate_limit:
        notify_rate_limit(response)
    if response.status_code != 200:
        raise MarketCapError(f"HTTP {response.status_code}")
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise MarketCapError("响应不是合法 JSON") from exc
    return payload


def _coingecko_headers(api_key: str | None) -> dict[str, str]:
    key = os.environ.get(COINGECKO_API_KEY_ENV) if api_key is None else api_key
    if key:
        return {_COINGECKO_KEY_HEADER: key}
    return {}


def fetch_binance_market_cap(
    symbol: str, *, client: httpx.Client | None = None
) -> MarketCap:
    """主源：Binance `openInterestHist` 的 CMC 流通量 × 隐含价格。"""
    normalized = _normalize_symbol(symbol)
    payload = _get_json(
        _BINANCE_OI_HIST_URL,
        {"symbol": normalized, "period": "1h", "limit": 1},
        client=client,
        report_rate_limit=True,
    )
    return parse_binance_open_interest(payload, symbol=normalized)


def _find_coingecko_entry(
    symbol: str,
    *,
    client: httpx.Client | None,
    api_key: str | None,
) -> dict[str, object]:
    headers = _coingecko_headers(api_key)
    candidates = _coingecko_candidates(symbol)
    for candidate in candidates:
        payload = _get_json(
            _COINGECKO_MARKETS_URL,
            {
                "vs_currency": "usd",
                "symbols": candidate,
                "per_page": 20,
                "page": 1,
            },
            headers=headers,
            client=client,
            report_rate_limit=False,
        )
        if not isinstance(payload, list):
            raise MarketCapError("CoinGecko 响应不是数组")
        entries = _coingecko_entries(
            cast(list[object], payload), candidates=candidates
        )
        if entries:
            return _select_largest_cap(entries, symbol=symbol)
    raise MarketCapError(f"CoinGecko 未找到 {symbol} 对应的币种")


def fetch_coingecko_market_cap(
    symbol: str,
    *,
    client: httpx.Client | None = None,
    api_key: str | None = None,
    now: int | None = None,
) -> MarketCap:
    """兜底源：CoinGecko `/coins/markets`；`api_key=None` 时读环境变量。"""
    normalized = _normalize_symbol(symbol)
    as_of = int(time.time()) if now is None else now
    entry = _find_coingecko_entry(normalized, client=client, api_key=api_key)
    return _cap_from_coingecko_entry(entry, symbol=normalized, as_of=as_of)


def resolve_market_cap(
    symbol: str,
    *,
    client: httpx.Client | None = None,
    api_key: str | None = None,
    now: int | None = None,
) -> MarketCap:
    """按 Binance → CoinGecko 顺序解析；两者都失败抛 `MarketCapError`。"""
    primary = ""
    try:
        return fetch_binance_market_cap(symbol, client=client)
    except MarketCapError as exc:
        primary = str(exc)
        logger.info("Binance 市值不可用，回退 CoinGecko：%s", exc)
    try:
        return fetch_coingecko_market_cap(
            symbol, client=client, api_key=api_key, now=now
        )
    except MarketCapError as exc:
        raise MarketCapError(
            f"{symbol} 市值获取失败：binance={primary}; coingecko={exc}"
        ) from exc


# ---------------------------------------------------------------------------
# 每日快照存储
# ---------------------------------------------------------------------------


class MarketCapStore:
    """`.data/market_cap/{symbol}.parquet` 的 UTC 日快照读写（每个 UTC 日一行）。"""

    def __init__(self, cache_dir: Path = DEFAULT_CACHE_DIR) -> None:
        self.cache_dir = cache_dir
        self._lock = threading.Lock()

    def path(self, symbol: str) -> Path:
        return self.cache_dir / f"{_normalize_symbol(symbol)}.parquet"

    def read(self, symbol: str) -> DataFrame:
        path = self.path(symbol)
        if not path.exists():
            return _empty_frame()
        try:
            frame = pd.read_parquet(path)
        except (OSError, ValueError):
            return _empty_frame()
        return _normalize_frame(frame)

    def snapshot_for_day(self, symbol: str, day: int) -> MarketCap | None:
        frame = self.read(symbol)
        if frame.empty:
            return None
        window = frame.loc[frame["time"] == day]
        if window.empty:
            return None
        return _cap_from_last_row(symbol, window)

    def latest(self, symbol: str) -> MarketCap | None:
        frame = self.read(symbol)
        if frame.empty:
            return None
        return _cap_from_last_row(symbol, frame)

    def upsert(self, cap: MarketCap, *, day: int) -> None:
        if day < 0 or day % _SECONDS_PER_DAY != 0:
            raise ValueError(f"day 必须是 UTC 日零点秒：{day}")
        row = DataFrame(
            [
                {
                    "time": day,
                    "symbol": _normalize_symbol(cap.symbol),
                    "price_usd": cap.price_usd,
                    "circulating_supply": cap.circulating_supply,
                    "market_cap_usd": cap.market_cap_usd,
                    "source": cap.source.value,
                    "as_of": cap.as_of,
                }
            ]
        )
        path = self.path(cap.symbol)
        with self._lock:
            existing = self.read(cap.symbol)
            merged = _normalize_frame(
                pd.concat([existing, row], ignore_index=True).drop_duplicates(
                    "time", keep="last"
                )
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".parquet.tmp")
            merged.to_parquet(temp, index=False)
            temp.replace(path)


def _empty_frame() -> DataFrame:
    return DataFrame(
        {
            "time": pd.Series(dtype="int64"),
            "symbol": pd.Series(dtype="str"),
            "price_usd": pd.Series(dtype="float64"),
            "circulating_supply": pd.Series(dtype="float64"),
            "market_cap_usd": pd.Series(dtype="float64"),
            "source": pd.Series(dtype="str"),
            "as_of": pd.Series(dtype="int64"),
        }
    )


def _normalize_frame(frame: DataFrame) -> DataFrame:
    if frame.empty or any(column not in frame.columns for column in _COLUMNS):
        return _empty_frame()
    normalized = frame.loc[:, list(_COLUMNS)].copy()
    normalized["time"] = normalized["time"].astype("int64")
    normalized["symbol"] = normalized["symbol"].astype("str")
    normalized["price_usd"] = normalized["price_usd"].astype("float64")
    normalized["circulating_supply"] = normalized["circulating_supply"].astype(
        "float64"
    )
    normalized["market_cap_usd"] = normalized["market_cap_usd"].astype(
        "float64"
    )
    normalized["source"] = normalized["source"].astype("str")
    normalized["as_of"] = normalized["as_of"].astype("int64")
    return (
        normalized.drop_duplicates("time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )


def _cap_from_last_row(symbol: str, frame: DataFrame) -> MarketCap | None:
    try:
        source = MarketCapSource(str(frame["source"].iloc[-1]))
        return MarketCap(
            symbol=_normalize_symbol(symbol),
            market_cap_usd=float(frame["market_cap_usd"].iloc[-1]),
            price_usd=float(frame["price_usd"].iloc[-1]),
            circulating_supply=float(frame["circulating_supply"].iloc[-1]),
            source=source,
            as_of=int(frame["as_of"].iloc[-1]),
        )
    except (KeyError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 当日解析（内存 → 磁盘 → 主源 → 兜底）
# ---------------------------------------------------------------------------

_store = MarketCapStore()
_cache: TtlCache[tuple[str, int], MarketCap | None] = TtlCache(
    ttl=_MEMORY_TTL_SECONDS, max_entries=256
)


def clear_cache() -> None:
    """清空内存市值缓存（测试用）；磁盘每日快照保留。"""
    _cache.clear()


def current_market_cap(
    symbol: str, *, now: int | None = None
) -> MarketCap | None:
    """读取当日市值快照：内存 → 当日磁盘 → Binance → CoinGecko。

    成功结果按 UTC 日落盘，同一天内不再重复请求上游；上游全部失败时返回 None
    并在内存中负缓存 TTL 秒，绝不抛出异常。`now` 仅用于测试注入时钟。
    """
    timestamp = int(time.time()) if now is None else now
    day = utc_day_start(timestamp)

    def load() -> MarketCap | None:
        stored: MarketCap | None = None
        try:
            stored = _store.snapshot_for_day(symbol, day)
        except Exception as exc:  # noqa: BLE001 - 磁盘异常降级为重新拉取
            logger.warning("读取 %s 市值快照失败：%s", symbol, exc)
        if stored is not None:
            return stored
        try:
            cap = resolve_market_cap(symbol, now=timestamp)
        except Exception as exc:  # noqa: BLE001 - 市值是可选上下文，失败降级为 None
            logger.warning("获取 %s 市值失败：%s", symbol, exc)
            return None
        try:
            _store.upsert(cap, day=day)
        except Exception as exc:  # noqa: BLE001 - 落盘失败不影响本次返回
            logger.warning("写入 %s 市值快照失败：%s", symbol, exc)
        return cap

    return _cache.get_or_create((symbol, day), load)


# ---------------------------------------------------------------------------
# CoinGecko 历史日快照回补
# ---------------------------------------------------------------------------


def fetch_coingecko_history(
    symbol: str,
    *,
    start_sec: int,
    end_sec: int,
    client: httpx.Client | None = None,
    api_key: str | None = None,
) -> list[MarketCap]:
    """用 CoinGecko `market_chart/range` 拉取按 UTC 日聚合的历史市值。"""
    normalized = _normalize_symbol(symbol)
    if end_sec < start_sec:
        raise MarketCapError(f"时间区间非法：{start_sec} > {end_sec}")
    entry = _find_coingecko_entry(normalized, client=client, api_key=api_key)
    coin_id = entry.get("id")
    if not isinstance(coin_id, str) or not coin_id:
        raise MarketCapError(f"CoinGecko 条目缺少 id：{normalized}")
    payload = _get_json(
        _COINGECKO_MARKET_CHART_RANGE_URL.format(
            coin_id=quote(coin_id, safe="")
        ),
        {"vs_currency": "usd", "from": start_sec, "to": end_sec},
        headers=_coingecko_headers(api_key),
        client=client,
        report_rate_limit=False,
    )
    return _parse_history(payload, symbol=normalized)


def backfill_market_cap_history(
    symbol: str,
    *,
    days: int = 365,
    end_sec: int | None = None,
    client: httpx.Client | None = None,
    api_key: str | None = None,
    store: MarketCapStore | None = None,
) -> int:
    """用 CoinGecko 回补最近 `days` 天的 UTC 日市值快照，返回写入行数。"""
    if days <= 0:
        raise ValueError(f"days 必须大于 0，实际 {days}")
    end = int(time.time()) if end_sec is None else end_sec
    start = end - days * _SECONDS_PER_DAY
    caps = fetch_coingecko_history(
        symbol,
        start_sec=start,
        end_sec=end,
        client=client,
        api_key=api_key,
    )
    target = _store if store is None else store
    for cap in caps:
        target.upsert(cap, day=utc_day_start(cap.as_of))
    if store is None:
        clear_cache()
    return len(caps)


def _parse_history(payload: object, *, symbol: str) -> list[MarketCap]:
    if not isinstance(payload, dict):
        raise MarketCapError("CoinGecko 历史市值响应不是对象")
    record = cast(dict[str, object], payload)
    raw_caps = record.get("market_caps")
    raw_prices = record.get("prices")
    if not isinstance(raw_caps, list) or not isinstance(raw_prices, list):
        raise MarketCapError("CoinGecko 历史响应缺少 market_caps/prices")

    price_by_ts: dict[int, float] = {}
    day_price: dict[int, tuple[int, float]] = {}
    for point in cast(list[object], raw_prices):
        parsed_price = _history_point(point)
        if parsed_price is None:
            continue
        ts_sec, price_value = parsed_price
        price_by_ts[ts_sec] = price_value
        day = utc_day_start(ts_sec)
        existing_price = day_price.get(day)
        if existing_price is None or ts_sec >= existing_price[0]:
            day_price[day] = (ts_sec, price_value)

    caps_by_day: dict[int, tuple[int, float]] = {}
    for point in cast(list[object], raw_caps):
        parsed_cap = _history_point(point)
        if parsed_cap is None:
            continue
        ts_sec, cap_value = parsed_cap
        day = utc_day_start(ts_sec)
        existing_cap = caps_by_day.get(day)
        if existing_cap is None or ts_sec >= existing_cap[0]:
            caps_by_day[day] = (ts_sec, cap_value)

    result: list[MarketCap] = []
    for day in sorted(caps_by_day):
        ts_sec, cap_value = caps_by_day[day]
        price = price_by_ts.get(ts_sec)
        if price is None:
            day_entry = day_price.get(day)
            price = None if day_entry is None else day_entry[1]
        if price is None:
            continue
        result.append(
            MarketCap(
                symbol=symbol,
                market_cap_usd=cap_value,
                price_usd=price,
                circulating_supply=cap_value / price,
                source=MarketCapSource.COINGECKO,
                as_of=ts_sec,
            )
        )
    return result


def _history_point(point: object) -> tuple[int, float] | None:
    if not isinstance(point, (list, tuple)):
        return None
    values = cast(list[object] | tuple[object, ...], point)
    if len(values) < 2:
        return None
    raw_ts, raw_value = values[0], values[1]
    if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        return None
    ts_float = float(raw_ts)
    value = float(raw_value)
    if not math.isfinite(ts_float) or ts_float <= 0:
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return int(raw_ts) // 1000, value
