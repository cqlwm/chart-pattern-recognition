"""Binance 公共行情客户端与 K 线解析。

支持现货（`/api/v3/klines`）与 U 本位合约（`/fapi/v1/klines`）两个公开接口，
不需要 API Key。网络错误、非 JSON、字段不足、空数组统一收敛为 `BinanceError`；
交易对在指定市场不存在时抛 `UnknownSymbolError`（Binance code -1121）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import cast

import httpx
import pandas as pd

from ..core.instruments import Instrument, Market
from ..core.intervals import next_open
from .keepalive import ConnectionKeepalive

_TIMEOUT_SECONDS = 10.0
_MAX_PAGE_LIMIT = 1000
_INVALID_SYMBOL_CODE = -1121
_CLIENT_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)

_client_lock = threading.Lock()
_client: httpx.Client | None = None

# Binance K 线行的前 6 个字段：open_time, open, high, low, close, volume
KlineRow = Sequence[str | int | float]


_KLINES_URLS: dict[Market, str] = {
    Market.SPOT: "https://api.binance.com/api/v3/klines",
    Market.USDM: "https://fapi.binance.com/fapi/v1/klines",
}
_PING_URLS: dict[Market, str] = {
    Market.SPOT: "https://api.binance.com/api/v3/ping",
    Market.USDM: "https://fapi.binance.com/fapi/v1/ping",
}
_TICKER_URLS: dict[Market, str] = {
    Market.SPOT: "https://api.binance.com/api/v3/ticker/24hr",
    Market.USDM: "https://fapi.binance.com/fapi/v1/ticker/24hr",
}
_MARKET_LABELS: dict[Market, str] = {
    Market.SPOT: "现货",
    Market.USDM: "U 本位",
    Market.COINM: "币本位",
}


@dataclass(frozen=True, slots=True)
class RateLimitSnapshot:
    """一次响应暴露的限流信号；缺失字段为 None。

    - `used_weight_1m`：IP 最近一分钟已用权重（`X-MBX-USED-WEIGHT-1M`）。
    - `retry_after`：仅 429/418 出现，币安建议的等待秒数。
    """

    used_weight_1m: int | None
    retry_after: int | None


RateLimitObserver = Callable[[RateLimitSnapshot], None]

_rate_limit_observer: RateLimitObserver | None = None
_observer_lock = threading.Lock()


def set_rate_limit_observer(observer: RateLimitObserver | None) -> None:
    """注册限流观察者；默认不设置，API 服务与 CLI 原有路径不受影响。

    观察者在每次拿到 HTTP 响应后同步调用（含 429/418），必须保持轻量。
    """
    global _rate_limit_observer
    with _observer_lock:
        _rate_limit_observer = observer


def has_rate_limit_observer() -> bool:
    """当前是否注册了限流观察者（供调度器与测试确认已注销）。"""
    with _observer_lock:
        return _rate_limit_observer is not None


def notify_rate_limit(response: httpx.Response) -> None:
    """向已注册的限流观察者上报一次响应；供 `market/` 其他端点复用。"""
    with _observer_lock:
        observer = _rate_limit_observer
    if observer is None:
        return
    snapshot = RateLimitSnapshot(
        used_weight_1m=_header_int(response, "x-mbx-used-weight-1m"),
        retry_after=_header_int(response, "retry-after"),
    )
    try:
        observer(snapshot)
    except Exception:  # noqa: BLE001 - 观察者故障不得影响行情拉取
        return


def _header_int(response: httpx.Response, name: str) -> int | None:
    raw = response.headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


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


@dataclass(frozen=True, slots=True)
class OhlcvResult:
    """一次行情拉取的结果：实际命中的 instrument 与 OHLCV 数据。

    `stale` / `last_bar_time` / `age_seconds` / `warning` 由读取编排层填写；
    `trimmed_start` 是因空洞无法补齐、窗口起点被自动后移后的第一根 K 线时间，
    未后移时为 None。网络层直接返回时全部保持默认值。
    """

    instrument: Instrument
    frame: pd.DataFrame
    stale: bool = False
    last_bar_time: int | None = None
    age_seconds: int | None = None
    warning: str | None = None
    trimmed_start: int | None = None


def fetch_ohlcv(
    instrument: Instrument,
    interval: str,
    limit: int,
    *,
    client: httpx.Client | None = None,
) -> OhlcvResult:
    """拉取 K 线并转换为内部 OHLCV DataFrame（time 为 UTC 秒）。

    市场由 `instrument.market` 显式指定，不做现货→合约回退。
    """
    if client is not None:
        return _fetch_ohlcv(instrument, interval, limit, client)

    result = _fetch_ohlcv(instrument, interval, limit, shared_client())
    _keepalive.touch(result.instrument.market)
    return result


def fetch_ticker_24hr(
    market: Market, *, client: httpx.Client | None = None
) -> object:
    """拉取指定市场的 24hr ticker 全量快照；币本位暂不支持。"""
    if market is Market.COINM:
        raise BinanceError("币本位合约暂不支持")
    http = client if client is not None else shared_client()
    try:
        response = http.get(_TICKER_URLS[market])
        # 先通知再抛错：429/418 的 retry-after 只在错误响应里。
        notify_rate_limit(response)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise BinanceError(
            f"Binance 返回 HTTP {exc.response.status_code}"
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise BinanceError(f"Binance 请求失败: {exc}") from exc


def fetch_klines(
    instrument: Instrument,
    interval: str,
    limit: int,
    *,
    client: httpx.Client | None = None,
    start_time: int | None = None,
    end_time: int | None = None,
) -> list[KlineRow]:
    """请求 Binance K 线接口并返回校验后的原始行。

    `client` 仅用于测试注入；为 None 时复用进程级连接池。
    `start_time` / `end_time` 为毫秒时间戳，用于翻页拉取历史。
    """
    params = {
        "symbol": instrument.symbol,
        "interval": interval,
        "limit": str(limit),
    }
    if start_time is not None:
        params["startTime"] = str(start_time)
    if end_time is not None:
        params["endTime"] = str(end_time)
    if client is not None:
        return _request_klines(client, params, instrument)
    _keepalive.touch(instrument.market)
    return _request_klines(shared_client(), params, instrument)


def fetch_klines_range(
    instrument: Instrument,
    interval: str,
    start_sec: int,
    end_sec: int,
    *,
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
            client, instrument, interval, start_sec, end_sec, page_limit
        )
    _keepalive.touch(instrument.market)
    return _fetch_range_pages(
        shared_client(), instrument, interval, start_sec, end_sec, page_limit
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
    instrument: Instrument,
    interval: str,
    start_sec: int,
    end_sec: int,
    page_limit: int,
) -> list[KlineRow]:
    end_ms = end_sec * 1000
    cursor_ms = start_sec * 1000
    rows: list[KlineRow] = []

    while cursor_ms <= end_ms:
        page = fetch_klines(
            instrument,
            interval,
            page_limit,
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
        cursor_ms = next_open(interval, last_ms // 1000) * 1000

    return rows


def _fetch_ohlcv(
    instrument: Instrument,
    interval: str,
    limit: int,
    client: httpx.Client,
) -> OhlcvResult:
    instrument.require_supported()
    rows = fetch_klines(instrument, interval, limit, client=client)
    return OhlcvResult(instrument, klines_to_frame(rows))


def _request_klines(
    client: httpx.Client,
    params: dict[str, str],
    instrument: Instrument,
) -> list[KlineRow]:
    instrument.require_supported()
    try:
        response = client.get(_KLINES_URLS[instrument.market], params=params)
        # 先通知再抛错：429/418 的 retry-after 只在错误响应里。
        notify_rate_limit(response)
        response.raise_for_status()
        payload: object = response.json()
    except httpx.HTTPStatusError as exc:
        if _error_code(exc.response) == _INVALID_SYMBOL_CODE:
            raise UnknownSymbolError(
                f"交易对 {instrument.symbol} 在{_MARKET_LABELS[instrument.market]}市场不存在"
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
