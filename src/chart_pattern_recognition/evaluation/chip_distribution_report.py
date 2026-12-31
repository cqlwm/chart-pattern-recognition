"""筹码分布最小原型探针（诊断/展示层，不写 evidence，不是交易信号）。

口径见 `analysis/chip_distribution.py`（`chip-distribution-v1`）：
固定半衰期近似换手衰减 + 三角价格分配 + 对数价格格子。

用法：
    uv run python -m chart_pattern_recognition.evaluation.chip_distribution_report
    uv run python -m chart_pattern_recognition.evaluation.chip_distribution_report \
        --market spot --symbols BTCUSDT,ETHUSDT
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import pandas as pd

from ..analysis.chip_distribution import (
    ChipSnapshot,
    ChipSpec,
    chip_distribution,
)
from ..core.instruments import Market
from ..core.intervals import interval_seconds
from ..market.klines_store import drop_forming
from .corpus import market_path

__all__ = [
    "DEFAULT_SYMBOLS",
    "SymbolProbe",
    "ascii_histogram",
    "build_spec",
    "main",
    "probe_symbol",
    "render_text",
]

DEFAULT_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT")
DEFAULT_MARKET = Market.USDM
DEFAULT_INTERVAL = "4h"
DEFAULT_HALF_LIFE_DAYS = 90.0
DEFAULT_LOOKBACK_DAYS = 360.0
DEFAULT_COMPARE_DAYS = 30.0


@dataclass(frozen=True, slots=True)
class SymbolProbe:
    """一个品种的最新快照与对照快照（`compare_bars` 根之前）。"""

    symbol: str
    rows: int
    as_of: int
    snapshot: ChipSnapshot
    earlier_as_of: int | None
    earlier: ChipSnapshot | None


def build_spec(
    interval: str,
    *,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    lookback_days: float = DEFAULT_LOOKBACK_DAYS,
    n_bins: int = 160,
) -> ChipSpec:
    """把天数换算成 bar 数，构造口径。"""
    seconds = interval_seconds(interval)
    half_life_bars = max(1, round(half_life_days * 86_400.0 / seconds))
    lookback_bars = max(1, round(lookback_days * 86_400.0 / seconds))
    return ChipSpec(
        half_life_bars=half_life_bars,
        lookback_bars=lookback_bars,
        n_bins=n_bins,
    )


def probe_symbol(
    symbol: str,
    frame: pd.DataFrame,
    spec: ChipSpec,
    *,
    compare_bars: int,
) -> SymbolProbe | None:
    if frame.empty:
        return None
    size = len(frame)
    snapshot = chip_distribution(
        frame["high"], frame["low"], frame["close"], frame["volume"], spec=spec
    )
    if snapshot is None:
        return None
    earlier_index = size - 1 - compare_bars
    earlier: ChipSnapshot | None = None
    earlier_as_of: int | None = None
    if earlier_index >= 0:
        earlier = chip_distribution(
            frame["high"],
            frame["low"],
            frame["close"],
            frame["volume"],
            index=earlier_index,
            spec=spec,
        )
        earlier_as_of = int(frame["time"].iloc[earlier_index])
    return SymbolProbe(
        symbol=symbol,
        rows=size,
        as_of=int(frame["time"].iloc[-1]),
        snapshot=snapshot,
        earlier_as_of=earlier_as_of,
        earlier=earlier,
    )


def ascii_histogram(snapshot: ChipSnapshot, *, rows: int = 28, width: int = 40) -> str:
    """把分布的格子合并成 `rows` 行，横向条形显示（高 → 低）。"""
    bins = snapshot.bins
    count = len(bins)
    buckets: list[tuple[float, float, float]] = []
    for row in range(rows):
        start = count * row // rows
        stop = count * (row + 1) // rows
        if stop <= start:
            continue
        block = bins[start:stop]
        buckets.append(
            (
                block[0].low,
                block[-1].high,
                sum(item.weight for item in block),
            )
        )
    peak_weight = max((weight for _, _, weight in buckets), default=0.0)
    lines: list[str] = []
    for low, high, weight in reversed(buckets):
        length = 0 if peak_weight <= 0.0 else round(width * weight / peak_weight)
        bar = "█" * max(length, 1 if weight > 0.0 else 0)
        marks: list[str] = []
        if low <= snapshot.close < high:
            marks.append("现价")
        if low <= snapshot.poc < high:
            marks.append("POC")
        suffix = f"  ← {'/'.join(marks)}" if marks else ""
        lines.append(f"{high:>10,.1f} ┤{bar}{suffix}")
    return "\n".join(lines)


def render_text(
    probes: Sequence[SymbolProbe], spec: ChipSpec, *, market: Market, interval: str
) -> str:
    lines: list[str] = [
        f"# 筹码分布探针 · {market.value} {interval}（{spec.version}，描述性，非信号）",
        "",
        (
            f"口径：lookback {spec.lookback_bars} 根 / 半衰期 {spec.half_life_bars} 根 / "
            f"{spec.n_bins} 个对数价格格子"
        ),
        "",
    ]
    for probe in probes:
        snap = probe.snapshot
        lines.append(f"## {probe.symbol} · {_utc(probe.as_of)} · {probe.rows} 根")
        lines.append("")
        lines.append(f"- 收盘：{snap.close:,.2f}")
        lines.append(f"- 平均成本：{snap.average_cost:,.2f}")
        lines.append(
            f"- POC：{snap.poc:,.2f}（单格占比 {snap.poc_share:.1%}）"
        )
        lines.append(
            f"- 90% 成本区间：[{snap.range_low:,.2f}, {snap.range_high:,.2f}]，"
            f"集中度 {snap.concentration:.3f}"
        )
        lines.append(f"- 获利盘：{snap.profit_ratio:.1%}")
        if snap.peaks:
            lines.append("- 峰区：")
            for peak in snap.peaks:
                lines.append(
                    f"  - {peak.price:,.2f}（{peak.low:,.2f}–{peak.high:,.2f}，"
                    f"占比 {peak.share:.1%}）"
                )
        else:
            lines.append("- 峰区：无（未达到最小占比）")
        if probe.earlier is not None and probe.earlier_as_of is not None:
            old = probe.earlier
            poc_change = snap.poc / old.poc - 1.0
            lines.append(
                f"- 对照 {_utc(probe.earlier_as_of)}：POC {old.poc:,.2f} → "
                f"{snap.poc:,.2f}（{poc_change:+.1%}），获利盘 "
                f"{old.profit_ratio:.1%} → {snap.profit_ratio:.1%}，集中度 "
                f"{old.concentration:.3f} → {snap.concentration:.3f}"
            )
        lines.append("")
        lines.append("```")
        lines.append(ascii_histogram(snap))
        lines.append("```")
        lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="筹码分布最小原型探针")
    parser.add_argument("--market", choices=[item.value for item in (Market.USDM, Market.SPOT)], default=DEFAULT_MARKET.value)
    parser.add_argument("--interval", default=DEFAULT_INTERVAL)
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--half-life-days", type=float, default=DEFAULT_HALF_LIFE_DAYS)
    parser.add_argument("--lookback-days", type=float, default=DEFAULT_LOOKBACK_DAYS)
    parser.add_argument("--n-bins", type=int, default=160)
    parser.add_argument("--compare-days", type=float, default=DEFAULT_COMPARE_DAYS)
    args = parser.parse_args(argv)

    market = Market(args.market)
    interval = str(args.interval)
    spec = build_spec(
        interval,
        half_life_days=float(args.half_life_days),
        lookback_days=float(args.lookback_days),
        n_bins=int(args.n_bins),
    )
    seconds = interval_seconds(interval)
    compare_bars = max(1, round(float(args.compare_days) * 86_400.0 / seconds))
    now = int(time.time())
    probes: list[SymbolProbe] = []
    for raw in str(args.symbols).split(","):
        symbol = raw.strip()
        if not symbol:
            continue
        path = market_path(symbol, interval, market)
        if not path.exists():
            print(f"[skip] {symbol}: 缺少 {path}")
            continue
        frame = drop_forming(pd.read_parquet(path), interval, now)
        probe = probe_symbol(symbol, frame, spec, compare_bars=compare_bars)
        if probe is None:
            print(f"[skip] {symbol}: 窗口内无有效成交量")
            continue
        probes.append(probe)
    if not probes:
        print("没有可用的品种")
        return 1
    print(render_text(probes, spec, market=market, interval=interval))
    return 0


def _utc(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


if __name__ == "__main__":
    raise SystemExit(main())