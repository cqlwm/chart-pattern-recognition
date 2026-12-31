"""出口轴对比：固定止盈 vs 移动止损（诊断）。

同一批订单块入场、同一止损宽度，只换出口：

- `fixed_3r`：止盈 = 3×风险（用户要求的 RR≥3）；
- `fixed_10p`：止盈 = 入场价 +10%（上一轮唯一为正的格子，作参照）；
- `trail_2atr`：无固定止盈，止损 = `max(原止损, 持仓最高价 − 2×入场ATR)`，
  只上移不下移，收盘更新、下一根生效。

止损宽度跑 1.5% 与 3% 两档，用来看"让利润奔跑"是否真的把盈亏比抬起来。

账本：$10,000 账户、每笔固定风险 $100、不滚动复利。
只读 `.data/*.parquet`，写 `.data/trade-review/TRAILING_EXITS.md/.json`；
不写 evidence、不追加台账、不改 Tier。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from ..analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockSetup,
    detect_order_block_events,
)
from ..analysis.pools import TargetRule
from ..core.atr import atr_series
from .corpus import spot_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")

_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_INTERVALS = ("1h", "4h")
_START = "2018-01-01"

_ACCOUNT = 10_000.0
_RISK_FRACTION = 0.01
_RISK_DOLLARS = _ACCOUNT * _RISK_FRACTION
_FEE = 0.0005
_SLIPPAGE = 0.0002
_MAX_HOLD = 1000

_KIND_TARGET = "target"
_KIND_STOP = "stop"
_KIND_TIMEOUT = "timeout"
_KIND_OPEN = "open"

_ROLE_PRIMARY = "primary"
_ROLE_CONTROL = "control"

type ExitKind = Literal["fixed_r", "fixed_pct", "trail"]

__all__ = [
    "Variant",
    "simulate_fixed",
    "simulate_trailing",
]


@dataclass(frozen=True, slots=True)
class Variant:
    """一档出口。"""

    name: str
    stop_pct: float
    kind: ExitKind
    param: float


_VARIANTS: tuple[Variant, ...] = (
    Variant(name="stop1.5_fixed_3r", stop_pct=0.015, kind="fixed_r", param=3.0),
    Variant(name="stop1.5_trail_2atr", stop_pct=0.015, kind="trail", param=2.0),
    Variant(name="stop3_fixed_3r", stop_pct=0.03, kind="fixed_r", param=3.0),
    Variant(name="stop3_trail_2atr", stop_pct=0.03, kind="trail", param=2.0),
    Variant(name="stop3_trail_4atr", stop_pct=0.03, kind="trail", param=4.0),
    Variant(name="stop3_trail_6atr", stop_pct=0.03, kind="trail", param=6.0),
    Variant(name="stop3_fixed_10p", stop_pct=0.03, kind="fixed_pct", param=0.10),
)


@dataclass(frozen=True, slots=True)
class Entry:
    """一个入场点（订单块本体或同色对照）。"""

    symbol: str
    interval: str
    role: str
    direction: int
    trigger_index: int
    trigger_time: int
    entry: float
    atr: float


@dataclass(frozen=True, slots=True)
class TradeResult:
    """一笔交易的美元账本。"""

    variant: str
    role: str
    symbol: str
    interval: str
    direction: int
    kind: str
    net: float
    fee: float
    bars: int
    trigger_time: int


@dataclass(frozen=True, slots=True)
class Stat:
    """一档出口 × 一个角色的汇总。"""

    n: int
    win_rate: float
    avg_win: float
    avg_loss: float
    avg_fee: float
    expectancy: float
    ci_low: float
    ci_high: float
    realized_rr: float
    profit_factor: float
    break_even: float
    median_bars: float
    timeout_share: float
    mean_long: float | None
    mean_short: float | None
    train_mean: float | None
    holdout_mean: float | None
    positive_symbols: int
    total_symbols: int
    mean_1h: float | None
    mean_4h: float | None


def main() -> None:
    entries = _collect_entries()
    if not entries:
        print("没有入场，未写入报告")
        return
    results = _run(entries)
    rows: list[tuple[str, str, Stat]] = []
    for variant in _VARIANTS:
        for role in (_ROLE_PRIMARY, _ROLE_CONTROL):
            rows.append((variant.name, role, _summarize(variant.name, role, results)))
    _write(rows, len(entries))
    for variant, role, item in rows:
        if role != _ROLE_PRIMARY:
            continue
        print(
            f"{variant:<20} n={item.n:<6} win={item.win_rate:.1%} "
            f"avgW=${item.avg_win:7.2f} avgL=${item.avg_loss:6.2f} "
            f"RR={item.realized_rr:4.2f} fee=${item.avg_fee:5.2f} "
            f"EV=${item.expectancy:7.2f} CI=[{item.ci_low:7.2f},{item.ci_high:7.2f}] "
            f"train/hold={item.train_mean:6.1f}/{item.holdout_mean:6.1f} "
            f"sym+={item.positive_symbols}/{item.total_symbols} "
            f"1h/4h={item.mean_1h:6.1f}/{item.mean_4h:6.1f}"
        )


def _collect_entries() -> list[Entry]:
    spec = replace(
        DEFAULT_ORDER_BLOCK_SPEC,
        target_rule=TargetRule.FIXED_2R,
        max_hold_bars=_MAX_HOLD,
    )
    entries: list[Entry] = []
    for symbol in _SYMBOLS:
        for interval in _INTERVALS:
            frame = _load_frame(symbol, interval)
            if frame is None:
                continue
            atr = atr_series(
                frame["high"].to_numpy(dtype=np.float64),
                frame["low"].to_numpy(dtype=np.float64),
                frame["close"].to_numpy(dtype=np.float64),
                period=8,
            )
            events, _ = detect_order_block_events(
                frame, atr, symbol=symbol, interval=interval, spec=spec
            )
            for event in events:
                entries.append(_entry(event.block))
                if event.control is not None:
                    entries.append(_entry(event.control))
    return entries


def _entry(setup: OrderBlockSetup) -> Entry:
    return Entry(
        symbol=setup.symbol,
        interval=setup.interval,
        role=setup.role.value,
        direction=setup.direction,
        trigger_index=setup.trigger_index,
        trigger_time=setup.trigger_time,
        entry=setup.entry_price,
        atr=setup.atr,
    )


def _load_frame(symbol: str, interval: str) -> pd.DataFrame | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    frame = pd.read_parquet(path).reset_index(drop=True)
    start = int(pd.Timestamp(_START, tz="UTC").timestamp())
    return frame[frame["time"] >= start].reset_index(drop=True)


def _run(entries: Sequence[Entry]) -> list[TradeResult]:
    frames: dict[tuple[str, str], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    results: list[TradeResult] = []
    for entry in entries:
        key = (entry.symbol, entry.interval)
        if key not in frames:
            frame = _load_frame(entry.symbol, entry.interval)
            assert frame is not None
            frames[key] = (
                frame["high"].to_numpy(dtype=np.float64),
                frame["low"].to_numpy(dtype=np.float64),
                frame["close"].to_numpy(dtype=np.float64),
            )
        high, low, close = frames[key]
        for variant in _VARIANTS:
            stop = entry.entry * (1.0 - entry.direction * variant.stop_pct)
            risk = entry.direction * (entry.entry - stop)
            if variant.kind == "fixed_r":
                kind, exit_price, bars = simulate_fixed(
                    high,
                    low,
                    close,
                    trigger=entry.trigger_index,
                    direction=entry.direction,
                    stop=stop,
                    target=entry.entry + entry.direction * variant.param * risk,
                )
            elif variant.kind == "fixed_pct":
                kind, exit_price, bars = simulate_fixed(
                    high,
                    low,
                    close,
                    trigger=entry.trigger_index,
                    direction=entry.direction,
                    stop=stop,
                    target=entry.entry * (1.0 + entry.direction * variant.param),
                )
            else:
                kind, exit_price, bars = simulate_trailing(
                    high,
                    low,
                    close,
                    trigger=entry.trigger_index,
                    direction=entry.direction,
                    stop=stop,
                    atr=entry.atr,
                    multiple=variant.param,
                )
            if kind == _KIND_OPEN:
                continue
            notional = _RISK_DOLLARS / variant.stop_pct
            fee = notional * (2.0 * _FEE + 2.0 * _SLIPPAGE)
            gross = entry.direction * (exit_price - entry.entry) / entry.entry * notional
            results.append(
                TradeResult(
                    variant=variant.name,
                    role=entry.role,
                    symbol=entry.symbol,
                    interval=entry.interval,
                    direction=entry.direction,
                    kind=kind,
                    net=gross - fee,
                    fee=fee,
                    bars=bars,
                    trigger_time=entry.trigger_time,
                )
            )
    return results


def _window(
    close: np.ndarray,
    trigger: int,
    max_hold: int,
) -> tuple[int, int] | None:
    start = trigger + 1
    if start >= close.shape[0]:
        return None
    return start, min(close.shape[0] - 1, trigger + max_hold)


def simulate_fixed(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    trigger: int,
    direction: int,
    stop: float,
    target: float,
    max_hold: int = _MAX_HOLD,
) -> tuple[str, float, int]:
    window = _window(close, trigger, max_hold)
    if window is None:
        return _KIND_OPEN, float(close[-1]), 0
    start, end = window
    seg_high = high[start : end + 1]
    seg_low = low[start : end + 1]
    if direction > 0:
        stop_hit = seg_low <= stop
        take_hit = seg_high >= target
    else:
        stop_hit = seg_high >= stop
        take_hit = seg_low <= target

    stop_at = int(np.argmax(stop_hit)) if bool(stop_hit.any()) else None
    take_at = int(np.argmax(take_hit)) if bool(take_hit.any()) else None
    if stop_at is not None and (take_at is None or stop_at <= take_at):
        return _KIND_STOP, stop, stop_at + 1
    if take_at is not None:
        return _KIND_TARGET, target, take_at + 1
    if trigger + max_hold <= close.shape[0] - 1:
        return _KIND_TIMEOUT, float(close[end]), end - trigger
    return _KIND_OPEN, float(close[-1]), 0


def simulate_trailing(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    trigger: int,
    direction: int,
    stop: float,
    atr: float,
    multiple: float,
    max_hold: int = _MAX_HOLD,
) -> tuple[str, float, int]:
    window = _window(close, trigger, max_hold)
    if window is None:
        return _KIND_OPEN, float(close[-1]), 0
    start, end = window
    seg_high = high[start : end + 1]
    seg_low = low[start : end + 1]

    if direction > 0:
        running = np.maximum.accumulate(seg_high)
        trail = np.maximum(stop, running - multiple * atr)
        trail_prev = np.empty_like(trail)
        trail_prev[0] = stop
        trail_prev[1:] = trail[:-1]
        hit = seg_low <= trail_prev
    else:
        running = np.minimum.accumulate(seg_low)
        trail = np.minimum(stop, running + multiple * atr)
        trail_prev = np.empty_like(trail)
        trail_prev[0] = stop
        trail_prev[1:] = trail[:-1]
        hit = seg_high >= trail_prev

    if bool(hit.any()):
        position = int(np.argmax(hit))
        return _KIND_STOP, float(trail_prev[position]), position + 1
    if trigger + max_hold <= close.shape[0] - 1:
        return _KIND_TIMEOUT, float(close[end]), end - trigger
    return _KIND_OPEN, float(close[-1]), 0


def _summarize(variant: str, role: str, results: Sequence[TradeResult]) -> Stat:
    closed = [item for item in results if item.variant == variant and item.role == role]
    if not closed:
        return Stat(
            n=0,
            win_rate=0.0,
            avg_win=0.0,
            avg_loss=0.0,
            avg_fee=0.0,
            expectancy=0.0,
            ci_low=0.0,
            ci_high=0.0,
            realized_rr=0.0,
            profit_factor=0.0,
            break_even=0.0,
            median_bars=0.0,
            timeout_share=0.0,
            mean_long=None,
            mean_short=None,
            train_mean=None,
            holdout_mean=None,
            positive_symbols=0,
            total_symbols=0,
            mean_1h=None,
            mean_4h=None,
        )
    nets = np.array([item.net for item in closed], dtype=np.float64)
    wins = nets[nets > 0.0]
    losses = nets[nets <= 0.0]
    avg_win = float(wins.mean()) if wins.size else 0.0
    avg_loss = abs(float(losses.mean())) if losses.size else 0.0
    break_even = avg_loss / (avg_win + avg_loss) if avg_win + avg_loss > 0.0 else 0.0
    se = float(nets.std(ddof=1) / math.sqrt(nets.size)) if nets.size > 1 else 0.0
    mean = float(nets.mean())

    by_symbol: dict[str, list[float]] = {}
    for item in closed:
        by_symbol.setdefault(item.symbol, []).append(item.net)
    positive = sum(1 for values in by_symbol.values() if float(np.mean(values)) > 0.0)

    def mean_of(values: list[float]) -> float | None:
        return float(np.mean(values)) if values else None

    ordered = sorted(closed, key=lambda item: item.trigger_time)
    split = min(max(int(len(ordered) * 0.7), 1), len(ordered))
    train = [item.net for item in ordered[:split]]
    holdout = [item.net for item in ordered[split:]] or train

    return Stat(
        n=int(nets.size),
        win_rate=float(wins.size / nets.size),
        avg_win=avg_win,
        avg_loss=avg_loss,
        avg_fee=float(np.mean([item.fee for item in closed])),
        expectancy=mean,
        ci_low=mean - 1.96 * se,
        ci_high=mean + 1.96 * se,
        realized_rr=avg_win / avg_loss if avg_loss > 0.0 else 0.0,
        profit_factor=(
            float(wins.sum() / abs(losses.sum())) if losses.size and losses.sum() != 0.0 else 0.0
        ),
        break_even=break_even,
        median_bars=float(np.median([item.bars for item in closed])),
        timeout_share=float(np.mean([item.kind == _KIND_TIMEOUT for item in closed])),
        mean_long=mean_of([item.net for item in closed if item.direction > 0]),
        mean_short=mean_of([item.net for item in closed if item.direction < 0]),
        train_mean=float(np.mean(train)) if train else None,
        holdout_mean=float(np.mean(holdout)) if holdout else None,
        positive_symbols=positive,
        total_symbols=len(by_symbol),
        mean_1h=mean_of([item.net for item in closed if item.interval == "1h"]),
        mean_4h=mean_of([item.net for item in closed if item.interval == "4h"]),
    )


def _write(rows: Sequence[tuple[str, str, Stat]], entry_count: int) -> None:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 出口轴对比：固定止盈 vs 移动止损（诊断）",
        "",
        f"- 账户 ${_ACCOUNT:,.0f}，每笔固定风险 ${_RISK_DOLLARS:,.0f}（{_RISK_FRACTION:.0%}），不滚动复利",
        f"- 成本：手续费 {_FEE:.2%} + 滑点 {_SLIPPAGE:.2%}，双边共 {(2 * _FEE + 2 * _SLIPPAGE):.2%}",
        f"- 入场：SMC2 订单块，{entry_count:,} 个入场点（含同色对照）",
        "`trail_2atr`：止损 = `max(原止损, 持仓最高价 − 2×入场ATR)`，收盘更新、下一根生效，只上移不下移",
        f"- 时间屏障：{_MAX_HOLD} 根；同根双触按止损；按屏障价成交",
        "- 置信区间为解析近似（±1.96×SE），**未校正持仓重叠**",
        f"- 生成于 {datetime.now(UTC).isoformat()}",
        "",
        "| 出口 | 角色 | n | 胜率 | 平均盈利 | 平均亏损 | 实现 RR | 盈利因子 | 手续费 | 单笔期望 | 95% CI | 平衡胜率 | train / holdout | 正品种 | 1h / 4h | 中位持仓 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for variant, role, item in rows:
        if item.n == 0:
            continue
        ci = f"[${item.ci_low:,.2f}, ${item.ci_high:,.2f}]"
        split = f"${item.train_mean:,.2f} / ${item.holdout_mean:,.2f}"
        interval = f"${item.mean_1h:,.2f} / ${item.mean_4h:,.2f}"
        lines.append(
            f"| {variant} | {role} | {item.n:,} | {item.win_rate:.1%} | "
            f"${item.avg_win:,.2f} | ${item.avg_loss:,.2f} | **{item.realized_rr:.2f}** | "
            f"{item.profit_factor:.2f} | ${item.avg_fee:,.2f} | **${item.expectancy:,.2f}** | "
            f"{ci} | {item.break_even:.1%} | {split} | "
            f"{item.positive_symbols}/{item.total_symbols} | {interval} | {item.median_bars:.0f} |"
        )
    path = _OUTPUT_DIR / "TRAILING_EXITS.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "account": _ACCOUNT,
        "risk_dollars": _RISK_DOLLARS,
        "fee": _FEE,
        "slippage": _SLIPPAGE,
        "max_hold_bars": _MAX_HOLD,
        "entries": entry_count,
        "rows": [
            {
                "variant": variant,
                "role": role,
                "n": item.n,
                "win_rate": item.win_rate,
                "avg_win": item.avg_win,
                "avg_loss": item.avg_loss,
                "realized_rr": item.realized_rr,
                "profit_factor": item.profit_factor,
                "avg_fee": item.avg_fee,
                "expectancy": item.expectancy,
                "ci_low": item.ci_low,
                "ci_high": item.ci_high,
                "break_even": item.break_even,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "total_symbols": item.total_symbols,
                "mean_1h": item.mean_1h,
                "mean_4h": item.mean_4h,
                "median_bars": item.median_bars,
                "timeout_share": item.timeout_share,
            }
            for variant, role, item in rows
        ],
    }
    (path.with_suffix(".json")).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"written: {path}")


if __name__ == "__main__":
    main()
