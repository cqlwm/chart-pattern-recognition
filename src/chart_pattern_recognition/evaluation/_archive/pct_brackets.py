"""固定百分比括号的美元账本（诊断）。

同一批订单块入场，只换止损/止盈：

- `structure_2r`：结构止损（区间外侧 0.25 ATR）+ 2R 目标（现行口径）；
- `pct_3_1` / `pct_5_2` / `pct_10_3`：止损、止盈都按入场价的百分比。

账本口径：$10,000 账户，每笔固定风险 1%（$100），不滚动复利。
名义仓位 = 风险金额 / 止损百分比；手续费 = 名义仓位 × 0.14%（双边）。

每档括号同时跑"订单块本体"与"同腿同色 K 线"对照，用来区分
"括号变宽带来的漂移收益"与"订单块标签本身的信息"。

只读 `.data/*.parquet`，写 `.data/trade-review/PCT_BRACKETS.md/.json`；
不写 evidence、不追加台账、不改 Tier。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ...analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockSetup,
    detect_order_block_events,
)
from ...analysis.pools import TargetRule
from ...core.atr import atr_series
from ..corpus import spot_path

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


@dataclass(frozen=True, slots=True)
class Bracket:
    """一档括号。"""

    name: str
    stop_pct: float | None = None
    target_pct: float | None = None
    target_r: float | None = None

    def levels(self, entry: float, direction: int, structural_stop: float) -> tuple[float, float]:
        stop = (
            structural_stop
            if self.stop_pct is None
            else entry * (1.0 - direction * self.stop_pct)
        )
        if self.target_r is not None:
            risk = direction * (entry - stop)
            target = entry + direction * self.target_r * risk
        else:
            assert self.target_pct is not None
            target = entry * (1.0 + direction * self.target_pct)
        return stop, target


_BRACKETS: tuple[Bracket, ...] = (
    Bracket(name="structure_2r", target_r=2.0),
    Bracket(name="pct_3_1", stop_pct=0.01, target_pct=0.03),
    Bracket(name="pct_5_2", stop_pct=0.02, target_pct=0.05),
    Bracket(name="pct_10_3", stop_pct=0.03, target_pct=0.10),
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
    structural_stop: float


@dataclass(frozen=True, slots=True)
class TradeResult:
    """一笔交易的美元账本。"""

    bracket: str
    role: str
    symbol: str
    interval: str
    kind: str
    net: float
    gross: float
    fee: float
    notional: float
    bars: int
    trigger_time: int
    direction: int


@dataclass(frozen=True, slots=True)
class Stat:
    """一档括号 × 一个角色的汇总。"""

    n: int
    win_rate: float
    avg_win: float
    avg_loss: float
    avg_fee: float
    expectancy: float
    ci_low: float
    ci_high: float
    total: float
    median_bars: float
    timeout_share: float
    break_even: float
    positive_symbols: int
    total_symbols: int
    mean_1h: float | None
    mean_4h: float | None
    mean_long: float | None
    mean_short: float | None
    train_mean: float | None
    holdout_mean: float | None


def main() -> None:
    entries = _collect_entries()
    if not entries:
        print("没有入场，未写入报告")
        return
    results = _run(entries)
    rows: list[tuple[str, str, Stat]] = []
    for bracket in _BRACKETS:
        for role in (_ROLE_PRIMARY, _ROLE_CONTROL):
            rows.append((bracket.name, role, _summarize(bracket.name, role, results)))
    _write(rows, len(entries), len({(item.symbol, item.interval) for item in entries}))
    _print(rows)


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
        structural_stop=setup.stop_price,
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
        for bracket in _BRACKETS:
            stop, target = bracket.levels(entry.entry, entry.direction, entry.structural_stop)
            kind, exit_price, bars = _simulate(
                high,
                low,
                close,
                trigger=entry.trigger_index,
                direction=entry.direction,
                stop=stop,
                target=target,
            )
            if kind == _KIND_OPEN:
                continue
            risk_pct = abs(entry.entry - stop) / entry.entry
            notional = _RISK_DOLLARS / risk_pct
            fee = notional * (2.0 * _FEE + 2.0 * _SLIPPAGE)
            gross = entry.direction * (exit_price - entry.entry) / entry.entry * notional
            results.append(
                TradeResult(
                    bracket=bracket.name,
                    role=entry.role,
                    symbol=entry.symbol,
                    interval=entry.interval,
                    kind=kind,
                    net=gross - fee,
                    gross=gross,
                    fee=fee,
                    notional=notional,
                    bars=bars,
                    trigger_time=entry.trigger_time,
                    direction=entry.direction,
                )
            )
    return results


def _simulate(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    trigger: int,
    direction: int,
    stop: float,
    target: float,
) -> tuple[str, float, int]:
    n = int(close.shape[0])
    start = trigger + 1
    if start >= n:
        return _KIND_OPEN, float(close[-1]), 0
    end = min(n - 1, trigger + _MAX_HOLD)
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
    if trigger + _MAX_HOLD <= n - 1:
        return _KIND_TIMEOUT, float(close[end]), end - trigger
    return _KIND_OPEN, float(close[-1]), 0


def _summarize(bracket: str, role: str, results: Sequence[TradeResult]) -> Stat:
    closed = [item for item in results if item.bracket == bracket and item.role == role]
    if not closed:
        return Stat(
            0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
            0, 0, None, None, None, None, None, None,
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

    def interval_mean(name: str) -> float | None:
        values = [item.net for item in closed if item.interval == name]
        return float(np.mean(values)) if values else None

    def direction_mean(value: int) -> float | None:
        values = [item.net for item in closed if item.direction == value]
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
        total=float(nets.sum()),
        median_bars=float(np.median([item.bars for item in closed])),
        timeout_share=float(np.mean([item.kind == _KIND_TIMEOUT for item in closed])),
        break_even=break_even,
        positive_symbols=positive,
        total_symbols=len(by_symbol),
        mean_1h=interval_mean("1h"),
        mean_4h=interval_mean("4h"),
        mean_long=direction_mean(1),
        mean_short=direction_mean(-1),
        train_mean=float(np.mean(train)) if train else None,
        holdout_mean=float(np.mean(holdout)) if holdout else None,
    )


def _write(
    rows: Sequence[tuple[str, str, Stat]],
    entry_count: int,
    dataset_count: int,
) -> None:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 固定百分比括号的美元账本（诊断）",
        "",
        f"- 账户 ${_ACCOUNT:,.0f}，每笔固定风险 ${_RISK_DOLLARS:,.0f}（{_RISK_FRACTION:.0%}），不滚动复利",
        f"- 成本：手续费 {_FEE:.2%} + 滑点 {_SLIPPAGE:.2%}，双边共 {(2 * _FEE + 2 * _SLIPPAGE):.2%}",
        f"- 入场：SMC2 订单块（{dataset_count} 个数据集，{entry_count:,} 个入场点，含同色对照）",
        f"- 时间屏障：{_MAX_HOLD} 根；同根双触按止损；按屏障价成交",
        "- 置信区间为解析近似（±1.96×SE），**未校正持仓重叠**，真实区间更宽",
        f"- 生成于 {datetime.now(UTC).isoformat()}",
        "",
        "| 括号 | 角色 | n | 胜率 | 平均盈利 | 平均亏损 | 手续费 | 单笔期望 | 95% CI | 平衡胜率 | 多 / 空 | train / holdout | 正品种 | 1h / 4h |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for bracket, role, item in rows:
        ci = f"[${item.ci_low:,.2f}, ${item.ci_high:,.2f}]"
        interval = (
            f"${item.mean_1h:,.2f} / ${item.mean_4h:,.2f}"
            if item.mean_1h is not None and item.mean_4h is not None
            else "—"
        )
        directional = (
            f"${item.mean_long:,.2f} / ${item.mean_short:,.2f}"
            if item.mean_long is not None and item.mean_short is not None
            else "—"
        )
        split = (
            f"${item.train_mean:,.2f} / ${item.holdout_mean:,.2f}"
            if item.train_mean is not None and item.holdout_mean is not None
            else "—"
        )
        lines.append(
            f"| {bracket} | {role} | {item.n:,} | {item.win_rate:.1%} | "
            f"${item.avg_win:,.2f} | ${item.avg_loss:,.2f} | ${item.avg_fee:,.2f} | "
            f"**${item.expectancy:,.2f}** | {ci} | {item.break_even:.1%} | "
            f"{directional} | {split} | {item.positive_symbols}/{item.total_symbols} | {interval} |"
        )
    path = _OUTPUT_DIR / "PCT_BRACKETS.md"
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
                "bracket": bracket,
                "role": role,
                "n": item.n,
                "win_rate": item.win_rate,
                "avg_win": item.avg_win,
                "avg_loss": item.avg_loss,
                "avg_fee": item.avg_fee,
                "expectancy": item.expectancy,
                "ci_low": item.ci_low,
                "ci_high": item.ci_high,
                "total": item.total,
                "median_bars": item.median_bars,
                "timeout_share": item.timeout_share,
                "break_even": item.break_even,
                "positive_symbols": item.positive_symbols,
                "total_symbols": item.total_symbols,
                "mean_1h": item.mean_1h,
                "mean_4h": item.mean_4h,
                "mean_long": item.mean_long,
                "mean_short": item.mean_short,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
            }
            for bracket, role, item in rows
        ],
    }
    (path.with_suffix(".json")).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"written: {path}")


def _print(rows: Sequence[tuple[str, str, Stat]]) -> None:
    for bracket, role, item in rows:
        print(
            f"{bracket:<13} {role:<8} n={item.n:<6} win={item.win_rate:.1%} "
            f"fee=${item.avg_fee:6.2f} EV=${item.expectancy:7.2f} "
            f"CI=[{item.ci_low:7.2f},{item.ci_high:7.2f}] "
            f"BE={item.break_even:.1%} sym+={item.positive_symbols}/{item.total_symbols} "
            f"L/S={item.mean_long:.1f}/{item.mean_short:.1f} "
            f"train/hold={item.train_mean:.1f}/{item.holdout_mean:.1f}"
        )


if __name__ == "__main__":
    main()
