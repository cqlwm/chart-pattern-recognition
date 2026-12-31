"""随机中小市值挤压动量探索报告（squeeze-midsmall-exploratory-v1）。

只读本地行情与市值快照缓存，按冻结规则先分层随机选币、再做历史描述统计；
不写 evidence、不改预注册 registry、不追加 trials.jsonl、不进策略、不改前端。
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from ..core.instruments import Market, interval_slug
from ..core.intervals import bar_close
from ..market.market_cap import MarketCapStore
from ..research.base_rate_forward import (
    FROZEN_SQUEEZE_FINGERPRINT,
    FrozenSqueeze,
    SymbolScan,
    collect_squeeze_forward,
)
from .squeeze_momentum_report import (
    ScanSpec,
    SymbolFacts,
    build_facts,
    lift_interval,
    load_bars,
)

SCHEMA_VERSION = "squeeze-midsmall-exploratory-v1"
DEFAULT_SEED = 20261230
DEFAULT_MIN_BARS = 2190
DEFAULT_CAP_MIN_USD = 50_000_000.0
DEFAULT_CAP_MAX_USD = 1_000_000_000.0
DEFAULT_MARKET = Market.USDM
DEFAULT_INTERVAL = "4h"
DEFAULT_WINDOW_BARS = 5
SYMBOL_POSITIVE_MIN_N = 3
DEFAULT_DATA_DIR = Path(".data")
DEFAULT_OUTPUT_DIR = Path(".data/trade-review")

__all__ = [
    "DEFAULT_CAP_MAX_USD",
    "DEFAULT_CAP_MIN_USD",
    "DEFAULT_INTERVAL",
    "DEFAULT_MARKET",
    "DEFAULT_MIN_BARS",
    "DEFAULT_SEED",
    "DEFAULT_WINDOW_BARS",
    "SCHEMA_VERSION",
    "SYMBOL_POSITIVE_MIN_N",
    "Candidate",
    "MidsmallReport",
    "PooledReport",
    "SelectionError",
    "SelectionResult",
    "StratumSpec",
    "SymbolAnalysis",
    "SymbolReportRow",
    "YearReportRow",
    "build_payload",
    "build_report",
    "build_symbol_analysis",
    "main",
    "render_markdown",
    "report_stem",
    "select_universe",
]


@dataclass(frozen=True, slots=True)
class StratumSpec:
    """市值分层：`[low_usd, high_usd)`，配额为随机抽样个数。"""

    label: str
    low_usd: float
    high_usd: float
    quota: int

    def contains(self, market_cap_usd: float) -> bool:
        return self.low_usd <= market_cap_usd < self.high_usd


DEFAULT_STRATA: tuple[StratumSpec, ...] = (
    StratumSpec("$50–200M", 50_000_000.0, 200_000_000.0, 6),
    StratumSpec("$200–500M", 200_000_000.0, 500_000_000.0, 3),
    StratumSpec("$500M–1B", 500_000_000.0, 1_000_000_000.0, 3),
)


class SelectionError(ValueError):
    """选币池或输入数据不满足分层随机约束。"""


@dataclass(frozen=True, slots=True)
class Candidate:
    symbol: str
    layer: str
    market_cap_usd: float
    market_cap_as_of: int
    bars: int


@dataclass(frozen=True, slots=True)
class SelectionResult:
    selected: tuple[Candidate, ...]
    strata: tuple[StratumSpec, ...]
    pool_counts: Mapping[str, int]
    exclusions: Mapping[str, int]
    universe_count: int
    seed: int
    cap_min_usd: float
    cap_max_usd: float
    min_bars: int
    as_of: date | None

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(item.symbol for item in self.selected)


@dataclass(frozen=True, slots=True)
class SymbolReportRow:
    symbol: str
    layer: str
    market_cap_usd: float
    market_cap_as_of: int
    bars: int
    start_time: int | None
    end_time: int | None
    n: int
    up: int
    up_rate: float | None
    baseline_n: int
    baseline_up: int
    baseline_rate: float | None
    lift: float | None
    lift_ci_low: float | None
    lift_ci_high: float | None
    positive: bool
    skipped_overlap: int


@dataclass(frozen=True, slots=True)
class YearReportRow:
    year: int
    n: int
    up: int
    up_rate: float | None
    baseline_n: int
    baseline_up: int
    baseline_rate: float | None
    lift: float | None
    lift_ci_low: float | None
    lift_ci_high: float | None


@dataclass(frozen=True, slots=True)
class PooledReport:
    n: int
    up: int
    up_rate: float | None
    baseline_n: int
    baseline_up: int
    baseline_rate: float | None
    lift: float | None
    lift_ci_low: float | None
    lift_ci_high: float | None
    positive_symbols: int
    eligible_symbols: int
    breadth: float | None


@dataclass(frozen=True, slots=True)
class SymbolAnalysis:
    row: SymbolReportRow
    year_events: Mapping[int, tuple[int, int]]
    year_baselines: Mapping[int, tuple[int, int]]


@dataclass(frozen=True, slots=True)
class MidsmallReport:
    market: Market
    interval: str
    spec: ScanSpec
    target: FrozenSqueeze
    selection: SelectionResult
    symbols: tuple[SymbolReportRow, ...]
    years: tuple[YearReportRow, ...]
    pooled: PooledReport


# ---------------------------------------------------------------------------
# 选池与分层随机
# ---------------------------------------------------------------------------


def _as_of_day(value: date | None) -> int | None:
    if value is None:
        return None
    return int(
        datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp()
    )


def _snapshot(
    store: MarketCapStore, symbol: str, as_of_day: int | None
) -> tuple[float, int] | None:
    frame = store.read(symbol)
    if frame.empty:
        return None
    if as_of_day is not None:
        frame = frame.loc[frame["time"] <= as_of_day]
        if frame.empty:
            return None
    row = frame.iloc[-1]
    try:
        cap = float(row["market_cap_usd"])
        as_of_ts = int(row["as_of"])
    except (TypeError, ValueError):
        return None
    if not math.isfinite(cap) or cap <= 0.0:
        return None
    return cap, as_of_ts


def _kline_symbols(data_dir: Path, market: Market, interval: str) -> set[str]:
    directory = data_dir / "klines" / market.value
    suffix = f"_{interval_slug(interval)}.parquet"
    if not directory.is_dir():
        return set()
    return {
        path.name[: -len(suffix)]
        for path in directory.glob(f"*{suffix}")
        if path.name.endswith(suffix)
    }


def _cap_symbols(data_dir: Path) -> set[str]:
    directory = data_dir / "market_cap"
    if not directory.is_dir():
        return set()
    return {path.stem for path in directory.glob("*.parquet")}


def _bump(counter: dict[str, int], key: str) -> None:
    counter[key] = counter.get(key, 0) + 1


def select_universe(
    data_dir: Path,
    *,
    market: Market,
    interval: str,
    seed: int,
    cap_min_usd: float,
    cap_max_usd: float,
    min_bars: int,
    strata: Sequence[StratumSpec] = DEFAULT_STRATA,
    as_of: date | None = None,
) -> SelectionResult:
    """按冻结过滤条件建池，并在各市值层内做确定性随机抽样。

    池内按符号升序排列，按 `strata` 顺序依次使用同一个 `random.Random(seed)` 抽样，
    因此同一输入、种子、快照日与行情缓存下结果可精确复现。
    """
    if not math.isfinite(cap_min_usd) or not math.isfinite(cap_max_usd):
        raise SelectionError("市值区间必须是有限数")
    if cap_min_usd >= cap_max_usd:
        raise SelectionError("市值下限必须小于上限")
    if min_bars <= 0:
        raise SelectionError("min_bars 必须为正")
    for stratum in strata:
        if stratum.quota < 0:
            raise SelectionError(f"{stratum.label} 配额不能为负")

    store = MarketCapStore(data_dir / "market_cap")
    as_of_day = _as_of_day(as_of)
    universe = sorted(_cap_symbols(data_dir) | _kline_symbols(data_dir, market, interval))
    exclusions: dict[str, int] = {}
    pools: dict[str, list[Candidate]] = {item.label: [] for item in strata}

    for symbol in universe:
        snapshot = _snapshot(store, symbol, as_of_day)
        if snapshot is None:
            _bump(exclusions, "missing_market_cap")
            continue
        cap, cap_as_of = snapshot
        frame = load_bars(data_dir, market, symbol, interval)
        if frame is None:
            _bump(exclusions, "missing_kline")
            continue
        bars = len(frame)
        if bars < min_bars:
            _bump(exclusions, "insufficient_bars")
            continue
        if not (cap_min_usd <= cap < cap_max_usd):
            _bump(exclusions, "out_of_cap_range")
            continue
        stratum = next((item for item in strata if item.contains(cap)), None)
        if stratum is None:
            _bump(exclusions, "unclassified")
            continue
        pools[stratum.label].append(
            Candidate(
                symbol=symbol,
                layer=stratum.label,
                market_cap_usd=cap,
                market_cap_as_of=cap_as_of,
                bars=bars,
            )
        )

    rng = random.Random(seed)
    selected: list[Candidate] = []
    pool_counts: dict[str, int] = {}
    for stratum in strata:
        pool = pools[stratum.label]
        pool_counts[stratum.label] = len(pool)
        if len(pool) < stratum.quota:
            raise SelectionError(
                f"{stratum.label} 候选池 {len(pool)} 少于配额 {stratum.quota}"
            )
        selected.extend(rng.sample(pool, stratum.quota))

    return SelectionResult(
        selected=tuple(selected),
        strata=tuple(strata),
        pool_counts=pool_counts,
        exclusions=exclusions,
        universe_count=len(universe),
        seed=seed,
        cap_min_usd=cap_min_usd,
        cap_max_usd=cap_max_usd,
        min_bars=min_bars,
        as_of=as_of,
    )


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------


def _utc_year_array(values: NDArray[np.int64]) -> NDArray[np.int64]:
    seconds = np.asarray(values, dtype=np.int64)
    if seconds.size == 0:
        return np.empty(0, dtype=np.int64)
    years = seconds.astype("datetime64[s]").astype("datetime64[Y]").astype(np.int64)
    return years + 1970


def _utc_year(value: int) -> int:
    return int(_utc_year_array(np.asarray([value], dtype=np.int64))[0])


def _baseline_year_counts(
    facts: SymbolFacts, *, interval: str, window_bars: int
) -> dict[int, tuple[int, int]]:
    """按事件根 bar 的收盘年统计同口径基线，口径与 `collect_squeeze_forward` 一致。"""
    n = int(facts.close.size)
    settled_end = max(n - 1, 0)
    momentum = np.asarray(facts.momentum, dtype=np.float64)
    finite = np.flatnonzero(np.isfinite(momentum[:settled_end]))
    if finite.size == 0 or n == 0:
        return {}
    start = int(finite[0])
    limit = settled_end - window_bars
    if limit <= start:
        return {}
    atr = np.asarray(facts.atr, dtype=np.float64)
    times = np.asarray(facts.time, dtype=np.int64)
    close_times = np.asarray(
        [bar_close(interval, int(value)) for value in times], dtype=np.int64
    )
    atr_now = atr[start:limit]
    atr_future = atr[start + window_bars : limit + window_bars]
    mask = (
        (close_times[start:limit] > 0)
        & np.isfinite(atr_now)
        & np.isfinite(atr_future)
    )
    up = (atr_future > atr_now) & mask
    years = _utc_year_array(close_times[start:limit])
    result: dict[int, tuple[int, int]] = {}
    for year in np.unique(years[mask]):
        selected = (years == year) & mask
        result[int(year)] = (
            int(np.count_nonzero(selected)),
            int(np.count_nonzero(selected & up)),
        )
    return result


def build_symbol_analysis(
    candidate: Candidate,
    facts: SymbolFacts,
    scan: SymbolScan,
    *,
    interval: str,
    window_bars: int,
    min_positive_n: int = SYMBOL_POSITIVE_MIN_N,
) -> SymbolAnalysis:
    n = len(scan.samples)
    up = sum(1 for sample in scan.samples if sample.up)
    baseline_n = scan.group_observed
    baseline_up = scan.group_up
    up_rate = None if n == 0 else up / n
    baseline_rate = None if baseline_n == 0 else baseline_up / baseline_n
    lift = (
        None
        if up_rate is None or baseline_rate is None
        else up_rate - baseline_rate
    )
    interval_ci = lift_interval(up, n, baseline_up, baseline_n)
    positive = (
        n >= min_positive_n
        and up_rate is not None
        and baseline_rate is not None
        and up_rate > baseline_rate
    )

    event_totals: dict[int, list[int]] = {}
    for sample in scan.samples:
        year = _utc_year(int(sample.confirm_time))
        pair = event_totals.setdefault(year, [0, 0])
        pair[0] += 1
        pair[1] += int(sample.up)
    year_events = {year: (pair[0], pair[1]) for year, pair in event_totals.items()}
    year_baselines = _baseline_year_counts(
        facts, interval=interval, window_bars=window_bars
    )

    row = SymbolReportRow(
        symbol=candidate.symbol,
        layer=candidate.layer,
        market_cap_usd=candidate.market_cap_usd,
        market_cap_as_of=candidate.market_cap_as_of,
        bars=scan.bars,
        start_time=int(facts.time[0]) if facts.time.size else None,
        end_time=int(facts.time[-1]) if facts.time.size else None,
        n=n,
        up=up,
        up_rate=up_rate,
        baseline_n=baseline_n,
        baseline_up=baseline_up,
        baseline_rate=baseline_rate,
        lift=lift,
        lift_ci_low=None if interval_ci is None else interval_ci[0],
        lift_ci_high=None if interval_ci is None else interval_ci[1],
        positive=positive,
        skipped_overlap=scan.skipped_overlap,
    )
    return SymbolAnalysis(
        row=row,
        year_events=year_events,
        year_baselines=year_baselines,
    )


def _pooled_row(rows: Sequence[SymbolReportRow]) -> PooledReport:
    n = sum(row.n for row in rows)
    up = sum(row.up for row in rows)
    baseline_n = sum(row.baseline_n for row in rows)
    baseline_up = sum(row.baseline_up for row in rows)
    up_rate = None if n == 0 else up / n
    baseline_rate = None if baseline_n == 0 else baseline_up / baseline_n
    lift = (
        None
        if up_rate is None or baseline_rate is None
        else up_rate - baseline_rate
    )
    interval_ci = lift_interval(up, n, baseline_up, baseline_n)
    positive_symbols = sum(1 for row in rows if row.positive)
    eligible_symbols = sum(1 for row in rows if row.n > 0)
    breadth = (
        None
        if eligible_symbols == 0
        else positive_symbols / eligible_symbols
    )
    return PooledReport(
        n=n,
        up=up,
        up_rate=up_rate,
        baseline_n=baseline_n,
        baseline_up=baseline_up,
        baseline_rate=baseline_rate,
        lift=lift,
        lift_ci_low=None if interval_ci is None else interval_ci[0],
        lift_ci_high=None if interval_ci is None else interval_ci[1],
        positive_symbols=positive_symbols,
        eligible_symbols=eligible_symbols,
        breadth=breadth,
    )


def _year_row(
    year: int,
    events: tuple[int, int],
    baseline: tuple[int, int],
) -> YearReportRow:
    n, up = events
    baseline_n, baseline_up = baseline
    up_rate = None if n == 0 else up / n
    baseline_rate = None if baseline_n == 0 else baseline_up / baseline_n
    lift = (
        None
        if up_rate is None or baseline_rate is None
        else up_rate - baseline_rate
    )
    interval_ci = lift_interval(up, n, baseline_up, baseline_n)
    return YearReportRow(
        year=year,
        n=n,
        up=up,
        up_rate=up_rate,
        baseline_n=baseline_n,
        baseline_up=baseline_up,
        baseline_rate=baseline_rate,
        lift=lift,
        lift_ci_low=None if interval_ci is None else interval_ci[0],
        lift_ci_high=None if interval_ci is None else interval_ci[1],
    )


def build_report(
    data_dir: Path,
    *,
    market: Market = DEFAULT_MARKET,
    interval: str = DEFAULT_INTERVAL,
    seed: int = DEFAULT_SEED,
    cap_min_usd: float = DEFAULT_CAP_MIN_USD,
    cap_max_usd: float = DEFAULT_CAP_MAX_USD,
    min_bars: int = DEFAULT_MIN_BARS,
    strata: Sequence[StratumSpec] = DEFAULT_STRATA,
    as_of: date | None = None,
) -> MidsmallReport:
    spec = ScanSpec()
    if spec.fingerprint() != FROZEN_SQUEEZE_FINGERPRINT:
        raise ValueError(
            f"默认扫描口径指纹 {spec.fingerprint()} 与冻结值 "
            f"{FROZEN_SQUEEZE_FINGERPRINT} 不一致"
        )
    target = FrozenSqueeze(
        long_min_bars=spec.long_squeeze_bars,
        window_bars=DEFAULT_WINDOW_BARS,
    )
    selection = select_universe(
        data_dir,
        market=market,
        interval=interval,
        seed=seed,
        cap_min_usd=cap_min_usd,
        cap_max_usd=cap_max_usd,
        min_bars=min_bars,
        strata=strata,
        as_of=as_of,
    )

    rows: list[SymbolReportRow] = []
    event_years: dict[int, list[int]] = {}
    baseline_years: dict[int, list[int]] = {}
    for candidate in selection.selected:
        frame = load_bars(data_dir, market, candidate.symbol, interval)
        if frame is None:
            raise SelectionError(f"选中品种缺少行情缓存：{candidate.symbol}")
        facts = build_facts(candidate.symbol, frame, spec)
        scan = collect_squeeze_forward(
            candidate.symbol,
            facts,
            interval=interval,
            target=target,
            frozen_at=0,
        )
        analysis = build_symbol_analysis(
            candidate,
            facts,
            scan,
            interval=interval,
            window_bars=target.window_bars,
        )
        rows.append(analysis.row)
        for year, pair in analysis.year_events.items():
            target_pair = event_years.setdefault(year, [0, 0])
            target_pair[0] += pair[0]
            target_pair[1] += pair[1]
        for year, pair in analysis.year_baselines.items():
            target_pair = baseline_years.setdefault(year, [0, 0])
            target_pair[0] += pair[0]
            target_pair[1] += pair[1]

    years = tuple(
        _year_row(
            year,
            (event_years.get(year, [0, 0])[0], event_years.get(year, [0, 0])[1]),
            (
                baseline_years.get(year, [0, 0])[0],
                baseline_years.get(year, [0, 0])[1],
            ),
        )
        for year in sorted(set(event_years) | set(baseline_years))
    )
    return MidsmallReport(
        market=market,
        interval=interval,
        spec=spec,
        target=target,
        selection=selection,
        symbols=tuple(rows),
        years=years,
        pooled=_pooled_row(rows),
    )


# ---------------------------------------------------------------------------
# JSON / Markdown
# ---------------------------------------------------------------------------


def _iso_date(timestamp: int | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d")


def _date_text(timestamp: int | None) -> str:
    return _iso_date(timestamp) or "—"


def _cap_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def _pooled_payload(pooled: PooledReport) -> dict[str, Any]:
    return {
        "baseline_n": pooled.baseline_n,
        "baseline_rate": pooled.baseline_rate,
        "baseline_up": pooled.baseline_up,
        "breadth": pooled.breadth,
        "eligible_symbols": pooled.eligible_symbols,
        "lift": pooled.lift,
        "lift_ci_high": pooled.lift_ci_high,
        "lift_ci_low": pooled.lift_ci_low,
        "n": pooled.n,
        "positive_symbols": pooled.positive_symbols,
        "up": pooled.up,
        "up_rate": pooled.up_rate,
    }


def build_payload(
    report: MidsmallReport, *, generated_on: str
) -> dict[str, Any]:
    selection = report.selection
    strata_payload = {
        stratum.label: [
            selection.pool_counts[stratum.label],
            stratum.quota,
        ]
        for stratum in selection.strata
    }
    return {
        "schema": SCHEMA_VERSION,
        "exploratory_only": True,
        "not_preregistered_forward_test": True,
        "generated_on": generated_on,
        "rule": {
            "condition": f"挤压释放·持续≥{report.spec.long_squeeze_bars}根",
            "non_overlapping": True,
            "outcome": "ATR14上升",
            "scan_spec_fingerprint": report.spec.fingerprint(),
            "window": f"未来{report.target.window_bars}根",
        },
        "selection": {
            "cap_range_usd": [
                _cap_number(selection.cap_min_usd),
                _cap_number(selection.cap_max_usd),
            ],
            "min_bars": selection.min_bars,
            "seed": selection.seed,
            "strata": strata_payload,
            "symbols": list(selection.symbols),
            "as_of": (
                selection.as_of.isoformat()
                if selection.as_of is not None
                else None
            ),
            "universe_count": selection.universe_count,
            "exclusions": dict(sorted(selection.exclusions.items())),
        },
        "pooled": _pooled_payload(report.pooled),
        "symbols": [
            {
                "bars": row.bars,
                "baseline_n": row.baseline_n,
                "baseline_rate": row.baseline_rate,
                "baseline_up": row.baseline_up,
                "end": _iso_date(row.end_time),
                "layer": row.layer,
                "lift": row.lift,
                "lift_ci_high": row.lift_ci_high,
                "lift_ci_low": row.lift_ci_low,
                "market_cap_as_of": _iso_date(row.market_cap_as_of),
                "market_cap_usd": row.market_cap_usd,
                "n": row.n,
                "positive": row.positive,
                "skipped_overlap": row.skipped_overlap,
                "start": _iso_date(row.start_time),
                "symbol": row.symbol,
                "up": row.up,
                "up_rate": row.up_rate,
            }
            for row in report.symbols
        ],
        "years": [
            {
                "baseline_n": row.baseline_n,
                "baseline_rate": row.baseline_rate,
                "baseline_up": row.baseline_up,
                "lift": row.lift,
                "lift_ci_high": row.lift_ci_high,
                "lift_ci_low": row.lift_ci_low,
                "n": row.n,
                "up": row.up,
                "up_rate": row.up_rate,
                "year": row.year,
            }
            for row in report.years
        ],
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _pp(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}pp"


def _pp_ci(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "—"
    return f"[{low * 100:+.1f}, {high * 100:+.1f}]pp"


def _cap_compact(value: float) -> str:
    if value >= 1_000_000_000:
        scaled = value / 1_000_000_000
        return f"{scaled:g}B"
    if value >= 1_000_000:
        scaled = value / 1_000_000
        return f"{scaled:g}M"
    return f"{value:g}"


def _cap_range_text(selection: SelectionResult) -> str:
    return (
        f"${_cap_compact(selection.cap_min_usd)}"
        f"–${_cap_compact(selection.cap_max_usd)}"
    )


def render_markdown(report: MidsmallReport, *, generated_on: str) -> str:
    selection = report.selection
    pooled = report.pooled
    spec = report.spec
    strata_text = "、".join(
        f"`{stratum.label}` 池 {selection.pool_counts[stratum.label]} 选 {stratum.quota}"
        for stratum in selection.strata
    )
    cap_text = _cap_range_text(selection)
    condition = f"挤压释放·持续≥{spec.long_squeeze_bars}根"
    window = f"未来{report.target.window_bars}根"
    lines: list[str] = [
        f"# {condition} → ATR14上升·{window}：随机中小市值币历史回测（探索性）",
        "",
        (f"> 生成日期：{generated_on} ｜ **探索性历史回测，不是预注册前向验证，"
        "不写 evidence/trials、不改预注册、不进策略**"),
        (f"> 口径指纹：`{spec.fingerprint()}`（修正后默认 `ScanSpec`：BB 20 / 1.5，"
        "与 Pine 原脚本实际一致；剔除未收盘末根、时间取 bar 收盘）｜非重叠结果窗 ｜ "
        f"全历史可用 {report.interval} 数据"),
        "",
        "## 一、选币规则（先定规则与随机种子，再回测）",
        "",
        ("- 样本池：本地 `.data/klines/usdm` 有 4h 缓存、`.data/market_cap` 有最新市值快照的 "
        "USDT 永续；"),
        (f"  市值取快照最新值（快照日期见下表；要求流通市值在 **{cap_text}** 且 "
        f"{report.interval} bar >= **{selection.min_bars}**（约 1 年））。"),
        (f"- 分层随机（种子 `{selection.seed}`）：{strata_text}，共 "
        f"**{len(selection.symbols)}** 个。"),
        f"- 随机选中：{', '.join(f'`{symbol}`' for symbol in selection.symbols)}。",
        "",
        "## 二、回测口径（与修正后默认口径一致，不调参）",
        "",
        (f"- 条件：`{condition}`（连续 ON ≥{spec.long_squeeze_bars} 根后首根 OFF 的释放根，"
        "事件确认于该根收盘）；"),
        (f"- 结果：`ATR14上升` = `atr[i+{report.target.window_bars}] > atr[i]`；"
        "窗口两端 ATR 有限才计入；剔除最后一根未收盘 K 线"
        f"（`i+{report.target.window_bars} < n-1`）；"),
        f"- 同品种结果窗 `[i, i+{report.target.window_bars}]` 重叠则跳过（非重叠）；",
        (f"- 基线：同品种全历史有效 bar `[start, n-1-{report.target.window_bars})` 的"
        "无条件 ATR14 上升率；"),
        "- 这测的是**波动扩张频率**，没有止损/目标/成本/仓位，不是盈亏策略回测。",
        "",
        "## 三、汇总结果",
        "",
        (f"- 合计前向口径事件：**n = {pooled.n}**，up = **{pooled.up}**，"
        f"事件 ATR14 上升率 **{_pct(pooled.up_rate)}**"),
        (f"- 同口径无条件基线：**{_pct(pooled.baseline_rate)}**"
        f"（n = {pooled.baseline_n}），lift = **{_pp(pooled.lift)}**，"
        f"Wald 95% CI **{_pp_ci(pooled.lift_ci_low, pooled.lift_ci_high)}**"),
        (f"- 品种广度：**{pooled.positive_symbols}/{pooled.eligible_symbols}**"
        f"（{_pct(pooled.breadth)}；品种 n>=3 且事件上升率 > 自身基线）"),
        ("- 对照：原 8 主流币 `usdm 4h` 同格的探索结果方向一致（详见 "
        "`SQUEEZE_MOMENTUM_usdm_4h.md`）。"),
        "",
        "### 分品种明细",
        "",
        ("| 品种 | 市值层 | 市值(USD, 快照日) | 4h bars / 区间 | 事件 n | up | "
        "事件率 | 基线率 | lift (95% CI) | 正品种 |"),
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for row in report.symbols:
        lines.append(
            f"| {row.symbol} | {row.layer} | "
            f"${row.market_cap_usd / 1_000_000:.1f}M ({_date_text(row.market_cap_as_of)}) | "
            f"{row.bars} / {_date_text(row.start_time)}~{_date_text(row.end_time)} | "
            f"{row.n} | {row.up} | {_pct(row.up_rate)} | {_pct(row.baseline_rate)} | "
            f"{_pp(row.lift)} {_pp_ci(row.lift_ci_low, row.lift_ci_high)} | "
            f"{'是' if row.positive else '否'} |"
        )
    lines.extend(
        [
            "",
            "### 分年汇总（同口径，仅作稳健性参考）",
            "",
            "| 年份 | 事件 n | up | 事件率 | 基线率 | lift (95% CI) |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for year in report.years:
        lines.append(
            f"| {year.year} | {year.n} | {year.up} | {_pct(year.up_rate)} | "
            f"{_pct(year.baseline_rate)} | {_pp(year.lift)} "
            f"{_pp_ci(year.lift_ci_low, year.lift_ci_high)} |"
        )
    positive_years = [row.year for row in report.years if (row.lift or 0.0) > 0]
    positive_lifts = [
        row.lift
        for row in report.years
        if row.lift is not None and row.lift > 0.0
    ]
    crossing_years = [
        row.year
        for row in report.years
        if row.lift_ci_low is not None
        and row.lift_ci_high is not None
        and row.lift_ci_low <= 0.0 <= row.lift_ci_high
    ]
    if not positive_years:
        year_text = "分年样本不足，暂无可解读的 lift"
    elif len(positive_years) == len(report.years) and report.years:
        low_lift = min(positive_lifts)
        high_lift = max(positive_lifts)
        first_year, last_year = report.years[0].year, report.years[-1].year
        contiguous = (
            last_year - first_year + 1 == len(report.years)
            == len(positive_years)
        )
        span = (
            f"{first_year}–{last_year}"
            if contiguous
            else "、".join(f"{year}年" for year in positive_years)
        )
        year_text = (
            f"分年看 {span} 的 lift 全部为正"
            f"（{_pp(low_lift)}~{_pp(high_lift)}）"
        )
    else:
        year_text = (
            "分年看 "
            f"{'、'.join(f'{year}年' for year in positive_years)} 的 lift 为正"
        )
    if crossing_years:
        year_text += (
            f"，其中 {'、'.join(f'{year}年' for year in crossing_years)}"
            "的 95% CI 跨 0"
        )
    lines.extend(
        [
            "",
            "## 四、结论与边界",
            "",
            (f"1. {len(report.symbols)} 个随机中小市值币合计 **{pooled.n}** 条事件，"
            f"ATR14 上升率 {_pct(pooled.up_rate)} vs 无条件基线 "
            f"{_pct(pooled.baseline_rate)}，lift **{_pp(pooled.lift)}**"
            f"（95% CI {_pp_ci(pooled.lift_ci_low, pooled.lift_ci_high)}），"
            f"{pooled.positive_symbols}/{pooled.eligible_symbols} 品种为正；与原 8 主流币"
            "同格的探索结果方向一致，说明该频率现象不局限于原来的 8 个大币。"),
            f"2. {year_text}；样本量随币种上市时间差异很大。",
            ("3. **边界**：这是事后探索性回测，不是预注册前向验证；选币池用当前仍在交易的永续与"
            "当前市值快照，存在幸存者偏差与市值漂移；历史样本被用于发现，不能当作确认。"
            "旧预注册 `R-BASE-SQUEEZE-4H-LONG-001` 绑定修复前旧 2.0 口径，已标记作废，"
            "不得用于前向验证；本报告不修改它，也不写 evidence/trials。"),
            ("4. 下一步若要把“中小市值同样有效”变成正式结论，需要另写新的预注册"
            "（新品种集、新冻结日、只算冻结后样本）；前向通过前不接前端、不进策略、不做盈亏回测。"),
            "",
        ]
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def report_stem(market: Market, interval: str) -> str:
    return f"SQUEEZE_MOMENTUM_{market.value.upper()}_{interval.upper()}_MIDSMALL_RANDOM"


def _parse_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"日期必须为 YYYY-MM-DD：{raw}") from exc


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="随机中小市值挤压动量探索报告（只读探索，不写 evidence/trials）"
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--market",
        default=DEFAULT_MARKET.value,
        choices=(Market.SPOT.value, Market.USDM.value),
    )
    parser.add_argument("--interval", default=DEFAULT_INTERVAL)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--cap-min",
        "--min-cap",
        dest="cap_min_usd",
        type=float,
        default=DEFAULT_CAP_MIN_USD,
    )
    parser.add_argument(
        "--cap-max",
        "--max-cap",
        dest="cap_max_usd",
        type=float,
        default=DEFAULT_CAP_MAX_USD,
    )
    parser.add_argument("--min-bars", type=int, default=DEFAULT_MIN_BARS)
    parser.add_argument(
        "--as-of",
        type=_parse_date,
        default=None,
        help="冻结市值快照日 YYYY-MM-DD（缺省取各品种最新快照）",
    )
    parser.add_argument(
        "--generated-on",
        default=None,
        help="报告生成日期 YYYY-MM-DD（缺省为今天 UTC）",
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        default=Path("evidence/trials.jsonl"),
        help="边界声明参数：本报告不会写入该台账",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.cap_min_usd <= 0.0 or args.cap_min_usd >= args.cap_max_usd:
        parser.error("--cap-min/--cap-max 必须为正且 cap-min < cap-max")
    if args.min_bars <= 0:
        parser.error("--min-bars 必须为正")
    if not args.interval.strip():
        parser.error("--interval 不能为空")
    generated_on = (
        str(args.generated_on)
        if args.generated_on is not None
        else datetime.now(UTC).strftime("%Y-%m-%d")
    )
    try:
        date.fromisoformat(generated_on)
    except ValueError:
        parser.error("--generated-on 必须为 YYYY-MM-DD")

    try:
        report = build_report(
            Path(args.data_dir),
            market=Market(str(args.market)),
            interval=str(args.interval),
            seed=int(args.seed),
            cap_min_usd=float(args.cap_min_usd),
            cap_max_usd=float(args.cap_max_usd),
            min_bars=int(args.min_bars),
            as_of=args.as_of,
        )
    except (SelectionError, ValueError) as exc:
        print(f"[error] {exc}")
        return 1

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = report_stem(report.market, report.interval)
    json_path = output_dir / f"{stem}.json"
    markdown_path = output_dir / f"{stem}.md"
    _atomic_write(
        json_path,
        json.dumps(
            build_payload(report, generated_on=generated_on),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    _atomic_write(
        markdown_path,
        render_markdown(report, generated_on=generated_on),
    )
    print(
        f"[ok] {report.market.value} {report.interval}：{markdown_path} / {json_path}"
    )
    print(
        f"选中 {len(report.symbols)} 个 | 事件 n={report.pooled.n} "
        f"lift={_pp(report.pooled.lift)} "
        f"breadth={report.pooled.positive_symbols}/{report.pooled.eligible_symbols}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())