"""区间边界假突破 fade：结构基率扫描。

事件定义：前 `lookback` 根高低点构成区间；收盘突破边界 `breakout_buffer_atr`
后，`max_wait` 根内收盘收回边界内 `reclaim_buffer_atr`，视为假突破并反向入场。
样本单位 = 一次收回确认；对照 = 同一收回根反向开仓（固定 1 ATR 止损）。

只读 `.data/*.parquet`，写 `.data/trade-review/RANGE_FALSE_BREAK_*.md/.json`；
不写 evidence、不追加台账。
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
from ..core.instruments import InstrumentParseError, Market
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_INTERVALS = frozenset({"1h", "4h"})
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


class StopMode(StrEnum):
    """止损口径。"""

    FIXED = "fixed_1atr"
    STRUCT = "structural"


class Side(StrEnum):
    """入场方向：fade 为假突破反向，control 为同一根同向。"""

    FADE = "fade"
    CONTROL = "control"


@dataclass(frozen=True, slots=True)
class FalseBreakSpec:
    """区间边界假突破参数；预注册后不得原地调参。"""

    version: str = "range-false-break-v1"
    lookback: int = 20
    min_width_atr: float = 1.5
    max_width_atr: float = 6.0
    breakout_buffer_atr: float = 0.25
    reclaim_buffer_atr: float = 0.25
    max_wait: int = 5
    stop_buffer_atr: float = 0.25
    max_hold_bars: int = 72

    def __post_init__(self) -> None:
        if self.lookback < 2:
            raise ValueError("lookback 必须至少为 2")
        if self.max_wait <= 0 or self.max_hold_bars <= 0:
            raise ValueError("max_wait / max_hold_bars 必须为正")
        if not 0.0 <= self.min_width_atr < self.max_width_atr:
            raise ValueError("区间宽度必须满足 0 <= min < max")
        for name in (
            "breakout_buffer_atr",
            "reclaim_buffer_atr",
            "stop_buffer_atr",
        ):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} 不能为负")


DEFAULT_FALSE_BREAK_SPEC = FalseBreakSpec()


@dataclass(frozen=True, slots=True)
class FalseBreakEvent:
    """一次已确认的区间边界假突破。"""

    symbol: str
    direction: int
    break_index: int
    reclaim_index: int
    level: float
    extreme: float
    entry: float
    structural_stop: float
    atr: float
    risk_atr: float
    width_atr: float


@dataclass(frozen=True, slots=True)
class FalseBreakTrade:
    """一个事件 × 方向 × 止损口径 × R 目标。"""

    symbol: str
    direction: int
    entry_time: int
    side: Side
    stop_mode: StopMode
    rr: float
    entry: float
    stop: float
    atr: float
    risk_atr: float
    cost_r: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float


@dataclass(frozen=True, slots=True)
class FalseBreakSummary:
    """一个方向 × 止损口径 × R 目标的聚合。"""

    side: Side
    stop_mode: StopMode
    rr: float
    opportunities: int
    filled: int
    long_n: int
    short_n: int
    mean_gross: float | None
    mean_r: float | None
    median_r: float | None
    win_rate: float | None
    edge: float | None
    train_mean: float | None
    holdout_mean: float | None
    long_mean: float | None
    short_mean: float | None
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mean_bars: float | None


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    spec: FalseBreakSpec = DEFAULT_FALSE_BREAK_SPEC,
) -> tuple[list[FalseBreakEvent], int]:
    """扫描一个品种；返回假突破事件与突破机会数。"""
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    events: list[FalseBreakEvent] = []
    opportunities = 0
    index = spec.lookback
    while index < len(bars):
        atr_i = float(atr[index])
        if not isfinite(atr_i) or atr_i <= 0.0:
            index += 1
            continue
        window_high = float(np.max(high[index - spec.lookback : index]))
        window_low = float(np.min(low[index - spec.lookback : index]))
        width = (window_high - window_low) / atr_i
        if not spec.min_width_atr <= width <= spec.max_width_atr:
            index += 1
            continue
        prior = float(close[index - 1])
        up_break = (
            close[index] > window_high + spec.breakout_buffer_atr * atr_i
            and prior <= window_high
        )
        down_break = (
            close[index] < window_low - spec.breakout_buffer_atr * atr_i
            and prior >= window_low
        )
        if not up_break and not down_break:
            index += 1
            continue
        opportunities += 1
        direction = -1 if up_break else 1
        level = window_high if up_break else window_low
        found = _find_reclaim(
            index,
            level,
            direction,
            high,
            low,
            close,
            atr,
            spec,
        )
        if found is None:
            index += spec.max_wait + 1
            continue
        reclaim_index, entry, stop, atr_at, extreme = found
        events.append(
            FalseBreakEvent(
                symbol=symbol,
                direction=direction,
                break_index=index,
                reclaim_index=reclaim_index,
                level=level,
                extreme=extreme,
                entry=entry,
                structural_stop=stop,
                atr=atr_at,
                risk_atr=abs(entry - stop) / atr_at,
                width_atr=width,
            )
        )
        index = reclaim_index + spec.lookback
    return events, opportunities


def simulate(
    event: FalseBreakEvent,
    bars: pd.DataFrame,
    side: Side,
    stop_mode: StopMode,
    rr: float,
    spec: FalseBreakSpec = DEFAULT_FALSE_BREAK_SPEC,
) -> FalseBreakTrade:
    """按方向、止损口径与 R 目标逐根模拟；同根先止损。"""
    if rr not in (2.0, 3.0):
        raise ValueError("rr 只支持 2.0 / 3.0")
    direction = event.direction if side is Side.FADE else -event.direction
    entry = event.entry
    if stop_mode is StopMode.FIXED:
        stop = entry - direction * event.atr
    else:
        if side is Side.CONTROL:
            raise ValueError("对照只支持固定止损")
        stop = event.structural_stop
    risk = direction * (entry - stop)
    if risk <= 0.0:
        raise ValueError(f"{event.symbol} 的止损方向非法")
    target = entry + direction * rr * risk
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    end = min(len(bars) - 1, event.reclaim_index + spec.max_hold_bars)
    config = DEFAULT_EPISODE_CONFIG
    cost = entry * (2.0 * config.fee + 2.0 * config.slippage) / risk

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - event.reclaim_index
    for index in range(event.reclaim_index + 1, end + 1):
        if (direction > 0 and float(low[index]) <= stop) or (
            direction < 0 and float(high[index]) >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - event.reclaim_index
            break
        if (direction > 0 and float(high[index]) >= target) or (
            direction < 0 and float(low[index]) <= target
        ):
            exit_reason = "target"
            exit_price = target
            bars_held = index - event.reclaim_index
            break
    r_gross = direction * (exit_price - entry) / risk
    return FalseBreakTrade(
        symbol=event.symbol,
        direction=direction,
        entry_time=int(times[event.reclaim_index]),
        side=side,
        stop_mode=stop_mode,
        rr=rr,
        entry=entry,
        stop=stop,
        atr=event.atr,
        risk_atr=risk / event.atr,
        cost_r=cost,
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_gross,
        r_net=r_gross - cost,
    )


def summarize(
    trades: Sequence[FalseBreakTrade],
    opportunities: int,
) -> tuple[FalseBreakSummary, ...]:
    """按方向 × 止损口径 × R 目标聚合；固定输出 6 组。"""
    combos = (
        (Side.FADE, StopMode.FIXED),
        (Side.FADE, StopMode.STRUCT),
        (Side.CONTROL, StopMode.FIXED),
    )
    summaries: list[FalseBreakSummary] = []
    for side, stop_mode in combos:
        for rr in (2.0, 3.0):
            selected = [
                trade
                for trade in trades
                if trade.side is side
                and trade.stop_mode is stop_mode
                and trade.rr == rr
            ]
            summaries.append(
                _summary(side, stop_mode, rr, selected, opportunities)
            )
    return tuple(summaries)


def _summary(
    side: Side,
    stop_mode: StopMode,
    rr: float,
    selected: Sequence[FalseBreakTrade],
    opportunities: int,
) -> FalseBreakSummary:
    values = [trade.r_net for trade in selected]
    ordered = sorted(selected, key=lambda item: item.entry_time)
    split = (
        min(max(int(len(ordered) * 0.7), 1), len(ordered) - 1)
        if len(ordered) >= 2
        else len(ordered)
    )
    train = [trade.r_net for trade in ordered[:split]]
    holdout = [trade.r_net for trade in ordered[split:]]
    cost = _mean([trade.cost_r for trade in selected]) or 0.0
    win = _win(values)
    return FalseBreakSummary(
        side=side,
        stop_mode=stop_mode,
        rr=rr,
        opportunities=opportunities,
        filled=len(selected),
        long_n=sum(1 for trade in selected if trade.direction > 0),
        short_n=sum(1 for trade in selected if trade.direction < 0),
        mean_gross=_mean([trade.r_gross for trade in selected]),
        mean_r=_mean(values),
        median_r=_median(values),
        win_rate=win,
        edge=None if win is None else win - (1.0 + cost) / (1.0 + rr),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        long_mean=_mean(
            [trade.r_net for trade in selected if trade.direction > 0]
        ),
        short_mean=_mean(
            [trade.r_net for trade in selected if trade.direction < 0]
        ),
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mean_bars=_mean([float(trade.bars_held) for trade in selected]),
    )


def render_markdown(
    summaries: Sequence[FalseBreakSummary],
    opportunities: int,
    filled: int,
    generated_at: str,
    *,
    interval: str = "1h",
    market: str = "spot",
    spec: FalseBreakSpec = DEFAULT_FALSE_BREAK_SPEC,
) -> str:
    """渲染扫描结果；fade 与对照分行展示。"""
    lines = [
        f"# 区间边界假突破 fade（{market} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 版本：`{spec.version}`",
        (
            f"- 突破机会：{opportunities}；假突破确认：{filled}"
            f"（fill {'—' if opportunities == 0 else f'{filled / opportunities:.1%}'}）"
        ),
        (
            f"- 区间：前 {spec.lookback} 根高低点，宽度 "
            f"{spec.min_width_atr:g}–{spec.max_width_atr:g} ATR"
        ),
        (
            f"- 确认：收盘突破 {spec.breakout_buffer_atr:g} ATR，"
            f"{spec.max_wait} 根内收盘收回 {spec.reclaim_buffer_atr:g} ATR"
        ),
        (
            f"- 结构止损：突破极值外侧 {spec.stop_buffer_atr:g} ATR；"
            f"固定止损：entry ∓ 1 ATR；最长持有 {spec.max_hold_bars} 根"
        ),
        "- 成本：单边 0.05% 手续费 + 0.02% 滑点",
        "",
        "> 诊断，不写 evidence、不追加台账。对照 = 同一收回根反向开仓。",
        "",
        "| 方向 | 止损 | 目标 | n | 多/空 | 毛均值 | 净均值 | 中位 R | 胜率 | 超额 | train | holdout | risk ATR | cost/R |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in summaries:
        lines.append(
            f"| `{item.side.value}` | `{item.stop_mode.value}` | "
            f"{item.rr:.0f}R | {item.filled} | "
            f"{item.long_n}/{item.short_n} | "
            f"{_signed(item.mean_gross)} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | {_pct(item.win_rate)} | "
            f"{_signed(item.edge)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} | {_number(item.mean_risk_atr)} | "
            f"{_number(item.mean_cost_r)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- `超额 = 胜率 - (1 + 平均成本/R) / (1 + R目标)`；≤0 直接淘汰。",
            "- `fade` 必须稳定优于 `control`，否则说明区间边界本身没有方向性信息。",
            "- 多头 fade = 下破失败做多；空头 fade = 上破失败做空；方向拆分用于排查单边偏置。",
            "- `train/holdout` 符号相反视为未验证；n<30 只报样本不足。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="区间边界假突破 fade 基率扫描")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="1h", choices=sorted(_INTERVALS))
    parser.add_argument(
        "--market",
        default="spot",
        choices=("spot", "usdm"),
        help="行情市场；结果文件名会带上该值",
    )
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    args = parser.parse_args(argv)

    market = Market(args.market)
    symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
    events: list[FalseBreakEvent] = []
    frames: dict[str, pd.DataFrame] = {}
    opportunities = 0
    for symbol in symbols:
        try:
            path = market_path(
                symbol, args.interval, market, data_dir=args.data_dir
            )
        except InstrumentParseError:
            # 交易所目录里存在中文交易对；一个脏 symbol 不该打断整轮扫描。
            print(f"跳过非法 symbol：{symbol}")
            continue
        if not path.exists():
            print(f"缺少行情缓存：{path}")
            continue
        bars = pd.read_parquet(path).reset_index(drop=True)
        found, count = scan_symbol(symbol, bars)
        events.extend(found)
        opportunities += count
        frames[symbol] = bars
    if not events:
        print("没有假突破事件")
        return
    trades = [
        simulate(event, frames[event.symbol], side, stop_mode, rr)
        for event in events
        for side, stop_mode in (
            (Side.FADE, StopMode.FIXED),
            (Side.FADE, StopMode.STRUCT),
            (Side.CONTROL, StopMode.FIXED),
        )
        for rr in (2.0, 3.0)
    ]
    summaries = summarize(trades, opportunities)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        summaries,
        opportunities,
        len(events),
        generated_at,
        interval=args.interval,
        market=args.market,
    )
    payload = {
        "generated_at": generated_at,
        "version": DEFAULT_FALSE_BREAK_SPEC.version,
        "market": args.market,
        "interval": args.interval,
        "symbols": symbols,
        "opportunities": opportunities,
        "filled": len(events),
        "summaries": [
            {
                "side": item.side.value,
                "stop_mode": item.stop_mode.value,
                "rr": item.rr,
                "filled": item.filled,
                "long_n": item.long_n,
                "short_n": item.short_n,
                "mean_gross": item.mean_gross,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "win_rate": item.win_rate,
                "edge": item.edge,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "long_mean": item.long_mean,
                "short_mean": item.short_mean,
                "mean_risk_atr": item.mean_risk_atr,
                "mean_cost_r": item.mean_cost_r,
                "mean_bars": item.mean_bars,
            }
            for item in summaries
        ],
        "events": [
            {
                "symbol": event.symbol,
                "direction": event.direction,
                "break_index": event.break_index,
                "reclaim_index": event.reclaim_index,
                "level": event.level,
                "extreme": event.extreme,
                "entry": event.entry,
                "stop": event.structural_stop,
                "risk_atr": event.risk_atr,
                "width_atr": event.width_atr,
            }
            for event in events
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"RANGE_FALSE_BREAK_{args.market}_{args.interval}"
    md = args.output_dir / f"{stem}.md"
    js = args.output_dir / f"{stem}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"假突破扫描已写入 {md} 与 {js}")


def _find_reclaim(
    break_index: int,
    level: float,
    direction: int,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    spec: FalseBreakSpec,
) -> tuple[int, float, float, float, float] | None:
    """在 max_wait 内寻找收回确认；返回根、入场、止损、ATR 与突破极值。"""
    end = min(len(close) - 1, break_index + spec.max_wait)
    extreme = (
        float(high[break_index]) if direction < 0 else float(low[break_index])
    )
    for index in range(break_index + 1, end + 1):
        atr_i = float(atr[index])
        if not isfinite(atr_i) or atr_i <= 0.0:
            continue
        if direction < 0:
            extreme = max(extreme, float(high[index]))
            reclaimed = close[index] < level - spec.reclaim_buffer_atr * atr_i
            stop = extreme + spec.stop_buffer_atr * atr_i
        else:
            extreme = min(extreme, float(low[index]))
            reclaimed = close[index] > level + spec.reclaim_buffer_atr * atr_i
            stop = extreme - spec.stop_buffer_atr * atr_i
        if reclaimed:
            return index, float(close[index]), stop, atr_i, extreme
    return None


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _win(values: Sequence[float]) -> float | None:
    return (
        float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
        if values
        else None
    )


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _number(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
