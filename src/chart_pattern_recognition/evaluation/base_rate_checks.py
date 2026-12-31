"""基率池未核验项补齐：从本地 klines 重算品种广度与分年分段 lift。

``CONVERGENCE_BREAKOUT_{market}.json`` 的 ``events`` 只是聚合字典，没有逐事件的
symbol / time，所以 ``base_rate_report`` 里 ``convergence_breakout`` 族的候选带着
``unchecked = (breadth, split)``。本模块按与 ``STRUCTURE_ATLAS`` 对齐的口径重算这两项，
写 ``BASE_RATES_CHECKS_{market}.json`` sidecar 供 ``base_rate_report.build_pool`` 回填。

口径（见 `.memory/89-base-rate-pool.md`）：

- 基线：同周期全体 bar 的无条件方向化命中率，向上取 ``up_rate``，向下取 ``1 - up_rate``；
  与 ``convergence_breakout.baseline_summary`` 同口径，只按 UTC 年份 / 品种再切分。
- 广度：品种内事件 ``n >= breadth_min_n`` 且该品种命中率 > 该品种同方向基线 →
  记一个正品种；``breadth = 正品种数 / 格内品种数``（没有基线的品种留在分母）。
  若没有任何品种达到 ``breadth_min_n``（稀疏事件格常见），广度**不可测**：
  ``breadth = None``、``eligible_symbols = 0``，由候选规则记入 ``unchecked``。
- 分段：事件按 ``breakout_time`` 的 UTC 年份归年；该年 ``n >= year_min_n`` 才给
  ``该年命中率 - 该年基线``，否则 None。
- 稀疏稳健性（``leave_one_out_lift``）：逐个剔除一个有事件的品种（该品种的事件进分子、
  该品种同窗口的 bar 进基线，同步扣除）后重算 lift，取全部留一折的最小值；只有单一品种
  有事件（剔除后 n=0）时为 None。``breadth`` 不可测时由它替代广度核验（须 > 0）。

只读本地缓存，不触网、不写 evidence。
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from ..analysis.convergence import ConvergenceDirection
from ..core.instruments import interval_slug
from .convergence_breakout import (
    FORWARD_WINDOWS,
    BreakoutSample,
    analyze_frame,
)

__all__ = [
    "BREADTH_MIN_N",
    "CHECKS_VERSION",
    "DISCOVERY_YEAR",
    "HOLDOUT_YEAR",
    "YEAR_MIN_N",
    "CheckCell",
    "FrameTally",
    "WindowTally",
    "checks_to_payload",
    "convergence_breakout_checks",
    "main",
    "tally_frame",
]

CHECKS_VERSION = "base-rate-checks-v2"
#: 与 `STRUCTURE_ATLAS` 的 discovery / holdout 年份、广度与分年门槛保持一致。
DISCOVERY_YEAR = 2025
HOLDOUT_YEAR = 2026
BREADTH_MIN_N = 10
YEAR_MIN_N = 10


@dataclass(frozen=True, slots=True)
class WindowTally:
    """一个窗口的全 bar 前瞻计数：总数 + 按 UTC 年份切分。"""

    n: int
    up: int
    year_n: Mapping[int, int]
    year_up: Mapping[int, int]


@dataclass(frozen=True, slots=True)
class FrameTally:
    """一个 (symbol, interval) 的全 bar 基线计数。"""

    symbol: str
    interval: str
    by_bars: Mapping[int, WindowTally]


@dataclass(frozen=True, slots=True)
class CheckCell:
    """一个 (周期 × 分组 × 方向 × 窗口) 的核验结果。"""

    interval: str
    group: str
    direction: str
    bars: int
    n: int
    hit_rate: float | None
    baseline_n: int
    baseline_rate: float | None
    lift: float | None
    breadth: float | None
    leave_one_out_lift: float | None
    positive_symbols: int
    eligible_symbols: int
    symbols: int
    discovery_lift: float | None
    discovery_n: int
    holdout_lift: float | None
    holdout_n: int

    def to_dict(self) -> dict[str, object]:
        return {
            "interval": self.interval,
            "group": self.group,
            "direction": self.direction,
            "bars": self.bars,
            "n": self.n,
            "hit_rate": self.hit_rate,
            "baseline_n": self.baseline_n,
            "baseline_rate": self.baseline_rate,
            "lift": self.lift,
            "breadth": self.breadth,
            "leave_one_out_lift": self.leave_one_out_lift,
            "positive_symbols": self.positive_symbols,
            "eligible_symbols": self.eligible_symbols,
            "symbols": self.symbols,
            "discovery_lift": self.discovery_lift,
            "discovery_n": self.discovery_n,
            "holdout_lift": self.holdout_lift,
            "holdout_n": self.holdout_n,
        }


def _years_of(times: NDArray[np.int64]) -> NDArray[np.int64]:
    """UTC 年份（epoch 秒 → 年）。"""
    return (
        times.astype("datetime64[s]").astype("datetime64[Y]").astype(np.int64) + 1970
    )


def _year_of_epoch(seconds: int) -> int:
    return int(
        datetime.fromtimestamp(seconds, tz=UTC).year
    )


def tally_frame(
    symbol: str,
    interval: str,
    close: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    windows: Sequence[int] = FORWARD_WINDOWS,
) -> FrameTally:
    """按 ``baseline_summary`` 同口径统计全 bar 前瞻方向，并按 UTC 年份切分。"""
    n = close.shape[0]
    years = _years_of(times)
    by_bars: dict[int, WindowTally] = {}
    for bars in windows:
        if n <= bars:
            continue
        base = close[:-bars]
        future = close[bars:]
        valid = (base > 0.0) & np.isfinite(base) & np.isfinite(future)
        if not bool(valid.any()):
            continue
        up = future[valid] / base[valid] - 1.0 > 0.0
        event_years = years[: n - bars][valid]
        year_n: dict[int, int] = {}
        year_up: dict[int, int] = {}
        for year in np.unique(event_years):
            mask = event_years == year
            key = int(year)
            year_n[key] = int(mask.sum())
            year_up[key] = int(up[mask].sum())
        by_bars[int(bars)] = WindowTally(
            n=int(up.shape[0]),
            up=int(up.sum()),
            year_n=year_n,
            year_up=year_up,
        )
    return FrameTally(symbol=symbol, interval=interval, by_bars=by_bars)


def _directional_baseline(n: int, up: int, direction: str) -> float | None:
    """方向化无条件基线：向上 `up / n`，向下 `1 - up / n`（与源报告基线同口径）。"""
    if n <= 0:
        return None
    up_rate = up / n
    if direction == ConvergenceDirection.UP.value:
        return up_rate
    return 1.0 - up_rate


def _leave_one_out_lift(
    samples: Sequence[tuple[str, int, bool]],
    *,
    direction: str,
    bars: int,
    tallies: Sequence[FrameTally],
) -> float | None:
    """留一品种 lift 下限：逐个剔除一个有事件的品种后重算 lift 的最小值。

    剔除品种 s 时，s 的事件从分子/分母扣除，s 在同窗口的 bar 也从未条件基线扣除；
    没有可用折（n=0，或剔除后没有剩余样本/基线）时返回 None（不可测）。
    """
    if not samples:
        return None
    by_symbol: dict[str, list[bool]] = defaultdict(list)
    for symbol, _, hit in samples:
        by_symbol[symbol].append(hit)
    tally_by_symbol = {item.symbol: item for item in tallies}
    total_n = len(samples)
    total_hits = sum(1 for _, _, hit in samples if hit)
    base_n = sum(item.by_bars[bars].n for item in tallies if bars in item.by_bars)
    base_up = sum(item.by_bars[bars].up for item in tallies if bars in item.by_bars)
    lifts: list[float] = []
    for symbol, outcomes in by_symbol.items():
        remaining_n = total_n - len(outcomes)
        if remaining_n <= 0:
            continue
        stats = tally_by_symbol.get(symbol)
        window = None if stats is None else stats.by_bars.get(bars)
        take_n = 0 if window is None else window.n
        take_up = 0 if window is None else window.up
        baseline = _directional_baseline(base_n - take_n, base_up - take_up, direction)
        if baseline is None:
            continue
        remaining_hits = total_hits - sum(1 for hit in outcomes if hit)
        lifts.append(remaining_hits / remaining_n - baseline)
    return None if not lifts else min(lifts)


def convergence_breakout_checks(
    tallies: Sequence[FrameTally],
    breakouts: Sequence[BreakoutSample],
    *,
    interval: str,
    discovery_year: int = DISCOVERY_YEAR,
    holdout_year: int = HOLDOUT_YEAR,
    breadth_min_n: int = BREADTH_MIN_N,
    year_min_n: int = YEAR_MIN_N,
) -> tuple[CheckCell, ...]:
    """重算一个周期下各 (分组 × 方向 × 窗口) 格的基线、广度与分年分段。"""
    interval_tallies = [item for item in tallies if item.interval == interval]
    if not interval_tallies:
        return ()
    by_symbol = {item.symbol: item for item in interval_tallies}

    grouped: dict[tuple[str, str, int], list[tuple[str, int, bool]]] = defaultdict(list)
    for sample in breakouts:
        if sample.interval != interval:
            continue
        year = _year_of_epoch(sample.breakout_time)
        for outcome in sample.windows:
            grouped[(sample.group, sample.direction.value, outcome.bars)].append(
                (sample.symbol, year, outcome.hit)
            )

    cells: list[CheckCell] = []
    for key in sorted(grouped):
        group, direction, bars = key
        samples = grouped[key]
        n = len(samples)
        hits = sum(1 for _, _, hit in samples if hit)
        hit_rate = hits / n
        base_n = sum(
            item.by_bars[bars].n
            for item in interval_tallies
            if bars in item.by_bars
        )
        base_up = sum(
            item.by_bars[bars].up
            for item in interval_tallies
            if bars in item.by_bars
        )
        baseline_rate = _directional_baseline(base_n, base_up, direction)
        lift = (
            None
            if baseline_rate is None
            else hit_rate - baseline_rate
        )

        symbol_hits: dict[str, list[bool]] = defaultdict(list)
        for symbol, _, hit in samples:
            symbol_hits[symbol].append(hit)
        positive_symbols = 0
        eligible_symbols = 0
        for symbol, outcomes in symbol_hits.items():
            if len(outcomes) < breadth_min_n:
                continue
            tally = by_symbol.get(symbol)
            stats = None if tally is None else tally.by_bars.get(bars)
            if stats is None:
                continue
            symbol_base = _directional_baseline(stats.n, stats.up, direction)
            if symbol_base is None:
                continue
            eligible_symbols += 1
            if sum(1 for hit in outcomes if hit) / len(outcomes) > symbol_base:
                positive_symbols += 1
        breadth = (
            positive_symbols / len(symbol_hits) if eligible_symbols > 0 else None
        )

        discovery_lift, discovery_n = _year_lift(
            samples,
            year=discovery_year,
            direction=direction,
            bars=bars,
            tallies=interval_tallies,
            year_min_n=year_min_n,
        )
        holdout_lift, holdout_n = _year_lift(
            samples,
            year=holdout_year,
            direction=direction,
            bars=bars,
            tallies=interval_tallies,
            year_min_n=year_min_n,
        )
        leave_one_out_lift = _leave_one_out_lift(
            samples, direction=direction, bars=bars, tallies=interval_tallies
        )
        cells.append(
            CheckCell(
                interval=interval,
                group=group,
                direction=direction,
                bars=bars,
                n=n,
                hit_rate=hit_rate,
                baseline_n=base_n,
                baseline_rate=baseline_rate,
                lift=lift,
                breadth=breadth,
                leave_one_out_lift=leave_one_out_lift,
                positive_symbols=positive_symbols,
                eligible_symbols=eligible_symbols,
                symbols=len(symbol_hits),
                discovery_lift=discovery_lift,
                discovery_n=discovery_n,
                holdout_lift=holdout_lift,
                holdout_n=holdout_n,
            )
        )
    return tuple(cells)


def _year_lift(
    samples: Sequence[tuple[str, int, bool]],
    *,
    year: int,
    direction: str,
    bars: int,
    tallies: Sequence[FrameTally],
    year_min_n: int,
) -> tuple[float | None, int]:
    """某一年的 lift 与事件数；事件数不足 `year_min_n` 时 lift 为 None。"""
    outcomes = [hit for _, sample_year, hit in samples if sample_year == year]
    count = len(outcomes)
    if count < year_min_n:
        return None, count
    base_n = sum(
        item.by_bars[bars].year_n.get(year, 0)
        for item in tallies
        if bars in item.by_bars
    )
    base_up = sum(
        item.by_bars[bars].year_up.get(year, 0)
        for item in tallies
        if bars in item.by_bars
    )
    baseline = _directional_baseline(base_n, base_up, direction)
    if baseline is None:
        return None, count
    rate = sum(1 for hit in outcomes if hit) / count
    return rate - baseline, count


def checks_to_payload(
    cells: Sequence[CheckCell],
    *,
    market: str,
    generated_at: str,
    discovery_year: int = DISCOVERY_YEAR,
    holdout_year: int = HOLDOUT_YEAR,
    breadth_min_n: int = BREADTH_MIN_N,
    year_min_n: int = YEAR_MIN_N,
) -> dict[str, object]:
    """sidecar JSON：原始键 (interval, group, direction, bars) + 诊断值。"""
    return {
        "version": CHECKS_VERSION,
        "market": market,
        "generated_at": generated_at,
        "discovery_year": discovery_year,
        "holdout_year": holdout_year,
        "breadth_min_n": breadth_min_n,
        "year_min_n": year_min_n,
        "cells": [cell.to_dict() for cell in cells],
    }


def _interval_list(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "基率池核验补齐：从本地 klines 重算 convergence_breakout 的广度与分年分段"
        )
    )
    parser.add_argument("--market", default="usdm")
    parser.add_argument("--cache-dir", type=Path, default=Path(".data/klines"))
    parser.add_argument("--intervals", default="1d,4h")
    parser.add_argument("--min-bars", type=int, default=300)
    parser.add_argument("--output-dir", type=Path, default=Path(".data/trade-review"))
    parser.add_argument("--discovery-year", type=int, default=DISCOVERY_YEAR)
    parser.add_argument("--holdout-year", type=int, default=HOLDOUT_YEAR)
    parser.add_argument("--breadth-min-n", type=int, default=BREADTH_MIN_N)
    parser.add_argument("--year-min-n", type=int, default=YEAR_MIN_N)
    args = parser.parse_args(argv)

    import pandas as pd

    market = str(args.market)
    intervals = _interval_list(str(args.intervals))
    tallies: list[FrameTally] = []
    breakouts: list[BreakoutSample] = []
    for interval in intervals:
        slug = interval_slug(interval)
        for path in sorted((Path(args.cache_dir) / market).glob(f"*_{slug}.parquet")):
            symbol = path.stem.rsplit("_", 1)[0]
            frame = pd.read_parquet(path)
            if len(frame) < int(args.min_bars):
                continue
            analysis = analyze_frame(symbol, interval, frame)
            breakouts.extend(analysis.breakouts)
            tallies.append(
                tally_frame(
                    symbol,
                    interval,
                    frame["close"].to_numpy(dtype=np.float64),
                    frame["time"].to_numpy(dtype=np.int64),
                )
            )
        print(f"[{interval}] 回放完成：累计 {len(tallies)} 帧")

    cells: list[CheckCell] = []
    for interval in intervals:
        cells.extend(
            convergence_breakout_checks(
                tallies,
                breakouts,
                interval=interval,
                discovery_year=int(args.discovery_year),
                holdout_year=int(args.holdout_year),
                breadth_min_n=int(args.breadth_min_n),
                year_min_n=int(args.year_min_n),
            )
        )

    payload = checks_to_payload(
        cells,
        market=market,
        generated_at=datetime.now(tz=UTC).isoformat(),
        discovery_year=int(args.discovery_year),
        holdout_year=int(args.holdout_year),
        breadth_min_n=int(args.breadth_min_n),
        year_min_n=int(args.year_min_n),
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"BASE_RATES_CHECKS_{market}.json"
    temp = out_path.with_suffix(out_path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(out_path)
    unmeasured = sum(1 for cell in cells if cell.breadth is None)
    print(f"核验 {len(cells)} 格（广度不可测 {unmeasured} 格）→ {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())