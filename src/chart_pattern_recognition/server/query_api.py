"""服务器只读查询 API：衍生品、前向 paper、交易账本与任务运行记录。

约定：

- 所有时间均为 UTC epoch 秒（与 parquet / JSONL / SQLite 中的口径一致）。
- 分页统一用 `limit` + 不透明 `cursor`，返回 `next_cursor=null` 表示已到末尾。
- 鉴权：`CPR_QUERY_TOKEN` 设置后要求 `Authorization: Bearer <token>`；
  未设置时仅允许回环地址访问，方便本地开发。`/api/health` 不需要鉴权。
- 只读：不提供任何写接口，交易账本通过 `TradingReader` 以只读方式打开。
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import time
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, cast

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..core.intervals import interval_seconds
from ..derivatives.contracts import (
    DEFAULT_PERIOD,
    LOOKBACK_DAYS,
    MAJOR_SYMBOLS,
    METRIC_SPECS,
    Metric,
)
from ..derivatives.store import DerivativeStore
from ..evaluation.perp_bos_forward import LEDGER_PATH, Record, load_ledger
from ..trading.ledger import TradingReader

SCHEMA_VERSION = 1
_MAX_LIMIT = 5_000
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})

Limit = Annotated[int, Query(ge=1, le=_MAX_LIMIT)]
Cursor = Annotated[str | None, Query(description="上一页返回的 next_cursor")]


class QueryPage(BaseModel):
    """分页查询的统一外层；`first_time/last_time` 描述整个数据集。"""

    schema_version: int = SCHEMA_VERSION
    dataset: str
    first_time: int | None = None
    last_time: int | None = None
    retention_start: int | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    next_cursor: str | None = None


class DatasetSummary(BaseModel):
    """`capabilities` 里的单个数据集概览。"""

    name: str
    kind: str
    rows: int
    first_time: int | None = None
    last_time: int | None = None
    retention_start: int | None = None
    retention_days: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict[str, Any])


class Capabilities(BaseModel):
    schema_version: int = SCHEMA_VERSION
    generated_at: int
    datasets: list[DatasetSummary]


class Health(BaseModel):
    status: str
    time: int
    schema_version: int = SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class QueryPaths:
    """查询数据根路径；全部可由环境变量覆盖。"""

    derivatives: Path
    forward: Path
    trading: Path
    jobs: Path

    @classmethod
    def from_env(cls) -> QueryPaths:
        return cls(
            derivatives=Path(
                os.environ.get("CPR_DERIVATIVES_DIR", ".data/derivatives")
            ),
            forward=Path(os.environ.get("CPR_FORWARD_LEDGER", str(LEDGER_PATH))),
            trading=Path(os.environ.get("CPR_TRADING_DB", ".data/trading/trading.db")),
            jobs=Path(os.environ.get("CPR_JOBS_DIR", ".data/jobs")),
        )


health_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api/query")


def require_token(request: Request) -> None:
    """Bearer 鉴权；未配置 token 时只放行回环地址。"""
    expected = os.environ.get("CPR_QUERY_TOKEN", "").strip()
    if not expected:
        host = request.client.host if request.client is not None else ""
        if host in _LOOPBACK:
            return
        raise HTTPException(
            status_code=401,
            detail="CPR_QUERY_TOKEN 未配置；仅允许回环地址访问",
        )
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="需要有效的 Bearer token")


# 每个数据端点显式声明鉴权，避免把开放的健康检查一起包进受保护路由


@health_router.get("/health", response_model=Health)
def health() -> Health:
    return Health(status="ok", time=int(time.time()))


def _trading_reader() -> Iterator[TradingReader]:
    reader = TradingReader(QueryPaths.from_env().trading)
    try:
        yield reader
    finally:
        reader.close()


@router.get(
    "/capabilities",
    response_model=Capabilities,
    dependencies=[Depends(require_token)],
)
def capabilities() -> Capabilities:
    """列出全部数据集的覆盖范围与保留窗口。"""
    paths = QueryPaths.from_env()
    datasets: list[DatasetSummary] = [_derivatives_summary(paths)]
    datasets.append(_forward_summary(paths))
    datasets.extend(_trading_summaries(paths))
    datasets.append(_jobs_summary(paths))
    return Capabilities(generated_at=int(time.time()), datasets=datasets)


@router.get(
    "/derivatives/{metric}",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def derivatives(
    metric: Metric,
    symbol: Annotated[str, Query(min_length=2, max_length=32)],
    period: Annotated[str, Query()] = DEFAULT_PERIOD,
    start: Annotated[int | None, Query(ge=0)] = None,
    end: Annotated[int | None, Query(ge=0)] = None,
    limit: Limit = 500,
    cursor: Cursor = None,
) -> QueryPage:
    """单个品种的衍生品指标，按 time 升序分页。"""
    try:
        interval_seconds(period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    normalized = symbol.strip().upper()
    store = DerivativeStore(QueryPaths.from_env().derivatives)
    try:
        frame = store.read(metric, normalized, period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _frame_page(
        frame,
        dataset=f"derivatives.{metric.value}",
        time_column="time",
        start=start,
        end=end,
        limit=limit,
        cursor=cursor,
    )


@router.get(
    "/forward/records",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def forward_records(
    status: Annotated[str | None, Query(min_length=1)] = None,
    limit: Limit = 500,
    cursor: Cursor = None,
) -> QueryPage:
    """前向 paper 台账，按 (signal_time, symbol, direction) 升序分页。"""
    records = list(load_ledger(QueryPaths.from_env().forward).values())
    if status is not None:
        records = [item for item in records if item.status == status]
    records.sort(key=_forward_key)
    first, last = _record_bounds(records, lambda item: item.signal_time)
    start_index = 0
    if cursor is not None:
        start_index = _forward_index(records, _decode_cursor(cursor))
    page = records[start_index : start_index + limit]
    has_more = start_index + limit < len(records)
    return QueryPage(
        dataset="forward.records",
        first_time=first,
        last_time=last,
        rows=[_jsonable(item) for item in page],
        next_cursor=_encode_cursor(_forward_key(page[-1])) if has_more and page else None,
    )


@router.get(
    "/trading/accounts",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_accounts(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
    include_archived: Annotated[bool, Query()] = True,
) -> QueryPage:
    accounts = reader.list_accounts(include_archived=include_archived)
    return QueryPage(
        dataset="trading.accounts",
        rows=[_jsonable(item) for item in accounts],
    )


@router.get(
    "/trading/runs",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_runs(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
    account_id: Annotated[str | None, Query()] = None,
) -> QueryPage:
    runs = reader.list_runs(account_id=account_id)
    return QueryPage(
        dataset="trading.runs",
        rows=[_jsonable(item) for item in runs],
    )


@router.get(
    "/trading/positions",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_positions(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
    account_id: Annotated[str | None, Query()] = None,
    run_id: Annotated[str | None, Query()] = None,
    open_only: Annotated[bool, Query()] = False,
    limit: Limit = 200,
) -> QueryPage:
    positions = reader.list_positions(
        account_id=account_id,
        run_id=run_id,
        open_only=open_only,
        limit=limit,
    )
    return QueryPage(
        dataset="trading.positions",
        rows=[_jsonable(item) for item in positions],
    )


@router.get(
    "/trading/fills",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_fills(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
    account_id: Annotated[str | None, Query()] = None,
    run_id: Annotated[str | None, Query()] = None,
    limit: Limit = 200,
) -> QueryPage:
    fills = reader.list_fills(account_id=account_id, run_id=run_id, limit=limit)
    return QueryPage(
        dataset="trading.fills",
        rows=[_jsonable(item) for item in fills],
    )


@router.get(
    "/trading/equity",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_equity(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
    account_id: Annotated[str, Query(min_length=1)],
    run_id: Annotated[str | None, Query()] = None,
    limit: Limit = 500,
) -> QueryPage:
    snapshots = reader.list_equity(account_id, run_id=run_id, limit=limit)
    first, last = _record_bounds(snapshots, lambda item: item.ts)
    return QueryPage(
        dataset="trading.equity",
        first_time=first,
        last_time=last,
        rows=[_jsonable(item) for item in snapshots],
    )


@router.get(
    "/trading/heartbeats",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def trading_heartbeats(
    reader: Annotated[TradingReader, Depends(_trading_reader)],
) -> QueryPage:
    beats = reader.list_heartbeats()
    return QueryPage(
        dataset="trading.heartbeats",
        rows=[_jsonable(item) for item in beats],
    )


@router.get(
    "/jobs/runs",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def jobs_runs(limit: Limit = 200, cursor: Cursor = None) -> QueryPage:
    """任务运行记录；cursor 是 JSONL 行偏移，文件只追加所以分页稳定。"""
    rows = _read_jsonl(QueryPaths.from_env().jobs / "runs.jsonl")
    offset = 0
    if cursor is not None:
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="cursor 无效") from exc
        if offset < 0:
            raise HTTPException(status_code=400, detail="cursor 无效")
    page = rows[offset : offset + limit]
    has_more = offset + limit < len(rows)
    first, last = _job_bounds(rows)
    return QueryPage(
        dataset="jobs.runs",
        first_time=first,
        last_time=last,
        rows=page,
        next_cursor=str(offset + limit) if has_more else None,
    )


@router.get(
    "/jobs/heartbeat",
    response_model=QueryPage,
    dependencies=[Depends(require_token)],
)
def jobs_heartbeat() -> QueryPage:
    path = QueryPaths.from_env().jobs / "heartbeat.json"
    if not path.exists():
        return QueryPage(dataset="jobs.heartbeat")
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return QueryPage(dataset="jobs.heartbeat")
    if not isinstance(raw, dict):
        return QueryPage(dataset="jobs.heartbeat")
    payload = cast(dict[str, Any], raw)
    return QueryPage(
        dataset="jobs.heartbeat",
        last_time=_optional_int(payload.get("updated_at")),
        rows=[_jsonable(payload)],
    )


def _frame_page(
    frame: pd.DataFrame,
    *,
    dataset: str,
    time_column: str,
    start: int | None,
    end: int | None,
    limit: int,
    cursor: str | None,
) -> QueryPage:
    if frame.empty:
        return QueryPage(dataset=dataset)
    times = frame[time_column].astype("int64")
    first, last = int(times.min()), int(times.max())
    mask = pd.Series(True, index=frame.index)
    if start is not None:
        mask &= times >= start
    if end is not None:
        mask &= times <= end
    if cursor is not None:
        try:
            after = int(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="cursor 无效") from exc
        mask &= times > after
    window = frame.loc[mask].sort_values(time_column)
    page = window.iloc[: limit + 1]
    has_more = len(page) > limit
    page = page.iloc[:limit]
    rows = [_record(row) for row in page.to_dict(orient="records")]
    next_cursor = None
    if has_more and rows:
        next_cursor = str(rows[-1][time_column])
    return QueryPage(
        dataset=dataset,
        first_time=first,
        last_time=last,
        retention_start=first,
        rows=rows,
        next_cursor=next_cursor,
    )


def _derivatives_summary(paths: QueryPaths) -> DatasetSummary:
    store = DerivativeStore(paths.derivatives)
    total_rows = 0
    firsts: list[int] = []
    lasts: list[int] = []
    covered = 0
    for metric in METRIC_SPECS:
        metric_rows = 0
        for symbol in MAJOR_SYMBOLS:
            frame = store.read(metric, symbol, DEFAULT_PERIOD)
            if frame.empty:
                continue
            covered += 1
            metric_rows += len(frame)
            firsts.append(int(frame["time"].min()))
            lasts.append(int(frame["time"].max()))
        total_rows += metric_rows
    return DatasetSummary(
        name="derivatives",
        kind="derivatives",
        rows=total_rows,
        first_time=min(firsts) if firsts else None,
        last_time=max(lasts) if lasts else None,
        retention_start=min(firsts) if firsts else None,
        retention_days=LOOKBACK_DAYS,
        meta={
            "period": DEFAULT_PERIOD,
            "metrics": [metric.value for metric in METRIC_SPECS],
            "symbols": len(MAJOR_SYMBOLS),
            "series": covered,
        },
    )


def _forward_summary(paths: QueryPaths) -> DatasetSummary:
    records = list(load_ledger(paths.forward).values())
    first, last = _record_bounds(records, lambda item: item.signal_time)
    return DatasetSummary(
        name="forward.records",
        kind="forward",
        rows=len(records),
        first_time=first,
        last_time=last,
    )


def _trading_summaries(paths: QueryPaths) -> list[DatasetSummary]:
    reader = TradingReader(paths.trading)
    try:
        accounts = reader.list_accounts(include_archived=True)
        runs = reader.list_runs()
        fills = reader.list_fills(limit=_MAX_LIMIT)
        positions = reader.list_positions(limit=_MAX_LIMIT)
    finally:
        reader.close()
    return [
        DatasetSummary(name="trading.accounts", kind="trading", rows=len(accounts)),
        DatasetSummary(name="trading.runs", kind="trading", rows=len(runs)),
        DatasetSummary(name="trading.positions", kind="trading", rows=len(positions)),
        DatasetSummary(name="trading.fills", kind="trading", rows=len(fills)),
    ]


def _jobs_summary(paths: QueryPaths) -> DatasetSummary:
    rows = _read_jsonl(paths.jobs / "runs.jsonl")
    first, last = _job_bounds(rows)
    return DatasetSummary(
        name="jobs.runs",
        kind="jobs",
        rows=len(rows),
        first_time=first,
        last_time=last,
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            payload: Any = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            mapping = cast(dict[object, object], payload)
            rows.append({str(key): value for key, value in mapping.items()})
    return rows


def _job_bounds(rows: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    starts = [_optional_int(row.get("started_at")) for row in rows]
    finishes = [_optional_int(row.get("finished_at")) for row in rows]
    first = min((item for item in starts if item is not None), default=None)
    last = max((item for item in finishes if item is not None), default=None)
    return first, last


def _forward_key(record: Record) -> tuple[int, str, int]:
    return (record.signal_time, record.symbol, record.direction)


def _forward_index(records: list[Record], raw: Any) -> int:
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="cursor 无效")
    items = cast(list[object], raw)
    if (
        len(items) != 3
        or not isinstance(items[0], int)
        or not isinstance(items[1], str)
        or not isinstance(items[2], int)
    ):
        raise HTTPException(status_code=400, detail="cursor 无效")
    target = (items[0], items[1], items[2])
    index = 0
    for record in records:
        if _forward_key(record) > target:
            break
        index += 1
    return index


def _record_bounds[T](
    items: Sequence[T],
    time_of: Callable[[T], int],
) -> tuple[int | None, int | None]:
    if not items:
        return None, None
    stamps = [time_of(item) for item in items]
    return min(stamps), max(stamps)


def _encode_cursor(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> Any:
    try:
        payload = base64.urlsafe_b64decode(cursor.encode("ascii"))
        return json.loads(payload.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="cursor 无效") from exc


def _jsonable(value: object) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _jsonable(getattr(value, field.name))
            for field in fields(value)
        }
    if isinstance(value, Mapping):
        mapping = cast(Mapping[object, object], value)
        return {str(key): _jsonable(item) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        sequence = cast(Sequence[object], value)
        return [_jsonable(item) for item in sequence]
    return value


def _record(row: Mapping[Hashable, Any]) -> dict[str, Any]:
    return {str(key): _scalar(value) for key, value in row.items()}


def _scalar(value: object) -> Any:
    item = getattr(value, "item", None)
    if callable(item):
        return item()
    return value


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None
