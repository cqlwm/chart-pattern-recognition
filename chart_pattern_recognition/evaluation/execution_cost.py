"""L4 执行成本：点差快照、止损穿价分布、把毛成本换成可证成本。

回答一个问题：**纸面 R 里有多少是执行假设撑起来的？**

- 点差：拉一次 `/fapi/v1/ticker/bookTicker` 快照（事实，不是历史模型）；
- 穿价：从历史 K 线量“止损触发根开盘价越过止损价”的幅度（gap 口径，
  不含盘中冲击，是真实滑点的下界）；
- 重定价：把额外成本折成 R，重算空头候选的净 R。

口径与禁止见 `.memory/46-execution-cost.md`。本模块不写台账、不产候选。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.structure_breakout import detect_structure_breaks
from ..atr import atr_series
from ..zigzag import ZigzagPivot, zigzag_indicator
from .perp_bos_funding_report import load_samples

__all__ = [
    "Bars",
    "ExecutionReport",
    "GapStats",
    "Quote",
    "ScenarioRow",
    "evaluate",
    "fetch_quotes",
    "main",
    "parse_quotes",
    "render_markdown",
    "reprice_net_r",
    "scenario_rows",
    "spread_bp",
    "stop_gap_bp",
    "write_report",
]

SCHEMA = "execution-cost-v1"
BASE_URL = "https://fapi.binance.com"
INTERVAL = "4h"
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
OUTPUT_DIR = Path(".data/trade-review")
SNAP_DIR = Path(".data/execution")
OUTPUT_STEM = "EXECUTION_COST"


@dataclass(frozen=True, slots=True)
class Bars:
    """带 open 的 4h 数组。"""

    times: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    atr: np.ndarray


@dataclass(frozen=True, slots=True)
class Quote:
    """一次盘口快照。"""

    symbol: str
    bid: float
    ask: float
    time: int


@dataclass(frozen=True, slots=True)
class StopFill:
    """一次止损出场的成交区间：开盘穿价（下界）与盘中极值（上界）。"""

    gap_bp: float
    overshoot_bp: float


@dataclass(frozen=True, slots=True)
class GapStats:
    """一个品种的止损穿价分布（bp）。"""

    symbol: str
    n: int
    gap_p50: float
    gap_p90: float
    gap_share: float
    over_p50: float
    over_p90: float


@dataclass(frozen=True, slots=True)
class ScenarioRow:
    """一种执行假设下的净 R。"""

    name: str
    extra_bp: float
    net_r: float
    note: str


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    """执行成本审计的产物。"""

    quotes: tuple[Quote, ...]
    gaps: dict[str, GapStats]
    rows: tuple[ScenarioRow, ...]
    base_r: float
    stop_pct: float
    n_samples: int
    generated_at: str


def spread_bp(*, bid: float, ask: float) -> float:
    """买卖价差（bp，按中间价）。"""
    if not (bid > 0.0 and ask > 0.0):
        raise ValueError(f"bid/ask 必须为正：{bid}/{ask}")
    if ask < bid:
        raise ValueError(f"盘口倒挂：bid={bid} > ask={ask}")
    mid = (bid + ask) / 2.0
    return (ask - bid) / mid * 10_000.0


def parse_quotes(
    payload: object, symbols: Sequence[str]
) -> tuple[Quote, ...]:
    """从 bookTicker 数组里取出目标品种，按 symbol 排序。"""
    if not isinstance(payload, list):
        raise TypeError("bookTicker 响应不是数组")
    wanted = set(symbols)
    quotes: dict[str, Quote] = {}
    for raw in cast(list[object], payload):
        if not isinstance(raw, dict):
            continue
        row = {
            str(key): value
            for key, value in cast(dict[object, object], raw).items()
        }
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or symbol not in wanted:
            continue
        quotes[symbol] = Quote(
            symbol=symbol,
            bid=float(str(row.get("bidPrice"))),
            ask=float(str(row.get("askPrice"))),
            time=int(str(row.get("time"))),
        )
    return tuple(quotes[symbol] for symbol in sorted(quotes))


def fetch_quotes(
    symbols: Sequence[str] = SYMBOLS,
    *,
    client: httpx.Client | None = None,
) -> tuple[Quote, ...]:
    """拉一次全市场盘口快照并落盘；只读端点，不需要签名。"""
    owned = client is None
    http = client or httpx.Client(timeout=20.0)
    try:
        response = http.get(f"{BASE_URL}/fapi/v1/ticker/bookTicker")
        response.raise_for_status()
        payload: object = response.json()
    finally:
        if owned:
            http.close()
    quotes = parse_quotes(payload, symbols)
    _save_snapshot(quotes)
    return quotes


def stop_fill(
    bars: Bars,
    entry_index: int,
    direction: int,
    *,
    stop_atr: float,
    horizon: int,
) -> StopFill | None:
    """止损出场的成交区间；非止损出场返回 None。

    - `gap_bp`：触发根开盘越过止损的幅度（下界，通常为 0）；
    - `overshoot_bp`：触发根盘中极值越过止损的幅度（上界，乐观假设下的最差成交）。
    """
    entry = float(bars.close[entry_index])
    atr = float(bars.atr[entry_index])
    if not (np.isfinite(atr) and atr > 0.0):
        return None
    risk = stop_atr * atr
    stop = entry - direction * risk
    target = entry + direction * atr
    outcome = simulate_barrier_arrays(
        bars.high,
        bars.low,
        bars.close,
        trigger_index=entry_index,
        direction=direction,
        entry=entry,
        stop=stop,
        target=target,
        spec=BarrierSpec(max_hold_bars=horizon, fee=0.0, slippage=0.0),
    )
    if outcome.kind is not BarrierKind.STOP:
        return None
    index = outcome.exit_index
    if direction < 0:
        gap = max(0.0, float(bars.open[index]) - stop)
        over = max(0.0, float(bars.high[index]) - stop)
    else:
        gap = max(0.0, stop - float(bars.open[index]))
        over = max(0.0, stop - float(bars.low[index]))
    return StopFill(
        gap_bp=gap / stop * 10_000.0,
        overshoot_bp=over / stop * 10_000.0,
    )


def stop_gap_bp(
    bars: Bars,
    entry_index: int,
    direction: int,
    *,
    stop_atr: float,
    horizon: int,
) -> float | None:
    """只取开盘穿价的便捷包装。"""
    fill = stop_fill(
        bars,
        entry_index,
        direction,
        stop_atr=stop_atr,
        horizon=horizon,
    )
    return None if fill is None else fill.gap_bp


def reprice_net_r(*, r_net: float, extra_bp: float, stop_pct: float) -> float:
    """额外成本（bp）折成 R 后从净 R 中扣除。"""
    if stop_pct <= 0.0:
        raise ValueError("stop_pct 必须为正")
    return r_net - (extra_bp / 10_000.0) / stop_pct


def scenario_rows(
    *,
    base_r: float,
    stop_pct: float,
    spread_p50: float,
    gap_p50: float,
) -> tuple[ScenarioRow, ...]:
    """三种执行假设：现状、taker 现实、maker 入场。"""
    taker_extra = spread_p50 + gap_p50
    maker_extra = taker_extra - (spread_p50 / 2.0 + 3.0)
    return (
        ScenarioRow(
            name="baseline",
            extra_bp=0.0,
            net_r=base_r,
            note="现行 14bp（fee 5 + 滑点 2，双边）",
        ),
        ScenarioRow(
            name="taker",
            extra_bp=taker_extra,
            net_r=reprice_net_r(
                r_net=base_r, extra_bp=taker_extra, stop_pct=stop_pct
            ),
            note="加点差全额 + 止损穿价中位数",
        ),
        ScenarioRow(
            name="maker_entry",
            extra_bp=maker_extra,
            net_r=reprice_net_r(
                r_net=base_r, extra_bp=maker_extra, stop_pct=stop_pct
            ),
            note="入场省半点差与 3bp fee（理论值，未计成交概率）",
        ),
    )


def evaluate(quotes: tuple[Quote, ...] | None = None) -> ExecutionReport:
    """汇总点差、穿价与重定价；网络失败时 `quotes` 可为空。"""
    live = quotes if quotes is not None else _safe_quotes()
    gaps: dict[str, GapStats] = {}
    pooled: list[float] = []
    for symbol in SYMBOLS:
        bars = _load_bars(symbol)
        if bars is None:
            continue
        pivots = _pivots(symbol)
        events = [
            event
            for event in detect_structure_breaks(
                pivots, bars.close, bars.atr
            )
            if event.direction < 0
            and event.kind.value == "bos"
        ]
        fills = [
            fill
            for fill in (
                stop_fill(bars, event.index, -1, stop_atr=1.0, horizon=60)
                for event in events
            )
            if fill is not None
        ]
        if not fills:
            continue
        gaps_bp = [item.gap_bp for item in fills]
        over_bp = [item.overshoot_bp for item in fills]
        pooled.extend(gaps_bp)
        gaps[symbol] = GapStats(
            symbol=symbol,
            n=len(fills),
            gap_p50=float(np.percentile(gaps_bp, 50)),
            gap_p90=float(np.percentile(gaps_bp, 90)),
            gap_share=float(np.mean([value > 0.0 for value in gaps_bp])),
            over_p50=float(np.percentile(over_bp, 50)),
            over_p90=float(np.percentile(over_bp, 90)),
        )
    samples, _ = load_samples()
    shorts = [item for item in samples if item.direction < 0]
    base_r = (
        float(np.mean([item.r_net for item in shorts])) if shorts else 0.0
    )
    stop_pct = (
        float(np.median([item.risk_pct for item in shorts]))
        if shorts
        else 0.0
    )
    spread_p50 = (
        float(np.median([spread_bp(bid=item.bid, ask=item.ask) for item in live]))
        if live
        else 0.0
    )
    gap_p50 = float(np.median(pooled)) if pooled else 0.0
    return ExecutionReport(
        quotes=live,
        gaps=gaps,
        rows=scenario_rows(
            base_r=base_r,
            stop_pct=stop_pct,
            spread_p50=spread_p50,
            gap_p50=gap_p50,
        ),
        base_r=base_r,
        stop_pct=stop_pct,
        n_samples=len(shorts),
        generated_at=datetime.now(UTC).isoformat(),
    )


def render_markdown(report: ExecutionReport) -> str:
    """渲染执行成本审计；先写“不是证据”，再给数字。"""
    spread_p50 = (
        float(np.median([spread_bp(bid=q.bid, ask=q.ask) for q in report.quotes]))
        if report.quotes
        else 0.0
    )
    lines = [
        "# L4 执行成本（`execution-cost-v1`）",
        "",
        "- 口径：`.memory/46-execution-cost.md`",
        "- **paper / 审计，不是证据**：不写台账、不产候选、不改信号",
        "- 点差是**一次实时快照**，不是历史分布；穿价是 gap 口径（下界）",
        "- 穿价只统计空头 BOS 的止损出场；止盈/时间出口不计",
        "- gap 与盘中极值构成真实成交价的上下界；真值在两者之间",
        f"- 样本：空头 {report.n_samples} 笔；止损中位 {report.stop_pct:.2%}",
        f"- 生成于 {report.generated_at}",
        "",
        "## 盘口快照",
        "",
        "| symbol | bid | ask | 点差 (bp) |",
        "| --- | ---: | ---: | ---: |",
    ]
    for quote in report.quotes:
        lines.append(
            f"| {quote.symbol} | {quote.bid:,.4f} | {quote.ask:,.4f} | "
            f"{spread_bp(bid=quote.bid, ask=quote.ask):.2f} |"
        )
    if not report.quotes:
        lines.append("| — | — | — | 快照缺失 |")

    lines += [
        "",
        f"点差中位：**{spread_p50:.2f} bp**",
        "",
        "## 止损穿价（gap，下界）",
        "",
        "| symbol | n | gap p50 | gap p90 | gap 占比 | 盘中 p50 | 盘中 p90 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for stats in report.gaps.values():
        lines.append(
            f"| {stats.symbol} | {stats.n} | {stats.gap_p50:.2f} | "
            f"{stats.gap_p90:.2f} | {stats.gap_share:.0%} | "
            f"{stats.over_p50:.2f} | {stats.over_p90:.2f} |"
        )

    lines += [
        "",
        "## 重定价（空头净 R）",
        "",
        "| 场景 | 额外成本 (bp) | 净 R | 说明 |",
        "| --- | ---: | ---: | --- |",
    ]
    for row in report.rows:
        lines.append(
            f"| {row.name} | {row.extra_bp:.1f} | {row.net_r:+.3f} | {row.note} |"
        )

    lines += [
        "",
        "## 判读",
        "",
        (
            "- 三行的差额就是“执行假设”的价格；baseline 与 taker 的差 = "
            "纸面收益里被 14bp 低估的部分。"
        ),
        (
            "- 穿价只取触发根开盘越过止损的幅度，**不含盘中冲击**；真实滑点"
            "更高，p90 比 p50 更接近坏日子。"
        ),
        "- 点差是快照：同一品种在亚洲时段、极端行情会显著变宽；不能当常数。",
        (
            "- maker 只省入场：止损永远 taker，收益上限就是半点差 + 3bp；"
            "且成交概率没有建模，负的额外成本只是理论值。"
        ),
        (
            "- gap 全为 0 说明 4h 上很少跳空越过止损；未测量的是触发根内的"
            "成交位置，盘中极值只是很松的上界，不能当滑点。"
        ),
        "- 未计保证金占用、强平、借币；空头样本来自已看窗口，不是 OOS。",
    ]
    return "\n".join(lines) + "\n"


def write_report(
    report: ExecutionReport, directory: Path = OUTPUT_DIR
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "generated_at": report.generated_at,
                "n_samples": report.n_samples,
                "stop_pct": report.stop_pct,
                "base_r": report.base_r,
                "quotes": [
                    {
                        "symbol": item.symbol,
                        "bid": item.bid,
                        "ask": item.ask,
                        "spread_bp": spread_bp(bid=item.bid, ask=item.ask),
                    }
                    for item in report.quotes
                ],
                "gaps": {
                    symbol: {
                        "n": stats.n,
                        "gap_p50": stats.gap_p50,
                        "gap_p90": stats.gap_p90,
                        "gap_share": stats.gap_share,
                        "over_p50": stats.over_p50,
                        "over_p90": stats.over_p90,
                    }
                    for symbol, stats in report.gaps.items()
                },
                "scenarios": [
                    {
                        "name": row.name,
                        "extra_bp": row.extra_bp,
                        "net_r": row.net_r,
                        "note": row.note,
                    }
                    for row in report.rows
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main() -> None:
    report = evaluate()
    path = write_report(report)
    print(f"written: {path}")
    for stats in report.gaps.values():
        print(
            f"{stats.symbol:<10} n={stats.n:<4} "
            f"gap={stats.gap_p50:4.1f}/{stats.gap_p90:4.1f}bp "
            f"over={stats.over_p50:4.1f}/{stats.over_p90:4.1f}bp"
        )
    for row in report.rows:
        print(f"{row.name:<12} +{row.extra_bp:5.1f}bp → {row.net_r:+.3f}R")


def _safe_quotes() -> tuple[Quote, ...]:
    try:
        return fetch_quotes()
    except (httpx.HTTPError, ValueError, TypeError):
        return ()


def _save_snapshot(quotes: Sequence[Quote]) -> None:
    if not quotes:
        return
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "quotes": [
            {"symbol": item.symbol, "bid": item.bid, "ask": item.ask,
             "time": item.time}
            for item in quotes
        ],
    }
    (SNAP_DIR / f"book_{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_bars(symbol: str) -> Bars | None:
    path = Path(f".data/klines/usdm/{symbol}_{INTERVAL}.parquet")
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if len(raw) < 500:
        return None
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    return Bars(
        times=raw["time"].to_numpy(dtype=np.int64),
        open=raw["open"].to_numpy(dtype=np.float64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )


def _pivots(symbol: str) -> tuple[ZigzagPivot, ...]:
    path = Path(f".data/klines/usdm/{symbol}_{INTERVAL}.parquet")
    raw = pd.read_parquet(path).reset_index(drop=True)
    return tuple(zigzag_indicator(raw, atr_multiple=1.0, period=8).pivots)


if __name__ == "__main__":
    main()
