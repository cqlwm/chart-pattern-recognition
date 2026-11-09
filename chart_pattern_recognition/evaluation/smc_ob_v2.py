"""SMC 订单块 v2：补资金费成本、按时间块重算置信区间、预注册 walk-forward。

背景：`evaluation/trailing_exits.py` 的 6×ATR 移动止损格子在 1h/4h 混合样本上
单笔期望 +$4.89，但报告里有两个已知缺口：

1. **没有资金费**：那是永续合约口径才有的成本/收入；正费率时空头收钱、多头付钱，
   符号随 regime 翻转，不能按常数费率近似。
2. **置信区间未校正持仓重叠**：47% 的持仓在时间上重叠，个体重采样会把 SE 压低。

本模块只做三件事，不引入新参数搜索：

- `FundingSeries.cost`：按真实 8h 结算序列累积资金费，正数表示支出；
- `block_bootstrap_ci`：按时间块重采样（块内保留全部品种、全部方向的交易），
  保持横截面与时间上的相关性；
- `walk_forward`：把预注册规则按日历切段，逐段报告，不回头调参。

预注册的 v2：3% 固定止损 + 6×入场 ATR 移动止损（只上移）+ 1000 根时间屏障 +
资金费成本。ATR 倍数来自探索阶段的二次选择，**不构成独立证据**；walk-forward
在同一份历史上切段，只能验证稳定性，不能替代未来样本。

产物：`.data/trade-review/SMC_OB_V2.md` / `.json`；不写 evidence、不改 Tier。
"""

from __future__ import annotations

import io
import json
import math
import time
import zipfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    OrderBlockSetup,
    detect_order_block_events,
)
from ..analysis.pools import TargetRule
from ..atr import atr_series
from .corpus import spot_path
from .trailing_exits import Entry, simulate_trailing

_DATA_DIR = Path(".data")
_FUNDING_DIR = _DATA_DIR / "funding"
_OUTPUT_DIR = _DATA_DIR / "trade-review"

_VISION_URL = "https://data.binance.vision/data/futures/um/monthly/fundingRate"
_TIMEOUT = 30.0

_INTERVAL_SECONDS = {"1h": 3_600, "4h": 14_400}

# 与 `evaluation/trailing_exits.py` 保持同口径的账本参数（诊断脚本，非生产常量）。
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
_RISK_DOLLARS = 100.0
_FEE = 0.0005
_SLIPPAGE = 0.0002
_MAX_HOLD = 1_000
_KIND_OPEN = "open"

# 预注册：版本号一旦冻结，参数不得原地调整。
V2_VERSION = "smc-ob-v2"
V2_STOP_PCT = 0.03
V2_TRAIL_ATR = 6.0
V2_NOT_SCANNED = (5.0, 7.0, 8.0)  # 明确未扫描，仅作边界声明

__all__ = [
    "FundingSeries",
    "Report",
    "V2Stats",
    "block_bootstrap_ci",
    "build_trades",
    "run_report",
    "walk_forward",
    "write_report",
]


@dataclass(frozen=True, slots=True)
class FundingSeries:
    """一个交易对的资金费结算序列（秒级时间戳 + 每次费率）。

    时间戳与行情 ``time`` 列、``trigger_time`` 同单位（秒），避免调用方换算。
    """

    symbol: str
    times: NDArray[np.int64]
    rates: NDArray[np.float64]

    def cost(
        self,
        *,
        entry_time: int,
        exit_time: int,
        direction: int,
        notional: float,
    ) -> float:
        """持仓区间的资金费成本；正数表示支出。

        结算时点落在 ``(entry_time, exit_time]`` 才计入：入场之前的结算与你无关，
        出场当根不会持有到下一次结算。
        """
        if exit_time <= entry_time:
            return 0.0
        mask = (self.times > entry_time) & (self.times <= exit_time)
        return float(direction * self.rates[mask].sum() * notional)

    def coverage(self, start: int, end: int) -> float:
        """结算序列覆盖的时间占比，用于暴露数据缺口。"""
        if end <= start or self.times.size == 0:
            return 0.0
        first = int(self.times[0])
        last = int(self.times[-1])
        covered = max(0, min(last, end) - max(first, start))
        return covered / (end - start)


