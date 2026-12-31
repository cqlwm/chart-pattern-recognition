"""Binance 衍生品数据可用性探测（只读骨架）。

对每个端点发一次小样本请求，记录 HTTP 状态、记录数、首末时间、字段与错误；
不写行情库、不做分页、不做清洗。目的是在写 collector 之前，把「哪些数据能回补、
哪些只能前向采集」钉死。

用法::

    uv run python -m chart_pattern_recognition.pipelines.data_probe --symbol BTCUSDT
    uv run python -m chart_pattern_recognition.pipelines.data_probe --symbol BTCUSDT --json .data/data_probe.json
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import httpx

ProbeStatus = Literal["ok", "empty", "auth_required", "error"]

_USER_AGENT = "cpr-data-probe/0.1"
_DEFAULT_TIMEOUT_S = 20.0
_DEFAULT_DELAY_S = 0.25

KLINE_COLUMNS: tuple[str, ...] = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "trades",
    "taker_buy_base",
    "taker_buy_quote",
    "ignore",
)

KNOWN_LIMITS: tuple[str, ...] = (
    "OI / basis / long-short / taker：仅最近 30 天，500 条/次；要多年历史必须自建每日快照或买数据。",
    "aggTrades：REST 最大回看 48 小时（2026-08-13 起）；历史逐笔需要自建采集或第三方数据。",
    "市场级爆仓：只有 WebSocket `!forceOrder@arr`；`forceOrders` 是 USER_DATA，仅自己的强平单，`allForceOrders` 已停止维护。",
    "funding / klines / premiumIndexKlines：可翻页拉全历史；funding 实测单次 500 条（limit=1000）。",
    "多年度 forced-flow 回测：funding + 价格 + premium/basis 可回补；OI / long-short / 爆仓 / aggTrades 只能前向采集或买历史数据。",
)


@dataclass(frozen=True, slots=True)
class ProbeSpec:
    """一个只读端点的探测定义。"""

    name: str
    category: str
    url: str
    params: Mapping[str, str | int]
    time_key: str | None = None
    list_key: str | None = None
    columns: tuple[str, ...] | None = None
    requires_auth: bool = False
    requires_signature: bool = False
    note: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("ProbeSpec.name 不能为空")
        if not self.url.startswith(("http://", "https://")):
            raise ValueError(f"ProbeSpec.url 必须是 HTTP(S)，实际 {self.url}")
        if self.columns is not None and not self.columns:
            raise ValueError("ProbeSpec.columns 不能为空元组")
        if self.requires_signature and not self.requires_auth:
            raise ValueError("requires_signature 必须同时 requires_auth=True")


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """一次探测的结果；`elapsed_ms` 包含网络与解析时间。"""

    name: str
    category: str
    url: str
    params: dict[str, str | int]
    status: ProbeStatus
    http_status: int | None
    n_records: int
    first_time: int | None
    last_time: int | None
    fields: tuple[str, ...]
    error: str | None
    elapsed_ms: int
    note: str


def default_specs(symbol: str = "BTCUSDT") -> tuple[ProbeSpec, ...]:
    """返回 U 本位合约核心数据端点的探测清单。"""
    base = "https://fapi.binance.com"
    return (
        ProbeSpec(
            name="funding_rate",
            category="funding",
            url=f"{base}/fapi/v1/fundingRate",
            params={"symbol": symbol, "limit": 1000},
            time_key="fundingTime",
            note="全历史可翻页；实测单次 500 条",
        ),
        ProbeSpec(
            name="open_interest_hist",
            category="positioning",
            url=f"{base}/futures/data/openInterestHist",
            params={"symbol": symbol, "period": "1h", "limit": 500},
            time_key="timestamp",
            note="仅最近 30 天；500 条/次",
        ),
        ProbeSpec(
            name="basis",
            category="basis",
            url=f"{base}/futures/data/basis",
            params={"pair": symbol, "contractType": "PERPETUAL", "period": "1h", "limit": 500},
            time_key="timestamp",
            note="仅最近 30 天",
        ),
        ProbeSpec(
            name="premium_index_klines",
            category="basis",
            url=f"{base}/fapi/v1/premiumIndexKlines",
            params={"symbol": symbol, "interval": "1h", "limit": 100},
            time_key="open_time",
            columns=KLINE_COLUMNS,
            note="premium index K 线；全历史可翻页；用于重建 basis/premium",
        ),
        ProbeSpec(
            name="global_long_short",
            category="positioning",
            url=f"{base}/futures/data/globalLongShortAccountRatio",
            params={"symbol": symbol, "period": "1h", "limit": 500},
            time_key="timestamp",
            note="仅最近 30 天",
        ),
        ProbeSpec(
            name="taker_buy_sell",
            category="flow",
            url=f"{base}/futures/data/takerlongshortRatio",
            params={"symbol": symbol, "period": "1h", "limit": 500},
            time_key="timestamp",
            note="仅最近 30 天",
        ),
        ProbeSpec(
            name="agg_trades",
            category="flow",
            url=f"{base}/fapi/v1/aggTrades",
            params={"symbol": symbol, "limit": 100},
            time_key="T",
            note="REST 最大回看 48 小时",
        ),
        ProbeSpec(
            name="force_orders",
            category="liquidations",
            url=f"{base}/fapi/v1/forceOrders",
            params={"symbol": symbol, "limit": 10},
            time_key="time",
            requires_auth=True,
            requires_signature=True,
            note="USER_DATA：仅自己的强平单，不是全市场",
        ),
    )


def probe(spec: ProbeSpec, client: httpx.Client, *, api_key: str | None = None) -> ProbeResult:
    """探测一个端点；任何异常都收敛为 `ProbeResult`，不抛出。"""
    started = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    if spec.requires_auth and spec.requires_signature:
        return _result(
            spec,
            status="auth_required",
            http_status=None,
            error="需要签名请求（data_probe 未实现签名）",
            elapsed_ms=elapsed(),
        )
    if spec.requires_auth and not api_key:
        return _result(
            spec,
            status="auth_required",
            http_status=None,
            error="缺少 API key（USER_DATA 端点）",
            elapsed_ms=elapsed(),
        )

    headers: dict[str, str] | None = {"X-MBX-APIKEY": api_key} if api_key else None
    try:
        response = client.get(spec.url, params=spec.params, headers=headers)
    except httpx.HTTPError as exc:
        return _result(
            spec,
            status="error",
            http_status=None,
            error=f"网络错误：{exc}",
            elapsed_ms=elapsed(),
        )

    if response.status_code != 200:
        return _result(
            spec,
            status="error",
            http_status=response.status_code,
            error=_error_message(response),
            elapsed_ms=elapsed(),
        )

    try:
        payload: object = response.json()
    except ValueError:
        return _result(
            spec,
            status="error",
            http_status=response.status_code,
            error="响应不是合法 JSON",
            elapsed_ms=elapsed(),
        )

    try:
        records = _records(payload, spec.list_key, spec.columns)
    except (TypeError, ValueError) as exc:
        return _result(
            spec,
            status="error",
            http_status=response.status_code,
            error=str(exc),
            elapsed_ms=elapsed(),
        )

    if not records:
        return _result(
            spec,
            status="empty",
            http_status=response.status_code,
            elapsed_ms=elapsed(),
        )

    first_time, last_time = _time_range(records, spec.time_key)
    fields = (
        spec.columns
        if spec.columns is not None
        else tuple(sorted(str(key) for key in records[0]))
    )
    return _result(
        spec,
        status="ok",
        http_status=response.status_code,
        n_records=len(records),
        first_time=first_time,
        last_time=last_time,
        fields=fields,
        elapsed_ms=elapsed(),
    )


def run_probes(
    specs: Sequence[ProbeSpec],
    client: httpx.Client,
    *,
    api_key: str | None = None,
    delay_s: float = _DEFAULT_DELAY_S,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[ProbeResult, ...]:
    """顺序探测；只在请求之间 sleep，不在最后一次之后。"""
    results: list[ProbeResult] = []
    for index, spec in enumerate(specs):
        if index > 0 and delay_s > 0:
            sleep(delay_s)
        results.append(probe(spec, client, api_key=api_key))
    return tuple(results)


def render_markdown(
    results: Sequence[ProbeResult],
    *,
    symbol: str,
    generated_at: datetime | None = None,
) -> str:
    """把结果渲染成可直接放进 `.memory` 的 Markdown 清单。"""
    stamp = (generated_at or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        f"# Binance 衍生品数据可用性（{symbol}）",
        "",
        f"生成时间：{stamp}",
        "",
        (
            "只读探测：每个端点取一小段样本，不写行情库、不做分页。"
            "`status=error` 表示端点不可用或参数不对；`auth_required` 表示需要 API key。"
        ),
        "",
        "| 名称 | 类别 | 状态 | HTTP | 记录数 | 时间范围（UTC） | 字段 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        time_range = "—"
        if item.first_time is not None and item.last_time is not None:
            time_range = f"{_format_ms(item.first_time)} → {_format_ms(item.last_time)}"
        fields = ", ".join(item.fields) if item.fields else "—"
        note = item.note
        if item.error:
            note = f"{note}；错误：{item.error}" if note else f"错误：{item.error}"
        lines.append(
            f"| {item.name} | {item.category} | {item.status} | {item.http_status if item.http_status is not None else '—'} "
            f"| {item.n_records} | {time_range} | {_escape(fields)} | {_escape(note)} |"
        )
    lines.extend(["", "## 已知限制", ""])
    lines.extend(f"- {item}" for item in KNOWN_LIMITS)
    return "\n".join(lines) + "\n"


def _result(
    spec: ProbeSpec,
    *,
    status: ProbeStatus,
    http_status: int | None,
    elapsed_ms: int,
    n_records: int = 0,
    first_time: int | None = None,
    last_time: int | None = None,
    fields: tuple[str, ...] = (),
    error: str | None = None,
) -> ProbeResult:
    return ProbeResult(
        name=spec.name,
        category=spec.category,
        url=spec.url,
        params=dict(spec.params),
        status=status,
        http_status=http_status,
        n_records=n_records,
        first_time=first_time,
        last_time=last_time,
        fields=fields,
        error=error,
        elapsed_ms=elapsed_ms,
        note=spec.note,
    )


def _records(
    payload: object,
    list_key: str | None,
    columns: tuple[str, ...] | None,
) -> list[dict[str, object]]:
    if list_key is not None:
        if not isinstance(payload, dict):
            raise TypeError("响应不是对象，无法读取 list_key")
        payload = cast(dict[str, object], payload).get(list_key)
    if not isinstance(payload, list):
        raise TypeError("响应不是数组")
    items = cast(list[object], payload)
    if columns is None:
        records: list[dict[str, object]] = []
        for item in items:
            if not isinstance(item, dict):
                raise TypeError("数组元素不是对象")
            records.append(cast(dict[str, object], item))
        return records

    rows: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, (list, tuple)):
            raise TypeError("数组元素不是数组")
        row = list(cast(list[object] | tuple[object, ...], item))
        if len(row) < len(columns):
            raise ValueError(f"数组行长度不足：需要 {len(columns)}，实际 {len(row)}")
        rows.append({columns[i]: row[i] for i in range(len(columns))})
    return rows


def _time_range(
    records: Sequence[Mapping[str, object]],
    time_key: str | None,
) -> tuple[int | None, int | None]:
    if time_key is None:
        return None, None
    values: list[int] = []
    for record in records:
        value = record.get(time_key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(int(value))
    if not values:
        return None, None
    return min(values), max(values)


def _error_message(response: httpx.Response) -> str:
    try:
        payload: object = response.json()
    except ValueError:
        return f"HTTP {response.status_code}：{response.text[:200]}"
    if isinstance(payload, dict):
        data = cast(dict[str, object], payload)
        code = data.get("code")
        message = data.get("msg")
        if code is not None or message is not None:
            return f"HTTP {response.status_code} code={code} msg={message}"
    return f"HTTP {response.status_code}：{response.text[:200]}"


def _format_ms(value: int) -> str:
    return datetime.fromtimestamp(value / 1000, tz=UTC).strftime("%Y-%m-%d %H:%M")


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cpr-data-probe", description="探测 Binance 衍生品数据可用性")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--output", default=".memory/13-data-availability.md")
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument("--api-key", default=os.environ.get("BINANCE_API_KEY"))
    parser.add_argument("--delay", type=float, default=_DEFAULT_DELAY_S)
    args = parser.parse_args(argv)

    symbol = str(args.symbol)
    specs = default_specs(symbol)
    with httpx.Client(timeout=_DEFAULT_TIMEOUT_S, headers={"User-Agent": _USER_AGENT}) as client:
        results = run_probes(specs, client, api_key=args.api_key, delay_s=float(args.delay))

    markdown = render_markdown(results, symbol=symbol)
    output = Path(str(args.output))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown, encoding="utf-8")

    if args.json_path:
        json_path = Path(str(args.json_path))
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    for item in results:
        print(f"{item.name:<24} {item.status:<14} n={item.n_records:<4} {item.error or ''}")
    print(f"\n清单：{output}")
    return 0 if all(item.status != "error" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
