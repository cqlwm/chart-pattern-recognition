"""结构图谱报告：按周期聚合 token 窗口的未来 N 笔方向与同锚点基线。

口径见 `analysis/structure_atlas.py` 与 `.memory/49-structure-atlas-plan.md`：

- 窗口 = L 条已确认腿（L=3..6），token = `标签:ATR 幅度桶`；
- 未来 N 笔（N=3/5/7/9）的净位移以锚点确认根收盘为起点，按 ATR 归一；
- 基线 = 同品种 × 同锚点类型 × 同腿数 × 同 horizon 的无条件 up 率；
- lift = 事件 up 率 − 基线 up 率；
- 时间切分 2025（discovery）/ 2026（holdout）；breadth 要求同品种 n 达到门槛。

只做描述性统计：不写 evidence、不追加台账、不注册策略；窗口重叠，
Wilson 区间只作离散度参考，不做显著性结论。

输出：`.data/trade-review/STRUCTURE_ATLAS_{market}_{interval}.md/.json`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.structure_atlas import (
    DEFAULT_ATLAS_SPEC,
    AtlasSpec,
    build_atlas_windows,
    measure_atlas_forward,
)
from ..atr import atr_series
from ..instruments import Market
from ..zigzag import zigzag_indicator
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_DEFAULT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_DEFAULT_INTERVALS = ("5m", "1h", "4h")
_REQUIRED_COLUMNS = ("time", "high", "low", "close", "volume")
_DISCOVERY_YEAR = 2025
_HOLDOUT_YEAR = 2026


@dataclass(frozen=True, slots=True)
class AtlasRecord:
    """一条窗口 × horizon 的观测记录。"""

    symbol: str
    interval: str
    pattern: str
    leg_count: int
    anchor_kind: str
    horizon: int
    confirm_time: int
    year: int
    observed: bool
    up: bool | None
    net_atr: float | None


@dataclass(frozen=True, slots=True)
class Coverage:
    """一个品种的行情与窗口覆盖。"""

    symbol: str
    bars: int
    start_time: int
    end_time: int
    confirmed_pivots: int
    windows: int
    observed: int
    censored: int


@dataclass(frozen=True, slots=True)
class CellStats:
    """一个 pattern × L × anchor_kind × horizon 的聚合。"""

    pattern: str
    leg_count: int
    anchor_kind: str
    horizon: int
    n: int
    up: int
    up_rate: float | None
    baseline_rate: float | None
    lift: float | None
    ci_low: float | None
    ci_high: float | None
    mean_net_atr: float | None
    breadth: int
    symbols: int
    discovery_n: int
    discovery_lift: float | None
    holdout_n: int
    holdout_lift: float | None


@dataclass(frozen=True, slots=True)
class BaselineStats:
    """一个 horizon 的总体基线。"""

    horizon: int
    n: int
    up: int
    up_rate: float | None


def scan_symbol(
    symbol: str,
    interval: str,
    bars: pd.DataFrame,
    *,
    spec: AtlasSpec = DEFAULT_ATLAS_SPEC,
) -> tuple[tuple[AtlasRecord, ...], Coverage]:
    """扫描一个品种 × 周期，产出窗口记录与覆盖。"""
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")

    ordered = bars.sort_values("time").reset_index(drop=True)
    result = zigzag_indicator(ordered)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    times = ordered["time"].to_numpy(dtype=np.int64)
    settled_index = len(ordered) - 2
    scan = build_atlas_windows(
        symbol,
        interval,
        result.pivots,
        atr,
        settled_index=settled_index,
        spec=spec,
    )

    records: list[AtlasRecord] = []
    observed = 0
    censored = 0
    for window in scan.windows:
        confirm_time = int(times[window.confirm_index])
        year = datetime.fromtimestamp(confirm_time, tz=UTC).year
        forwards = measure_atlas_forward(scan, window, close, atr)
        for outcome in forwards:
            if outcome.observed:
                observed += 1
            else:
                censored += 1
            records.append(
                AtlasRecord(
                    symbol=symbol,
                    interval=interval,
                    pattern=window.pattern,
                    leg_count=window.leg_count,
                    anchor_kind=window.anchor_kind.name.lower(),
                    horizon=outcome.horizon,
                    confirm_time=confirm_time,
                    year=year,
                    observed=outcome.observed,
                    up=outcome.up,
                    net_atr=outcome.net_atr,
                )
            )

    coverage = Coverage(
        symbol=symbol,
        bars=len(ordered),
        start_time=int(times[0]),
        end_time=int(times[-1]),
        confirmed_pivots=sum(1 for pivot in result.pivots if pivot.confirmed),
        windows=len(scan.windows),
        observed=observed,
        censored=censored,
    )
    return tuple(records), coverage


def aggregate_atlas(
    records: Sequence[AtlasRecord],
    *,
    breadth_min_n: int = 10,
    year_min_n: int = 10,
) -> tuple[CellStats, ...]:
    """按 pattern × L × anchor_kind × horizon 聚合，并附同组基线。"""
    observed = [
        record
        for record in records
        if record.observed and record.up is not None
    ]
    if not observed:
        return ()

    base: dict[tuple[str, int, int], list[int]] = defaultdict(lambda: [0, 0])
    base_year: dict[tuple[int, str, int, int], list[int]] = defaultdict(
        lambda: [0, 0]
    )
    base_symbol: dict[tuple[str, str, int, int], list[int]] = defaultdict(
        lambda: [0, 0]
    )
    for record in observed:
        group = (record.anchor_kind, record.leg_count, record.horizon)
        _add(base[group], record.up)
        _add(
            base_year[
                (record.year, record.anchor_kind, record.leg_count, record.horizon)
            ],
            record.up,
        )
        _add(
            base_symbol[
                (
                    record.symbol,
                    record.anchor_kind,
                    record.leg_count,
                    record.horizon,
                )
            ],
            record.up,
        )

    cells: dict[tuple[str, int, str, int], list[AtlasRecord]] = defaultdict(list)
    for record in observed:
        cells[
            (
                record.pattern,
                record.leg_count,
                record.anchor_kind,
                record.horizon,
            )
        ].append(record)

    rows: list[CellStats] = []
    for (pattern, leg_count, anchor_kind, horizon), group in cells.items():
        n = len(group)
        up_count = sum(1 for record in group if record.up)
        up_rate = up_count / n if n else None
        base_n, base_up = base[(anchor_kind, leg_count, horizon)]
        baseline_rate = base_up / base_n if base_n else None
        lift = (
            up_rate - baseline_rate
            if up_rate is not None and baseline_rate is not None
            else None
        )
        ci = wilson_interval(up_count, n)
        breadth = 0
        symbol_groups: dict[str, list[AtlasRecord]] = defaultdict(list)
        for record in group:
            symbol_groups[record.symbol].append(record)
        for symbol, symbol_rows in symbol_groups.items():
            if len(symbol_rows) < breadth_min_n:
                continue
            symbol_rate = sum(1 for record in symbol_rows if record.up) / len(
                symbol_rows
            )
            sym_n, sym_up = base_symbol[
                (symbol, anchor_kind, leg_count, horizon)
            ]
            sym_base = sym_up / sym_n if sym_n else None
            if sym_base is not None and symbol_rate > sym_base:
                breadth += 1
        year_groups: dict[int, list[AtlasRecord]] = defaultdict(list)
        for record in group:
            year_groups[record.year].append(record)
        discovery_rows = year_groups.get(_DISCOVERY_YEAR, [])
        holdout_rows = year_groups.get(_HOLDOUT_YEAR, [])
        discovery_lift = _year_lift(
            discovery_rows,
            year=_DISCOVERY_YEAR,
            anchor_kind=anchor_kind,
            leg_count=leg_count,
            horizon=horizon,
            base_year=base_year,
            min_n=year_min_n,
        )
        holdout_lift = _year_lift(
            holdout_rows,
            year=_HOLDOUT_YEAR,
            anchor_kind=anchor_kind,
            leg_count=leg_count,
            horizon=horizon,
            base_year=base_year,
            min_n=year_min_n,
        )
        rows.append(
            CellStats(
                pattern=pattern,
                leg_count=leg_count,
                anchor_kind=anchor_kind,
                horizon=horizon,
                n=n,
                up=up_count,
                up_rate=up_rate,
                baseline_rate=baseline_rate,
                lift=lift,
                ci_low=None if ci is None else ci[0],
                ci_high=None if ci is None else ci[1],
                mean_net_atr=_mean(
                    [record.net_atr for record in group]
                ),
                breadth=breadth,
                symbols=len(symbol_groups),
                discovery_n=len(discovery_rows),
                discovery_lift=discovery_lift,
                holdout_n=len(holdout_rows),
                holdout_lift=holdout_lift,
            )
        )
    return tuple(
        sorted(
            rows,
            key=lambda cell: (
                cell.horizon,
                -(cell.lift if cell.lift is not None else -math.inf),
                -cell.n,
            ),
        )
    )


def baseline_stats(records: Sequence[AtlasRecord]) -> tuple[BaselineStats, ...]:
    """按 horizon 汇总总体基线 up 率。"""
    grouped: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for record in records:
        if record.observed and record.up is not None:
            _add(grouped[record.horizon], record.up)
    return tuple(
        BaselineStats(
            horizon=horizon,
            n=values[0],
            up=values[1],
            up_rate=values[1] / values[0] if values[0] else None,
        )
        for horizon, values in sorted(grouped.items())
    )


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """Wilson 得分区间；只作描述。"""
    if total <= 0:
        return None
    p = successes / total
    denominator = 1.0 + z * z / total
    center = (p + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt(p * (1.0 - p) / total + z * z / (4.0 * total * total))
        / denominator
    )
    return (max(0.0, center - half), min(1.0, center + half))


def load_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
    market: Market,
) -> pd.DataFrame | None:
    """只读本地 parquet；缺缓存返回 None。"""
    path = market_path(symbol, interval, market, data_dir=data_dir)
    if not path.exists():
        return None
    return pd.read_parquet(path).reset_index(drop=True)


def render_markdown(
    *,
    market: str,
    interval: str,
    generated_at: str,
    spec: AtlasSpec,
    coverages: Sequence[Coverage],
    baselines: Sequence[BaselineStats],
    cells: Sequence[CellStats],
    min_n: int,
    top: int,
    breadth_min: int,
) -> str:
    """渲染一个周期的结构图谱报告。"""
    eligible = [cell for cell in cells if cell.n >= min_n]
    candidates = [
        cell
        for cell in eligible
        if cell.breadth >= breadth_min
        and cell.discovery_lift is not None
        and cell.holdout_lift is not None
        and cell.discovery_lift > 0.0
        and cell.holdout_lift > 0.0
    ]
    lines: list[str] = [
        f"# 结构图谱：{market} {interval}",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则版本：`{spec.version}`",
        (
            f"- 窗口：{spec.leg_counts} 条腿；token = 标签:ATR 幅度桶 "
            f"{spec.amplitude_edges}；horizons = {spec.horizons}"
        ),
        (
            f"- 基线：同品种 × 同锚点类型 × 同腿数 × 同 horizon 的无条件 up 率；"
            f"候选要求 n ≥ {min_n}、breadth ≥ {breadth_min}、2025/2026 lift 同为正"
        ),
        "",
        (
            "> 描述性研究，不是证据：窗口高度重叠，未做 FDR/block bootstrap；"
            "候选只用于下一阶段预注册，不得直接交易。"
        ),
        "",
        "## 数据覆盖",
        "",
        "| 品种 | K 线 | 起 | 止 | 已确认折点 | 窗口 | 观测 | 截尾 |",
        "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for coverage in coverages:
        lines.append(
            f"| {coverage.symbol} | {coverage.bars} | "
            f"{_format_time(coverage.start_time)} | "
            f"{_format_time(coverage.end_time)} | "
            f"{coverage.confirmed_pivots} | {coverage.windows} | "
            f"{coverage.observed} | {coverage.censored} |"
        )
    lines.extend(
        [
            "",
            "## 总体基线",
            "",
            "| horizon | n | up | up 率 |",
            "| ---: | ---: | ---: | ---: |",
        ]
    )
    for baseline in baselines:
        lines.append(
            f"| {baseline.horizon} | {baseline.n} | {baseline.up} | "
            f"{_pct(baseline.up_rate)} |"
        )
    lines.extend(
        [
            "",
            f"## n ≥ {min_n} 的 pattern（每个 horizon 前 {top}，按 lift 降序）",
            "",
        ]
    )
    for horizon in spec.horizons:
        horizon_cells = [
            cell for cell in eligible if cell.horizon == horizon
        ][:top]
        lines.extend([f"### 未来 {horizon} 笔", ""])
        if not horizon_cells:
            lines.extend(["无满足样本门槛的 pattern。", ""])
            continue
        lines.extend(
            [
                (
                    "| pattern | L | 锚点 | n | up 率 | 基线 | lift | Wilson 95% | "
                    "广度 | 2025 lift | 2026 lift | 净位移 ATR |"
                ),
                (
                    "| --- | ---: | --- | ---: | ---: | ---: | ---: | --- | "
                    "---: | ---: | ---: | ---: |"
                ),
            ]
        )
        for cell in horizon_cells:
            lines.append(
                f"| {cell.pattern} | {cell.leg_count} | {cell.anchor_kind} | "
                f"{cell.n} | {_pct(cell.up_rate)} | {_pct(cell.baseline_rate)} | "
                f"{_num(cell.lift)} | {_ci(cell)} | {cell.breadth}/{cell.symbols} | "
                f"{_num(cell.discovery_lift)} | {_num(cell.holdout_lift)} | "
                f"{_num(cell.mean_net_atr)} |"
            )
        lines.append("")
    lines.extend(
        [
            "## 候选 shortlist（仅假设生成）",
            "",
            (
                f"通过 `n ≥ {min_n}` + `breadth ≥ {breadth_min}` + 2025/2026 lift 同为正 "
                f"的 pattern：{len(candidates)} 个。"
            ),
            "",
        ]
    )
    if candidates:
        lines.extend(
            [
                "| pattern | L | 锚点 | horizon | n | lift | 广度 | 2025 lift | 2026 lift |",
                "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for cell in sorted(
            candidates,
            key=lambda item: (-(item.lift or 0.0), -item.n),
        )[:20]:
            lines.append(
                f"| {cell.pattern} | {cell.leg_count} | {cell.anchor_kind} | "
                f"{cell.horizon} | {cell.n} | {_num(cell.lift)} | "
                f"{cell.breadth}/{cell.symbols} | {_num(cell.discovery_lift)} | "
                f"{_num(cell.holdout_lift)} |"
            )
    else:
        lines.append("没有 pattern 同时满足样本、广度与分年同向条件。")
    lines.extend(
        [
            "",
            "## 读法与限制",
            "",
            "1. 窗口按每个锚点 × 每个 L 构造，相邻窗口共享折点；样本不独立，",
            "   Wilson 区间会低估真实不确定性，不做显著性结论。",
            "2. 分年只看 2025/2026；4h 的 2020–2024 样本进入全样本但不在分年列。",
            "3. lift 是相对同组基线的差值，不是收益；高 lift 可能来自小样本或",
            "   某个品种的单一行情。",
            "4. 本报告只生成候选；下一阶段必须选少量 motif 预注册，",
            "   在独立时间/品种上验证，并扣 14bp 成本后再决定是否值得前向 paper。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AlphaTrend Zigzag 结构图谱（描述性）")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument(
        "--intervals",
        default=",".join(_DEFAULT_INTERVALS),
        help="逗号分隔，例如 5m,1h,4h",
    )
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default=",".join(_DEFAULT_SYMBOLS))
    parser.add_argument("--min-n", type=int, default=30)
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--breadth-min", type=int, default=4)
    args = parser.parse_args(argv)

    market = Market(args.market)
    symbols = [
        item.strip().upper()
        for item in str(args.symbols).split(",")
        if item.strip()
    ]
    intervals = [
        item.strip()
        for item in str(args.intervals).split(",")
        if item.strip()
    ]
    spec = DEFAULT_ATLAS_SPEC
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    for interval in intervals:
        all_records: list[AtlasRecord] = []
        coverages: list[Coverage] = []
        missing: list[str] = []
        for symbol in symbols:
            bars = load_bars(args.data_dir, symbol, interval, market)
            if bars is None:
                missing.append(symbol)
                continue
            records, coverage = scan_symbol(
                symbol,
                interval,
                bars,
                spec=spec,
            )
            all_records.extend(records)
            coverages.append(coverage)
        if not coverages:
            print(f"{interval}: 没有可用行情，跳过")
            continue
        cells = aggregate_atlas(all_records)
        baselines = baseline_stats(all_records)
        markdown = render_markdown(
            market=market.value,
            interval=interval,
            generated_at=generated_at,
            spec=spec,
            coverages=coverages,
            baselines=baselines,
            cells=cells,
            min_n=args.min_n,
            top=args.top,
            breadth_min=args.breadth_min,
        )
        payload = {
            "generated_at": generated_at,
            "spec": asdict(spec),
            "market": market.value,
            "interval": interval,
            "missing_symbols": missing,
            "coverage": [asdict(item) for item in coverages],
            "baselines": [asdict(item) for item in baselines],
            "cells": [asdict(item) for item in cells],
        }
        stem = f"STRUCTURE_ATLAS_{market.value}_{interval}"
        markdown_path = args.output_dir / f"{stem}.md"
        json_path = args.output_dir / f"{stem}.json"
        _atomic_write(markdown_path, markdown)
        _atomic_write(
            json_path,
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
            + "\n",
        )
        eligible = sum(1 for cell in cells if cell.n >= args.min_n)
        candidates = sum(
            1
            for cell in cells
            if cell.n >= args.min_n
            and cell.breadth >= args.breadth_min
            and cell.discovery_lift is not None
            and cell.holdout_lift is not None
            and cell.discovery_lift > 0.0
            and cell.holdout_lift > 0.0
        )
        print(
            f"{interval}: {len(all_records)} 条记录，{eligible} 个 n>={args.min_n} cells，"
            f"{candidates} 个候选；已写 {markdown_path}"
        )
    return 0


def _year_lift(
    rows: Sequence[AtlasRecord],
    *,
    year: int,
    anchor_kind: str,
    leg_count: int,
    horizon: int,
    base_year: dict[tuple[int, str, int, int], list[int]],
    min_n: int,
) -> float | None:
    if len(rows) < min_n:
        return None
    base_n, base_up = base_year[(year, anchor_kind, leg_count, horizon)]
    if base_n <= 0:
        return None
    up = sum(1 for record in rows if record.up)
    return up / len(rows) - base_up / base_n


def _add(values: list[int], up: bool | None) -> None:
    values[0] += 1
    if up:
        values[1] += 1


def _mean(values: Sequence[float | None]) -> float | None:
    present: list[float] = []
    for value in values:
        if value is not None:
            present.append(value)
    if not present:
        return None
    return float(np.mean(np.asarray(present, dtype=np.float64)))


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.3f}" if abs(value) < 10.0 else f"{value:.3f}"


def _ci(cell: CellStats) -> str:
    if cell.ci_low is None or cell.ci_high is None:
        return "—"
    return f"{cell.ci_low * 100:.1f}–{cell.ci_high * 100:.1f}%"


def _format_time(value: int) -> str:
    return datetime.fromtimestamp(int(value), tz=UTC).strftime("%Y-%m-%d %H:%M")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