def _month_keys(start: int, end: int) -> list[str]:
    """[start, end] 覆盖的月份，格式 YYYY-MM。"""
    first = datetime.fromtimestamp(start, tz=UTC)
    last = datetime.fromtimestamp(end, tz=UTC)
    keys: list[str] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        keys.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return keys


def _vision_get(url: str) -> httpx.Response | None:
    """静态归档下载；404 表示当月未上市，网络抖动则退避重试。"""
    last: Exception | None = None
    for attempt in range(4):
        try:
            response = httpx.get(url, timeout=_TIMEOUT)
        except httpx.HTTPError as error:
            last = error
            time.sleep(0.6 * (attempt + 1))
            continue
        if response.status_code == 404:
            return None
        if response.status_code == 200:
            return response
        last = httpx.HTTPStatusError(
            f"HTTP {response.status_code}", request=response.request, response=response
        )
        time.sleep(0.6 * (attempt + 1))
    assert last is not None
    raise last


def _month_frame(symbol: str, month: str) -> pd.DataFrame | None:
    """下载一个月的资金费归档；未上市（404）返回 None。"""
    url = f"{_VISION_URL}/{symbol}/{symbol}-fundingRate-{month}.zip"
    response = _vision_get(url)
    if response is None:
        return None
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        name = archive.namelist()[0]
        raw = pd.read_csv(io.BytesIO(archive.read(name)))
    return pd.DataFrame(
        {
            "time": raw["calc_time"].to_numpy(dtype=np.int64) // 1000,
            "rate": raw["last_funding_rate"].to_numpy(dtype=np.float64),
        }
    )


def fetch_funding(symbol: str, *, start: int, end: int) -> FundingSeries:
    """按月归档拉取资金费率（data.binance.vision），失败直接抛错。

    归档里的 ``calc_time`` 是毫秒，落库统一换算成秒，与行情 ``time`` 对齐。
    用归档而不是 REST：REST 在连续分页时会触发 403，归档是静态 CDN，可复现。
    """
    months = _month_keys(start, end)
    frames: list[pd.DataFrame] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_month_frame, symbol, month) for month in months]
        for future in futures:
            frame = future.result()
            if frame is not None and not frame.empty:
                frames.append(frame)
    if not frames:
        return FundingSeries(
            symbol=symbol,
            times=np.asarray([], dtype=np.int64),
            rates=np.asarray([], dtype=np.float64),
        )
    merged = pd.concat(frames, ignore_index=True).drop_duplicates(subset="time")
    merged = merged[(merged["time"] >= start) & (merged["time"] <= end)]
    merged = merged.sort_values("time")
    return FundingSeries(
        symbol=symbol,
        times=merged["time"].to_numpy(dtype=np.int64),
        rates=merged["rate"].to_numpy(dtype=np.float64),
    )


def load_funding(symbol: str, *, start: int, end: int, refresh: bool = False) -> FundingSeries:
    """读缓存；缺缓存或要求刷新时走网络并落盘。"""
    path = _FUNDING_DIR / f"{symbol}.parquet"
    if path.exists() and not refresh:
        frame = pd.read_parquet(path)
        mask = (frame["time"] >= start) & (frame["time"] <= end)
        return FundingSeries(
            symbol=symbol,
            times=frame.loc[mask, "time"].to_numpy(dtype=np.int64),
            rates=frame.loc[mask, "rate"].to_numpy(dtype=np.float64),
        )
    series = fetch_funding(symbol, start=start, end=end)
    _FUNDING_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"time": series.times, "rate": series.rates}).to_parquet(path, index=False)
    return series


