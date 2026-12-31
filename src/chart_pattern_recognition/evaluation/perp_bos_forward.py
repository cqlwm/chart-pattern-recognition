"""4h BOS 空头的前向 paper 台账。

预注册：`.memory/40-preregistration-perp-bos-funding.md`
（`perp-bos-funding-v1`）与冻结的 `perp-bos-short-forward-v1`。

回测只能证明“这段历史里样本均值是正的”，不能证明未来还会正。本模块把
回测里唯一过判据的格子（USDT-M 永续 4h BOS 空头）冻结成前向 paper：

- 冻结时刻之后才允许产生信号；之前的 K 线只用于折点/ATR 预热。
- 只允许已收盘 K 线参与扫描；未收盘的 bar 一律截断。
- 每笔信号按 1 ATR 止损 / 2 ATR 目标 / 60 根时间屏障，扣 14bp 往返。
- 资金费只用真实结算点，且必须覆盖 `(入场收盘, 出场收盘]` 才结算；
  覆盖不足的记录保持 pending，不用估计值替代。
- 台账是追加式 JSONL，按 `symbol:signal_time:direction` 去重，重复运行
  不会重复记录，也不会改写已结算记录。

产物：`.data/forward/perp_bos_short.jsonl` 与
`.data/trade-review/PERP_BOS_SHORT_FORWARD.md`。
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import zigzag_indicator
from .smc_ob_v2 import FundingSeries, load_funding

__all__ = [
    "BAR_SECONDS",
    "LEDGER_PATH",
    "REGISTERED_AT",
    "REPORT_PATH",
    "Record",
    "SignalPoint",
    "Spec",
    "Summary",
    "load_ledger",
    "record_from_dict",
    "render_markdown",
    "resolve_record",
    "scan_signals",
    "spec_hash",
    "summarize",
    "update",
    "update_ledger",
    "write_ledger",
]

# 2026-12-07 06:00 UTC：预注册冻结时刻。
REGISTERED_AT = 1_796_623_200
BAR_SECONDS = 4 * 3600
SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
KLINE_DIR = Path(".data/klines/usdm")
FUNDING_DIR = Path(".data/funding")
LEDGER_PATH = Path(".data/forward/perp_bos_short.jsonl")
REPORT_PATH = Path(".data/trade-review/PERP_BOS_SHORT_FORWARD.md")
_MIN_FUNDING_COVERAGE = 0.99


@dataclass(frozen=True, slots=True)
class Spec:
    """冻结的前向 paper 参数；改任何一项都是新 spec。"""

    version: str = "perp-bos-short-forward-v1"
    interval: str = "4h"
    stop_atr: float = 1.0
    target_atr: float = 2.0
    horizon_bars: int = 60
    registered_at: int = REGISTERED_AT
    fee: float = 0.0005
    slippage: float = 0.0002


@dataclass(frozen=True, slots=True)
class SignalPoint:
    """一根已收盘 K 线上的结构破位事件。"""

    index: int
    direction: int
    kind: StructureEventKind
    level: float


@dataclass(frozen=True, slots=True)
class Record:
    """一笔前向信号及其结算状态。"""

    key: str
    symbol: str
    signal_time: int
    direction: int
    entry: float
    atr: float
    stop: float
    target: float
    status: str = "open"
    exit_time: int | None = None
    exit_price: float | None = None
    bars: int | None = None
    gross_r: float | None = None
    fee_r: float | None = None
    funding_r: float | None = None
    funding_status: str = "pending"
    net_r: float | None = None


@dataclass(frozen=True, slots=True)
class Summary:
    """已结算记录的汇总；未结算记录只计数。"""

    total: int
    n: int
    mean: float
    se: float
    win_rate: float
    gross: float
    fee: float
    funding: float
    pending: int
    open: int


def spec_hash(spec: Spec | None = None) -> str:
    """冻结参数的短指纹；用于报告与日志互相引用。"""
    active = spec if spec is not None else Spec()
    payload = {
        "version": active.version,
        "interval": active.interval,
        "stop_atr": active.stop_atr,
        "target_atr": active.target_atr,
        "horizon_bars": active.horizon_bars,
        "registered_at": active.registered_at,
        "fee": active.fee,
        "slippage": active.slippage,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def scan_signals(
    frame: pd.DataFrame,
    signals: Sequence[SignalPoint],
    *,
    atr: np.ndarray,
    symbol: str,
    spec: Spec,
) -> list[Record]:
    """把冻结时刻之后、已收盘 K 线上的空头 BOS 转成待跟踪记录。"""
    times = frame["time"].to_numpy(dtype=np.int64)
    close = frame["close"].to_numpy(dtype=np.float64)
    records: dict[str, Record] = {}
    for point in signals:
        if point.direction != -1 or point.kind is not StructureEventKind.BOS:
            continue
        if point.index < 0 or point.index >= times.shape[0]:
            continue
        stamp = int(times[point.index])
        if stamp < spec.registered_at:
            continue
        value = float(atr[point.index])
        if not (math.isfinite(value) and value > 0.0):
            continue
        entry = float(close[point.index])
        stop = entry + spec.stop_atr * value
        target = entry - spec.target_atr * value
        key = f"{symbol}:{stamp}:{point.direction}"
        records[key] = Record(
            key=key,
            symbol=symbol,
            signal_time=stamp,
            direction=point.direction,
            entry=entry,
            atr=value,
            stop=stop,
            target=target,
        )
    return sorted(records.values(), key=lambda record: record.signal_time)


def resolve_record(
    record: Record,
    frame: pd.DataFrame,
    *,
    funding: FundingSeries | None = None,
    spec: Spec | None = None,
) -> Record:
    """按屏障结算一笔记录；数据不足时原样返回。

    `frame` 必须只含已收盘 K 线。资金费缺失或覆盖不足时只结算价格部分，
    `net_r` 保持 None，等待后续运行补齐。
    """
    if record.status != "open":
        return record
    active = spec if spec is not None else Spec()
    times = frame["time"].to_numpy(dtype=np.int64)
    matches = np.flatnonzero(times == record.signal_time)
    if matches.size == 0:
        return record
    index = int(matches[0])
    if index >= times.shape[0] - 1:
        return record
    outcome = simulate_barrier_arrays(
        frame["high"],
        frame["low"],
        frame["close"],
        trigger_index=index,
        direction=record.direction,
        entry=record.entry,
        stop=record.stop,
        target=record.target,
        spec=BarrierSpec(
            max_hold_bars=active.horizon_bars,
            fee=active.fee,
            slippage=active.slippage,
        ),
    )
    if outcome.kind is BarrierKind.OPEN or outcome.r_gross is None:
        return record
    entry_time = record.signal_time + BAR_SECONDS
    exit_time = int(times[outcome.exit_index]) + BAR_SECONDS
    risk = abs(record.stop - record.entry)
    funding_r: float | None = None
    funding_status = "pending"
    net_r: float | None = None
    if (
        funding is not None
        and risk > 0.0
        and funding.coverage(entry_time, exit_time) >= _MIN_FUNDING_COVERAGE
    ):
        cost = funding.cost(
            entry_time=entry_time,
            exit_time=exit_time,
            direction=record.direction,
            notional=record.entry,
        )
        funding_r = cost / risk
        funding_status = "settled"
        net_r = outcome.r_gross - outcome.cost_r - funding_r
    return replace(
        record,
        status=outcome.kind.value,
        exit_time=exit_time,
        exit_price=outcome.exit_price,
        bars=outcome.bars_held,
        gross_r=outcome.r_gross,
        fee_r=outcome.cost_r,
        funding_r=funding_r,
        funding_status=funding_status,
        net_r=net_r,
    )


def update_ledger(
    records: Mapping[str, Record],
    frames: Mapping[str, pd.DataFrame],
    signals: Mapping[str, Sequence[SignalPoint]],
    *,
    now: int,
    spec: Spec,
    funding: Mapping[str, FundingSeries] | None = None,
) -> dict[str, Record]:
    """增量更新台账：先截断到已收盘 bar，再扫描新信号并结算旧记录。"""
    updated = dict(records)
    closed: dict[str, pd.DataFrame] = {}
    for symbol, frame in frames.items():
        times = frame["time"].to_numpy(dtype=np.int64)
        mask = pd.Series((times + BAR_SECONDS) <= now)
        if not bool(mask.any()):
            continue
        closed[symbol] = frame[mask].reset_index(drop=True)
    for symbol, frame in closed.items():
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, 8)
        for record in scan_signals(
            frame,
            signals.get(symbol, ()),
            atr=atr,
            symbol=symbol,
            spec=spec,
        ):
            current = updated.get(record.key)
            if current is None:
                updated[record.key] = record
    for key, record in list(updated.items()):
        if record.status != "open":
            continue
        frame = closed.get(record.symbol)
        if frame is None:
            continue
        series = None if funding is None else funding.get(record.symbol)
        updated[key] = resolve_record(record, frame, funding=series, spec=spec)
    return updated


def write_ledger(records: Mapping[str, Record], path: Path = LEDGER_PATH) -> None:
    """原子写 JSONL，按 key 排序，内容只由记录决定。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(asdict(records[key]), ensure_ascii=False, sort_keys=True)
        for key in sorted(records)
    ]
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
    )
    temporary.replace(path)


