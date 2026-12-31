"""趋势突破回抽：4h 趋势 + 1h 整理突破 + 回抽确认的基率扫描。

样本单位 = 一次 1h 整理区间突破；只有回抽确认才成交。对比：

- 固定 1 ATR 止损（基率口径）；
- 结构止损（回抽低点/突破位外侧）；
- 目标 2R / 3R。

只读 `.data/*.parquet`，写 `.data/trade-review/TREND_BREAKOUT_RETEST.md/.json`；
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

from ..analysis.zone_entry import htf_trend_mask
from ..core.atr import atr_series, ema_series
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .corpus import spot_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_MAX_BARS = 72
_INTERVAL_SECONDS: dict[str, int] = {"1h": 3600, "4h": 14400, "1d": 86400}


class StopMode(StrEnum):
    """止损口径。"""

    FIXED = "fixed_1atr"
    STRUCT = "structural"


@dataclass(frozen=True, slots=True)
class BreakoutSpec:
    """趋势突破回抽参数；预注册后不得原地调参。"""

    version: str = "trend-breakout-retest-v1"
    lookback: int = 20
    max_wait: int = 20
    min_width_atr: float = 1.5
    max_width_atr: float = 6.0
    breakout_buffer_atr: float = 0.25
    retest_tolerance_atr: float = 0.5
    stop_buffer_atr: float = 0.25
    invalidate_buffer_atr: float = 0.5
    max_hold_bars: int = _MAX_BARS

    def __post_init__(self) -> None:
        if self.lookback < 2:
            raise ValueError("lookback 必须至少为 2")
        if self.max_wait <= 0 or self.max_hold_bars <= 0:
            raise ValueError("max_wait / max_hold_bars 必须为正")
        if not 0.0 <= self.min_width_atr < self.max_width_atr:
            raise ValueError("区间宽度必须满足 0 <= min < max")
        for name in (
            "breakout_buffer_atr",
            "retest_tolerance_atr",
            "stop_buffer_atr",
            "invalidate_buffer_atr",
        ):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} 不能为负")


DEFAULT_BREAKOUT_SPEC = BreakoutSpec()


@dataclass(frozen=True, slots=True)
class BreakoutEvent:
    """一次已回抽成交的突破事件。"""

    symbol: str
    direction: int
    breakout_index: int
    retest_index: int
    level: float
    entry: float
    structural_stop: float
    atr: float
    risk_atr: float
    width_atr: float = 0.0
    trend_atr: float = 0.0
    slope_atr: float = 0.0
    retest_depth_atr: float = 0.0
    retest_bars: int = 0
    vol_ratio: float = 1.0


@dataclass(frozen=True, slots=True)
class RetestTrade:
    """一个事件 × 止损口径 × R 目标。"""

    symbol: str
    direction: int
    entry_time: int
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
class RetestSummary:
    """一个止损口径 × R 目标的聚合。"""

    stop_mode: StopMode
    rr: float
    opportunities: int
    filled: int
    mean_gross: float | None
    mean_r: float | None
    median_r: float | None
    win_rate: float | None
    edge: float | None
    train_mean: float | None
    holdout_mean: float | None
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mean_bars: float | None


@dataclass(frozen=True, slots=True)
class RetestStudy:
    """全部事件与聚合。"""

    events: tuple[BreakoutEvent, ...]
    trades: tuple[RetestTrade, ...]
    summaries: tuple[RetestSummary, ...]
    opportunities: int
    spec: BreakoutSpec


def scan_symbol(
    symbol: str,
    df1h: pd.DataFrame,
    df4h: pd.DataFrame,
    spec: BreakoutSpec = DEFAULT_BREAKOUT_SPEC,
) -> tuple[list[BreakoutEvent], int]:
    """兼容旧调用：1h 入场 + 4h 趋势。"""
    return scan_timeframes(
        symbol,
        df1h,
        df4h,
        entry_interval="1h",
        trend_interval="4h",
        spec=spec,
    )


def scan_timeframes(
    symbol: str,
    entry_bars: pd.DataFrame,
    trend_bars: pd.DataFrame,
    *,
    entry_interval: str,
    trend_interval: str,
    spec: BreakoutSpec = DEFAULT_BREAKOUT_SPEC,
) -> tuple[list[BreakoutEvent], int]:
    """任意趋势周期 + 任意入场周期；只用已收盘的高周期。"""
    if entry_interval not in _INTERVAL_SECONDS:
        raise ValueError(f"不支持的 entry_interval：{entry_interval}")
    if trend_interval not in _INTERVAL_SECONDS:
        raise ValueError(f"不支持的 trend_interval：{trend_interval}")
    bucket = _INTERVAL_SECONDS[trend_interval]
    atr = atr_series(
        entry_bars["high"].to_numpy(dtype=np.float64),
        entry_bars["low"].to_numpy(dtype=np.float64),
        entry_bars["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    up_mask = htf_trend_mask(trend_bars)
    down_mask = _htf_down_mask(trend_bars)
    up = _align_mask(entry_bars, trend_bars, up_mask, bucket)
    down = _align_mask(entry_bars, trend_bars, down_mask, bucket)
    ema = _align_values(
        entry_bars,
        trend_bars,
        np.asarray(
            ema_series(trend_bars["close"].to_numpy(dtype=np.float64), period=200)
        ),
        bucket,
    )
    slope = _align_values(entry_bars, trend_bars, _ema_slope(trend_bars, 6), bucket)
    ratio = atr / entry_bars["close"].to_numpy(dtype=np.float64)
    vol_ratio = ratio / pd.Series(ratio).rolling(500, min_periods=100).median().to_numpy()
    events: list[BreakoutEvent] = []
    opportunities = 0
    for direction, mask in ((1, up), (-1, down)):
        found, count = _scan_direction(
            symbol,
            entry_bars,
            atr,
            mask,
            direction,
            spec,
            ema,
            slope,
            vol_ratio,
        )
        events.extend(found)
        opportunities += count
    return events, opportunities


def load_trend_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
) -> pd.DataFrame:
    """读取趋势周期；1d 用 1h（缺失时 4h）重采样为 UTC 日线。"""
    path = spot_path(symbol, interval, data_dir=data_dir)
    if path.exists():
        return pd.read_parquet(path).reset_index(drop=True)
    if interval != "1d":
        raise FileNotFoundError(f"缺少行情缓存：{path}")
    source = spot_path(symbol, "1h", data_dir=data_dir)
    if not source.exists():
        source = spot_path(symbol, "4h", data_dir=data_dir)
    if not source.exists():
        raise FileNotFoundError(f"缺少 {symbol} 的 1h/4h 缓存，无法重采样 1d")
    frame = pd.read_parquet(source).reset_index(drop=True)
    working = frame.copy()
    working["dt"] = pd.to_datetime(working["time"], unit="s", utc=True)
    daily = (
        working.set_index("dt")
        .resample("1D")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna()
        .reset_index()
    )
    daily["time"] = [int(pd.Timestamp(ts).timestamp()) for ts in daily["dt"]]
    return daily[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)

def simulate(
    event: BreakoutEvent,
    bars: pd.DataFrame,
    stop_mode: StopMode,
    rr: float,
    spec: BreakoutSpec = DEFAULT_BREAKOUT_SPEC,
) -> RetestTrade:
    """按止损口径与 R 目标逐根模拟；同根先止损。"""
    if rr not in (2.0, 3.0):
        raise ValueError("rr 只支持 2.0 / 3.0")
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    direction = event.direction
    entry = event.entry
    stop = (
        entry - direction * event.atr
        if stop_mode is StopMode.FIXED
        else event.structural_stop
    )
    risk = direction * (entry - stop)
    if risk <= 0.0:
        raise ValueError(f"{event.symbol} 的止损方向非法")
    target = entry + direction * rr * risk
    end = min(len(bars) - 1, event.retest_index + spec.max_hold_bars)
    config = DEFAULT_EPISODE_CONFIG
    cost = entry * (2.0 * config.fee + 2.0 * config.slippage) / risk

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - event.retest_index
    for index in range(event.retest_index + 1, end + 1):
        if (direction > 0 and float(low[index]) <= stop) or (
            direction < 0 and float(high[index]) >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - event.retest_index
            break
        if (direction > 0 and float(high[index]) >= target) or (
            direction < 0 and float(low[index]) <= target
        ):
            exit_reason = "target"
            exit_price = target
            bars_held = index - event.retest_index
            break
    r_gross = direction * (exit_price - entry) / risk
    return RetestTrade(
        symbol=event.symbol,
        direction=direction,
        entry_time=int(times[event.retest_index]),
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
    trades: Sequence[RetestTrade],
    opportunities: int,
) -> tuple[RetestSummary, ...]:
    """按止损口径 × R 目标聚合。"""
    summaries: list[RetestSummary] = []
    for rr in (2.0, 3.0):
        for stop_mode in StopMode:
            selected = [
                trade
                for trade in trades
                if trade.rr == rr and trade.stop_mode is stop_mode
            ]
            summaries.append(_summary(stop_mode, rr, selected, opportunities))
    return tuple(summaries)


def _summary(
    stop_mode: StopMode,
    rr: float,
    selected: Sequence[RetestTrade],
    opportunities: int,
) -> RetestSummary:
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
    return RetestSummary(
        stop_mode=stop_mode,
        rr=rr,
        opportunities=opportunities,
        filled=len(selected),
        mean_gross=_mean([trade.r_gross for trade in selected]),
        mean_r=_mean(values),
        median_r=_median(values),
        win_rate=win,
        edge=None if win is None else win - (1.0 + cost) / (1.0 + rr),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mean_bars=_mean([float(trade.bars_held) for trade in selected]),
    )

def _scan_direction(
    symbol: str,
    bars: pd.DataFrame,
    atr: np.ndarray,
    mask: np.ndarray,
    direction: int,
    spec: BreakoutSpec,
    ema4: np.ndarray,
    slope4: np.ndarray,
    vol_ratio: np.ndarray,
) -> tuple[list[BreakoutEvent], int]:
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    n = len(bars)
    events: list[BreakoutEvent] = []
    opportunities = 0
    index = spec.lookback
    while index < n:
        atr_i = float(atr[index])
        if not mask[index] or not isfinite(atr_i) or atr_i <= 0.0:
            index += 1
            continue
        window_high = float(np.max(high[index - spec.lookback : index]))
        window_low = float(np.min(low[index - spec.lookback : index]))
        width = (window_high - window_low) / atr_i
        if not spec.min_width_atr <= width <= spec.max_width_atr:
            index += 1
            continue
        level = window_high if direction > 0 else window_low
        broke = (
            close[index] > level + spec.breakout_buffer_atr * atr_i
            if direction > 0
            else close[index] < level - spec.breakout_buffer_atr * atr_i
        )
        prior = close[index - 1]
        fresh = prior <= level if direction > 0 else prior >= level
        if not broke or not fresh:
            index += 1
            continue
        opportunities += 1
        found = find_retest(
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
            index = breakout_index_skip(index, spec)
            continue
        retest_index, entry, stop, atr_at = found
        depth = (
            (level - float(low[retest_index])) / atr_at
            if direction > 0
            else (float(high[retest_index]) - level) / atr_at
        )
        events.append(
            BreakoutEvent(
                symbol=symbol,
                direction=direction,
                breakout_index=index,
                retest_index=retest_index,
                level=level,
                entry=entry,
                structural_stop=stop,
                atr=atr_at,
                risk_atr=abs(entry - stop) / atr_at,
                width_atr=width,
                trend_atr=direction
                * (float(close[index]) - float(ema4[index]))
                / atr_i,
                slope_atr=direction * float(slope4[index]) / atr_i,
                retest_depth_atr=depth,
                retest_bars=retest_index - index,
                vol_ratio=float(vol_ratio[index]),
            )
        )
        index = max(index + 1, retest_index + spec.lookback)
    return events, opportunities


def breakout_index_skip(index: int, spec: BreakoutSpec) -> int:
    """未回抽时跳过本次突破窗口，避免同一水平重复计数。"""
    return index + spec.max_wait + 1


def find_retest(
    breakout_index: int,
    level: float,
    direction: int,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    spec: BreakoutSpec,
) -> tuple[int, float, float, float] | None:
    end = min(len(close) - 1, breakout_index + spec.max_wait)
    for index in range(breakout_index + 1, end + 1):
        atr_i = float(atr[index])
        if not isfinite(atr_i) or atr_i <= 0.0:
            continue
        invalid = (
            close[index] < level - spec.invalidate_buffer_atr * atr_i
            if direction > 0
            else close[index] > level + spec.invalidate_buffer_atr * atr_i
        )
        if invalid:
            return None
        touched = (
            low[index] <= level + spec.retest_tolerance_atr * atr_i
            if direction > 0
            else high[index] >= level - spec.retest_tolerance_atr * atr_i
        )
        held = close[index] > level if direction > 0 else close[index] < level
        if touched and held:
            entry = float(close[index])
            if direction > 0:
                stop = min(float(low[index]), level) - spec.stop_buffer_atr * atr_i
            else:
                stop = max(float(high[index]), level) + spec.stop_buffer_atr * atr_i
            return index, entry, stop, atr_i
    return None


def _align_values(
    df_low: pd.DataFrame,
    df_high: pd.DataFrame,
    values: np.ndarray,
    bucket_seconds: int = 14400,
) -> np.ndarray:
    """把高周期数值对齐到低周期；只用上一根已收盘高周期。"""
    if values.shape[0] != len(df_high):
        raise ValueError("高周期数值长度与行情不一致")
    high_bucket = (
        df_high["time"].to_numpy(dtype=np.int64) // bucket_seconds
    ) * bucket_seconds
    lookup = {
        int(bucket): float(value)
        for bucket, value in zip(high_bucket, values)
    }
    low_bucket = (
        df_low["time"].to_numpy(dtype=np.int64) // bucket_seconds
    ) * bucket_seconds
    return np.asarray(
        [lookup.get(int(bucket) - bucket_seconds, np.nan) for bucket in low_bucket],
        dtype=np.float64,
    )


def _align_mask(
    df_low: pd.DataFrame,
    df_high: pd.DataFrame,
    mask: np.ndarray,
    bucket_seconds: int = 14400,
) -> np.ndarray:
    """把高周期布尔掩码对齐到低周期；只用上一根已收盘高周期。"""
    values = np.asarray(mask, dtype=np.float64)
    aligned = _align_values(df_low, df_high, values, bucket_seconds)
    return np.asarray(np.nan_to_num(aligned, nan=0.0) > 0.5, dtype=np.bool_)


def _ema_slope(df: pd.DataFrame, lookback: int = 6) -> np.ndarray:
    close = df["close"].to_numpy(dtype=np.float64)
    ema = np.asarray(ema_series(close, period=200), dtype=np.float64)
    slope = np.full(close.shape, np.nan, dtype=np.float64)
    if lookback < len(ema):
        slope[lookback:] = ema[lookback:] - ema[:-lookback]
    return slope


def _htf_down_mask(df: pd.DataFrame) -> np.ndarray:
    close = df["close"].to_numpy(dtype=np.float64)
    ema = np.asarray(ema_series(close, period=200), dtype=np.float64)
    lookback = np.full(close.shape, np.nan, dtype=np.float64)
    if len(ema) > 6:
        lookback[6:] = ema[:-6]
    mask = (
        (close < ema)
        & (ema < lookback)
        & np.isfinite(ema)
        & np.isfinite(lookback)
    )
    return np.asarray(mask, dtype=np.bool_)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="趋势突破回抽基率扫描")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--entry-interval", default="1h")
    parser.add_argument("--trend-interval", default="4h")
    args = parser.parse_args(argv)

    symbols = sorted(
        path.stem.rsplit("_", 1)[0] for path in args.data_dir.glob("*_1h.parquet")
    )
    events: list[BreakoutEvent] = []
    opportunities = 0
    frames: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        entry_path = args.data_dir / f"{symbol}_{args.entry_interval}.parquet"
        if not entry_path.exists():
            continue
        entry_bars = pd.read_parquet(entry_path).reset_index(drop=True)
        trend_bars = load_trend_bars(
            args.data_dir, symbol, args.trend_interval
        )
        found, count = scan_timeframes(
            symbol,
            entry_bars,
            trend_bars,
            entry_interval=args.entry_interval,
            trend_interval=args.trend_interval,
        )
        events.extend(found)
        opportunities += count
        frames[symbol] = entry_bars
    if not events:
        print("没有突破回抽事件")
        return
    trades = [
        simulate(event, frames[event.symbol], mode, rr)
        for event in events
        for mode in StopMode
        for rr in (2.0, 3.0)
    ]
    summaries = summarize(trades, opportunities)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        summaries,
        opportunities,
        len(events),
        generated_at,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    payload = {
        "generated_at": generated_at,
        "entry_interval": args.entry_interval,
        "trend_interval": args.trend_interval,
        "opportunities": opportunities,
        "filled": len(events),
        "summaries": [
            {
                "stop_mode": item.stop_mode.value,
                "rr": item.rr,
                "opportunities": item.opportunities,
                "filled": item.filled,
                "mean_gross": item.mean_gross,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "win_rate": item.win_rate,
                "edge": item.edge,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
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
                "breakout_index": event.breakout_index,
                "retest_index": event.retest_index,
                "level": event.level,
                "entry": event.entry,
                "stop": event.structural_stop,
                "risk_atr": event.risk_atr,
            }
            for event in events
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suffix = (
        ""
        if args.entry_interval == "1h" and args.trend_interval == "4h"
        else f"_{args.entry_interval}_{args.trend_interval}"
    )
    md = args.output_dir / f"TREND_BREAKOUT_RETEST{suffix}.md"
    js = args.output_dir / f"TREND_BREAKOUT_RETEST{suffix}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"突破回抽扫描已写入 {md} 与 {js}")

def render_markdown(
    summaries: Sequence[RetestSummary],
    opportunities: int,
    filled: int,
    generated_at: str,
    *,
    entry_interval: str = "1h",
    trend_interval: str = "4h",
) -> str:
    """渲染扫描结果。"""
    lines = [
        f"# 趋势突破回抽（{trend_interval} 趋势 + {entry_interval} 整理突破 + 回抽）",
        "",
        f"- 生成时间：{generated_at}",
        (
            f"- 突破机会：{opportunities}；回抽成交：{filled}"
            f"（fill {'—' if opportunities == 0 else f'{filled / opportunities:.1%}'}）"
        ),
        "- 口径：突破前 20 根整理宽度 1.5–6 ATR；突破 0.25 ATR；回抽 0.5 ATR 内收盘守住",
        "- 固定止损 = entry ∓ 1 ATR；结构止损 = 回抽低点/突破位外侧 0.25 ATR",
        "- 成本：单边 0.05% 手续费 + 0.02% 滑点",
        "",
        "> 诊断，不写 evidence、不追加台账。",
        "",
        "| 止损 | 目标 | n | 毛均值 | 净均值 | 中位 R | 胜率 | 超额 | train | holdout | risk ATR | cost/R |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in summaries:
        lines.append(
            f"| `{item.stop_mode.value}` | {item.rr:.0f}R | {item.filled} | "
            f"{_signed(item.mean_gross)} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | "
            f"{_pct(item.win_rate)} | {_signed(item.edge)} | "
            f"{_signed(item.train_mean)} | {_signed(item.holdout_mean)} | "
            f"{_number(item.mean_risk_atr)} | {_number(item.mean_cost_r)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- `超额 = 胜率 - (1 + 平均成本/R) / (1 + R目标)`；≤0 直接淘汰。",
            "- 结构止损的 risk ATR 越大，仓位越小；不要只看 R 均值。",
            "- fill rate 低时，高均值可能只来自少数回抽；必须看 n。",
        ]
    )
    return "\n".join(lines) + "\n"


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
