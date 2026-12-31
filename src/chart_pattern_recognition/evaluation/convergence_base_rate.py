"""收敛形态（对称三角、上升楔形、下降楔形）基率扫描。

事件 = 形态确认根收盘（`confirmed_at_index`）；方向 = 形态突破方向。
统一口径：1 ATR 止损、2R/3R 目标、72 根 horizon、同根先止损；
对照 = 同一根反向开仓。

只读 `.data/klines/spot`，写 `.data/trade-review/CONVERGENCE_BASE_RATE_*.md/.json`；
不写 evidence、不追加台账。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from ..core.atr import atr_series
from ..core.instruments import InstrumentParseError, Market
from ..core.patterns import (
    DEFAULT_PATTERN_SPEC,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    detect_patterns,
)
from ..core.zigzag import zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .alpha_htf_pyramid_oos import resample_ohlcv
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_INTERVALS = frozenset({"1h", "2h", "4h", "6h", "12h"})
_RESAMPLE_FACTOR: dict[str, int] = {"2h": 2, "4h": 4, "6h": 6, "12h": 12}
_MAX_BARS = 72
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
_CONVERGENCE_KINDS = (
    PatternKind.SYMMETRIC_TRIANGLE,
    PatternKind.RISING_WEDGE,
    PatternKind.FALLING_WEDGE,
)
_DIRECTION_BY_PATTERN: dict[PatternDirection, int] = {
    PatternDirection.BULLISH: 1,
    PatternDirection.BEARISH: -1,
}


def spec_hash() -> str:
    """冻结规则指纹；任何参数改动都会改变指纹，旧指纹作废。"""
    config = DEFAULT_EPISODE_CONFIG
    payload = {
        "version": "convergence-sym-triangle-v1",
        "pattern_spec": asdict(DEFAULT_PATTERN_SPEC),
        "entry": "confirmed_at_index_close",
        "stop_atr": 1.0,
        "target_r": 3.0,
        "max_hold_bars": _MAX_BARS,
        "fee": config.fee,
        "slippage": config.slippage,
        "interval": "4h",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


def load_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
    market: Market,
) -> pd.DataFrame | None:
    """读取指定市场与周期；目标周期无缓存时从 1h 重采样。"""
    try:
        path = market_path(symbol, interval, market, data_dir=data_dir)
    except InstrumentParseError:
        # 交易所目录里有中文交易对；一个脏 symbol 不该打断整轮扫描。
        return None
    if path.exists():
        return pd.read_parquet(path).reset_index(drop=True)
    factor = _RESAMPLE_FACTOR.get(interval)
    if factor is None:
        return None
    try:
        source = market_path(symbol, "1h", market, data_dir=data_dir)
    except InstrumentParseError:
        return None
    if not source.exists():
        return None
    return resample_ohlcv(pd.read_parquet(source).reset_index(drop=True), factor)


class PatternSide(StrEnum):
    """入场方向：breakout 按形态方向，contra 反向。"""

    BREAKOUT = "breakout"
    CONTRA = "contra"


@dataclass(frozen=True, slots=True)
class ConvergenceEvent:
    """一次已确认的收敛形态。"""

    symbol: str
    kind: PatternKind
    direction: int
    entry_index: int
    entry: float
    atr: float
    score: float


@dataclass(frozen=True, slots=True)
class ConvergenceTrade:
    """一个事件 × 方向 × R 目标。"""

    symbol: str
    kind: PatternKind
    entry_time: int
    side: PatternSide
    direction: int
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
class ConvergenceSummary:
    """一个形态 × 方向 × R 目标的聚合。"""

    kind: PatternKind
    side: PatternSide
    rr: float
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
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mean_bars: float | None


def to_events(
    symbol: str,
    patterns: Sequence[PatternMatch],
    close: ArrayLike,
    atr: ArrayLike,
) -> list[ConvergenceEvent]:
    """把已确认的收敛形态转成事件；方向不明或无确认根时跳过。"""
    close_arr = np.asarray(close, dtype=np.float64)
    atr_arr = np.asarray(atr, dtype=np.float64)
    events: list[ConvergenceEvent] = []
    for pattern in patterns:
        if pattern.kind not in _CONVERGENCE_KINDS:
            continue
        if pattern.status is not PatternStatus.CONFIRMED:
            continue
        index = pattern.confirmed_at_index
        if index is None or not 0 <= index < len(close_arr):
            continue
        direction = _DIRECTION_BY_PATTERN.get(pattern.direction)
        if direction is None:
            continue
        atr_at = float(atr_arr[index])
        if not np.isfinite(atr_at) or atr_at <= 0.0:
            continue
        events.append(
            ConvergenceEvent(
                symbol=symbol,
                kind=pattern.kind,
                direction=direction,
                entry_index=index,
                entry=float(close_arr[index]),
                atr=atr_at,
                score=pattern.score,
            )
        )
    return events


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
) -> list[ConvergenceEvent]:
    """扫描一个品种的收敛形态事件。"""
    close = bars["close"].to_numpy(dtype=np.float64)
    result = zigzag_indicator(bars)
    atr = atr_series(
        bars["high"].to_numpy(dtype=np.float64),
        bars["low"].to_numpy(dtype=np.float64),
        close,
        period=8,
    )
    patterns = detect_patterns(
        result.pivots,
        atr,
        close,
        settled_index=len(bars) - 2,
    )
    return to_events(symbol, patterns, close, atr)


def simulate(
    event: ConvergenceEvent,
    bars: pd.DataFrame,
    side: PatternSide,
    rr: float,
    max_hold_bars: int = _MAX_BARS,
) -> ConvergenceTrade:
    """固定 1 ATR 止损 + rr×ATR 目标，逐根扫描；同根先止损。"""
    if rr not in (2.0, 3.0):
        raise ValueError("rr 只支持 2.0 / 3.0")
    direction = event.direction if side is PatternSide.BREAKOUT else -event.direction
    entry = event.entry
    stop = entry - direction * event.atr
    target = entry + direction * rr * event.atr
    risk = event.atr
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    end = min(len(bars) - 1, event.entry_index + max_hold_bars)
    config = DEFAULT_EPISODE_CONFIG
    cost = entry * (2.0 * config.fee + 2.0 * config.slippage) / risk

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars_held = end - event.entry_index
    for index in range(event.entry_index + 1, end + 1):
        if (direction > 0 and float(low[index]) <= stop) or (
            direction < 0 and float(high[index]) >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars_held = index - event.entry_index
            break
        if (direction > 0 and float(high[index]) >= target) or (
            direction < 0 and float(low[index]) <= target
        ):
            exit_reason = "target"
            exit_price = target
            bars_held = index - event.entry_index
            break
    r_gross = direction * (exit_price - entry) / risk
    return ConvergenceTrade(
        symbol=event.symbol,
        kind=event.kind,
        entry_time=int(times[event.entry_index]),
        side=side,
        direction=direction,
        rr=rr,
        entry=entry,
        stop=stop,
        atr=event.atr,
        risk_atr=1.0,
        cost_r=cost,
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_gross,
        r_net=r_gross - cost,
    )


def summarize(
    trades: Sequence[ConvergenceTrade],
) -> tuple[ConvergenceSummary, ...]:
    """按形态 × 方向 × R 目标聚合；固定输出 12 组。"""
    summaries: list[ConvergenceSummary] = []
    for kind in _CONVERGENCE_KINDS:
        for side in PatternSide:
            for rr in (2.0, 3.0):
                selected = [
                    trade
                    for trade in trades
                    if trade.kind is kind
                    and trade.side is side
                    and trade.rr == rr
                ]
                summaries.append(_summary(kind, side, rr, selected))
    return tuple(summaries)


def _summary(
    kind: PatternKind,
    side: PatternSide,
    rr: float,
    selected: Sequence[ConvergenceTrade],
) -> ConvergenceSummary:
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
    return ConvergenceSummary(
        kind=kind,
        side=side,
        rr=rr,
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
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mean_bars=_mean([float(trade.bars_held) for trade in selected]),
    )


def render_markdown(
    summaries: Sequence[ConvergenceSummary],
    events: int,
    generated_at: str,
    *,
    interval: str = "1h",
    market: str = "spot",
    fingerprint: str = "",
) -> str:
    """渲染收敛形态基率。"""
    lines = [
        f"# 收敛形态基率（{market} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 已确认形态：{events}",
        f"- 规则指纹：`{fingerprint}`" if fingerprint else "- 规则指纹：—",
        "- 口径：确认根收盘入场；1 ATR 止损；2R/3R 目标；最长 72 根；同根先止损",
        "- 成本：单边 0.05% 手续费 + 0.02% 滑点",
        "",
        "> 诊断，不写 evidence、不追加台账。对照 = 同一根反向开仓。",
        "",
        "| 形态 | 方向 | 目标 | n | 多/空 | 毛均值 | 净均值 | 中位 R | 胜率 | 超额 | train | holdout |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in summaries:
        lines.append(
            f"| `{item.kind.value}` | `{item.side.value}` | {item.rr:.0f}R | "
            f"{item.filled} | {item.long_n}/{item.short_n} | "
            f"{_signed(item.mean_gross)} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | {_pct(item.win_rate)} | "
            f"{_signed(item.edge)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- `超额 = 胜率 - (1 + 平均成本/R) / (1 + R目标)`；≤0 直接淘汰。",
            "- `breakout` 为形态方向，`contra` 为同根反向；两者都不过线说明形态无方向性信息。",
            "- `train/holdout` 符号相反视为未验证；n<30 只报样本不足。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="收敛形态基率扫描")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="1h", choices=sorted(_INTERVALS))
    parser.add_argument("--market", default="spot", choices=("spot", "usdm"))
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    args = parser.parse_args(argv)

    market = Market(args.market)
    fingerprint = spec_hash()
    symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
    events: list[ConvergenceEvent] = []
    frames: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {args.market}")
            continue
        events.extend(scan_symbol(symbol, bars))
        frames[symbol] = bars
    if not events:
        print("没有收敛形态事件")
        return
    trades = [
        simulate(event, frames[event.symbol], side, rr)
        for event in events
        for side in PatternSide
        for rr in (2.0, 3.0)
    ]
    summaries = summarize(trades)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        summaries,
        len(events),
        generated_at,
        interval=args.interval,
        market=args.market,
        fingerprint=fingerprint,
    )
    payload = {
        "generated_at": generated_at,
        "spec_hash": fingerprint,
        "market": args.market,
        "interval": args.interval,
        "symbols": symbols,
        "events": len(events),
        "summaries": [
            {
                "kind": item.kind.value,
                "side": item.side.value,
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
                "mean_cost_r": item.mean_cost_r,
                "mean_bars": item.mean_bars,
            }
            for item in summaries
        ],
        "event_rows": [
            {
                "symbol": event.symbol,
                "kind": event.kind.value,
                "direction": event.direction,
                "entry_index": event.entry_index,
                "entry": event.entry,
                "atr": event.atr,
                "score": event.score,
            }
            for event in events
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"CONVERGENCE_BASE_RATE_{args.market}_{args.interval}"
    md = args.output_dir / f"{stem}.md"
    js = args.output_dir / f"{stem}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"收敛形态基率已写入 {md} 与 {js}")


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


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
