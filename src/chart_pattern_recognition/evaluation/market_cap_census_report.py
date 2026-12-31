"""低市值池子普查报告：把宇宙快照、本地 K 线 ATR、盘口与市值快照 join。

只输出事实：按流通市值分层给出币数、上市时长、24h 成交额、点差、ATR% 与
成本/R 分布。不选币、不生成信号、不进台账、不估计收益。

口径：`.memory/43-universe-census.md` 第十节
产物：`.data/trade-review/MARKET_CAP_CENSUS.md/.json`
数据源：最新 pool/universe 快照、`.data/klines/usdm/` 本地缓存、
`.data/market_cap/` UTC 日快照（`--offline` 不触网，只读已有缓存）。
"""

from __future__ import annotations

import json
import math
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.atr import atr_series
from ..core.instruments import Instrument, InstrumentError
from ..derivatives.universe import (
    BookTicker,
    ContractInfo,
    ContractType,
    Ticker24h,
    UnderlyingType,
    UniverseError,
    UniverseSnapshot,
)
from ..market.market_cap import (
    MarketCap,
    MarketCapSource,
    MarketCapStore,
    current_market_cap,
    utc_day_start,
)
from .pool_screen_report import load_pool_snapshot
from .universe_census_report import load_latest_snapshot

__all__ = [
    "ATR_INTERVALS",
    "ATR_PERIOD",
    "TAKER_FEE_BP",
    "AtrSnapshot",
    "CensusRow",
    "LayerSummary",
    "MarketCapCensus",
    "build_census",
    "cost_to_risk",
    "load_census_snapshot",
    "main",
    "market_cap_bucket",
    "render_markdown",
    "round_trip_cost_bp",
    "scan_atr",
    "write_report",
]

SCHEMA = "market-cap-census-v1"
DEFAULT_POOL_DIR = Path(".data/universe/pools")
DEFAULT_SNAPSHOT_DIR = Path(".data/universe/snapshots")
DEFAULT_KLINE_DIR = Path(".data/klines/usdm")
DEFAULT_MARKET_CAP_DIR = Path(".data/market_cap")
DEFAULT_OUTPUT_DIR = Path(".data/trade-review")
OUTPUT_STEM = "MARKET_CAP_CENSUS"
ATR_PERIOD = 14
ATR_INTERVALS: tuple[str, ...] = ("4h", "1h")
#: 单边 taker 手续费（0.05%，与项目默认回测口径一致）。
TAKER_FEE_BP = 5.0
_DAY_MS = 86_400_000
_UNKNOWN_CAPS_LIMIT = 20

_CAP_LAYERS: tuple[tuple[str, float | None], ...] = (
    ("< $50M", 50_000_000.0),
    ("$50–200M", 200_000_000.0),
    ("$200–500M", 500_000_000.0),
    ("$500M–1B", 1_000_000_000.0),
    ("≥ $1B", None),
)
_CAP_UNKNOWN = "unknown"
_CAP_LABELS: tuple[str, ...] = tuple(
    label for label, _ in _CAP_LAYERS
) + (_CAP_UNKNOWN,)
_COST_R_BUCKETS: tuple[tuple[str, float | None], ...] = (
    ("<0.05R", 0.05),
    ("0.05–0.10R", 0.10),
    ("0.10–0.15R", 0.15),
    ("≥0.15R", None),
)


@dataclass(frozen=True, slots=True)
class AtrSnapshot:
    """一个品种最新 ATR 占价格比例（百分数，5.0 = 5%）。"""

    interval: str
    bars: int
    atr_pct: float


@dataclass(frozen=True, slots=True)
class CensusRow:
    """一个 TRADING COIN USDT 永续的普查明细。"""

    contract: ContractInfo
    ticker: Ticker24h | None
    spread_bp: float | None
    age_days: float | None
    market_cap_usd: float | None
    circulating_supply: float | None
    market_cap_source: MarketCapSource | None
    atr_pct: float | None
    atr_interval: str | None
    atr_bars: int
    cost_bp: float | None
    cost_r: float | None
    cap_bucket: str