def load_ledger(path: Path = LEDGER_PATH) -> dict[str, Record]:
    """读 JSONL；损坏行跳过，不让一行坏数据毁掉整个台账。"""
    if not path.exists():
        return {}
    records: dict[str, Record] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            data: Any = json.loads(text)
            record = _record_from_dict(data)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        records[record.key] = record
    return records


def summarize(records: Sequence[Record]) -> Summary:
    """只把资金费已结算的记录纳入收益统计。"""
    settled = [
        record
        for record in records
        if record.funding_status == "settled" and record.net_r is not None
    ]
    pending = sum(
        1
        for record in records
        if record.status != "open" and record.funding_status != "settled"
    )
    opened = sum(1 for record in records if record.status == "open")
    if not settled:
        return Summary(
            total=len(records),
            n=0,
            mean=0.0,
            se=0.0,
            win_rate=0.0,
            gross=0.0,
            fee=0.0,
            funding=0.0,
            pending=pending,
            open=opened,
        )
    values = np.asarray([_value(record.net_r) for record in settled])
    gross = np.asarray([_value(record.gross_r) for record in settled])
    fee = np.asarray([_value(record.fee_r) for record in settled])
    funding = np.asarray([_value(record.funding_r) for record in settled])
    se = float(values.std(ddof=1) / math.sqrt(values.size)) if values.size > 1 else 0.0
    return Summary(
        total=len(records),
        n=int(values.size),
        mean=float(values.mean()),
        se=se,
        win_rate=float((values > 0.0).mean()),
        gross=float(gross.mean()),
        fee=float(fee.mean()),
        funding=float(funding.mean()),
        pending=pending,
        open=opened,
    )