def block_bootstrap_ci(
    samples: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """按时间块重采样的均值置信区间。

    同一个时间块内的全部样本一起被抽中或一起不被抽中，因此块内相关性
    （同品种连续持仓、跨品种同涨同跌）不会被当成独立观测。
    """
    draws = bootstrap_means(
        samples, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    if draws is None:
        value = float(np.mean([v for _, v in samples])) if samples else 0.0
        return (value, value)
    alpha = (1.0 - confidence) / 2.0
    low, high = np.quantile(draws, [alpha, 1.0 - alpha])
    return (float(low), float(high))


def bootstrap_means(
    samples: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 0,
) -> NDArray[np.float64] | None:
    """块重采样得到的一组均值；样本不足以分块时返回 None。"""
    if not samples:
        return None
    blocks: dict[int, list[float]] = {}
    for stamp, value in samples:
        blocks.setdefault(stamp // block_seconds, []).append(value)
    keys = sorted(blocks)
    if len(keys) < 2:
        return None
    rng = np.random.default_rng(seed)
    arrays: list[NDArray[np.float64]] = [
        np.asarray(blocks[key], dtype=np.float64) for key in keys
    ]
    draws = np.empty(n_boot, dtype=np.float64)
    for i in range(n_boot):
        pick = rng.integers(0, len(keys), len(keys)).tolist()
        draws[i] = np.concatenate([arrays[int(k)] for k in pick]).mean()
    return draws


def block_bootstrap_p(
    samples: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 0,
) -> float:
    """单侧 p 值：块重采样均值 ≤ 0 的比例。"""
    draws = bootstrap_means(
        samples, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    if draws is None:
        return 1.0
    return float((draws <= 0.0).mean())


@dataclass(frozen=True, slots=True)
class Fold:
    """walk-forward 的一段。"""

    start: int
    end: int
    n: int
    mean: float
    win_rate: float


def walk_forward(
    samples: Sequence[tuple[int, float]],
    *,
    folds: int = 5,
) -> tuple[Fold, ...]:
    """按触发时间等分日历段，逐段汇报；不做任何段内拟合。"""
    if not samples:
        return ()
    ordered = sorted(samples, key=lambda item: item[0])
    size = max(1, math.ceil(len(ordered) / folds))
    out: list[Fold] = []
    for index in range(0, len(ordered), size):
        chunk = ordered[index : index + size]
        values = np.asarray([value for _, value in chunk], dtype=np.float64)
        out.append(
            Fold(
                start=int(chunk[0][0]),
                end=int(chunk[-1][0]),
                n=int(values.size),
                mean=float(values.mean()),
                win_rate=float((values > 0.0).mean()),
            )
        )
    return tuple(out)


@dataclass(frozen=True, slots=True)
class V2Trade:
    """一笔预注册口径的交易。"""

    symbol: str
    interval: str
    role: str
    direction: int
    trigger_time: int
    kind: str
    bars: int
    gross: float
    fee: float
    funding: float

    @property
    def net(self) -> float:
        return self.gross - self.fee - self.funding


@dataclass(frozen=True, slots=True)
class V2Stats:
    """一档角色 × 周期的汇总。"""

    n: int
    win_rate: float
    avg_win: float
    avg_loss: float
    mean_gross: float
    mean_fee: float
    mean_funding: float
    expectancy: float
    ci_analytic_low: float
    ci_analytic_high: float
    ci_block_low: float
    ci_block_high: float
    p_block: float
    median_bars: float
    folds: tuple[Fold, ...]


@dataclass(frozen=True, slots=True)
class Report:
    """整份报告。"""

    version: str
    generated_at: str
    entries: int
    funding_start: dict[str, int]
    unfunded_dropped: int
    stats: dict[str, V2Stats]
    stats_all: dict[str, V2Stats]
    trades: list[V2Trade]


def collect_entries() -> list[Entry]:
    """与 TRAILING_EXITS 完全一致的入场集合（订单块本体 + 同色对照）。"""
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


def _simulate_v2(
    entry: Entry,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
) -> tuple[str, float, int]:
    stop = entry.entry * (1.0 - entry.direction * V2_STOP_PCT)
    return simulate_trailing(
        high,
        low,
        close,
        trigger=entry.trigger_index,
        direction=entry.direction,
        stop=stop,
        atr=entry.atr,
        multiple=V2_TRAIL_ATR,
        max_hold=_MAX_HOLD,
    )


type PriceFrame = tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]


def _frames(symbols: Sequence[str], intervals: Sequence[str]) -> dict[tuple[str, str], PriceFrame]:
    out: dict[tuple[str, str], PriceFrame] = {}
    for symbol in symbols:
        for interval in intervals:
            path = _DATA_DIR / f"{symbol}_{interval}.parquet"
            if not path.exists():
                continue
            frame = pd.read_parquet(path).reset_index(drop=True)
            out[(symbol, interval)] = (
                frame["high"].to_numpy(dtype=np.float64),
                frame["low"].to_numpy(dtype=np.float64),
                frame["close"].to_numpy(dtype=np.float64),
            )
    return out


def build_trades(
    entries: Sequence[Entry],
    frames: dict[tuple[str, str], PriceFrame],
    funding: dict[str, FundingSeries],
) -> list[V2Trade]:
    """把入场点翻译成 v2 账本；未平仓的不计入。"""
    notional = _RISK_DOLLARS / V2_STOP_PCT
    fee = notional * (2.0 * _FEE + 2.0 * _SLIPPAGE)
    trades: list[V2Trade] = []
    for entry in entries:
        key = (entry.symbol, entry.interval)
        if key not in frames:
            continue
        high, low, close = frames[key]
        kind, exit_price, bars = _simulate_v2(entry, high, low, close)
        if kind == _KIND_OPEN:
            continue
        gross = entry.direction * (exit_price - entry.entry) / entry.entry * notional
        exit_time = entry.trigger_time + bars * _INTERVAL_SECONDS[entry.interval]
        series = funding.get(entry.symbol)
        funding_cost = (
            0.0
            if series is None
            else series.cost(
                entry_time=entry.trigger_time,
                exit_time=exit_time,
                direction=entry.direction,
                notional=notional,
            )
        )
        trades.append(
            V2Trade(
                symbol=entry.symbol,
                interval=entry.interval,
                role=entry.role,
                direction=entry.direction,
                trigger_time=entry.trigger_time,
                kind=kind,
                bars=bars,
                gross=gross,
                fee=fee,
                funding=funding_cost,
            )
        )
    return trades


def _stats(trades: Sequence[V2Trade], *, block_seconds: int) -> V2Stats:
    nets = np.asarray([t.net for t in trades], dtype=np.float64)
    gross = np.asarray([t.gross for t in trades], dtype=np.float64)
    funding = np.asarray([t.funding for t in trades], dtype=np.float64)
    wins = nets[nets > 0.0]
    losses = nets[nets <= 0.0]
    mean = float(nets.mean())
    se = float(nets.std(ddof=1) / math.sqrt(nets.size)) if nets.size > 1 else 0.0
    stamped = [(t.trigger_time, t.net) for t in trades]
    low, high = block_bootstrap_ci(stamped, block_seconds=block_seconds)
    p_block = block_bootstrap_p(stamped, block_seconds=block_seconds)
    return V2Stats(
        n=int(nets.size),
        win_rate=float(wins.size / nets.size),
        avg_win=float(wins.mean()) if wins.size else 0.0,
        avg_loss=float(abs(losses.mean())) if losses.size else 0.0,
        mean_gross=float(gross.mean()),
        mean_fee=float(np.mean([t.fee for t in trades])),
        mean_funding=float(funding.mean()),
        expectancy=mean,
        ci_analytic_low=mean - 1.96 * se,
        ci_analytic_high=mean + 1.96 * se,
        ci_block_low=low,
        ci_block_high=high,
        p_block=p_block,
        median_bars=float(np.median([t.bars for t in trades])),
        folds=walk_forward([(t.trigger_time, t.net) for t in trades]),
    )


def run_report(*, refresh_funding: bool = False) -> Report:
    """跑完整流程：入场 → 模拟 → 资金费 → 分组统计。"""
    entries = collect_entries()
    symbols = sorted({entry.symbol for entry in entries})
    intervals = sorted({entry.interval for entry in entries})
    frames = _frames(symbols, intervals)
    times = [entry.trigger_time for entry in entries]
    start, end = min(times), max(times)
    funding: dict[str, FundingSeries] = {}
    funding_start: dict[str, int] = {}
    for symbol in symbols:
        series = load_funding(
            symbol, start=start, end=end + 30 * 86_400, refresh=refresh_funding
        )
        funding[symbol] = series
        if series.times.size:
            funding_start[symbol] = int(series.times[0])
    trades = build_trades(entries, frames, funding)
    # 资金费起始之前的交易无法定价持有成本，剔除并显式记录，避免把无成本样本混进来。
    priced = [
        t for t in trades if t.trigger_time >= funding_start.get(t.symbol, 0)
    ]
    dropped = len(trades) - len(priced)
    stats_all = _group_stats(trades)
    trades = priced
    stats = _group_stats(trades)

    return Report(
        version=V2_VERSION,
        generated_at=datetime.now(UTC).isoformat(),
        entries=len(entries),
        funding_start=funding_start,
        unfunded_dropped=dropped,
        stats=stats,
        stats_all=stats_all,
        trades=trades,
    )


def _group_stats(trades: Sequence[V2Trade]) -> dict[str, V2Stats]:
    """按角色 × 周期汇总；ALL 为两周期合并。"""
    stats: dict[str, V2Stats] = {}
    for role in ("primary", "control"):
        for interval in ("1h", "4h", "ALL"):
            subset = [
                t
                for t in trades
                if t.role == role and (interval == "ALL" or t.interval == interval)
            ]
            if not subset:
                continue
            if interval == "ALL":
                block_seconds = 86_400
            else:
                bar_seconds = _INTERVAL_SECONDS[interval]
                block_seconds = max(int(np.median([t.bars for t in subset])) * bar_seconds, 86_400)
            stats[f"{role}:{interval}"] = _stats(subset, block_seconds=block_seconds)
    return stats


def _fmt(value: float) -> str:
    return f"{value:+.2f}"


def write_report(report: Report) -> Path:
    """写 markdown + json；只写 trade-review，不碰 evidence。"""
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# SMC 订单块 v2：资金费 + 重叠校正 + 预注册 walk-forward",
        "",
        (
            f"- 预注册规则：{V2_STOP_PCT:.0%} 固定止损 + {V2_TRAIL_ATR:g}×入场 ATR 只上移追踪"
            f" + {_MAX_HOLD} 根时间屏障"
        ),
        (
            f"- 成本：手续费 {_FEE:.2%} + 滑点 {_SLIPPAGE:.2%}（双边）；"
            "资金费按真实 8h 结算累积（永续口径）"
        ),
        "- 重叠校正：按时间块重采样，块内保留全部品种与方向的交易",
        "- ATR 倍数 2/4/6 来自 TRAILING_EXITS 的事后扫描，**不构成独立证据**；5/7/8 未扫描",
        (
            f"- 资金费定价：剔除 {report.unfunded_dropped:,} 笔在资金费起始之前的交易"
            f"（保留 {len(report.trades):,} 笔）"
        ),
        f"- 生成于 {report.generated_at}",
        "",
        "| 角色:周期 | n | 胜率 | 毛期望 | 手续费 | 资金费 | 净期望 | 解析 CI | 块 CI | p(块) | 中位持仓 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, item in report.stats.items():
        lines.append(
            f"| {key} | {item.n:,} | {item.win_rate:.1%} | ${_fmt(item.mean_gross)} | "
            f"${item.mean_fee:.2f} | ${_fmt(item.mean_funding)} | **${_fmt(item.expectancy)}** | "
            f"[{item.ci_analytic_low:+.2f}, {item.ci_analytic_high:+.2f}] | "
            f"**[{item.ci_block_low:+.2f}, {item.ci_block_high:+.2f}]** | "
            f"{item.p_block:.3f} | {item.median_bars:.0f} 根 |"
        )

    lines += [
        "",
        "## 口径敏感性：把资金费起始之前的交易按 0 成本计入（与 TRAILING_EXITS 可比）",
        "",
        "| 角色:周期 | n | 净期望 | 块 CI | p(块) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, item in report.stats_all.items():
        lines.append(
            f"| {key} | {item.n:,} | **${_fmt(item.expectancy)}** | "
            f"[{item.ci_block_low:+.2f}, {item.ci_block_high:+.2f}] | {item.p_block:.3f} |"
        )

    lines += ["", "## walk-forward（同一份历史切段，只验证稳定性）", ""]
    for key, item in report.stats.items():
        cells = " → ".join(
            f"{datetime.fromtimestamp(fold.start, tz=UTC):%Y-%m} ${fold.mean:+.1f}"
            for fold in item.folds
        )
        lines.append(f"- `{key}`：{cells}")

    path = _OUTPUT_DIR / "SMC_OB_V2.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {
        "version": report.version,
        "generated_at": report.generated_at,
        "entries": report.entries,
        "funding_start": report.funding_start,
        "unfunded_dropped": report.unfunded_dropped,
        "pre_registered": {
            "stop_pct": V2_STOP_PCT,
            "trail_atr": V2_TRAIL_ATR,
            "max_hold_bars": _MAX_HOLD,
            "funding": "perp",
            "not_scanned": list(V2_NOT_SCANNED),
            "caveat": "ATR 倍数来自 TRAILING_EXITS 的事后扫描，不构成独立证据",
        },
        "stats_including_unfunded": {
            key: {
                "n": item.n,
                "expectancy": item.expectancy,
                "ci_block": [item.ci_block_low, item.ci_block_high],
                "p_block": item.p_block,
            }
            for key, item in report.stats_all.items()
        },
        "stats": {
            key: {
                "n": item.n,
                "win_rate": item.win_rate,
                "avg_win": item.avg_win,
                "avg_loss": item.avg_loss,
                "mean_gross": item.mean_gross,
                "mean_fee": item.mean_fee,
                "mean_funding": item.mean_funding,
                "expectancy": item.expectancy,
                "ci_analytic": [item.ci_analytic_low, item.ci_analytic_high],
                "ci_block": [item.ci_block_low, item.ci_block_high],
                "p_block": item.p_block,
                "median_bars": item.median_bars,
                "folds": [
                    {
                        "start": fold.start,
                        "end": fold.end,
                        "n": fold.n,
                        "mean": fold.mean,
                        "win_rate": fold.win_rate,
                    }
                    for fold in item.folds
                ],
            }
            for key, item in report.stats.items()
        },
    }
    path.with_suffix(".json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def main() -> None:
    report = run_report()
    path = write_report(report)
    print(f"written: {path}")
    for key, item in report.stats.items():
        print(
            f"{key:<14} n={item.n:<6} EV=${_fmt(item.expectancy)} "
            f"gross=${_fmt(item.mean_gross)} funding=${_fmt(item.mean_funding)} "
            f"CI(block)=[{item.ci_block_low:+.2f},{item.ci_block_high:+.2f}]"
        )


if __name__ == "__main__":
    main()
