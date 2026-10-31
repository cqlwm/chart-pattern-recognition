"""Binance 公共行情客户端与 K 线解析。

支持现货（`/api/v3/klines`）与 U 本位合约（`/fapi/v1/klines`）两个公开接口，
不需要 API Key。网络错误、非 JSON、字段不足、空数组统一收敛为 `BinanceError`；
交易对在指定市场不存在时抛 `UnknownSymbolError`（Binance code -1121）。
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import cast

import httpx
import pandas as pd

from .keepalive import ConnectionKeepalive

SUPPORTED_INTERVALS = (
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
)
_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14_400,
    "6h": 21_600,
    "8h": 28_800,
    "12h": 43_200,
    "1d": 86_400,
    "3d": 259_200,
    "1w": 604_800,
}
_TIMEOUT_SECONDS = 10.0
_MAX_PAGE_LIMIT = 1000
_INVALID_SYMBOL_CODE = -1121
_CLIENT_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)

_client_lock = threading.Lock()
_client: httpx.Client | None = None

# Binance K 线行的前 6 个字段：open_time, open, high, low, close, volume
KlineRow = Sequence[str | int | float]


class Market(StrEnum):
    """行情市场。"""

    SPOT = "spot"
    FUTURES = "futures"


_KLINES_URLS: dict[Market, str] = {
    Market.SPOT: "https://api.binance.com/api/v3/klines",
    Market.FUTURES: "https://fapi.binance.com/fapi/v1/klines",
}
_PING_URLS: dict[Market, str] = {
    Market.SPOT: "https://api.binance.com/api/v3/ping",
    Market.FUTURES: "https://fapi.binance.com/fapi/v1/ping",
}
_MARKET_LABELS: dict[Market, str] = {
    Market.SPOT: "现货",
    Market.FUTURES: "合约",
}


class BinanceError(RuntimeError):
    """行情拉取或解析失败。"""


class UnknownSymbolError(BinanceError):
    """交易对在指定市场不存在（Binance code -1121）。"""


def shared_client() -> httpx.Client:
    """返回进程级复用的 HTTP 客户端（keep-alive）。

    每次请求新建 client 会重做 DNS + TCP + TLS，一次内存未命中就要多付数百毫秒
    甚至数秒；连接池让后续请求只付一次网络往返。`httpx.Client` 线程安全。
    """
    global _client
    with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(timeout=_TIMEOUT_SECONDS, limits=_CLIENT_LIMITS)
        return _client


def close_shared_client() -> None:
    """关闭进程级客户端（应用关停与测试用）。"""
    global _client
    with _client_lock:
        client, _client = _client, None
    if client is not None:
        client.close()


def _ping_market(market: Market) -> None:
    """走连接池 ping 对应市场，保持 TCP/TLS 连接存活。"""
    shared_client().get(_PING_URLS[market])


_keepalive: ConnectionKeepalive[Market] = ConnectionKeepalive(_ping_market)


def start_keepalive() -> None:
    """启动连接保活线程（应用启动时调用）。"""
    _keepalive.start()


def stop_keepalive() -> None:
    """停止连接保活线程（应用关停时调用）。"""
    _keepalive.stop()


def interval_seconds(interval: str) -> int:
    """周期对应的秒数。

    Raises
    ------
    ValueError
        未知周期。
    """
    try:
        return _INTERVAL_SECONDS[interval]
    except KeyError:
        raise ValueError(f"未知 interval: {interval}") from None


@dataclass(frozen=True, slots=True)
class OhlcvResult:
    """一次行情拉取的结果：实际命中的市场与 OHLCV 数据。"""

    market: Market
    frame: pd.DataFrame


def fetch_ohlcv(
    symbol: str,
    interval: str,
    limit: int,
    *,
    market: Market | None = None,
    client: httpx.Client | None = None,
) -> OhlcvResult:
    """拉取 K 线并转换为内部 OHLCV DataFrame（time 为 UTC 秒）。

    返回实际命中的市场与数据。`market` 为 None 时自动选择市场：先现货，
    交易对不存在（-1121）再试合约；显式指定市场时不回退，直接抛 `UnknownSymbolError`。
    """
    if client is not None:
        return _fetch_ohlcv(symbol, interval, limit, market, client)

    result = _fetch_ohlcv(
        symbol, interval, limit, market, shared_client()
    )
    _keepalive.touch(result.market)
    return result


def fetch_klines(
    symbol: str,
    interval: str,
    limit: int,
    *,
    market: Market = Market.SPOT,
    client: httpx.Client | None = None,
    start_time: int | None = None,
    end_time: int | None = None,
) -> list[KlineRow]:
    """请求 Binance K 线接口并返回校验后的原始行。

    `client` 仅用于测试注入；为 None 时自行创建并关闭连接。
    `start_time` / `end_time` 为毫秒时间戳，用于翻页拉取历史。
    """
    params = {"symbol": symbol, "interval": interval, "limit": str(limit)}
    if start_time is not None:
        params["startTime"] = str(start_time)
    if end_time is not None:
        params["endTime"] = str(end_time)
    if client is not None:
        return _request_klines(client, params, market)
    _keepalive.touch(market)
    return _request_klines(shared_client(), params, market)


def fetch_klines_range(
    symbol: str,
    interval: str,
    start_sec: int,
    end_sec: int,
    *,
    market: Market = Market.SPOT,
    page_limit: int = _MAX_PAGE_LIMIT,
    client: httpx.Client | None = None,
) -> list[KlineRow]:
    """按闭区间 `[start_sec, end_sec]`（UTC 秒）分页拉取 K 线。

    游标推进到上一页最后一根的下一根；空页或不足一页即停止。`client` 仅用于测试注入。
    """
    if page_limit < 1 or page_limit > _MAX_PAGE_LIMIT:
        raise ValueError(f"page_limit 必须在 1~{_MAX_PAGE_LIMIT}，实际 {page_limit}")
    if start_sec > end_sec:
        raise ValueError(f"start 不能晚于 end：{start_sec} > {end_sec}")

    if client is not None:
        return _fetch_range_pages(
            client, symbol, interval, start_sec, end_sec, market, page_limit
        )
    _keepalive.touch(market)
    return _fetch_range_pages(
        shared_client(), symbol, interval, start_sec, end_sec, market, page_limit
    )


def klines_to_frame(klines: Sequence[KlineRow]) -> pd.DataFrame:
    """把 Binance K 线行转换为 `time/open/high/low/close/volume` DataFrame。"""
    if not klines:
        raise BinanceError("Binance 返回空 K 线")

    records = [
        {
            "time": int(row[0]) // 1000,
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
        }
        for row in klines
    ]
    return pd.DataFrame.from_records(records)


def _fetch_range_pages(
    client: httpx.Client,
    symbol: str,
    interval: str,
    start_sec: int,
    end_sec: int,
    market: Market,
    page_limit: int,
) -> list[KlineRow]:
    step_ms = interval_seconds(interval) * 1000
    end_ms = end_sec * 1000
    cursor_ms = start_sec * 1000
    rows: list[KlineRow] = []

    while cursor_ms <= end_ms:
        page = fetch_klines(
            symbol,
            interval,
            page_limit,
            market=market,
            client=client,
            start_time=cursor_ms,
            end_time=end_ms,
        )
        if not page:
            break
        rows.extend(page)

        last_ms = int(page[-1][0])
        if last_ms < cursor_ms:
            break
        if len(page) < page_limit:
            break
        cursor_ms = last_ms + step_ms

    return rows


def _fetch_ohlcv(
    symbol: str,
    interval: str,
    limit: int,
    market: Market | None,
    client: httpx.Client,
) -> OhlcvResult:
    candidates = (Market.SPOT, Market.FUTURES) if market is None else (market,)
    for candidate in candidates:
        try:
            rows = fetch_klines(symbol, interval, limit, market=candidate, client=client)
        except UnknownSymbolError:
            continue
        return OhlcvResult(candidate, klines_to_frame(rows))
    raise UnknownSymbolError(f"交易对 {symbol} 在现货与合约市场均不存在")


def _request_klines(
    client: httpx.Client,
    params: dict[str, str],
    market: Market,
) -> list[KlineRow]:
    try:
        response = client.get(_KLINES_URLS[market], params=params)
        response.raise_for_status()
        payload: object = response.json()
    except httpx.HTTPStatusError as exc:
        if _error_code(exc.response) == _INVALID_SYMBOL_CODE:
            raise UnknownSymbolError(
                f"交易对 {params['symbol']} 在{_MARKET_LABELS[market]}市场不存在"
            ) from exc
        raise BinanceError(
            f"Binance 返回 HTTP {exc.response.status_code}"
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise BinanceError(f"Binance 请求失败: {exc}") from exc

    if not isinstance(payload, list):
        raise BinanceError("Binance 返回格式非法：期望 K 线数组")
    return _validate_rows(cast("list[object]", payload))


def _error_code(response: httpx.Response) -> int | None:
    """读取 Binance 错误体里的 `code`；缺失或非整数时返回 None。"""
    try:
        payload: object = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    code = cast("dict[str, object]", payload).get("code")
    return code if isinstance(code, int) else None


def _validate_rows(payload: list[object]) -> list[KlineRow]:
    rows: list[KlineRow] = []
    for item in payload:
        if not isinstance(item, list):
            raise BinanceError("Binance 返回的 K 线行必须是数组")
        values = cast("list[object]", item)
        if len(values) < 6:
            raise BinanceError("Binance 返回的 K 线字段不足")

        row: list[str | int | float] = []
        for value in values[:6]:
            if not isinstance(value, (str, int, float)):
                raise BinanceError("Binance 返回的 K 线字段类型非法")
            row.append(value)
        rows.append(row)
    return rows
