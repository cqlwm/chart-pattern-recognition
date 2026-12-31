"""FVG 限价入场 vs 市价入场：同一批突破事件的执行成本对照。

样本单位 = 一次 1d 趋势下的 4h 整理突破。对同一事件对比：

- 市价回抽收盘入场（对照）；
- 市价突破收盘入场（追价对照）；
- 突破位移根形成 FVG 后，在缺口上沿 / 50% / 远边挂限价入场。

限价入场按 maker 计费（0.02%），另跑一份 taker 成本作压力对照，
用来把“限价省成本”和“FVG 有 alpha”两个效应分开：同一模式在
maker / taker 两档下毛值完全相同，差值只可能来自成本项。

只读 `.data/*.parquet`，写 `.data/trade-review/FVG_ENTRY*.md/.json`；
不写 evidence、不追加台账。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.atr import atr_series
from .corpus import spot_files
from .trend_breakout_retest import (
    BreakoutEvent,
    load_trend_bars,
    scan_timeframes,
)

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")


class EntryMode(StrEnum):
    """入场方式。"""

    MARKET_RETEST = "market_retest"
    MARKET_BREAKOUT = "market_breakout"
    FVG_EDGE = "fvg_edge"
    FVG_CE = "fvg_ce"
    FVG_FULL = "fvg_full"


FVG_MODES: tuple[EntryMode, ...] = (
    EntryMode.FVG_EDGE,
    EntryMode.FVG_CE,
    EntryMode.FVG_FULL,
)


class CostModel(StrEnum):
    """成本口径。"""

    TAKER = "taker"
    MAKER = "maker"


@dataclass(frozen=True, slots=True)
class FvgSpec:
    """FVG 入场参数；预注册后不得原地调参。"""

    version: str = "fvg-entry-v1"
    max_wait: int = 20
    stop_buffer_atr: float = 0.25
    max_hold_bars: int = 72
    target_rr: float = 3.0
    taker_fee: float = 0.0005
    taker_slippage: float = 0.0002
    maker_fee: float = 0.0002

    def __post_init__(self) -> None:
        if self.max_wait <= 0 or self.max_hold_bars <= 0:
            raise ValueError("max_wait / max_hold_bars 必须为正")
        if self.target_rr <= 0.0:
            raise ValueError("target_rr 必须为正")
        for name in (
            "stop_buffer_atr",
            "taker_fee",
            "taker_slippage",
            "maker_fee",
        ):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} 不能为负")


DEFAULT_FVG_SPEC = FvgSpec()


@dataclass(frozen=True, slots=True)
class FvgTrade:
    """一个事件 × 入场 × 成本口径。"""

    symbol: str
    event_key: str
    direction: int
    mode: EntryMode
    cost_model: CostModel
    entry_time: int
    entry: float
    stop: float
    target: float
    risk_atr: float
    cost_r: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float


@dataclass(frozen=True, slots=True)
class FvgSummary:
    """一个入场 × 成本口径的聚合。"""

    mode: EntryMode
    cost_model: CostModel
    opportunities: int
    filled: int
    fill_rate: float | None
    win_rate: float | None
    mean_gross: float | None
    mean_r: float | None
    median_r: float | None
    train_mean: float | None
    holdout_mean: float | None
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mean_bars: float | None


@dataclass(frozen=True, slots=True)
class FvgStudy:
    """全部成交与聚合。"""

    trades: tuple[FvgTrade, ...]
    summaries: tuple[FvgSummary, ...]
    matched: tuple[FvgSummary, ...]
    events: int
    gap_events: int


def detect_gap(
    high: np.ndarray,
    low: np.ndarray,
    index: int,
) -> tuple[float, float] | None:
    """突破根 index 与前两根构成的三根 FVG；返回 (下沿, 上沿)。"""
    if index < 2:
        return None
    gap_low = float(high[index - 2])
    gap_high = float(low[index])
    return (gap_low, gap_high) if gap_high > gap_low else None


def limit_price(
    mode: EntryMode,
    direction: int,
    gap_low: float,
    gap_high: float,
) -> float:
    """限价位置：上沿 / 50% / 远边；多头深边在下，空头反之。"""
    if mode is EntryMode.FVG_EDGE:
        return gap_high if direction > 0 else gap_low
    if mode is EntryMode.FVG_CE:
        return (gap_low + gap_high) / 2.0
    if mode is EntryMode.FVG_FULL:
        return gap_low if direction > 0 else gap_high
    raise ValueError(f"{mode.value} 不是 FVG 入场")


def find_fill(
    bars: pd.DataFrame,
    breakout_index: int,
    direction: int,
    limit: float,
    spec: FvgSpec = DEFAULT_FVG_SPEC,
) -> tuple[int, float] | None:
    """挂单成交：max_wait 根内触及限价即按限价成交；返回 (成交下标, 成交价)。"""
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    end = min(len(bars) - 1, breakout_index + spec.max_wait)
    for index in range(breakout_index + 1, end + 1):
        touched = (
            low[index] <= limit if direction > 0 else high[index] >= limit
        )
        if touched:
            return index, float(limit)
    return None


def simulate(
    bars: pd.DataFrame,
    atr: np.ndarray,
    symbol: str,
    direction: int,
    mode: EntryMode,
    cost_model: CostModel,
    entry_index: int,
    entry: float,
    stop: float,
    spec: FvgSpec = DEFAULT_FVG_SPEC,
    *,
    event_key: str = "",
    check_entry_bar: bool = False,
) -> FvgTrade:
    """逐根模拟；同根先止损。

    限价成交根没有子根路径：只允许判止损，不判目标，避免把“买在当根最低点、
    又在当根高点止盈”这种不可能验证的路径算成收益。目标从下一根起算。
    """
    risk = direction * (entry - stop)
    if risk <= 0.0:
        raise ValueError("止损方向非法")
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    target = entry + direction * spec.target_rr * risk
    start = entry_index if check_entry_bar else entry_index + 1
    end = min(len(bars) - 1, entry_index + spec.max_hold_bars)

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - entry_index
    for index in range(start, end + 1):
        if (direction > 0 and low[index] <= stop) or (
            direction < 0 and high[index] >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - entry_index
            break
        allow_target = index > entry_index or not check_entry_bar
        if allow_target and ((direction > 0 and high[index] >= target) or (
            direction < 0 and low[index] <= target
        )):
            exit_reason = "target"
            exit_price = target
            bars_held = index - entry_index
            break
        if index == end:
            exit_reason = "timeout"
            exit_price = float(close[index])
            bars_held = index - entry_index
            break

    atr_entry = float(atr[entry_index])
    cost = _cost_r(entry, risk, cost_model, spec)
    r_gross = direction * (exit_price - entry) / risk
    return FvgTrade(
        symbol=symbol,
        event_key=event_key,
        direction=direction,
        mode=mode,
        cost_model=cost_model,
        entry_time=int(times[entry_index]),
        entry=entry,
        stop=stop,
        target=target,
        risk_atr=risk / atr_entry,
        cost_r=cost,
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_gross,
        r_net=r_gross - cost,
    )


def run_study(
    events: Sequence[BreakoutEvent],
    frames: dict[str, pd.DataFrame],
    spec: FvgSpec = DEFAULT_FVG_SPEC,
) -> FvgStudy:
    """跑全部入场 × 成本口径，并给出同事件基准。"""
    market: list[FvgTrade] = []
    fvg: list[FvgTrade] = []
    atr_cache: dict[str, np.ndarray] = {}
    gap_events = 0
    for event in events:
        bars = frames[event.symbol]
        atr = atr_cache.get(event.symbol)
        if atr is None:
            atr = atr_series(
                bars["high"], bars["low"], bars["close"], period=8
            )
            atr_cache[event.symbol] = atr
        key = _event_key(event)
        gap = detect_gap(
            bars["high"].to_numpy(dtype=np.float64),
            bars["low"].to_numpy(dtype=np.float64),
            event.breakout_index,
        )
        market.extend(_market_trades(event, bars, atr, spec, key))
        if gap is not None:
            gap_events += 1
            fvg.extend(_fvg_trades(event, bars, atr, spec, key, gap))
    trades = market + fvg
    summaries = tuple(
        summarize(mode, cost_model, trades, len(events))
        for mode in EntryMode
        for cost_model in CostModel
    )
    return FvgStudy(
        trades=tuple(trades),
        summaries=summaries,
        matched=_matched_baselines(market, fvg),
        events=len(events),
        gap_events=gap_events,
    )


def _event_key(event: BreakoutEvent) -> str:
    return f"{event.symbol}:{event.breakout_index}:{event.direction}"


def _matched_baselines(
    market: Sequence[FvgTrade],
    fvg: Sequence[FvgTrade],
) -> tuple[FvgSummary, ...]:
    """同一批事件的市价突破基准：只在有 FVG 成交的样本上比较。"""
    found: list[FvgSummary] = []
    for mode in FVG_MODES:
        keys = {
            trade.event_key
            for trade in fvg
            if trade.mode is mode and trade.cost_model is CostModel.TAKER
        }
        baseline = [
            trade
            for trade in market
            if trade.mode is EntryMode.MARKET_BREAKOUT and trade.event_key in keys
        ]
        found.append(
            summarize(
                EntryMode.MARKET_BREAKOUT,
                CostModel.TAKER,
                baseline,
                len(keys),
            )
        )
    return tuple(found)


def _market_trades(
    event: BreakoutEvent,
    bars: pd.DataFrame,
    atr: np.ndarray,
    spec: FvgSpec,
    event_key: str,
) -> list[FvgTrade]:
    """市价入场只能吃 taker：回抽收盘与突破收盘两条对照。"""
    close = bars["close"].to_numpy(dtype=np.float64)
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    breakout = event.breakout_index
    direction = event.direction
    atr_breakout = float(atr[breakout])
    breakout_stop = (
        min(float(low[breakout]), event.level) - spec.stop_buffer_atr * atr_breakout
        if direction > 0
        else max(float(high[breakout]), event.level)
        + spec.stop_buffer_atr * atr_breakout
    )
    entries: list[tuple[EntryMode, int, float, float]] = [
        (
            EntryMode.MARKET_RETEST,
            event.retest_index,
            float(close[event.retest_index]),
            event.structural_stop,
        ),
        (
            EntryMode.MARKET_BREAKOUT,
            breakout,
            float(close[breakout]),
            breakout_stop,
        ),
    ]
    found: list[FvgTrade] = []
    for mode, index, entry, stop in entries:
        risk = direction * (entry - stop)
        if risk <= 0.0:
            continue
        found.append(
            simulate(
                bars,
                atr,
                event.symbol,
                direction,
                mode,
                CostModel.TAKER,
                index,
                entry,
                stop,
                spec,
                event_key=event_key,
            )
        )
    return found


def _fvg_trades(
    event: BreakoutEvent,
    bars: pd.DataFrame,
    atr: np.ndarray,
    spec: FvgSpec,
    event_key: str,
    gap: tuple[float, float],
) -> list[FvgTrade]:
    """突破位移根的 FVG 上挂限价，maker / taker 各跑一份。"""
    direction = event.direction
    breakout = event.breakout_index
    gap_low, gap_high = gap
    atr_breakout = float(atr[breakout])
    stop = (
        gap_low - spec.stop_buffer_atr * atr_breakout
        if direction > 0
        else gap_high + spec.stop_buffer_atr * atr_breakout
    )
    found: list[FvgTrade] = []
    for mode in FVG_MODES:
        limit = limit_price(mode, direction, gap_low, gap_high)
        fill = find_fill(bars, breakout, direction, limit, spec)
        if fill is None:
            continue
        index, price = fill
        for cost_model in CostModel:
            found.append(
                simulate(
                    bars,
                    atr,
                    event.symbol,
                    direction,
                    mode,
                    cost_model,
                    index,
                    price,
                    stop,
                    spec,
                    event_key=event_key,
                    check_entry_bar=True,
                )
            )
    return found


def _cost_r(
    entry: float,
    risk: float,
    cost_model: CostModel,
    spec: FvgSpec,
) -> float:
    """往返成本折算成 R；限价入场只付 maker 手续费、无逆向滑点。"""
    if cost_model is CostModel.TAKER:
        rate = 2.0 * (spec.taker_fee + spec.taker_slippage)
    else:
        rate = spec.maker_fee + spec.taker_fee + spec.taker_slippage
    return entry * rate / risk


def summarize(
    mode: EntryMode,
    cost_model: CostModel,
    trades: Sequence[FvgTrade],
    opportunities: int,
) -> FvgSummary:
    selected = [
        trade
        for trade in trades
        if trade.mode is mode and trade.cost_model is cost_model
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
    filled = len(selected)
    return FvgSummary(
        mode=mode,
        cost_model=cost_model,
        opportunities=opportunities,
        filled=filled,
        fill_rate=filled / opportunities if opportunities else None,
        win_rate=_rate(values),
        mean_gross=_mean([trade.r_gross for trade in selected]),
        mean_r=_mean(values),
        median_r=_median(values),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mean_bars=_mean([float(trade.bars_held) for trade in selected]),
    )


def render_markdown(
    study: FvgStudy,
    generated_at: str,
    *,
    entry_interval: str = "4h",
    trend_interval: str = "1d",
) -> str:
    """渲染对照结果。"""
    lines = [
        f"# FVG 限价入场 vs 市价（{trend_interval} 趋势 + {entry_interval} 突破）",
        "",
        f"- 生成时间：{generated_at}",
        (
            f"- 事件：{study.events}；突破根形成三根 FVG：{study.gap_events}"
            f"（{'—' if study.events == 0 else f'{study.gap_events / study.events:.0%}'}）"
        ),
        "- 止损：FVG 远边外侧 0.25 ATR；市价对照用结构止损（回抽低点/突破位外侧）",
        "- 目标：固定 3R；同根先止损；限价成交根只判止损、不判目标（无子根路径）",
        "- 成本：taker 0.05%+0.02% 双边；maker 0.02% 入场 + taker 出场",
        "",
        "> 诊断，不写 evidence、不追加台账。",
        "",
        "| 入场 | 成本 | 成交 | 成交率 | 胜率 | 毛均值 | 净均值 | 中位 | train | holdout | risk ATR | cost/R | 平均根数 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in study.summaries:
        lines.append(
            f"| `{item.mode.value}` | {item.cost_model.value} | {item.filled} | "
            f"{_pct(item.fill_rate)} | {_pct(item.win_rate)} | "
            f"{_signed(item.mean_gross)} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} | {_num(item.mean_risk_atr)} | "
            f"{_num(item.mean_cost_r)} | {_num(item.mean_bars)} |"
        )
    if study.matched:
        lines.extend(
            [
                "",
                "## 同事件基准（只在有 FVG 成交的样本上比较）",
                "",
                "| FVG 模式 | 基准 | n | 胜率 | 毛均值 | 净均值 | 中位 | train | holdout | risk ATR |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for mode, item in zip(FVG_MODES, study.matched):
            lines.append(
                f"| `{mode.value}` | `market_breakout` | {item.filled} | "
                f"{_pct(item.win_rate)} | {_signed(item.mean_gross)} | "
                f"{_signed(item.mean_r)} | {_signed(item.median_r)} | "
                f"{_signed(item.train_mean)} | {_signed(item.holdout_mean)} | "
                f"{_num(item.mean_risk_atr)} |"
            )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            (
                "- 同一 FVG 模式在 maker / taker 两档毛值相同，净差恒等于成本差；"
                "因此只有 `毛均值` 才反映“FVG 有 alpha”，净差只反映“限价省成本”。"
            ),
            "- FVG 止损远小于 1 ATR 时 risk ATR 很小、cost/R 反而更大，不要只看净 R。",
            ("- 成交率低说明缺口没被回补；这类样本天然是强趋势，不能与高成交率模式直接比，"
            "必须看“同事件基准”。"),
        ]
    )
    return "\n".join(lines) + "\n"


def build_events(
    data_dir: Path,
    *,
    entry_interval: str = "4h",
    trend_interval: str = "1d",
) -> tuple[list[BreakoutEvent], dict[str, pd.DataFrame]]:
    """趋势 + 入场周期的突破事件；返回事件与入场周期行情。"""
    events: list[BreakoutEvent] = []
    frames: dict[str, pd.DataFrame] = {}
    for path in spot_files(entry_interval, data_dir=data_dir):
        symbol = path.stem.rsplit("_", 1)[0]
        bars = pd.read_parquet(path).reset_index(drop=True)
        trend = load_trend_bars(data_dir, symbol, trend_interval)
        found, _ = scan_timeframes(
            symbol,
            bars,
            trend,
            entry_interval=entry_interval,
            trend_interval=trend_interval,
        )
        events.extend(found)
        frames[symbol] = bars
    return events, frames


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="FVG 限价入场对照")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--entry-interval", default="4h")
    parser.add_argument("--trend-interval", default="1d")
    args = parser.parse_args(argv)

    events, frames = build_events(
        args.data_dir,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    if not events:
        print("没有突破事件")
        return
    study = run_study(events, frames)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        study,
        generated_at,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    payload = {
        "generated_at": generated_at,
        "entry_interval": args.entry_interval,
        "trend_interval": args.trend_interval,
        "events": study.events,
        "gap_events": study.gap_events,
        "matched": [
            {
                "mode": mode.value,
                "filled": item.filled,
                "win_rate": item.win_rate,
                "mean_gross": item.mean_gross,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "mean_risk_atr": item.mean_risk_atr,
            }
            for mode, item in zip(FVG_MODES, study.matched)
        ],
        "summaries": [
            {
                "mode": item.mode.value,
                "cost_model": item.cost_model.value,
                "opportunities": item.opportunities,
                "filled": item.filled,
                "fill_rate": item.fill_rate,
                "win_rate": item.win_rate,
                "mean_gross": item.mean_gross,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "mean_risk_atr": item.mean_risk_atr,
                "mean_cost_r": item.mean_cost_r,
                "mean_bars": item.mean_bars,
            }
            for item in study.summaries
        ],
        "trades": [
            {
                "symbol": trade.symbol,
                "event_key": trade.event_key,
                "mode": trade.mode.value,
                "cost_model": trade.cost_model.value,
                "entry_time": trade.entry_time,
                "entry": trade.entry,
                "stop": trade.stop,
                "risk_atr": trade.risk_atr,
                "r_gross": trade.r_gross,
                "r_net": trade.r_net,
                "exit_reason": trade.exit_reason,
                "bars_held": trade.bars_held,
            }
            for trade in study.trades
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suffix = (
        ""
        if args.entry_interval == "4h" and args.trend_interval == "1d"
        else f"_{args.entry_interval}_{args.trend_interval}"
    )
    md = args.output_dir / f"FVG_ENTRY{suffix}.md"
    js = args.output_dir / f"FVG_ENTRY{suffix}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"FVG 入场对照已写入 {md} 与 {js}")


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
