"""L0.2 衍生品采集编排：首轮回看 30 天，之后按已有最后时间增量续采。

单指标失败不影响其他指标/品种；CLI 是单次执行，由外部 cron/launchd 调度。
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pandas import DataFrame

from ..core.instruments import Instrument
from ..core.intervals import interval_seconds
from .client import build_client, fetch_metric_range
from .contracts import (
    DEFAULT_METRICS,
    DEFAULT_PERIOD,
    LOOKBACK_DAYS,
    MAJOR_SYMBOLS,
    METRIC_SPECS,
    PAGE_LIMIT,
    Metric,
    MetricSpec,
)
from .frames import merge_metric_frames
from .store import DEFAULT_DATA_DIR, DerivativeStore, missing_bars

Sleeper = Callable[[float], None]
_MS_PER_DAY = 86_400_000


@dataclass(frozen=True, slots=True)
class CollectionResult:
    """一次 `(metric, symbol)` 采集的摘要；`error` 非空表示该项失败。"""

    metric: Metric
    symbol: str
    fetched_rows: int
    stored_rows: int
    first_time: int | None
    last_time: int | None
    missing_bars: int
    error: str | None


def collect_one(
    spec: MetricSpec,
    symbol: str,
    *,
    store: DerivativeStore,
    client: httpx.Client,
    period: str = DEFAULT_PERIOD,
    now: datetime | None = None,
    limit: int = PAGE_LIMIT,
    delay_s: float = 0.0,
    sleep: Sleeper = time.sleep,
) -> CollectionResult:
    """采集一个指标/品种；异常向上抛出，由 `collect_all` 隔离。"""
    moment = now if now is not None else datetime.now(UTC)
    now_ms = int(moment.timestamp() * 1000)

    existing = store.read(spec.metric, symbol, period)
    # 每轮都覆盖完整 30 天：既吸收上游回填，也能修复上一次运行留下的缺口；
    # 已有数据只参与去重，不再作为增量起点。
    start_ms = now_ms - LOOKBACK_DAYS * _MS_PER_DAY

    fetched = fetch_metric_range(
        spec,
        symbol,
        period,
        client=client,
        start_ms=start_ms,
        end_ms=now_ms,
        limit=limit,
        delay_s=delay_s,
        sleep=sleep,
    )
    merged = merge_metric_frames(spec, [existing, fetched])
    if not fetched.empty:
        store.write(spec.metric, symbol, period, merged)

    return CollectionResult(
        metric=spec.metric,
        symbol=symbol,
        fetched_rows=len(fetched),
        stored_rows=len(merged),
        first_time=_first_time(merged),
        last_time=_last_time(merged),
        missing_bars=missing_bars(merged, period),
        error=None,
    )


def collect_all(
    *,
    symbols: Sequence[str] = MAJOR_SYMBOLS,
    metrics: Sequence[Metric] = DEFAULT_METRICS,
    store: DerivativeStore,
    client: httpx.Client,
    period: str = DEFAULT_PERIOD,
    now: datetime | None = None,
    limit: int = PAGE_LIMIT,
    delay_s: float = 0.25,
    sleep: Sleeper = time.sleep,
) -> tuple[CollectionResult, ...]:
    """逐项采集；任一项失败只记录 `error`，不中断后续项。"""
    moment = now if now is not None else datetime.now(UTC)
    results: list[CollectionResult] = []
    first = True
    for symbol in symbols:
        for metric in metrics:
            if not first and delay_s > 0:
                sleep(delay_s)
            first = False
            spec = METRIC_SPECS[metric]
            try:
                results.append(
                    collect_one(
                        spec,
                        symbol,
                        store=store,
                        client=client,
                        period=period,
                        now=moment,
                        limit=limit,
                        delay_s=delay_s,
                        sleep=sleep,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - 单项失败必须隔离
                results.append(
                    CollectionResult(
                        metric=metric,
                        symbol=symbol,
                        fetched_rows=0,
                        stored_rows=0,
                        first_time=None,
                        last_time=None,
                        missing_bars=0,
                        error=str(exc) or type(exc).__name__,
                    )
                )
    return tuple(results)


def main(
    argv: Sequence[str] | None = None,
    *,
    client: httpx.Client | None = None,
    store: DerivativeStore | None = None,
    now: datetime | None = None,
) -> int:
    """CLI 入口：单次采集，返回 0（全部成功）或 1（有失败项）。"""
    parser = argparse.ArgumentParser(
        prog="cpr-derivatives",
        description="采集 Binance 滚动 30 天衍生品指标（OI/basis/多空比/taker）",
    )
    parser.add_argument("--symbols", default=",".join(MAJOR_SYMBOLS))
    parser.add_argument("--metrics", default=",".join(metric.value for metric in DEFAULT_METRICS))
    parser.add_argument("--period", default=DEFAULT_PERIOD)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--delay", type=float, default=0.25)
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args(argv)

    try:
        symbols = _parse_symbols(str(args.symbols))
        metrics = _parse_metrics(str(args.metrics))
        interval_seconds(str(args.period))
    except ValueError as exc:
        parser.error(str(exc))

    target_store = store if store is not None else DerivativeStore(Path(str(args.data_dir)))
    own_client = client is None
    http_client = client if client is not None else build_client()
    try:
        results = collect_all(
            symbols=symbols,
            metrics=metrics,
            store=target_store,
            client=http_client,
            period=str(args.period),
            now=now,
            delay_s=float(args.delay),
        )
    finally:
        if own_client:
            http_client.close()

    for item in results:
        status = item.error if item.error is not None else "ok"
        print(
            f"{item.metric.value:<20} {item.symbol:<10} "
            f"fetched={item.fetched_rows:<4} stored={item.stored_rows:<5} "
            f"gap={item.missing_bars:<3} {status}"
        )

    if args.json_path:
        json_path = Path(str(args.json_path))
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return 0 if all(item.error is None for item in results) else 1


def _parse_symbols(raw: str) -> tuple[str, ...]:
    symbols = tuple(item.strip().upper() for item in raw.split(",") if item.strip())
    if not symbols:
        raise ValueError("symbols 不能为空")
    for symbol in symbols:
        Instrument.usdm(symbol)
    return symbols


def _parse_metrics(raw: str) -> tuple[Metric, ...]:
    try:
        metrics = tuple(Metric(item.strip()) for item in raw.split(",") if item.strip())
    except ValueError as exc:
        raise ValueError(f"未知指标：{exc}") from exc
    if not metrics:
        raise ValueError("metrics 不能为空")
    if len(set(metrics)) != len(metrics):
        raise ValueError("metrics 不能重复")
    return metrics


def _first_time(frame: DataFrame) -> int | None:
    if frame.empty:
        return None
    return int(frame["time"].min())


def _last_time(frame: DataFrame) -> int | None:
    if frame.empty:
        return None
    return int(frame["time"].max())