def render_markdown(
    records: Sequence[Record],
    summary: Summary,
    spec: Spec,
    *,
    generated_at: str,
) -> str:
    """渲染前向 paper 报告。"""
    lines = [
        "# 4h BOS 空头前向 paper 台账",
        "",
        f"- 冻结指纹：`{spec_hash(spec)}`",
        f"- 版本：`{spec.version}`",
        f"- 冻结时刻：{_stamp(spec.registered_at)}",
        (
            f"- 参数：1 ATR 止损 / {spec.target_atr:g} ATR 目标 / "
            f"{spec.horizon_bars} 根时间屏障 / "
            f"{2 * (spec.fee + spec.slippage) * 10_000:g}bp 往返"
        ),
        f"- 生成于：{generated_at}",
        "",
        "## 状态",
        "",
        (
            f"- 记录：{summary.total}；已结算 {summary.n}；"
            f"待资金费 {summary.pending}；持仓中 {summary.open}"
        ),
    ]
    if summary.total == 0:
        lines.append(
            f"- 冻结（{_stamp(spec.registered_at)}）之后尚无信号；"
            "等待新的已收盘 4h bar。"
        )
    if summary.n == 0:
        lines.append("- 尚无已结算记录；在资金费覆盖完整之前不做任何收益解读。")
    else:
        low = summary.mean - 1.96 * summary.se
        high = summary.mean + 1.96 * summary.se
        lines.extend(
            [
                (
                    f"- 净 R：均值 {summary.mean:+.3f}，近似 95% CI "
                    f"[{low:+.3f},{high:+.3f}]，胜率 {summary.win_rate:.1%}"
                ),
                (
                    f"- 拆分：毛 {summary.gross:+.3f}，"
                    f"手续费 {summary.fee:.3f}，"
                    f"资金费 {summary.funding:+.3f}"
                ),
            ]
        )
    lines.extend(
        [
            "",
            "## 记录",
            "",
            (
                "| 信号时间 | 品种 | 方向 | 入场 | 状态 | 出场 | 根数 | 毛 R | "
                "手续费 | 资金费 | 净 R |"
            ),
            (
                "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | "
                "---: | ---: |"
            ),
        ]
    )
    for record in sorted(records, key=lambda item: item.signal_time):
        lines.append(
            f"| {_stamp(record.signal_time)} | {record.symbol} | "
            f"{'空' if record.direction < 0 else '多'} | "
            f"{record.entry:.4f} | {_status_text(record)} | "
            f"{'' if record.exit_price is None else f'{record.exit_price:.4f}'} | "
            f"{'' if record.bars is None else record.bars} | "
            f"{_fmt(record.gross_r)} | {_fmt(record.fee_r)} | "
            f"{_fmt(record.funding_r)} | {_fmt(record.net_r)} |"
        )
    lines.extend(
        [
            "",
            "## 边界",
            "",
            (
                "- 这是前向 paper，不是 edge 证明；样本未达到预注册判据前，"
                "不得据此加仓或上线。"
            ),
            (
                "- 回测阶段的 CI 下界只有 +0.015R，2026 年已转负；"
                "前向记录的价值在于检验它是否只是历史拟合，而不是复述回测。"
            ),
            "- 台账只增不改：已结算记录不会被重算覆盖。",
            "- 资金费覆盖不足的记录保持 pending，不使用估计值。",
        ]
    )
    return "\n".join(lines) + "\n"