@dataclass(frozen=True, slots=True)
class LayerSummary:
    """一个市值层的汇总；无样本的统计量为 None。"""

    label: str
    count: int
    with_spread: int
    with_atr: int
    with_4h_atr: int
    median_age_days: float | None
    median_quote_volume: float | None
    median_spread_bp: float | None
    median_atr_pct: float | None
    median_cost_r: float | None
    cost_r_buckets: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class MarketCapCensus:
    """普查的完整产物；所有字段都是事实，不含收益与选币结论。"""

    fetched_at: str
    now_ms: int
    universe: int
    rows: tuple[CensusRow, ...]
    layers: tuple[LayerSummary, ...]
    cap_coverage: int
    unknown_caps: tuple[CensusRow, ...]
    unscannable: tuple[str, ...]
    atr_4h: int
    atr_1h: int
    spread_coverage: int


def round_trip_cost_bp(spread_bp: float) -> float:
    """往返成本下限（bp）：双边 taker 手续费 + 一次跨点差。"""
    if not math.isfinite(spread_bp) or spread_bp < 0.0:
        raise ValueError(f"spread_bp 必须是非负有限数：{spread_bp}")
    return 2.0 * TAKER_FEE_BP + spread_bp


def cost_to_risk(cost_bp: float, atr_pct: float) -> float:
    """成本/R：往返成本占 1 ATR 止损距离的比例（0.03 = 3% R）。"""
    if not math.isfinite(cost_bp) or cost_bp < 0.0:
        raise ValueError(f"cost_bp 必须是非负有限数：{cost_bp}")
    if not math.isfinite(atr_pct) or atr_pct <= 0.0:
        raise ValueError(f"atr_pct 必须是有限正数：{atr_pct}")
    return (cost_bp / 10_000.0) / (atr_pct / 100.0)


def market_cap_bucket(market_cap_usd: float | None) -> str:
    """市值分层标签；未知/非正/非有限值归入 `unknown`。"""
    if (
        market_cap_usd is None
        or not math.isfinite(market_cap_usd)
        or market_cap_usd <= 0.0
    ):
        return _CAP_UNKNOWN
    for label, edge in _CAP_LAYERS:
        if edge is None or market_cap_usd < edge:
            return label
    return _CAP_UNKNOWN


def _cost_r_bucket(value: float) -> str:
    for label, edge in _COST_R_BUCKETS:
        if edge is None or value < edge:
            return label
    return _COST_R_BUCKETS[-1][0]


# ---------------------------------------------------------------------------
# 本地 K 线 ATR
# ---------------------------------------------------------------------------


def scan_atr(
    symbols: Sequence[str],
    *,
    cache_dir: Path = DEFAULT_KLINE_DIR,
    intervals: Sequence[str] = ATR_INTERVALS,
    period: int = ATR_PERIOD,
) -> dict[str, AtrSnapshot]:
    """只读本地 parquet，按 `intervals` 顺序取第一个有效 ATR；不触网。"""
    result: dict[str, AtrSnapshot] = {}
    for symbol in symbols:
        for interval in intervals:
            path = cache_dir / f"{symbol}_{interval}.parquet"
            if not path.exists():
                continue
            snapshot = _atr_from_file(path, interval, period)
            if snapshot is not None:
                result[symbol] = snapshot
                break
    return result


def _atr_from_file(
    path: Path, interval: str, period: int
) -> AtrSnapshot | None:
    try:
        frame = pd.read_parquet(path, columns=["high", "low", "close"])
    except (OSError, ValueError, KeyError):
        return None
    if len(frame) <= period:
        return None
    try:
        atr = atr_series(
            frame["high"].to_numpy(dtype=np.float64),
            frame["low"].to_numpy(dtype=np.float64),
            frame["close"].to_numpy(dtype=np.float64),
            period,
        )
    except ValueError:
        return None
    last_atr = float(atr[-1])
    last_close = float(frame["close"].iloc[-1])
    if (
        not math.isfinite(last_atr)
        or last_atr <= 0.0
        or not math.isfinite(last_close)
        or last_close <= 0.0
    ):
        return None
    return AtrSnapshot(
        interval=interval,
        bars=len(frame),
        atr_pct=last_atr / last_close * 100.0,
    )


