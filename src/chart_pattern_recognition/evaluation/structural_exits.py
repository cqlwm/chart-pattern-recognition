"""结构出场对照：同一批 1d→4h 突破回抽事件，替换止盈止损方式。

对比：

- 固定 3R（对照）；
- 前高/前低目标；
- 整理区间测量幅度目标；
- AlphaValue 反向穿越退出；
- 4h 结构跟踪（收盘跌破最后一个 HL / 升破最后一个 LH）。

入场固定为回抽收盘；另加“突破收盘直接入场”作为追价对照。
R 以入场到结构止损的距离归一，成本按风险距离折算。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.atr import atr_series
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .trend_breakout_retest import (
    BreakoutEvent,
    load_trend_bars,
    scan_timeframes,
)

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_MAX_BARS = 72


class EntryPoint(StrEnum):
    RETEST = "retest"
    BREAKOUT = "breakout"


class ExitKind(StrEnum):
    FIXED_3R = "fixed_3r"
    PRIOR_SWING = "prior_swing"
    MEASURED = "measured_move"
    ALPHA_CROSS = "alpha_cross"
    STRUCTURE_TRAIL = "structure_trail"


@dataclass(frozen=True, slots=True)
class StructuralTrade:
    """一个事件 × 入场 × 出场的结果。"""

    symbol: str
    direction: int
    entry_point: EntryPoint
    exit_kind: ExitKind
    entry_time: int
    entry: float
    stop: float
    target: float | None
    risk_atr: float
    cost_r: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float
    mfe_r: float
    mae_r: float


@dataclass(frozen=True, slots=True)
class StructuralSummary:
    """一个入场 × 出场变体的聚合。"""

    entry_point: EntryPoint
    exit_kind: ExitKind
    n: int
    win_rate: float | None
    mean_r: float | None
    median_r: float | None
    train_mean: float | None
    holdout_mean: float | None
    mean_bars: float | None
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mfe_capture: float | None


@dataclass(frozen=True, slots=True)
class StructuralStudy:
    trades: tuple[StructuralTrade, ...]
    summaries: tuple[StructuralSummary, ...]
    events: int


def build_events(
    data_dir: Path,
) -> tuple[list[BreakoutEvent], dict[str, pd.DataFrame]]:
    """1d 趋势 + 4h 入场的事件；返回事件与 4h 行情。"""
    events: list[BreakoutEvent] = []
    frames: dict[str, pd.DataFrame] = {}
    for path in sorted(data_dir.glob("*_4h.parquet")):
        symbol = path.stem.rsplit("_", 1)[0]
        bars = pd.read_parquet(path).reset_index(drop=True)
        trend = load_trend_bars(data_dir, symbol, "1d")
        found, _ = scan_timeframes(
            symbol,
            bars,
            trend,
            entry_interval="4h",
            trend_interval="1d",
        )
        events.extend(found)
        frames[symbol] = bars
    return events, frames


def run_study(
    events: Sequence[BreakoutEvent],
    frames: dict[str, pd.DataFrame],
) -> StructuralStudy:
    """跑全部入场 × 出场。"""
    trades: list[StructuralTrade] = []
    cache: dict[str, _SymbolArrays] = {}
    for event in events:
        bars = frames[event.symbol]
        arrays = cache.get(event.symbol)
        if arrays is None:
            arrays = _prepare_symbol(bars)
            cache[event.symbol] = arrays
        prep = _Prepared(bars, event, arrays)
        for entry_point, index, entry, stop in _entries(prep, event):
            for kind in ExitKind:
                trade = _simulate(prep, entry_point, index, entry, stop, kind)
                if trade is not None:
                    trades.append(trade)
    summaries = tuple(
        _summary(entry_point, kind, trades)
        for entry_point in EntryPoint
        for kind in ExitKind
    )
    return StructuralStudy(tuple(trades), summaries, len(events))


@dataclass(frozen=True, slots=True)
class _SymbolArrays:
    atr: np.ndarray
    alpha: np.ndarray
    trend: np.ndarray
    last_low: np.ndarray
    last_high: np.ndarray
    pivots: tuple[ZigzagPivot, ...]


@dataclass(frozen=True, slots=True)
class _Prepared:
    bars: pd.DataFrame
    event: BreakoutEvent
    arrays: _SymbolArrays

    @property
    def high(self) -> np.ndarray:
        return self.bars["high"].to_numpy(dtype=np.float64)

    @property
    def low(self) -> np.ndarray:
        return self.bars["low"].to_numpy(dtype=np.float64)

    @property
    def close(self) -> np.ndarray:
        return self.bars["close"].to_numpy(dtype=np.float64)


def _prepare_symbol(bars: pd.DataFrame) -> _SymbolArrays:
    atr = atr_series(
        bars["high"], bars["low"], bars["close"], period=8
    )
    result = zigzag_indicator(bars)
    frame = result.df
    pivots = tuple(result.pivots)
    return _SymbolArrays(
        atr=np.asarray(atr, dtype=np.float64),
        alpha=frame["alpha_value"].to_numpy(dtype=np.float64),
        trend=frame["trend"].to_numpy(dtype=np.float64),
        last_low=_last_pivot_series(pivots, len(bars), PivotKind.LOW),
        last_high=_last_pivot_series(pivots, len(bars), PivotKind.HIGH),
        pivots=pivots,
    )


def _last_pivot_series(
    pivots: Sequence[ZigzagPivot],
    n: int,
    kind: PivotKind,
) -> np.ndarray:
    values = np.full(n, np.nan, dtype=np.float64)
    for pivot in pivots:
        if pivot.confirm_index is None or pivot.kind is not kind:
            continue
        values[pivot.confirm_index] = pivot.price
    return pd.Series(values).ffill().to_numpy(dtype=np.float64)


def _entries(
    prep: _Prepared,
    event: BreakoutEvent,
) -> list[tuple[EntryPoint, int, float, float]]:
    """返回 (入场, 下标, 价格, 止损)；突破入场只用突破根已知结构。"""
    close = prep.close
    high = prep.high
    low = prep.low
    atr = prep.arrays.atr
    breakout = event.breakout_index
    direction = event.direction
    breakout_stop = (
        min(float(low[breakout]), event.level) - 0.25 * float(atr[breakout])
        if direction > 0
        else max(float(high[breakout]), event.level) + 0.25 * float(atr[breakout])
    )
    return [
        (
            EntryPoint.RETEST,
            event.retest_index,
            float(close[event.retest_index]),
            event.structural_stop,
        ),
        (
            EntryPoint.BREAKOUT,
            breakout,
            float(close[breakout]),
            breakout_stop,
        ),
    ]


def _simulate(
    prep: _Prepared,
    entry_point: EntryPoint,
    entry_index: int,
    entry: float,
    stop: float,
    kind: ExitKind,
) -> StructuralTrade | None:
    event = prep.event
    direction = event.direction
    risk = direction * (entry - stop)
    if risk <= 0.0:
        return None
    atr = float(prep.arrays.atr[entry_index])
    if not isfinite(atr) or atr <= 0.0:
        return None
    target = _target(prep, entry_index, entry, stop, kind)
    if kind in (ExitKind.PRIOR_SWING, ExitKind.MEASURED) and target is None:
        return None
    if target is not None and direction * (target - entry) <= 0.0:
        return None
    alpha = prep.arrays.alpha
    last_low, last_high = prep.arrays.last_low, prep.arrays.last_high
    high, low, close = prep.high, prep.low, prep.close
    end = min(len(prep.bars) - 1, entry_index + _MAX_BARS)
    config = DEFAULT_EPISODE_CONFIG
    cost = entry * (2.0 * config.fee + 2.0 * config.slippage) / risk

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - entry_index
    for index in range(entry_index + 1, end + 1):
        if (direction > 0 and low[index] <= stop) or (
            direction < 0 and high[index] >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - entry_index
            break
        if target is not None:
            hit = (
                high[index] >= target if direction > 0 else low[index] <= target
            )
            if hit:
                exit_reason = "target"
                exit_price = target
                bars_held = index - entry_index
                break
        if kind is ExitKind.ALPHA_CROSS and isfinite(alpha[index]):
            crossed = (
                close[index] < alpha[index]
                if direction > 0
                else close[index] > alpha[index]
            )
            if crossed:
                exit_reason = "alpha"
                exit_price = float(close[index])
                bars_held = index - entry_index
                break
        if kind is ExitKind.STRUCTURE_TRAIL:
            level = last_low[index] if direction > 0 else last_high[index]
            if isfinite(level):
                broken = (
                    close[index] < level if direction > 0 else close[index] > level
                )
                if broken:
                    exit_reason = "structure"
                    exit_price = float(close[index])
                    bars_held = index - entry_index
                    break
        if index == end:
            exit_reason = "timeout"
            exit_price = float(close[index])
            bars_held = index - entry_index
            break

    r_gross = direction * (exit_price - entry) / risk
    window_high = float(np.max(high[entry_index : bars_held + entry_index + 1]))
    window_low = float(np.min(low[entry_index : bars_held + entry_index + 1]))
    if direction > 0:
        mfe = (window_high - entry) / risk
        mae = (entry - window_low) / risk
    else:
        mfe = (entry - window_low) / risk
        mae = (window_high - entry) / risk
    return StructuralTrade(
        symbol=event.symbol,
        direction=direction,
        entry_point=entry_point,
        exit_kind=kind,
        entry_time=int(prep.bars["time"].iloc[entry_index]),
        entry=entry,
        stop=stop,
        target=target,
        risk_atr=risk / atr,
        cost_r=cost,
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_gross,
        r_net=r_gross - cost,
        mfe_r=max(mfe, 0.0),
        mae_r=max(mae, 0.0),
    )


def _target(
    prep: _Prepared,
    entry_index: int,
    entry: float,
    stop: float,
    kind: ExitKind,
) -> float | None:
    event = prep.event
    if kind is ExitKind.FIXED_3R:
        return entry + event.direction * 3.0 * abs(entry - stop)
    if kind is ExitKind.MEASURED:
        width = event.width_atr * event.atr
        return (
            event.level + width
            if event.direction > 0
            else event.level - width
        )
    if kind is ExitKind.PRIOR_SWING:
        pivots = zigzag_indicator(prep.bars).pivots
        wanted = PivotKind.HIGH if event.direction > 0 else PivotKind.LOW
        for pivot in reversed(pivots):
            if pivot.index >= entry_index:
                continue
            if pivot.confirm_index is None or pivot.confirm_index > entry_index:
                continue
            if pivot.kind is wanted:
                return pivot.price
    return None



def _summary(
    entry_point: EntryPoint,
    kind: ExitKind,
    trades: Sequence[StructuralTrade],
) -> StructuralSummary:
    selected = [
        trade
        for trade in trades
        if trade.entry_point is entry_point and trade.exit_kind is kind
    ]
    values = [trade.r_net for trade in selected]
    ordered = sorted(selected, key=lambda item: item.entry_time)
    split = (
        min(max(int(len(ordered) * 0.7), 1), len(ordered) - 1)
        if len(ordered) >= 2
        else len(ordered)
    )
    train = [trade.r_net for trade in ordered[:split]]
    holdout = [trade.r_net for trade in ordered[split:]]
    captures = [
        max(trade.r_gross, 0.0) / trade.mfe_r
        for trade in selected
        if trade.mfe_r > 0.0
    ]
    return StructuralSummary(
        entry_point=entry_point,
        exit_kind=kind,
        n=len(selected),
        win_rate=_rate(values),
        mean_r=_mean(values),
        median_r=_median(values),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        mean_bars=_mean([float(trade.bars_held) for trade in selected]),
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mfe_capture=_mean(captures),
    )


def render_markdown(
    study: StructuralStudy,
    generated_at: str,
) -> str:
    lines = [
        "# 1d 趋势 + 4h 回抽：结构出场对照",
        "",
        f"- 生成时间：{generated_at}",
        f"- 事件：{study.events}；入场固定为回抽收盘（另有突破收盘对照）",
        "- 止损：结构止损（回抽低点/突破位外侧 0.25 ATR）",
        "- 目标/退出：固定 3R、前高/前低、测量幅度、AlphaValue 反向穿越、4h 结构跟踪",
        "- R 以入场到结构止损归一；成本按风险距离折算",
        "",
        "> 诊断，不写 evidence、不追加台账。",
        "",
        "| 入场 | 出场 | n | 胜率 | 净均值 | 中位 | train | holdout | 平均根数 | risk ATR | cost/R | MFE 捕获 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in study.summaries:
        lines.append(
            f"| `{item.entry_point.value}` | `{item.exit_kind.value}` | "
            f"{item.n} | {_pct(item.win_rate)} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} | {_num(item.mean_bars)} | "
            f"{_num(item.mean_risk_atr)} | {_num(item.mean_cost_r)} | "
            f"{_pct(item.mfe_capture)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- 固定 3R 是对照；前高/前低与测量幅度是结构目标；Alpha 与结构跟踪是动态退出。",
            "- MFE 捕获 = 实现毛 R / 最大有利偏移；过高说明目标太远，过低说明回吐太多。",
            "- 所有变体共用同一批事件与同一结构止损；差异只来自入场价与退出规则。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="结构出场对照")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)
    events, frames = build_events(args.data_dir)
    if not events:
        print("没有 1d→4h 突破回抽事件")
        return
    study = run_study(events, frames)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(study, generated_at)
    payload = {
        "generated_at": generated_at,
        "events": study.events,
        "summaries": [
            {
                "entry_point": item.entry_point.value,
                "exit_kind": item.exit_kind.value,
                "n": item.n,
                "win_rate": item.win_rate,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "mean_bars": item.mean_bars,
                "mean_risk_atr": item.mean_risk_atr,
                "mean_cost_r": item.mean_cost_r,
                "mfe_capture": item.mfe_capture,
            }
            for item in study.summaries
        ],
        "trades": [
            {
                "symbol": trade.symbol,
                "entry_point": trade.entry_point.value,
                "exit_kind": trade.exit_kind.value,
                "entry_time": trade.entry_time,
                "r_net": trade.r_net,
                "exit_reason": trade.exit_reason,
                "bars_held": trade.bars_held,
            }
            for trade in study.trades
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    md = args.output_dir / "STRUCTURAL_EXITS.md"
    js = args.output_dir / "STRUCTURAL_EXITS.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"结构出场对照已写入 {md} 与 {js}")


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _rate(values: Sequence[float]) -> float | None:
    return (
        float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
        if values
        else None
    )


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
