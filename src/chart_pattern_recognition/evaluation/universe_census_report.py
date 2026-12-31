"""宇宙普查报告：把 exchangeInfo / ticker 快照与本地 K 线缓存 join。

只输出事实：类别构成、上市年龄、状态、流动性分桶、本地覆盖与补数优先级。
不选币、不生成信号、不进台账、不估计收益。

口径：`.memory/43-universe-census.md`
产物：`.data/trade-review/UNIVERSE_CENSUS.md/.json`
快照：`.data/universe/snapshots/<UTC>/`
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import numpy as np
import pandas as pd

from ..derivatives.universe import (
    ContractInfo,
    Ticker24h,
    UnderlyingType,
    UniverseError,
    UniverseSnapshot,
    fetch_snapshot,
    parse_exchange_info,
    parse_tickers,
)

__all__ = [
    "CacheCoverage",
    "Census",
    "CensusRow",
    "TypeSummary",
    "build_census",
    "load_latest_snapshot",
    "main",
    "render_markdown",
    "save_snapshot",
    "scan_cache",
    "write_report",
]

SCHEMA = "universe-census-v1"
DEFAULT_CACHE_DIR = Path(".data/klines/usdm")
DEFAULT_SNAPSHOT_DIR = Path(".data/universe/snapshots")
DEFAULT_OUTPUT_DIR = Path(".data/trade-review")
OUTPUT_STEM = "UNIVERSE_CENSUS"
INTERVALS: tuple[str, ...] = ("5m", "1h", "4h")
_DAY_MS = 86_400_000
_LIQUID_LIMIT = 20
_LIQUID_FLOOR = 1_000_000.0


@dataclass(frozen=True, slots=True)
class CacheCoverage:
    """一个品种在本地 USD-M 缓存里的覆盖。"""

    symbol: str
    intervals: tuple[str, ...]
    bars: int
    first_s: int | None
    last_s: int | None


@dataclass(frozen=True, slots=True)
class CensusRow:
    """一个合约的普查明细。"""

    contract: ContractInfo
    ticker: Ticker24h | None
    coverage: CacheCoverage | None
    age_days: float | None


@dataclass(frozen=True, slots=True)
class TypeSummary:
    """一个 `underlyingType` 的汇总。"""

    underlying_type: UnderlyingType
    contracts: int
    trading: int
    unique_bases: int
    cached: int
    median_quote_volume: float
    median_age_days: float
    lt_1y_share: float


@dataclass(frozen=True, slots=True)
class Census:
    """普查的完整产物。"""

    fetched_at: str
    now_ms: int
    rows: tuple[CensusRow, ...]
    by_type: tuple[TypeSummary, ...]
    status_counts: Mapping[str, int]
    contract_type_counts: Mapping[str, int]
    age_buckets: Mapping[str, int]
    liquidity_buckets: Mapping[str, int]
    cached_symbols: int
    cached_by_interval: Mapping[str, int]
    uncached_liquid: tuple[CensusRow, ...]


def scan_cache(
    symbols: Sequence[str],
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    intervals: Sequence[str] = INTERVALS,
) -> dict[str, CacheCoverage]:
    """只读本地 parquet；不存在就跳过，不补数、不触网。"""
    coverage: dict[str, CacheCoverage] = {}
    for symbol in symbols:
        present: list[str] = []
        bars = 0
        first: int | None = None
        last: int | None = None
        for interval in intervals:
            path = cache_dir / f"{symbol}_{interval}.parquet"
            if not path.exists():
                continue
            times = pd.read_parquet(path, columns=["time"])["time"]
            if times.empty:
                continue
            present.append(interval)
            bars += int(times.size)
            low = int(times.min())
            high = int(times.max())
            first = low if first is None else min(first, low)
            last = high if last is None else max(last, high)
        if present:
            coverage[symbol] = CacheCoverage(
                symbol=symbol,
                intervals=tuple(present),
                bars=bars,
                first_s=first,
                last_s=last,
            )
    return coverage


def build_census(
    snapshot: UniverseSnapshot,
    coverage: Mapping[str, CacheCoverage],
    *,
    now_ms: int,
) -> Census:
    """把快照与缓存 join 成普查；所有汇总只看可交易池（TRADING）。"""
    tickers = {ticker.symbol: ticker for ticker in snapshot.tickers}
    rows = tuple(
        CensusRow(
            contract=contract,
            ticker=tickers.get(contract.symbol),
            coverage=coverage.get(contract.symbol),
            age_days=contract.age_days(now_ms),
        )
        for contract in snapshot.contracts
    )
    trading = [row for row in rows if row.contract.is_trading]
    return Census(
        fetched_at=snapshot.fetched_at,
        now_ms=now_ms,
        rows=rows,
        by_type=_by_type(rows),
        status_counts=_count(row.contract.status.value for row in rows),
        contract_type_counts=_count(
            row.contract.contract_type.value for row in rows
        ),
        age_buckets=_age_buckets(trading),
        liquidity_buckets=_liquidity_buckets(trading),
        cached_symbols=sum(1 for row in rows if row.coverage is not None),
        cached_by_interval=_cached_by_interval(rows),
        uncached_liquid=_uncached_liquid(trading),
    )


def render_markdown(census: Census) -> str:
    """渲染普查报告；先写快照警告与口径，再列数字。"""
    lines = [
        "# 宇宙普查（Binance USD-M）",
        "",
        f"- 快照时间：{census.fetched_at}",
        f"- 口径：`.memory/43-universe-census.md`（`{SCHEMA}`）",
        "- **这是当前快照，不是历史宇宙。** 已退市且不在 exchangeInfo 里的合约不可见；",
        "  所有宇宙级结论都必须写成 `survivor-conditional`。",
        "- `SETTLING` / `PENDING_TRADING` 只单列，不进入可交易池。",
        "- 24hr 端点不返回 bid/ask；本报告不估计点差，只用高低振幅作波动代理。",
        "",
        "## 状态",
        "",
        "| 状态 | 合约数 |",
        "| --- | ---: |",
    ]
    for key, value in sorted(census.status_counts.items()):
        lines.append(f"| {key} | {value} |")
    lines.extend(
        [
            "",
            "## 合约类型",
            "",
            "| contractType | 合约数 |",
            "| --- | ---: |",
        ]
    )
    for key, value in sorted(census.contract_type_counts.items()):
        lines.append(f"| {key} | {value} |")

    lines.extend(
        [
            "",
            "## 类别概览（仅 TRADING）",
            "",
            "| underlyingType | 合约 | 可交易 | unique base | 本地缓存 | 24h 成交额中位数 | 上市天数中位数 | <1 年占比 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in census.by_type:
        lines.append(
            f"| {item.underlying_type.value} | {item.contracts} | "
            f"{item.trading} | {item.unique_bases} | {item.cached} | "
            f"{_money(item.median_quote_volume)} | "
            f"{item.median_age_days:.0f} | {item.lt_1y_share:.1%} |"
        )

    lines.extend(
        [
            "",
            "## 上市年龄（仅 TRADING）",
            "",
            "| 桶 | 合约数 |",
            "| --- | ---: |",
        ]
    )
    for key, value in census.age_buckets.items():
        lines.append(f"| {key} | {value} |")

    lines.extend(
        [
            "",
            "## 流动性（24h quoteVolume，仅 TRADING）",
            "",
            "| 桶 | 合约数 |",
            "| --- | ---: |",
        ]
    )
    for key, value in census.liquidity_buckets.items():
        lines.append(f"| {key} | {value} |")

    lines.extend(
        [
            "",
            "## 本地缓存覆盖",
            "",
            f"- 有任意 USD-M K 线缓存的合约：{census.cached_symbols} / {len(census.rows)}",
            "",
            "| interval | 有缓存的品种数 |",
            "| --- | ---: |",
        ]
    )
    for key, value in census.cached_by_interval.items():
        lines.append(f"| {key} | {value} |")

    lines.extend(
        [
            "",
            "## 未缓存且流动性最高（补数优先级）",
            "",
            "| symbol | 类别 | 24h 成交额 | 上市天数 | 24h 涨跌 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
    )
    for row in census.uncached_liquid:
        age = "—" if row.age_days is None else f"{row.age_days:.0f}"
        change = "—" if row.ticker is None else f"{row.ticker.change_pct:+.2f}%"
        volume = (
            "—" if row.ticker is None else _money(row.ticker.quote_volume)
        )
        lines.append(
            f"| {row.contract.symbol} | "
            f"{row.contract.underlying_type.value} | {volume} | {age} | {change} |"
        )

    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- 本报告不判断收益，也不构成任何选币结论。",
            "- 类别对比的前置闸门：≥30 个 TRADING 且 ≥30 个上市满 1 年；否则只报事实。",
            "- 横截面研究的前置闸门：≥500 根目标周期 K 线、24h 成交额 ≥ $1M，且资格 as-of。",
            "- `SETTLING` 只是近期退市代理，不是完整退市历史；缺完整名单时不得写“全市场”。",
            "- 统一 14bp 成本不适用于小山寨与 TradFi 合约；本报告不估计成本。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_report(census: Census, directory: Path = DEFAULT_OUTPUT_DIR) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(census), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "fetched_at": census.fetched_at,
                "now_ms": census.now_ms,
                "summary": {
                    "contracts": len(census.rows),
                    "trading": sum(
                        1 for row in census.rows if row.contract.is_trading
                    ),
                    "cached": census.cached_symbols,
                },
                "by_type": [
                    {
                        "underlying_type": item.underlying_type.value,
                        "contracts": item.contracts,
                        "trading": item.trading,
                        "unique_bases": item.unique_bases,
                        "cached": item.cached,
                        "median_quote_volume": item.median_quote_volume,
                        "median_age_days": item.median_age_days,
                        "lt_1y_share": item.lt_1y_share,
                    }
                    for item in census.by_type
                ],
                "status_counts": dict(census.status_counts),
                "contract_type_counts": dict(census.contract_type_counts),
                "age_buckets": dict(census.age_buckets),
                "liquidity_buckets": dict(census.liquidity_buckets),
                "cached_by_interval": dict(census.cached_by_interval),
                "rows": [
                    {
                        "symbol": row.contract.symbol,
                        "base_asset": row.contract.base_asset,
                        "underlying_type": row.contract.underlying_type.value,
                        "underlying_sub_type": row.contract.underlying_sub_type,
                        "contract_type": row.contract.contract_type.value,
                        "status": row.contract.status.value,
                        "onboard_ms": row.contract.onboard_ms,
                        "age_days": row.age_days,
                        "quote_volume": (
                            None if row.ticker is None else row.ticker.quote_volume
                        ),
                        "change_pct": (
                            None if row.ticker is None else row.ticker.change_pct
                        ),
                        "range_bps": (
                            None if row.ticker is None else row.ticker.range_bps
                        ),
                        "cached_intervals": (
                            []
                            if row.coverage is None
                            else list(row.coverage.intervals)
                        ),
                        "cached_bars": (
                            0 if row.coverage is None else row.coverage.bars
                        ),
                    }
                    for row in census.rows
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def save_snapshot(
    snapshot: UniverseSnapshot, directory: Path = DEFAULT_SNAPSHOT_DIR
) -> Path:
    """原始响应 append-only 落盘；同一 UTC 秒重跑覆盖同目录。"""
    stamp = _stamp(snapshot.fetched_at)
    target = directory / stamp
    target.mkdir(parents=True, exist_ok=True)
    (target / "exchange_info.json").write_text(
        json.dumps(snapshot.raw_exchange_info, ensure_ascii=False),
        encoding="utf-8",
    )
    (target / "tickers_24hr.json").write_text(
        json.dumps(snapshot.raw_tickers, ensure_ascii=False),
        encoding="utf-8",
    )
    (target / "manifest.json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "fetched_at": snapshot.fetched_at,
                "contracts": len(snapshot.contracts),
                "tickers": len(snapshot.tickers),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return target


def load_latest_snapshot(
    directory: Path = DEFAULT_SNAPSHOT_DIR,
) -> UniverseSnapshot:
    """读取最近一次快照；没有快照时抛出 `UniverseError`。"""
    if not directory.exists():
        raise UniverseError(f"快照目录不存在：{directory}")
    candidates = sorted(path for path in directory.iterdir() if path.is_dir())
    if not candidates:
        raise UniverseError(f"快照目录为空：{directory}")
    target = candidates[-1]
    manifest_obj: object = json.loads(
        (target / "manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(manifest_obj, dict):
        raise UniverseError(f"manifest 不是对象：{target}")
    manifest = cast(dict[object, object], manifest_obj)
    fetched_at = manifest.get("fetched_at")
    if not isinstance(fetched_at, str):
        raise UniverseError(f"manifest 缺少 fetched_at：{target}")
    raw_info: object = json.loads(
        (target / "exchange_info.json").read_text(encoding="utf-8")
    )
    raw_tickers: object = json.loads(
        (target / "tickers_24hr.json").read_text(encoding="utf-8")
    )
    return UniverseSnapshot(
        fetched_at=fetched_at,
        contracts=parse_exchange_info(raw_info),
        tickers=parse_tickers(raw_tickers),
        raw_exchange_info=raw_info,
        raw_tickers=raw_tickers,
    )


def main(*, fetch: bool = True) -> None:
    if fetch:
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            snapshot = fetch_snapshot(client)
        directory = save_snapshot(snapshot)
        print(f"snapshot: {directory}")
    else:
        snapshot = load_latest_snapshot()
        print(f"snapshot: {snapshot.fetched_at}")
    now_ms = int(time.time() * 1000)
    coverage = scan_cache(
        tuple(contract.symbol for contract in snapshot.contracts)
    )
    census = build_census(snapshot, coverage, now_ms=now_ms)
    path = write_report(census)
    trading = sum(1 for row in census.rows if row.contract.is_trading)
    print(f"written: {path}")
    print(
        f"contracts {len(census.rows)} trading {trading} "
        f"cached {census.cached_symbols}"
    )
    for item in census.by_type:
        print(
            f"{item.underlying_type.value:<12} contracts={item.contracts:<4} "
            f"trading={item.trading:<4} cached={item.cached:<3} "
            f"vol_med={_money(item.median_quote_volume)} "
            f"age_med={item.median_age_days:.0f}d lt1y={item.lt_1y_share:.0%}"
        )


def _by_type(rows: Sequence[CensusRow]) -> tuple[TypeSummary, ...]:
    grouped: dict[UnderlyingType, list[CensusRow]] = {}
    for row in rows:
        grouped.setdefault(row.contract.underlying_type, []).append(row)
    summaries: list[TypeSummary] = []
    for underlying_type, group in grouped.items():
        trading = [row for row in group if row.contract.is_trading]
        ages = [
            row.age_days for row in trading if row.age_days is not None
        ]
        volumes = [
            row.ticker.quote_volume
            for row in trading
            if row.ticker is not None
        ]
        summaries.append(
            TypeSummary(
                underlying_type=underlying_type,
                contracts=len(group),
                trading=len(trading),
                unique_bases=len(
                    {row.contract.base_asset for row in trading}
                ),
                cached=sum(
                    1 for row in trading if row.coverage is not None
                ),
                median_quote_volume=_median(volumes),
                median_age_days=_median(ages),
                lt_1y_share=(
                    sum(1 for age in ages if age < 365.0) / len(ages)
                    if ages
                    else 0.0
                ),
            )
        )
    summaries.sort(
        key=lambda item: (-item.trading, item.underlying_type.value)
    )
    return tuple(summaries)


def _age_buckets(trading: Sequence[CensusRow]) -> dict[str, int]:
    buckets = {
        "<90d": 0,
        "90-365d": 0,
        "1-2y": 0,
        "2-5y": 0,
        ">5y": 0,
        "unknown": 0,
    }
    for row in trading:
        if row.age_days is None:
            buckets["unknown"] += 1
        elif row.age_days < 90.0:
            buckets["<90d"] += 1
        elif row.age_days < 365.0:
            buckets["90-365d"] += 1
        elif row.age_days < 730.0:
            buckets["1-2y"] += 1
        elif row.age_days < 1825.0:
            buckets["2-5y"] += 1
        else:
            buckets[">5y"] += 1
    return buckets


def _liquidity_buckets(trading: Sequence[CensusRow]) -> dict[str, int]:
    buckets = {"<1M": 0, "1-10M": 0, ">=10M": 0, "no_ticker": 0}
    for row in trading:
        if row.ticker is None:
            buckets["no_ticker"] += 1
        elif row.ticker.quote_volume < _LIQUID_FLOOR:
            buckets["<1M"] += 1
        elif row.ticker.quote_volume < 10 * _LIQUID_FLOOR:
            buckets["1-10M"] += 1
        else:
            buckets[">=10M"] += 1
    return buckets


def _uncached_liquid(trading: Sequence[CensusRow]) -> tuple[CensusRow, ...]:
    pairs = [
        (row, row.ticker.quote_volume)
        for row in trading
        if row.coverage is None
        and row.ticker is not None
        and row.ticker.quote_volume >= _LIQUID_FLOOR
    ]
    pairs.sort(key=lambda pair: pair[1], reverse=True)
    return tuple(row for row, _ in pairs[:_LIQUID_LIMIT])


def _cached_by_interval(rows: Sequence[CensusRow]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        if row.coverage is None:
            continue
        for interval in row.coverage.intervals:
            counts[interval] = counts.get(interval, 0) + 1
    return counts


def _count(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _median(values: Sequence[float]) -> float:
    return float(np.median(values)) if values else 0.0


def _money(value: float) -> str:
    if value >= 1_000_000_000.0:
        return f"${value / 1_000_000_000.0:.2f}B"
    if value >= 1_000_000.0:
        return f"${value / 1_000_000.0:.2f}M"
    if value >= 1_000.0:
        return f"${value / 1_000.0:.1f}K"
    return f"${value:.0f}"


def _stamp(fetched_at: str) -> str:
    try:
        moment = datetime.fromisoformat(fetched_at).astimezone(UTC)
    except ValueError:
        moment = datetime.now(UTC)
    return moment.strftime("%Y%m%dT%H%M%SZ")


if __name__ == "__main__":
    main(fetch="--offline" not in sys.argv)