# ---------------------------------------------------------------------------
# 普查汇总
# ---------------------------------------------------------------------------


def _population_contracts(
    contracts: Sequence[ContractInfo],
) -> tuple[ContractInfo, ...]:
    return tuple(
        contract
        for contract in contracts
        if contract.is_trading
        and contract.underlying_type is UnderlyingType.COIN
        and contract.contract_type is ContractType.PERPETUAL
        and contract.quote_asset == "USDT"
    )


def build_census(
    contracts: Sequence[ContractInfo],
    tickers: Sequence[Ticker24h],
    quotes: Sequence[BookTicker],
    market_caps: Mapping[str, MarketCap],
    atr: Mapping[str, AtrSnapshot],
    *,
    now_ms: int,
    fetched_at: str,
) -> MarketCapCensus:
    """把快照/盘口/市值/ATR join 成普查；只统计可交易 COIN USDT 永续。"""
    population = _population_contracts(contracts)
    ticker_by_symbol = {ticker.symbol: ticker for ticker in tickers}
    quote_by_symbol = {quote.symbol: quote for quote in quotes}
    rows: list[CensusRow] = []
    for contract in population:
        symbol = contract.symbol
        ticker = ticker_by_symbol.get(symbol)
        quote = quote_by_symbol.get(symbol)
        spread = None if quote is None else quote.spread_bp
        cap = market_caps.get(symbol)
        snapshot = atr.get(symbol)
        market_cap_usd = None if cap is None else cap.market_cap_usd
        cost_bp = None if spread is None else round_trip_cost_bp(spread)
        cost_r = (
            None
            if cost_bp is None or snapshot is None
            else cost_to_risk(cost_bp, snapshot.atr_pct)
        )
        rows.append(
            CensusRow(
                contract=contract,
                ticker=ticker,
                spread_bp=spread,
                age_days=contract.age_days(now_ms),
                market_cap_usd=market_cap_usd,
                circulating_supply=(
                    None if cap is None else cap.circulating_supply
                ),
                market_cap_source=None if cap is None else cap.source,
                atr_pct=None if snapshot is None else snapshot.atr_pct,
                atr_interval=None if snapshot is None else snapshot.interval,
                atr_bars=0 if snapshot is None else snapshot.bars,
                cost_bp=cost_bp,
                cost_r=cost_r,
                cap_bucket=market_cap_bucket(market_cap_usd),
            )
        )
    unknown = [row for row in rows if row.cap_bucket == _CAP_UNKNOWN]
    unknown.sort(
        key=lambda row: -(
            row.ticker.quote_volume if row.ticker is not None else 0.0
        )
    )
    return MarketCapCensus(
        fetched_at=fetched_at,
        now_ms=now_ms,
        universe=len(rows),
        rows=tuple(rows),
        layers=_layer_summaries(rows),
        cap_coverage=sum(
            1 for row in rows if row.market_cap_usd is not None
        ),
        unknown_caps=tuple(unknown),
        unscannable=_unscannable(population),
        atr_4h=sum(1 for row in rows if row.atr_interval == "4h"),
        atr_1h=sum(1 for row in rows if row.atr_interval == "1h"),
        spread_coverage=sum(
            1 for row in rows if row.spread_bp is not None
        ),
    )


