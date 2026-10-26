"""Binance 公共行情客户端与 K 线解析。

只使用公开的 `/api/v3/klines` 接口，不需要 API Key。
网络错误、非 JSON、字段不足、空数组统一收敛为 `BinanceError`。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

import httpx
import pandas as pd

BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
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
_TIMEOUT_SECONDS = 10.0

# Binance K 线行的前 6 个字段：open_time, open, high, low, close, volume
KlineRow = Sequence[str | int | float]


class BinanceError(RuntimeError):
    """行情拉取或解析失败。"""


def fetch_ohlcv(
    symbol: str,
    interval: str,
    limit: int,
    *,
    client: httpx.Client | None = None,
) -> pd.DataFrame:
    """拉取 K 线并转换为内部 OHLCV DataFrame（time 为 UTC 秒）。"""
    return klines_to_frame(fetch_klines(symbol, interval, limit, client=client))


def fetch_klines(
    symbol: str,
    interval: str,
    limit: int,
    *,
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
        return _request_klines(client, params)
    with httpx.Client(timeout=_TIMEOUT_SECONDS) as owned:
        return _request_klines(owned, params)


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


def _request_klines(
    client: httpx.Client,
    params: dict[str, str],
) -> list[KlineRow]:
    try:
        response = client.get(BINANCE_KLINES_URL, params=params)
        response.raise_for_status()
        payload: object = response.json()
    except httpx.HTTPStatusError as exc:
        raise BinanceError(
            f"Binance 返回 HTTP {exc.response.status_code}"
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise BinanceError(f"Binance 请求失败: {exc}") from exc

    if not isinstance(payload, list):
        raise BinanceError("Binance 返回格式非法：期望 K 线数组")
    return _validate_rows(cast("list[object]", payload))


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
