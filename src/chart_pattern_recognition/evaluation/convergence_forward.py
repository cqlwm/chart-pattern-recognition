"""对称三角形 paper 前向台账。

只接受预注册冻结时间（2026-12-03 00:00 UTC）之后确认的 4h 对称三角形；
规则与预注册一致：确认根收盘入场、1 ATR 止损、3R 目标、72 根屏障、14bp。
账本 `.data/trade-review/CONVERGENCE_FORWARD_LEDGER.jsonl`，
按 `symbol:confirm_time` 幂等，只追加新信号与更新未结算记录。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ..core.atr import atr_series
from ..core.instruments import Market
from ..core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    detect_patterns,
)
from ..core.zigzag import zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from .convergence_base_rate import load_bars

_DATA_DIR = Path(".data")
_LEDGER = _DATA_DIR / "trade-review" / "CONVERGENCE_FORWARD_LEDGER.jsonl"
_MAX_BARS = 72
_TARGET_R = 3.0
_FORWARD_START = 1796256000  # 2026-12-03 00:00:00 UTC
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
_DIRECTION_BY_PATTERN: dict[PatternDirection, int] = {
    PatternDirection.BULLISH: 1,
    PatternDirection.BEARISH: -1,
}


@dataclass(frozen=True, slots=True)
class ForwardRecord:
    """一条 paper 前向记录。"""

    key: str
    symbol: str
    confirm_time: int
    direction: int
    entry: float
    atr: float
    stop: float
    target: float
    status: str
    exit_time: int | None
    exit_price: float | None
    bars: int
    net_r: float | None
    recorded_at: int

    def to_json(self) -> dict[str, object]:
        return {
            "key": self.key,
            "symbol": self.symbol,
            "confirm_time": self.confirm_time,
            "direction": self.direction,
            "entry": self.entry,
            "atr": self.atr,
            "stop": self.stop,
            "target": self.target,
            "status": self.status,
            "exit_time": self.exit_time,
            "exit_price": self.exit_price,
            "bars": self.bars,
            "net_r": self.net_r,
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_json(cls, payload: dict[str, object]) -> ForwardRecord:
        return cls(
            key=str(payload["key"]),
            symbol=str(payload["symbol"]),
            confirm_time=int(payload["confirm_time"]),  # type: ignore[arg-type]
            direction=int(payload["direction"]),  # type: ignore[arg-type]
            entry=float(payload["entry"]),  # type: ignore[arg-type]
            atr=float(payload["atr"]),  # type: ignore[arg-type]
            stop=float(payload["stop"]),  # type: ignore[arg-type]
            target=float(payload["target"]),  # type: ignore[arg-type]
            status=str(payload["status"]),
            exit_time=(
                None
                if payload.get("exit_time") is None
                else int(payload["exit_time"])  # type: ignore[arg-type]
            ),
            exit_price=(
                None
                if payload.get("exit_price") is None
                else float(payload["exit_price"])  # type: ignore[arg-type]
            ),
            bars=int(payload["bars"]),  # type: ignore[arg-type]
            net_r=(
                None
                if payload.get("net_r") is None
                else float(payload["net_r"])  # type: ignore[arg-type]
            ),
            recorded_at=int(payload["recorded_at"]),  # type: ignore[arg-type]
        )


def to_signals(
    symbol: str,
    patterns: Sequence[PatternMatch],
    close: np.ndarray,
    atr: np.ndarray,
    times: np.ndarray,
    *,
    start_time: int,
    recorded_at: int | None = None,
) -> list[ForwardRecord]:
    """把冻结时间后确认的对称三角形转成台账记录。"""
    stamp = (
        int(datetime.now(UTC).timestamp()) if recorded_at is None else recorded_at
    )
    records: list[ForwardRecord] = []
    for pattern in patterns:
        if pattern.kind is not PatternKind.SYMMETRIC_TRIANGLE:
            continue
        if pattern.status is not PatternStatus.CONFIRMED:
            continue
        index = pattern.confirmed_at_index
        if index is None or not 0 <= index < len(close):
            continue
        direction = _DIRECTION_BY_PATTERN.get(pattern.direction)
        if direction is None:
            continue
        confirm_time = int(times[index])
        if confirm_time < start_time:
            continue
        atr_at = float(atr[index])
        if not np.isfinite(atr_at) or atr_at <= 0.0:
            continue
        entry = float(close[index])
        records.append(
            ForwardRecord(
                key=f"{symbol}:{confirm_time}",
                symbol=symbol,
                confirm_time=confirm_time,
                direction=direction,
                entry=entry,
                atr=atr_at,
                stop=entry - direction * atr_at,
                target=entry + direction * _TARGET_R * atr_at,
                status="open",
                exit_time=None,
                exit_price=None,
                bars=0,
                net_r=None,
                recorded_at=stamp,
            )
        )
    return records


def resolve(
    record: ForwardRecord,
    bars: pd.DataFrame,
    *,
    max_hold_bars: int = _MAX_BARS,
) -> ForwardRecord:
    """按已收盘 K 线结算；数据不足时保持 open。"""
    if record.status != "open":
        return record
    times = bars["time"].to_numpy(dtype=np.int64)
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    index = int(np.searchsorted(times, record.confirm_time))
    if index >= len(times) or int(times[index]) != record.confirm_time:
        return record
    end = min(len(times) - 1, index + max_hold_bars)
    direction = record.direction
    for cursor in range(index + 1, end + 1):
        hit_stop = (
            float(high[cursor]) >= record.stop
            if direction < 0
            else float(low[cursor]) <= record.stop
        )
        hit_target = (
            float(low[cursor]) <= record.target
            if direction < 0
            else float(high[cursor]) >= record.target
        )
        if hit_stop:
            return _close(record, record.stop, cursor, index, bars, "stop")
        if hit_target:
            return _close(record, record.target, cursor, index, bars, "target")
    if end >= index + max_hold_bars:
        return _close(record, float(close[end]), end, index, bars, "timeout")
    return record


def _close(
    record: ForwardRecord,
    exit_price: float,
    exit_index: int,
    entry_index: int,
    bars: pd.DataFrame,
    status: str,
) -> ForwardRecord:
    times = bars["time"].to_numpy(dtype=np.int64)
    gross = record.direction * (exit_price - record.entry) / record.atr
    config = DEFAULT_EPISODE_CONFIG
    cost = record.entry * (2.0 * config.fee + 2.0 * config.slippage) / record.atr
    return replace(
        record,
        status=status,
        exit_time=int(times[exit_index]),
        exit_price=exit_price,
        bars=exit_index - entry_index,
        net_r=gross - cost,
    )


def load_ledger(path: Path = _LEDGER) -> dict[str, ForwardRecord]:
    """读账本；坏行跳过并保留其余记录。"""
    if not path.exists():
        return {}
    records: dict[str, ForwardRecord] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = cast(dict[str, object], json.loads(line))
            record = ForwardRecord.from_json(payload)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        records[record.key] = record
    return records


def write_ledger(records: dict[str, ForwardRecord], path: Path = _LEDGER) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records.values(), key=lambda item: (item.confirm_time, item.symbol))
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        for record in ordered:
            handle.write(json.dumps(record.to_json(), ensure_ascii=False) + "\n")
    temp.replace(path)


def run(
    *,
    symbols: Sequence[str] = _DEFAULT_SYMBOLS,
    interval: str = "4h",
    market: Market = Market.SPOT,
    data_dir: Path = _DATA_DIR,
    ledger: Path = _LEDGER,
    start_time: int = _FORWARD_START,
) -> list[ForwardRecord]:
    """扫描缓存行情、更新账本；已结算记录不重复计入。"""
    records = load_ledger(ledger)
    for symbol in symbols:
        bars = load_bars(data_dir, symbol, interval, market)
        if bars is None:
            continue
        close = bars["close"].to_numpy(dtype=np.float64)
        atr = atr_series(
            bars["high"].to_numpy(dtype=np.float64),
            bars["low"].to_numpy(dtype=np.float64),
            close,
            period=8,
        )
        result = zigzag_indicator(bars)
        patterns = detect_patterns(
            result.pivots,
            atr,
            close,
            settled_index=len(bars) - 2,
        )
        times = bars["time"].to_numpy(dtype=np.int64)
        for signal in to_signals(
            symbol,
            patterns,
            close,
            atr,
            times,
            start_time=start_time,
        ):
            existing = records.get(signal.key)
            if existing is not None and existing.status != "open":
                continue
            records[signal.key] = resolve(signal, bars)
    write_ledger(records, ledger)
    return sorted(records.values(), key=lambda item: (item.confirm_time, item.symbol))


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="对称三角形 paper 前向台账")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--ledger", type=Path, default=_LEDGER)
    parser.add_argument("--market", default="spot", choices=("spot", "usdm"))
    parser.add_argument("--interval", default="4h")
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    parser.add_argument("--start-time", type=int, default=_FORWARD_START)
    args = parser.parse_args(argv)

    symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
    records = run(
        symbols=symbols,
        interval=args.interval,
        market=Market(args.market),
        data_dir=args.data_dir,
        ledger=args.ledger,
        start_time=args.start_time,
    )
    settled = [record for record in records if record.status != "open"]
    values = [record.net_r for record in settled if record.net_r is not None]
    print(f"前向记录：{len(records)}；已结算：{len(settled)}；未结算：{len(records) - len(settled)}")
    if values:
        wins = sum(1 for value in values if value > 0.0)
        print(
            f"净均值：{np.mean(values):+.3f}R；胜率：{wins / len(values):.1%}；"
            f"目标：{sum(1 for r in settled if r.status == 'target')}；"
            f"止损：{sum(1 for r in settled if r.status == 'stop')}；"
            f"时间：{sum(1 for r in settled if r.status == 'timeout')}"
        )
    print(f"账本：{args.ledger}")


if __name__ == "__main__":
    main()