def _layer_summaries(rows: Sequence[CensusRow]) -> tuple[LayerSummary, ...]:
    summaries: list[LayerSummary] = []
    for label in _CAP_LABELS:
        group = [row for row in rows if row.cap_bucket == label]
        buckets = {bucket_label: 0 for bucket_label, _ in _COST_R_BUCKETS}
        for row in group:
            if row.cost_r is not None:
                buckets[_cost_r_bucket(row.cost_r)] += 1
        summaries.append(
            LayerSummary(
                label=label,
                count=len(group),
                with_spread=sum(
                    1 for row in group if row.spread_bp is not None
                ),
                with_atr=sum(
                    1 for row in group if row.atr_pct is not None
                ),
                with_4h_atr=sum(
                    1 for row in group if row.atr_interval == "4h"
                ),
                median_age_days=_median(
                    [
                        row.age_days
                        for row in group
                        if row.age_days is not None
                    ]
                ),
                median_quote_volume=_median(
                    [
                        row.ticker.quote_volume
                        for row in group
                        if row.ticker is not None
                    ]
                ),
                median_spread_bp=_median(
                    [
                        row.spread_bp
                        for row in group
                        if row.spread_bp is not None
                    ]
                ),
                median_atr_pct=_median(
                    [
                        row.atr_pct
                        for row in group
                        if row.atr_pct is not None
                    ]
                ),
                median_cost_r=_median(
                    [
                        row.cost_r
                        for row in group
                        if row.cost_r is not None
                    ]
                ),
                cost_r_buckets=buckets,
            )
        )
    return tuple(summaries)


def _unscannable(contracts: Sequence[ContractInfo]) -> tuple[str, ...]:
    blocked: list[str] = []
    for contract in contracts:
        try:
            Instrument.usdm(contract.symbol)
        except InstrumentError:
            blocked.append(contract.symbol)
    return tuple(blocked)


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return float(np.median(np.asarray(values, dtype=np.float64)))


# ---------------------------------------------------------------------------
# 渲染与落盘
# ---------------------------------------------------------------------------


