"""把服务器只读查询增量拉回本地：HTTP 分页、只增不删、watermark。

方向固定为 server → local。服务器是衍生品与前向台账的唯一写者，本地只合并：

- 衍生品：按 `(symbol, metric, period)` 读取远端全部新行，`DerivativeStore.write`
  合并去重（远端优先），本地已有的额外行不受影响。
- 前向 paper：分页读取全部记录，与本地台账按键合并（远端优先），
  不删除只在本地存在的记录。

watermark 只用于下一次的默认起点，不会自动触发拉取。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx
import pandas as pd

from ..derivatives.contracts import (
    DEFAULT_METRICS,
    DEFAULT_PERIOD,
    MAJOR_SYMBOLS,
    METRIC_SPECS,
    Metric,
)
from ..derivatives.store import DerivativeStore, merge_frames
from ..evaluation.perp_bos_forward import (
    LEDGER_PATH,
    Record,
    load_ledger,
    record_from_dict,
    write_ledger,
)

DEFAULT_WATERMARK_PATH = Path(".data/sync/watermarks.json")
PAGE_LIMIT = 1_000
_MAX_PAGE_LIMIT = 5_000


class PullError(Exception):
    """拉取失败：缺少配置、HTTP 错误或响应结构不符。"""


@dataclass(slots=True)
class Watermarks:
    """`dataset -> last_time` 的简单水位；损坏文件按空处理。"""

    path: Path
    values: dict[str, int]

    @classmethod
    def load(cls, path: Path) -> Watermarks:
        if not path.exists():
            return cls(path=path, values={})
        try:
            raw: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(path=path, values={})
        if not isinstance(raw, dict):
            return cls(path=path, values={})
        mapping = cast(dict[object, object], raw)
        values = {
            str(key): int(value)
            for key, value in mapping.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        return cls(path=path, values=values)

    def get(self, key: str) -> int | None:
        return self.values.get(key)

    def set(self, key: str, value: int) -> None:
        self.values[key] = value

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.values, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


def resolve_server(*, server: str | None, token: str | None) -> tuple[str, str]:
    """解析服务器地址与 token；缺一不可，避免拉到一半才发现。"""
    base = (server or os.environ.get("CPR_SERVER_URL", "")).strip().rstrip("/")
    if not base:
        raise PullError("需要 --server 或环境变量 CPR_SERVER_URL")
    secret = (token or os.environ.get("CPR_QUERY_TOKEN", "")).strip()
    if not secret:
        raise PullError("需要 --token 或环境变量 CPR_QUERY_TOKEN")
    return base, secret


def build_client(base_url: str, token: str) -> httpx.Client:
    """默认 HTTP 客户端；调用方负责关闭。"""
    return httpx.Client(
        base_url=base_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60.0,
    )


def pull_derivatives(
    client: httpx.Client,
    *,
    store: DerivativeStore,
    symbols: Sequence[str] = MAJOR_SYMBOLS,
    metrics: Sequence[Metric] = DEFAULT_METRICS,
    period: str = DEFAULT_PERIOD,
    start: int | None = None,
    until: int | None = None,
    watermarks: Watermarks | None = None,
    page_limit: int = PAGE_LIMIT,
) -> int:
    """逐品种逐指标拉取并写入本地；返回拉取行数。"""
    limit = _checked_limit(page_limit)
    pulled = 0
    for symbol in symbols:
        for metric in metrics:
            key = f"derivatives.{metric.value}.{symbol}.{period}"
            since = (
                start
                if start is not None
                else (watermarks.get(key) if watermarks is not None else None)
            )
            rows = _fetch_pages(
                client,
                path=f"/api/query/derivatives/{metric.value}",
                params={
                    "symbol": symbol,
                    "period": period,
                    "limit": limit,
                    **({"start": since} if since is not None else {}),
                    **({"end": until} if until is not None else {}),
                },
            )
            if not rows:
                continue
            frame = _derivative_frame(metric, rows)
            existing = store.read(metric, symbol, period)
            merged = merge_frames(METRIC_SPECS[metric], [existing, frame])
            store.write(metric, symbol, period, merged)
            pulled += len(frame)
            if watermarks is not None:
                watermarks.set(key, int(frame["time"].max()))
    if watermarks is not None:
        watermarks.save()
    return pulled


def pull_forward(
    client: httpx.Client,
    *,
    ledger_path: Path = LEDGER_PATH,
    watermarks: Watermarks | None = None,
    page_limit: int = PAGE_LIMIT,
) -> int:
    """分页拉取前向台账并与本地合并（远端优先，只增不删）。"""
    rows = _fetch_pages(
        client,
        path="/api/query/forward/records",
        params={"limit": _checked_limit(page_limit)},
    )
    if not rows:
        return 0
    remote: dict[str, Record] = {}
    for row in rows:
        record = record_from_dict(row)
        remote[record.key] = record
    merged = load_ledger(ledger_path)
    merged.update(remote)
    write_ledger(merged, ledger_path)
    if watermarks is not None:
        watermarks.set("forward.records", max(item.signal_time for item in remote.values()))
        watermarks.save()
    return len(remote)


def _fetch_pages(
    client: httpx.Client,
    *,
    path: str,
    params: Mapping[str, str | int],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        query = dict(params)
        if cursor is not None:
            query["cursor"] = cursor
        payload = _get_page(client, path, query)
        page_rows = payload.get("rows")
        if not isinstance(page_rows, list):
            raise PullError(f"{path} 响应缺少 rows 列表")
        for row in cast(list[object], page_rows):
            if not isinstance(row, dict):
                raise PullError(f"{path} 的 rows 元素不是对象")
            rows.append(cast(dict[str, Any], row))
        next_cursor = payload.get("next_cursor")
        if next_cursor is None:
            return rows
        if not isinstance(next_cursor, str) or not next_cursor:
            raise PullError(f"{path} 的 next_cursor 无效")
        cursor = next_cursor


def _get_page(
    client: httpx.Client,
    path: str,
    params: Mapping[str, str | int],
) -> dict[str, Any]:
    try:
        response = client.get(path, params=params)
    except httpx.HTTPError as exc:
        raise PullError(f"请求 {path} 失败：{exc}") from exc
    if response.status_code != 200:
        raise PullError(
            f"请求 {path} 返回 {response.status_code}：{response.text[:300]}"
        )
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise PullError(f"{path} 返回的不是 JSON") from exc
    if not isinstance(payload, dict):
        raise PullError(f"{path} 响应不是对象")
    return cast(dict[str, Any], payload)


def _derivative_frame(metric: Metric, rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    spec = METRIC_SPECS[metric]
    frame = pd.DataFrame(rows, columns=list(spec.columns))
    frame["time"] = frame["time"].astype("int64")
    for _, internal in spec.fields:
        frame[internal] = frame[internal].astype("float64")
    return frame


def _checked_limit(limit: int) -> int:
    if limit < 1 or limit > _MAX_PAGE_LIMIT:
        raise PullError(f"page_limit 必须在 1..{_MAX_PAGE_LIMIT}，实际 {limit}")
    return limit
