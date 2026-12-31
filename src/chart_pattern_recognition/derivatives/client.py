"""L0.2 Binance 衍生品端点客户端：单页请求、纯解析与区间分页。

网络错误、非 JSON、非数组、字段缺失/非数值统一收敛为 `DerivativeError`；
测试通过注入 `httpx.Client(MockTransport)` 完成，不触网。
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from typing import cast

import httpx
from pandas import DataFrame

from ..core.intervals import interval_seconds
from .contracts import BASE_URL, PAGE_LIMIT, MetricSpec, empty_metric_frame
from .frames import merge_metric_frames

_USER_AGENT = "cpr-derivatives/0.1"
_DEFAULT_TIMEOUT_S = 20.0

Sleeper = Callable[[float], None]


class DerivativeError(RuntimeError):
    """衍生品数据拉取或解析失败。"""


def parse_metric_page(spec: MetricSpec, payload: object) -> DataFrame:
    """把一页 JSON 解析为 `time`(UTC 秒) + 数值列；空数组返回空表。"""
    if not isinstance(payload, list):
        raise DerivativeError(f"{spec.metric.value} 响应不是数组")

    rows: list[dict[str, float | int]] = []
    for index, item in enumerate(cast(list[object], payload)):
        if not isinstance(item, dict):
            raise DerivativeError(f"{spec.metric.value} 第 {index} 行不是对象")
        record = cast(dict[str, object], item)
        if spec.time_field not in record:
            raise DerivativeError(
                f"{spec.metric.value} 第 {index} 行缺少时间字段 {spec.time_field}"
            )
        row: dict[str, float | int] = {
            "time": _as_time_seconds(record[spec.time_field], spec, index)
        }
        for source, internal in spec.fields:
            if source not in record:
                raise DerivativeError(
                    f"{spec.metric.value} 第 {index} 行缺少字段 {source}"
                )
            row[internal] = _as_number(record[source], spec, index, source)
        rows.append(row)

    if not rows:
        return empty_metric_frame(spec)

    frame = DataFrame(rows)
    return _normalize(spec, frame)


def fetch_metric_page(
    spec: MetricSpec,
    symbol: str,
    period: str,
    *,
    client: httpx.Client,
    start_ms: int | None = None,
    end_ms: int | None = None,
    limit: int = PAGE_LIMIT,
) -> DataFrame:
    """请求一页指标数据；任何网络/协议错误都转为 `DerivativeError`。"""
    params = spec.params(symbol, period, start_ms=start_ms, end_ms=end_ms, limit=limit)
    try:
        response = client.get(BASE_URL + spec.path, params=params)
    except httpx.HTTPError as exc:
        raise DerivativeError(f"{spec.metric.value} 网络错误：{exc}") from exc

    if response.status_code != 200:
        raise DerivativeError(
            f"{spec.metric.value} HTTP {response.status_code}：{_error_message(response)}"
        )

    try:
        payload: object = response.json()
    except ValueError as exc:
        raise DerivativeError(f"{spec.metric.value} 响应不是合法 JSON") from exc

    return parse_metric_page(spec, payload)


def fetch_metric_range(
    spec: MetricSpec,
    symbol: str,
    period: str,
    *,
    client: httpx.Client,
    start_ms: int,
    end_ms: int,
    limit: int = PAGE_LIMIT,
    delay_s: float = 0.0,
    sleep: Sleeper = time.sleep,
) -> DataFrame:
    """覆盖 `[start_ms, end_ms]` 的全部数据。

    Binance 各端点的分页方向并不一致：OI / 多空比 / taker 在没有足够空间时
    返回 `endTime` 前最近 `limit` 条，basis 返回 `startTime` 后最早 `limit` 条。
    因此同时做前向与后向两遍分页，再由合并层去重；任一方向无进展立即停止。
    """
    if end_ms < start_ms:
        return empty_metric_frame(spec)

    step_ms = interval_seconds(period) * 1000
    pages: list[DataFrame] = []

    cursor = start_ms
    while True:
        page = fetch_metric_page(
            spec,
            symbol,
            period,
            client=client,
            start_ms=cursor,
            end_ms=end_ms,
            limit=limit,
        )
        if page.empty:
            break
        pages.append(page)

        last_ms = int(cast(float, page["time"].max())) * 1000
        if last_ms <= cursor:
            break
        next_start = last_ms + step_ms
        if next_start > end_ms:
            break
        cursor = next_start
        if delay_s > 0:
            sleep(delay_s)

    cursor_end = end_ms
    while True:
        page = fetch_metric_page(
            spec,
            symbol,
            period,
            client=client,
            start_ms=start_ms,
            end_ms=cursor_end,
            limit=limit,
        )
        if page.empty:
            break
        pages.append(page)

        first_ms = int(cast(float, page["time"].min())) * 1000
        if first_ms >= cursor_end:
            break
        next_end = first_ms - 1
        if next_end < start_ms:
            break
        cursor_end = next_end
        if delay_s > 0:
            sleep(delay_s)

    return merge_metric_frames(spec, pages)


def build_client(*, timeout_s: float = _DEFAULT_TIMEOUT_S) -> httpx.Client:
    """采集器默认 HTTP 客户端；调用方负责关闭。"""
    return httpx.Client(timeout=timeout_s, headers={"User-Agent": _USER_AGENT})


def _normalize(spec: MetricSpec, frame: DataFrame) -> DataFrame:
    normalized = frame.loc[:, list(spec.columns)].copy()
    normalized["time"] = normalized["time"].astype("int64")
    for _, internal in spec.fields:
        normalized[internal] = normalized[internal].astype("float64")
    return (
        normalized.drop_duplicates("time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )


def _as_time_seconds(value: object, spec: MetricSpec, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行时间字段 {spec.time_field} 不是数值：{value!r}"
        )
    try:
        milliseconds = float(value)
    except ValueError as exc:
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行时间字段 {spec.time_field} 不是数值：{value!r}"
        ) from exc
    if not math.isfinite(milliseconds) or milliseconds <= 0:
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行时间字段 {spec.time_field} 非法：{value!r}"
        )
    return int(milliseconds) // 1000


def _as_number(value: object, spec: MetricSpec, index: int, source: str) -> float:
    if isinstance(value, str) and not value.strip():
        # 空字符串是上游的显式缺失值（例如 PERPETUAL 的 annualizedBasisRate），
        # 保留为 NaN，不因为一行缺失丢掉整个 30 天窗口。
        return math.nan
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行字段 {source} 不是数值：{value!r}"
        )
    try:
        number = float(value)
    except ValueError as exc:
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行字段 {source} 不是数值：{value!r}"
        ) from exc
    if not math.isfinite(number):
        raise DerivativeError(
            f"{spec.metric.value} 第 {index} 行字段 {source} 不是有限数值：{value!r}"
        )
    return number


def _error_message(response: httpx.Response) -> str:
    try:
        payload: object = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(payload, Mapping):
        data = cast(Mapping[str, object], payload)
        code = data.get("code")
        message = data.get("msg")
        if code is not None or message is not None:
            return f"code={code} msg={message}"
    return response.text[:200]