def render_markdown(census: MarketCapCensus) -> str:
    coverage_pct = (
        census.cap_coverage / census.universe * 100.0
        if census.universe > 0
        else 0.0
    )
    lines = [
        "# 低市值池子普查（Binance USD-M 永续）",
        "",
        f"- 生成时间：{census.fetched_at}",
        f"- 口径：`.memory/43-universe-census.md` 第十节（`{SCHEMA}`）",
        (
            f"- 样本：TRADING / COIN / PERPETUAL / USDT 永续，"
            f"共 {census.universe} 个"
        ),
        (
            f"- 市值覆盖：{census.cap_coverage}/{census.universe}"
            f"（{coverage_pct:.1f}%）；缺失 "
            f"{census.universe - census.cap_coverage}"
        ),
        (
            f"- 点差覆盖：{census.spread_coverage}/{census.universe}；"
            f"ATR 覆盖：4h {census.atr_4h} / 1h {census.atr_1h}"
        ),
        "- **当前快照不是历史宇宙**：退市品种不可见，所有结论必须写成 `survivor-conditional`。",
        "- 市值取当日 UTC 快照（Binance CMC 流通量 × 隐含价格，CoinGecko 兜底）；",
        "  点差是单次盘口快照；ATR 来自本地缓存（4h 优先、缺失回退 1h）。",
        "",
        "## 一、市值分层概览",
        "",
        "| 市值层 | 币数 | 4h ATR 覆盖 | 上市天数中位 | 24h 成交额中位 | 点差中位 | ATR% 中位 | 成本/R 中位 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for layer in census.layers:
        lines.append(
            f"| {layer.label} | {layer.count} | {layer.with_4h_atr} | "
            f"{_fmt_int(layer.median_age_days)} | "
            f"{_fmt_money(layer.median_quote_volume)} | "
            f"{_fmt_float(layer.median_spread_bp, 2, 'bp')} | "
            f"{_fmt_float(layer.median_atr_pct, 2, '%')} | "
            f"{_fmt_float(layer.median_cost_r, 3, 'R')} |"
        )

    lines.extend(
        [
            "",
            "## 二、成本/R 分布",
            "",
            (
                f"- `cost_bp = 2 × {TAKER_FEE_BP:g}bp taker + spread_bp`"
                "（不含滑点与冲击，是成本下限）"
            ),
            "- `cost_r = (cost_bp / 10000) / (ATR% / 100)`：按 1 ATR 止损距离估算",
            "- 分档：<0.05R / 0.05–0.10R / 0.10–0.15R / ≥0.15R",
            "",
            "| 市值层 | <0.05R | 0.05–0.10R | 0.10–0.15R | ≥0.15R | 有值数 |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for layer in census.layers:
        buckets = layer.cost_r_buckets
        lines.append(
            f"| {layer.label} | {buckets.get('<0.05R', 0)} | "
            f"{buckets.get('0.05–0.10R', 0)} | "
            f"{buckets.get('0.10–0.15R', 0)} | "
            f"{buckets.get('≥0.15R', 0)} | {sum(buckets.values())} |"
        )

    lines.extend(
        [
            "",
            "## 三、市值缺失清单（按 24h 成交额前 20）",
            "",
        ]
    )
    if census.unknown_caps:
        lines.extend(
            [
                "| symbol | 上市天数 | 24h 成交额 | 点差 |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for row in census.unknown_caps[:_UNKNOWN_CAPS_LIMIT]:
            volume = (
                "—"
                if row.ticker is None
                else _fmt_money(row.ticker.quote_volume)
            )
            lines.append(
                f"| `{row.contract.symbol}` | {_fmt_int(row.age_days)} | "
                f"{volume} | {_fmt_float(row.spread_bp, 2, 'bp')} |"
            )
        if len(census.unknown_caps) > _UNKNOWN_CAPS_LIMIT:
            lines.append(
                f"\n> 仅列前 {_UNKNOWN_CAPS_LIMIT} 个，"
                f"共 {len(census.unknown_caps)} 个缺失。"
            )
    else:
        lines.append("无缺失。")

    if census.unscannable:
        blocked = "、".join(f"`{symbol}`" for symbol in census.unscannable)
        lines.extend(
            [
                "",
                (
                    f"> {len(census.unscannable)} 个 symbol 无法被 `Instrument` "
                    f"解析（非 ASCII 或长度不符）：{blocked}。"
                ),
            ]
        )

    lines.extend(
        [
            "",
            "## 四、读法",
            "",
            "- 本报告只报事实：不选币、不生成信号、不估计收益、不进台账。",
            "- 分层阈值 $50M / $200M / $500M / $1B 是描述口径；若用于策略池必须预注册冻结，不得看到结果后回头调阈值。",
            "- 市值、成交额与点差都是当前快照，不能回填历史 as-of 筛选；历史低市值回测需等待每日快照积累。",
            "- `cost_r` 只衡量点差 + 手续费相对 1 ATR 止损的下限；滑点、冲击成本与资金费未计入，低市值实际成本更高。",
            "- 0.15R 仅为参考阈值（项目已有经验：高成本/R 事件期望为负），不构成交易规则。",
            "- 未知市值单列一层，不并入任何档位，不得把 `unknown` 当低市值。",
            "- ATR 来自本地缓存：优先 4h，缺失回退 1h；无缓存品种 ATR 为空。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_report(
    census: MarketCapCensus, directory: Path = DEFAULT_OUTPUT_DIR
) -> Path:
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
                "universe": census.universe,
                "summary": {
                    "cap_coverage": census.cap_coverage,
                    "unknown_caps": len(census.unknown_caps),
                    "spread_coverage": census.spread_coverage,
                    "atr_4h": census.atr_4h,
                    "atr_1h": census.atr_1h,
                    "unscannable": list(census.unscannable),
                },
                "layers": [
                    {
                        "label": layer.label,
                        "count": layer.count,
                        "with_spread": layer.with_spread,
                        "with_atr": layer.with_atr,
                        "with_4h_atr": layer.with_4h_atr,
                        "median_age_days": layer.median_age_days,
                        "median_quote_volume": layer.median_quote_volume,
                        "median_spread_bp": layer.median_spread_bp,
                        "median_atr_pct": layer.median_atr_pct,
                        "median_cost_r": layer.median_cost_r,
                        "cost_r_buckets": dict(layer.cost_r_buckets),
                    }
                    for layer in census.layers
                ],
                "rows": [
                    {
                        "symbol": row.contract.symbol,
                        "base_asset": row.contract.base_asset,
                        "age_days": row.age_days,
                        "quote_volume": (
                            None
                            if row.ticker is None
                            else row.ticker.quote_volume
                        ),
                        "spread_bp": row.spread_bp,
                        "market_cap_usd": row.market_cap_usd,
                        "circulating_supply": row.circulating_supply,
                        "market_cap_source": (
                            None
                            if row.market_cap_source is None
                            else row.market_cap_source.value
                        ),
                        "cap_bucket": row.cap_bucket,
                        "atr_pct": row.atr_pct,
                        "atr_interval": row.atr_interval,
                        "atr_bars": row.atr_bars,
                        "cost_bp": row.cost_bp,
                        "cost_r": row.cost_r,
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


def _fmt_int(value: float | None) -> str:
    return "—" if value is None else f"{value:.0f}"


def _fmt_float(
    value: float | None, digits: int, suffix: str = ""
) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{suffix}"


def _fmt_money(value: float | None) -> str:
    if value is None:
        return "—"
    if value >= 1_000_000_000.0:
        return f"${value / 1_000_000_000.0:.2f}B"
    if value >= 1_000_000.0:
        return f"${value / 1_000_000.0:.2f}M"
    if value >= 1_000.0:
        return f"${value / 1_000.0:.1f}K"
    return f"${value:.0f}"


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def load_census_snapshot(
    pool_dir: Path = DEFAULT_POOL_DIR,
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
) -> tuple[UniverseSnapshot, tuple[BookTicker, ...]]:
    """优先读带盘口的最新池子快照；缺失时回退宇宙快照（无点差）。"""
    try:
        return load_pool_snapshot(pool_dir)
    except UniverseError:
        return load_latest_snapshot(snapshot_dir), ()


def main(
    *,
    fetch_market_cap: bool = True,
    delay_s: float = 0.15,
    pool_dir: Path = DEFAULT_POOL_DIR,
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
    kline_dir: Path = DEFAULT_KLINE_DIR,
    market_cap_dir: Path = DEFAULT_MARKET_CAP_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    now_ms: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Path:
    """生成低市值池子普查；`fetch_market_cap=False` 时完全离线。"""
    snapshot, quotes = load_census_snapshot(pool_dir, snapshot_dir)
    now = int(time.time() * 1000) if now_ms is None else now_ms
    population = _population_contracts(snapshot.contracts)
    store = MarketCapStore(market_cap_dir)
    day = utc_day_start(now // 1000)
    caps: dict[str, MarketCap] = {}
    missing: list[str] = []
    for contract in population:
        stored = store.snapshot_for_day(contract.symbol, day)
        if stored is not None:
            caps[contract.symbol] = stored
        else:
            missing.append(contract.symbol)

    if fetch_market_cap and missing:
        total = len(missing)
        for index, symbol in enumerate(missing):
            if index > 0 and delay_s > 0.0:
                sleep(delay_s)
            cap = current_market_cap(symbol, now=now // 1000)
            if cap is not None:
                caps[symbol] = cap
            if (index + 1) % 50 == 0:
                print(f"market cap {index + 1}/{total}")

    atr = scan_atr(
        tuple(contract.symbol for contract in population),
        cache_dir=kline_dir,
    )
    census = build_census(
        snapshot.contracts,
        snapshot.tickers,
        quotes,
        caps,
        atr,
        now_ms=now,
        fetched_at=snapshot.fetched_at,
    )
    path = write_report(census, output_dir)
    print(f"written: {path}")
    print(
        f"universe {census.universe} cap_coverage {census.cap_coverage} "
        f"unknown {len(census.unknown_caps)} atr_4h {census.atr_4h} "
        f"atr_1h {census.atr_1h} spread {census.spread_coverage}"
    )
    for layer in census.layers:
        print(
            f"{layer.label:<12} n={layer.count:<4} "
            f"vol_med={_fmt_money(layer.median_quote_volume):<10} "
            f"spread_med={_fmt_float(layer.median_spread_bp, 2, 'bp'):<10} "
            f"atr_med={_fmt_float(layer.median_atr_pct, 2, '%'):<8} "
            f"cost_r_med={_fmt_float(layer.median_cost_r, 3, 'R')}"
        )
    return path


if __name__ == "__main__":
    main(fetch_market_cap="--offline" not in sys.argv)