def update(now: int, *, fetch: bool = False) -> Summary:
    """按给定时刻更新台账与报告，返回汇总；供 jobs 与 CLI 复用。"""
    spec = Spec()
    if fetch:
        sync_caches(now=now)
    frames: dict[str, pd.DataFrame] = {}
    signals: dict[str, list[SignalPoint]] = {}
    funding: dict[str, FundingSeries] = {}
    for symbol in SYMBOLS:
        path = KLINE_DIR / f"{symbol}_4h.parquet"
        if not path.exists():
            continue
        raw: pd.DataFrame = pd.read_parquet(path)
        keep = (raw["time"] >= 0) & (raw["time"] <= now - BAR_SECONDS)
        raw = raw[keep].reset_index(drop=True)
        if raw.empty:
            continue
        high = raw["high"].to_numpy(dtype=np.float64)
        low = raw["low"].to_numpy(dtype=np.float64)
        close = raw["close"].to_numpy(dtype=np.float64)
        atr = atr_series(high, low, close, 8)
        pivots = zigzag_indicator(raw, atr_multiple=1.0, period=8).pivots
        events = detect_structure_breaks(pivots, close, atr)
        frames[symbol] = raw
        signals[symbol] = [
            SignalPoint(event.index, event.direction, event.kind, event.level_price)
            for event in events
        ]
        # 刷新统一走 sync_caches；load_funding(refresh=True) 会用月度归档
        # 覆盖掉刚追加的 REST 数据，把端点退回上个月。
        funding[symbol] = load_funding(
            symbol,
            start=int(raw["time"].iloc[0]),
            end=now,
            refresh=False,
        )
    records = update_ledger(
        load_ledger(),
        frames,
        signals,
        now=now,
        spec=spec,
        funding=funding,
    )
    write_ledger(records)
    report = render_markdown(
        list(records.values()),
        summarize(list(records.values())),
        spec,
        generated_at=datetime.fromtimestamp(now, tz=UTC).isoformat(
            timespec="seconds"
        ),
    )
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(report, encoding="utf-8")
    return summarize(list(records.values()))


def main(fetch: bool = False) -> None:
    """运行一次前向 paper 更新并打印汇总。"""
    now = int(datetime.now(UTC).timestamp())
    summary = update(now, fetch=fetch)
    print(
        f"records={summary.total} settled={summary.n} "
        f"pending={summary.pending} open={summary.open} -> {REPORT_PATH}"
    )


def sync_caches(*, now: int) -> None:
    """把 4h K 线与资金费补到最新已收盘 bar；只追加已收盘数据。"""
    for symbol in SYMBOLS:
        _sync_klines(symbol, now=now)
        _sync_funding(symbol, now=now)


