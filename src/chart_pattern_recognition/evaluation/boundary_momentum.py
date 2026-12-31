"""边界动量的预注册前向记录（最小实现）。

规则（`boundary-momentum-v1`，冻结于 2026-11-02）：

- 周期：1h；品种：8 个 USDT 永续；
- 入场：S2 区间反转的**反向**——价格在区间下沿附近确认低点时做空、在上沿附近确认高点时做多，
  即"顺边界方向"，赌突破而不是回归；入场价 = 确认根收盘；
- 屏障：4×入场 ATR 止损、8×入场 ATR 止盈、200 根时间屏障；
- 成本：双边手续费 0.05% + 滑点 0.02%，永续资金费按真实结算点累积；
- 样本：只接受 `PREREGISTERED_AT` 之后确认的信号，之前的全部属于探索段，不进入前向统计。

该模块只做记录，不做参数搜索：任何 width/ratio/horizon 的调整都需要新版本号。

账本：`.data/trade-review/BOUNDARY_MOMENTUM_LEDGER.jsonl`（按 symbol+确认时间幂等）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.labels import PivotLabel
from ..analysis.range import DEFAULT_RANGE_SPEC, range_context
from ..analysis.snapshot import PivotFact
from ..core.atr import atr_series
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .corpus import usdm_path
from .smc_ob_v2 import FundingSeries, load_funding

_DATA_DIR = Path(".data")
_LEDGER = _DATA_DIR / "trade-review" / "BOUNDARY_MOMENTUM_LEDGER.jsonl"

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
_INTERVAL = "1h"
_BAR_SECONDS = 3_600
_FEE = 0.0005
_SLIPPAGE = 0.0002
_RISK_DOLLARS = 100.0

VERSION = "boundary-momentum-v1"
STOP_ATR = 4.0
TARGET_ATR = 8.0
HORIZON_BARS = 200
# 预注册时间：2026-11-02 00:00 UTC。此前的信号属于探索段，不得计入前向。
PREREGISTERED_AT = 1_793_577_600

__all__ = [
    "Record",
    "Spec",
    "Summary",
    "load_ledger",
    "record_signals",
    "resolve_record",
    "scan_signals",
    "spec_hash",
    "summarize",
    "write_ledger",
]


@dataclass(frozen=True, slots=True)
class Spec:
    """预注册参数；改动必须提升 `version`。"""

    version: str = VERSION
    interval: str = _INTERVAL
    stop_atr: float = STOP_ATR
    target_atr: float = TARGET_ATR
    horizon_bars: int = HORIZON_BARS
    registered_at: int = PREREGISTERED_AT

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.stop_atr <= 0 or self.target_atr <= 0 or self.horizon_bars <= 0:
            raise ValueError("屏障参数必须为正")
        if self.target_atr <= self.stop_atr:
            raise ValueError("预注册要求目标大于止损")


DEFAULT_SPEC = Spec()


def spec_hash(spec: Spec = DEFAULT_SPEC) -> str:
    """参数指纹，写进预注册文档，防止事后调参。"""
    payload = json.dumps(
        {
            "version": spec.version,
            "interval": spec.interval,
            "stop_atr": spec.stop_atr,
            "target_atr": spec.target_atr,
            "horizon_bars": spec.horizon_bars,
            "registered_at": spec.registered_at,
            "fee": _FEE,
            "slippage": _SLIPPAGE,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Summary:
    """前向样本汇总。"""

    n: int
    mean: float
    ci_low: float
    ci_high: float
    p: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class Record:
    """账本一行：一个信号及其（可能尚未产生的）结果。"""

    key: str
    symbol: str
    confirm_time: int
    direction: int
    entry: float
    atr: float
    stop: float
    target: float
    status: str
    exit_time: int | None = None
    exit_price: float | None = None
    bars: int | None = None
    net_r: float | None = None
    funding_r: float | None = None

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
            "funding_r": self.funding_r,
        }

    @classmethod
    def from_json(cls, payload: dict[str, object]) -> Record:
        return cls(
            key=cast(str, payload["key"]),
            symbol=cast(str, payload["symbol"]),
            confirm_time=cast(int, payload["confirm_time"]),
            direction=cast(int, payload["direction"]),
            entry=float(cast(float, payload["entry"])),
            atr=float(cast(float, payload["atr"])),
            stop=float(cast(float, payload["stop"])),
            target=float(cast(float, payload["target"])),
            status=cast(str, payload["status"]),
            exit_time=cast(int | None, payload["exit_time"]),
            exit_price=cast(float | None, payload["exit_price"]),
            bars=cast(int | None, payload["bars"]),
            net_r=cast(float | None, payload["net_r"]),
            funding_r=cast(float | None, payload["funding_r"]),
        )


def _label(price: float, previous: float, atr: float, kind: PivotKind) -> PivotLabel:
    if not (np.isfinite(atr) and atr > 0):
        return PivotLabel.NA
    delta = (price - previous) / atr
    if abs(delta) <= 0.1:
        return PivotLabel.EQH if kind is PivotKind.HIGH else PivotLabel.EQL
    if kind is PivotKind.HIGH:
        return PivotLabel.HH if delta > 0 else PivotLabel.LH
    return PivotLabel.HL if delta > 0 else PivotLabel.LL


def _state(high_label: PivotLabel | None, low_label: PivotLabel | None) -> str:
    if high_label in (None, PivotLabel.NA) or low_label in (None, PivotLabel.NA):
        return "unknown"
    if high_label is PivotLabel.HH and low_label is PivotLabel.HL:
        return "uptrend"
    if high_label is PivotLabel.LH and low_label is PivotLabel.LL:
        return "downtrend"
    return "range"


def scan_signals(
    frame: pd.DataFrame,
    pivots: tuple[ZigzagPivot, ...],
    atr: NDArray[np.float64],
    *,
    symbol: str,
    spec: Spec = DEFAULT_SPEC,
) -> list[Record]:
    """扫出预注册时间之后的 S2 反向信号（未判定）。

    与 `analysis/setups.py` 的 S2 规则同源，只把方向取反；区间判定用
    `DEFAULT_RANGE_SPEC`，与探索段保持一致。
    """
    close = frame["close"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)
    n = len(close)
    visible: list[PivotFact] = []
    last_price: dict[PivotKind, float] = {}
    last_label: dict[PivotKind, PivotLabel] = {}
    out: list[Record] = []
    seen: set[int] = set()

    ordered = sorted(
        (p for p in pivots if p.confirm_index is not None and p.index < n),
        key=lambda p: (int(cast(int, p.confirm_index)), p.index),
    )
    grouped: dict[int, list[ZigzagPivot]] = {}
    for pivot in ordered:
        grouped.setdefault(int(cast(int, pivot.confirm_index)), []).append(pivot)

    for c in sorted(grouped):
        if c >= n:
            continue
        for pivot in grouped[c]:
            a_pivot = float(atr[pivot.index])
            previous = last_price.get(pivot.kind)
            label = (
                PivotLabel.NA
                if previous is None
                else _label(pivot.price, previous, a_pivot, pivot.kind)
            )
            visible.append(
                PivotFact(
                    index=pivot.index,
                    time=None,
                    price=pivot.price,
                    kind=pivot.kind,
                    confirmed=True,
                    confirm_index=c,
                    label=label,
                    amplitude_atr=None,
                )
            )
            last_price[pivot.kind] = pivot.price
            last_label[pivot.kind] = label

        if int(times[c]) < spec.registered_at or c in seen:
            continue
        a = float(atr[c])
        if not (np.isfinite(a) and a > 0):
            continue
        if _state(last_label.get(PivotKind.HIGH), last_label.get(PivotKind.LOW)) != "range":
            continue
        context = range_context(visible, a, float(close[c]), DEFAULT_RANGE_SPEC)
        if (
            context.width_atr is None
            or context.width_atr < DEFAULT_RANGE_SPEC.min_width_atr
            or context.high is None
            or context.low is None
        ):
            continue
        current = visible[-1]
        if current.kind is PivotKind.LOW:
            if (current.price - context.low) / a > DEFAULT_RANGE_SPEC.boundary_tolerance_atr:
                continue
            direction = -1  # 原 S2 做多，反向做空
        elif current.kind is PivotKind.HIGH:
            if (context.high - current.price) / a > DEFAULT_RANGE_SPEC.boundary_tolerance_atr:
                continue
            direction = 1
        else:
            continue
        seen.add(c)
        entry = float(close[c])
        out.append(
            Record(
                key=f"{symbol}:{int(times[c])}",
                symbol=symbol,
                confirm_time=int(times[c]),
                direction=direction,
                entry=entry,
                atr=a,
                stop=entry - direction * spec.stop_atr * a,
                target=entry + direction * spec.target_atr * a,
                status="open",
            )
        )
    return out


def resolve_record(
    record: Record,
    frame: pd.DataFrame,
    *,
    spec: Spec = DEFAULT_SPEC,
    funding: FundingSeries | None = None,
) -> Record:
    """按已收盘 K 线判定；数据不足时保持 open。"""
    times = frame["time"].to_numpy(dtype=np.int64)
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    index = int(np.searchsorted(times, record.confirm_time))
    if index >= len(times) or int(times[index]) != record.confirm_time:
        return record
    end = min(len(times) - 1, index + spec.horizon_bars)
    direction = record.direction
    risk = record.atr * spec.stop_atr

    for j in range(index + 1, end + 1):
        hit_sl = high[j] >= record.stop if direction < 0 else low[j] <= record.stop
        hit_tp = low[j] <= record.target if direction < 0 else high[j] >= record.target
        if hit_sl or hit_tp:
            price = record.stop if hit_sl else record.target
            return _closed(record, price, j, index, risk, frame, funding, spec)
    if end >= index + spec.horizon_bars:
        return _closed(record, float(close[end]), end, index, risk, frame, funding, spec)
    return record


def _closed(
    record: Record,
    exit_price: float,
    exit_index: int,
    entry_index: int,
    risk: float,
    frame: pd.DataFrame,
    funding: FundingSeries | None,
    spec: Spec,
) -> Record:
    times = frame["time"].to_numpy(dtype=np.int64)
    bars = exit_index - entry_index
    gross = record.direction * (exit_price - record.entry) / risk
    fee = record.entry * (2.0 * _FEE + 2.0 * _SLIPPAGE) / risk
    notional = _RISK_DOLLARS * record.entry / risk
    funding_r = (
        0.0
        if funding is None
        else funding.cost(
            entry_time=int(times[entry_index]) + _BAR_SECONDS,
            exit_time=int(times[exit_index]) + _BAR_SECONDS,
            direction=record.direction,
            notional=notional,
        )
        / _RISK_DOLLARS
    )
    return Record(
        key=record.key,
        symbol=record.symbol,
        confirm_time=record.confirm_time,
        direction=record.direction,
        entry=record.entry,
        atr=record.atr,
        stop=record.stop,
        target=record.target,
        status="stop" if abs(exit_price - record.stop) < 1e-12 else ("target" if abs(exit_price - record.target) < 1e-12 else "timeout"),
        exit_time=int(times[exit_index]),
        exit_price=exit_price,
        bars=bars,
        net_r=gross - fee - funding_r,
        funding_r=funding_r,
    )


def load_ledger(path: Path = _LEDGER) -> dict[str, Record]:
    """读账本；坏行跳过并保留其余记录。"""
    if not path.exists():
        return {}
    records: dict[str, Record] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = cast(dict[str, object], json.loads(line))
            record = Record.from_json(payload)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        records[record.key] = record
    return records


def write_ledger(records: dict[str, Record], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records.values(), key=lambda r: (r.confirm_time, r.symbol))
    with path.open("w", encoding="utf-8") as handle:
        for record in ordered:
            handle.write(json.dumps(record.to_json(), ensure_ascii=False) + "\n")


def record_signals(
    *,
    spec: Spec = DEFAULT_SPEC,
    data_dir: Path = _DATA_DIR,
    symbols: tuple[str, ...] = _SYMBOLS,
    ledger: Path = _LEDGER,
) -> list[Record]:
    """扫描缓存行情、更新账本；已存在的 key 只更新状态，不重复计入。"""
    records = load_ledger(ledger)
    for symbol in symbols:
        path = usdm_path(symbol, spec.interval, data_dir=data_dir)
        if not path.exists():
            continue
        frame = pd.read_parquet(path).reset_index(drop=True)
        zig = zigzag_indicator(frame)
        df = zig.df
        atr = atr_series(
            df["high"].to_numpy(dtype=np.float64),
            df["low"].to_numpy(dtype=np.float64),
            df["close"].to_numpy(dtype=np.float64),
            period=8,
        )
        for signal in scan_signals(df, tuple(zig.pivots), atr, symbol=symbol, spec=spec):
            existing = records.get(signal.key)
            if existing is not None and existing.status != "open":
                continue
            records[signal.key] = resolve_record(signal, df, spec=spec, funding=_funding(symbol))
    write_ledger(records, ledger)
    return sorted(records.values(), key=lambda r: r.confirm_time)


def _funding(symbol: str) -> FundingSeries | None:
    try:
        return load_funding(
            symbol,
            start=PREREGISTERED_AT - 30 * 86_400,
            end=int(datetime.now(UTC).timestamp()) + 86_400,
        )
    except (httpx.HTTPError, OSError, ValueError):
        return None


def summarize(records: list[Record]) -> Summary:
    """只统计已判定的前向样本。"""
    closed = [
        r for r in records if r.status in ("stop", "target", "timeout") and r.net_r is not None
    ]
    if not closed:
        return Summary(n=0, mean=0.0, ci_low=0.0, ci_high=0.0, p=1.0, win_rate=0.0)
    values = np.asarray([cast(float, r.net_r) for r in closed], dtype=np.float64)
    stamped = [(r.confirm_time, cast(float, r.net_r)) for r in closed]
    low, high = block_bootstrap_ci(stamped, block_seconds=HORIZON_BARS * _BAR_SECONDS)
    return Summary(
        n=int(values.size),
        mean=float(values.mean()),
        ci_low=low,
        ci_high=high,
        p=block_bootstrap_p(stamped, block_seconds=HORIZON_BARS * _BAR_SECONDS),
        win_rate=float((values > 0).mean()),
    )


def main() -> None:
    records = record_signals()
    stats = summarize(records)
    print(f"spec {DEFAULT_SPEC.version} hash={spec_hash()}")
    print(
        f"账本 {len(records)} 条，已判定 {stats.n} 条，"
        f"均值 {stats.mean:+.3f}R  "
        f"块 CI [{stats.ci_low:+.3f},{stats.ci_high:+.3f}]  p={stats.p:.3f}  "
        f"胜率 {stats.win_rate:.1%}"
    )
    if stats.n == 0:
        print("尚无已判定的前向样本（数据截止日之前在数据里没有符合规则的信号即为正常）。")


if __name__ == "__main__":
    main()