def _sync_klines(symbol: str, *, now: int) -> None:
    path = KLINE_DIR / f"{symbol}_4h.parquet"
    existing: pd.DataFrame = (
        pd.read_parquet(path).reset_index(drop=True)
        if path.exists()
        else pd.DataFrame(
            columns=["time", "open", "high", "low", "close", "volume"]
        )
    )
    start = int(existing["time"].iloc[-1]) if not existing.empty else 0
    rows: list[pd.DataFrame] = []
    cursor = start * 1000
    while True:
        response = httpx.get(
            "https://fapi.binance.com/fapi/v1/klines",
            params={
                "symbol": symbol,
                "interval": "4h",
                "startTime": cursor,
                "limit": 1500,
            },
            timeout=30.0,
        )
        response.raise_for_status()
        batch = response.json()
        if not batch:
            break
        frames: pd.DataFrame = pd.DataFrame(
            {
                "time": [int(row[0]) // 1000 for row in batch],
                "open": [float(row[1]) for row in batch],
                "high": [float(row[2]) for row in batch],
                "low": [float(row[3]) for row in batch],
                "close": [float(row[4]) for row in batch],
                "volume": [float(row[5]) for row in batch],
            }
        )
        rows.append(frames)
        if len(batch) < 1500:
            break
        cursor = (int(batch[-1][0]) // 1000 + BAR_SECONDS) * 1000
        if cursor // 1000 >= now:
            break
    if not rows:
        return
    fetched: pd.DataFrame = pd.concat(rows, ignore_index=True)
    keep = (fetched["time"] >= 0) & (fetched["time"] <= now - BAR_SECONDS)
    fetched = fetched[keep].reset_index(drop=True)
    if fetched.empty:
        return
    merged: pd.DataFrame = pd.concat([existing, fetched], ignore_index=True)
    merged = (
        merged.drop_duplicates(subset="time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(path, index=False)


def _sync_funding(symbol: str, *, now: int) -> None:
    path = FUNDING_DIR / f"{symbol}.parquet"
    existing: pd.DataFrame = (
        pd.read_parquet(path).reset_index(drop=True)
        if path.exists()
        else pd.DataFrame(columns=["time", "rate"])
    )
    start = int(existing["time"].iloc[-1]) + 1 if not existing.empty else 0
    rows: list[pd.DataFrame] = []
    cursor = start * 1000
    while True:
        response = httpx.get(
            "https://fapi.binance.com/fapi/v1/fundingRate",
            params={"symbol": symbol, "startTime": cursor, "limit": 1000},
            timeout=30.0,
        )
        response.raise_for_status()
        batch = response.json()
        if not batch:
            break
        frames: pd.DataFrame = pd.DataFrame(
            {
                "time": [int(row["fundingTime"]) // 1000 for row in batch],
                "rate": [float(row["fundingRate"]) for row in batch],
            }
        )
        rows.append(frames)
        if len(batch) < 1000:
            break
        cursor = (int(batch[-1]["fundingTime"]) // 1000 + 1) * 1000
        if cursor // 1000 >= now:
            break
    if not rows:
        return
    fetched = pd.concat(rows, ignore_index=True)
    fetched = fetched[fetched["time"] <= now]
    if fetched.empty:
        return
    merged: pd.DataFrame = pd.concat([existing, fetched], ignore_index=True)
    merged = (
        merged.drop_duplicates(subset="time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(path, index=False)


def record_from_dict(data: Any) -> Record:
    """把一条 JSONL/HTTP 记录解析为 `Record`，未知字段或缺失字段报错。"""
    return _record_from_dict(data)


def _record_from_dict(data: Any) -> Record:
    if not isinstance(data, dict):
        raise TypeError("记录必须是 JSON 对象")
    payload = cast(dict[str, Any], data)
    unknown = set(payload) - {field.name for field in fields(Record)}
    if unknown:
        raise ValueError(f"未知字段：{sorted(unknown)}")
    return Record(
        key=_text(payload["key"]),
        symbol=_text(payload["symbol"]),
        signal_time=_integer(payload["signal_time"]),
        direction=_integer(payload["direction"]),
        entry=_number(payload["entry"]),
        atr=_number(payload["atr"]),
        stop=_number(payload["stop"]),
        target=_number(payload["target"]),
        status=_text(payload.get("status", "open")),
        exit_time=_optional_int(payload.get("exit_time")),
        exit_price=_optional_float(payload.get("exit_price")),
        bars=_optional_int(payload.get("bars")),
        gross_r=_optional_float(payload.get("gross_r")),
        fee_r=_optional_float(payload.get("fee_r")),
        funding_r=_optional_float(payload.get("funding_r")),
        funding_status=_text(payload.get("funding_status", "pending")),
        net_r=_optional_float(payload.get("net_r")),
    )


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError("需要非空字符串")
    return value


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("需要数字")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("数字必须有限")
    return result


def _integer(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("需要整数")
    return value


def _optional_int(value: Any) -> int | None:
    return None if value is None else _integer(value)


def _optional_float(value: Any) -> float | None:
    return None if value is None else _number(value)


def _value(value: float | None) -> float:
    return 0.0 if value is None else value


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _status_text(record: Record) -> str:
    mapping = {
        "open": "持仓中",
        "target": "止盈",
        "stop": "止损",
        "timeout": "超时",
    }
    text = mapping.get(record.status, record.status)
    if record.status != "open" and record.funding_status != "settled":
        return f"{text}（待资金费）"
    return text


def _stamp(value: int) -> str:
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d %H:%M")


if __name__ == "__main__":
    main(fetch="--fetch" in sys.argv)
