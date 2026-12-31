"""`is_breakout` 翻转策略的 5m 回测（诊断，不写 evidence）。

口径
----
- 指标：`alpha_trend_indicator(period=8, atr_multiple=1.0)`，只用 `is_breakout` / `trend`。
- 入场：突破根收盘价成交；`trend > 0` 做多，`trend < 0` 做空。
- 离场：下一次反向突破根收盘价平仓 —— 即「突破即反手」，单仓、永远在场。
- 成本：taker 5bp + 滑点 2bp，单边；往返 14bp 直接从收益里扣。
- 数据：Binance 现货 5m，缓存到 `.data/klines/spot/`，只补缺失区间。

输出
----
- `.data/trade-review/ALPHA_BREAKOUT_5M.md` / `.json`
- 盈利交易的时间分布：UTC 小时、星期、持仓时长、方向。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_breakout_5m
```
"""

from __future__ import annotations

import itertools
import json
import sys
import time as time_module
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.alpha_trend_indicator import alpha_trend_indicator
from ..core.instruments import Instrument, Market, kline_cache_path
from ..core.intervals import interval_seconds
from ..market.binance import (
    BinanceError,
    fetch_klines_range,
    klines_to_frame,
)
from ..research.stats import StatsConfig, summarize

_INTERVAL = "5m"
_START = "2024-11-01"
_CACHE_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")

SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)

_FEE = 0.0005
_SLIPPAGE = 0.0002
_COST = 2.0 * (_FEE + _SLIPPAGE)

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"

_HOURS = tuple(range(24))
_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_STATS = StatsConfig(min_samples=30)
_BOOT_SEED = 7


@dataclass(frozen=True, slots=True)
class Trade:
    """一次突破翻转交易（入场根收盘 → 反向突破根收盘）。"""

    symbol: str
    direction: int
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    entry_index: int
    exit_index: int
    bars: int
    gross: float
    net: float

    @property
    def entry_hour(self) -> int:
        return _utc_datetime(self.entry_time).hour

    @property
    def entry_weekday(self) -> int:
        return _utc_datetime(self.entry_time).weekday()

    @property
    def is_win(self) -> bool:
        return self.net > 0.0


def _utc_datetime(seconds: int) -> datetime:
    return datetime.fromtimestamp(int(seconds), tz=UTC)


def load_5m(
    symbol: str,
    start: datetime,
    end: datetime,
    *,
    cache_dir: Path = _CACHE_DIR,
) -> pd.DataFrame:
    """读取缓存并补齐 `[start, end]` 区间，返回升序去重的 OHLCV 表。"""
    instrument = Instrument(Market.SPOT, symbol)
    path = kline_cache_path(cache_dir, instrument, _INTERVAL)
    existing = (
        pd.read_parquet(path).reset_index(drop=True)
        if path.exists()
        else pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    )
    start_sec = int(start.timestamp())
    end_sec = int(end.timestamp())

    known = existing["time"].to_numpy(dtype=np.int64)
    gaps = _missing_ranges(known, start_sec, end_sec, interval_seconds(_INTERVAL))
    fetched: list[pd.DataFrame] = []
    for low, high in gaps:
        try:
            rows = fetch_klines_range(instrument, _INTERVAL, low, high)
        except BinanceError as exc:  # 网络抖动不该让整轮回测失败，用已有缓存继续
            print(f"{symbol} 补齐行情失败，使用缓存继续：{exc}", file=sys.stderr)
            break
        if rows:
            fetched.append(klines_to_frame(rows))

    frames = [existing, *fetched]
    merged = (
        pd.concat(frames, ignore_index=True)
        .drop_duplicates(subset="time")
        .sort_values("time")
        .reset_index(drop=True)
    )
    if fetched:
        path.parent.mkdir(parents=True, exist_ok=True)
        merged.to_parquet(path, index=False)
    in_window = (merged["time"] >= start_sec) & (merged["time"] <= end_sec)
    return merged[in_window].reset_index(drop=True)


def _missing_ranges(
    times: NDArray[np.int64], start: int, end: int, step: int
) -> list[tuple[int, int]]:
    """返回 `[start, end]` 内未覆盖的闭区间。"""
    if start > end:
        return []
    if times.size == 0:
        return [(start, end)]

    gaps: list[tuple[int, int]] = []
    first = int(times[0])
    if start < first:
        gaps.append((start, min(first - step, end)))
    for index in np.flatnonzero(np.diff(times) > step):
        low = int(times[int(index)]) + step
        high = int(times[int(index) + 1]) - step
        gaps.append((max(low, start), min(high, end)))
    last = int(times[-1])
    if end > last:
        gaps.append((max(last + step, start), end))
    return [(low, high) for low, high in gaps if low <= high]


def build_trades(
    symbol: str,
    frame: pd.DataFrame,
    *,
    cost: float = _COST,
    invert: bool = False,
    min_bars: int = 0,
) -> list[Trade]:
    """按 `is_breakout` 建仓，返回已平仓交易（末尾未平仓的持仓丢弃）。

    `invert=True` 时反向交易：看涨突破做空、看跌突破做多，平仓时点不变。
    `min_bars > 0` 时启用双向对冲持仓：多空可同时在场，每个方向至少持有
    `min_bars` 根，之后遇到反向突破才平仓；`min_bars=0` 退化为单仓翻转。
    """
    out = alpha_trend_indicator(frame)
    times = frame["time"].to_numpy(dtype=np.int64)
    close = frame["close"].to_numpy(dtype=np.float64)
    breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
    trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
    if min_bars > 0:
        return hedge_trades(
            symbol, times, close, breakout, trend, cost=cost, min_bars=min_bars, invert=invert
        )
    return flip_trades(symbol, times, close, breakout, trend, cost=cost, invert=invert)


def flip_trades(
    symbol: str,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    breakout: NDArray[np.bool_],
    trend: NDArray[np.int64],
    *,
    cost: float = _COST,
    invert: bool = False,
) -> list[Trade]:
    """把突破序列翻译成翻转交易：突破根入场，下一突破根平仓并反手。

    `invert=True` 时方向取反（看涨突破做空），入场/平仓时点与持仓时长不变。
    """
    pivots = np.flatnonzero(breakout)
    trades: list[Trade] = []
    for left, right in itertools.pairwise(pivots):
        entry_index = int(left)
        direction = 1 if trend[entry_index] > 0 else -1
        if invert:
            direction = -direction
        trades.append(
            _make_trade(symbol, direction, entry_index, int(right), times, close, cost)
        )
    return trades


def hedge_trades(
    symbol: str,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    breakout: NDArray[np.bool_],
    trend: NDArray[np.int64],
    *,
    cost: float = _COST,
    min_bars: int = 0,
    invert: bool = False,
) -> list[Trade]:
    """双向对冲版：多空各最多一仓，同时在场；每个方向至少持有 `min_bars` 根。

    规则
    ----
    - 突破根按方向入场（该方向已持仓则不重复开）。
    - 反向突破到来时，只有当前持仓已满足 `min_bars` 才平仓；未满足则继续持有，
      同时允许开反向仓（这就是"多空同时持仓"）。
    - 仓位互不干扰，各自按自己的入场价结算。
    """
    pivots = np.flatnonzero(breakout)
    trades: list[Trade] = []
    open_positions: dict[int, tuple[int, float]] = {}
    for index in pivots:
        i = int(index)
        direction = 1 if trend[i] > 0 else -1
        if invert:
            direction = -direction
        opposite = -direction
        held = open_positions.get(opposite)
        if held is not None and i - held[0] >= min_bars:
            trades.append(_make_trade(symbol, opposite, held[0], i, times, close, cost))
            del open_positions[opposite]
        if direction not in open_positions:
            open_positions[direction] = (i, float(close[i]))
    return trades


def _make_trade(
    symbol: str,
    direction: int,
    entry_index: int,
    exit_index: int,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    cost: float,
) -> Trade:
    entry_price = float(close[entry_index])
    exit_price = float(close[exit_index])
    gross = direction * (exit_price / entry_price - 1.0)
    return Trade(
        symbol=symbol,
        direction=direction,
        entry_time=int(times[entry_index]),
        exit_time=int(times[exit_index]),
        entry_price=entry_price,
        exit_price=exit_price,
        entry_index=entry_index,
        exit_index=exit_index,
        bars=exit_index - entry_index,
        gross=gross,
        net=gross - cost,
    )


@dataclass(frozen=True, slots=True)
class Bucket:
    """时间分桶的统计。"""

    label: str
    trades: int
    wins: int
    win_rate: float
    mean_net: float
    total_net: float
    share_wins: float
    share_trades: float


def _bucket(label: str, rows: Sequence[Trade], total_wins: int, total_trades: int) -> Bucket:
    n = len(rows)
    wins = sum(1 for row in rows if row.is_win)
    nets = np.array([row.net for row in rows], dtype=np.float64)
    return Bucket(
        label=label,
        trades=n,
        wins=wins,
        win_rate=wins / n if n else 0.0,
        mean_net=float(nets.mean()) if n else 0.0,
        total_net=float(nets.sum()) if n else 0.0,
        share_wins=wins / total_wins if total_wins else 0.0,
        share_trades=n / total_trades if total_trades else 0.0,
    )


def hour_table(trades: Sequence[Trade]) -> list[Bucket]:
    total_wins = sum(1 for row in trades if row.is_win)
    return [
        _bucket(
            f"{hour:02d}",
            [row for row in trades if row.entry_hour == hour],
            total_wins,
            len(trades),
        )
        for hour in _HOURS
    ]


def weekday_table(trades: Sequence[Trade]) -> list[Bucket]:
    total_wins = sum(1 for row in trades if row.is_win)
    return [
        _bucket(
            name,
            [row for row in trades if row.entry_weekday == day],
            total_wins,
            len(trades),
        )
        for day, name in enumerate(_WEEKDAYS)
    ]


def duration_table(trades: Sequence[Trade]) -> list[Bucket]:
    edges = ((0, 5), (5, 10), (10, 20), (20, 40), (40, 80), (80, 10**9))
    total_wins = sum(1 for row in trades if row.is_win)
    buckets: list[Bucket] = []
    for low, high in edges:
        rows = [row for row in trades if low <= row.bars < high]
        label = f"{low}-{high - 1} 根" if high < 10**9 else f">= {low} 根"
        buckets.append(_bucket(label, rows, total_wins, len(trades)))
    return buckets


def direction_table(trades: Sequence[Trade]) -> list[Bucket]:
    total_wins = sum(1 for row in trades if row.is_win)
    return [
        _bucket("做多", [row for row in trades if row.direction > 0], total_wins, len(trades)),
        _bucket("做空", [row for row in trades if row.direction < 0], total_wins, len(trades)),
    ]


def year_table(trades: Sequence[Trade]) -> list[Bucket]:
    """按入场年份分桶，用来判断结论是否只在某一段行情成立。"""
    total_wins = sum(1 for row in trades if row.is_win)
    years = sorted({_utc_datetime(row.entry_time).year for row in trades})
    return [
        _bucket(
            str(year),
            [row for row in trades if _utc_datetime(row.entry_time).year == year],
            total_wins,
            len(trades),
        )
        for year in years
    ]


def symbol_table(trades: Sequence[Trade]) -> list[Bucket]:
    total_wins = sum(1 for row in trades if row.is_win)
    symbols = sorted({row.symbol for row in trades})
    return [
        _bucket(name, [row for row in trades if row.symbol == name], total_wins, len(trades))
        for name in symbols
    ]


def hour_permutation_p(trades: Sequence[Trade], *, n_perm: int = 2000, seed: int = 0) -> float:
    """盈利交易的入场小时分布 vs 全部交易的入场小时分布（置换检验）。

    零假设：盈利与否与入场小时无关 → 从全部交易里随机抽 `wins` 笔，
    其小时分布应与真实盈利样本相当。统计量用 Pearson 卡方。
    """
    if len(trades) < 2:
        return 1.0
    hours = np.array([row.entry_hour for row in trades], dtype=np.int64)
    is_win = np.array([row.is_win for row in trades], dtype=np.bool_)
    wins = int(is_win.sum())
    if wins == 0 or wins == len(trades):
        return 1.0

    expected = np.bincount(hours, minlength=24).astype(np.float64) * (wins / len(trades))
    observed = np.bincount(hours[is_win], minlength=24).astype(np.float64)

    def chi_square(counts: NDArray[np.float64]) -> float:
        mask = expected > 0
        return float(((counts[mask] - expected[mask]) ** 2 / expected[mask]).sum())

    true_stat = chi_square(observed)
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(n_perm):
        sampled = np.bincount(
            hours[rng.permutation(len(hours))[:wins]], minlength=24
        ).astype(np.float64)
        if chi_square(sampled) >= true_stat:
            hits += 1
    return (hits + 1) / (n_perm + 1)


def _fmt_pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def _print_bucket_table(title: str, rows: Sequence[Bucket]) -> None:
    print(f"\n{title}")
    print(f"{'分桶':<10}{'笔数':>7}{'盈利':>7}{'胜率':>9}{'均值':>10}{'合计':>10}{'盈利占比':>10}")
    for row in rows:
        print(
            f"{row.label:<10}{row.trades:>7}{row.wins:>7}{row.win_rate:>8.1%}"
            f"{_fmt_pct(row.mean_net):>10}{_fmt_pct(row.total_net):>10}"
            f"{row.share_wins:>9.1%}"
        )


@dataclass(frozen=True, slots=True)
class Report:
    """一次回测的汇总结果。"""

    start: str
    end: str
    trades: int
    wins: int
    losses: int
    win_rate: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    total_net: float
    profit_factor: float
    avg_bars: float
    median_bars: float
    top5pct_profit_share: float
    hour_homogeneity_p: float
    tables: dict[str, tuple[Bucket, ...]]

    def to_dict(self) -> dict[str, object]:
        return {
            "interval": _INTERVAL,
            "start": self.start,
            "end": self.end,
            "cost_per_trade": _COST,
            "trades": self.trades,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": self.win_rate,
            "mean_net": self.mean_net,
            "median_net": self.median_net,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "total_net": self.total_net,
            "profit_factor": self.profit_factor,
            "avg_bars": self.avg_bars,
            "median_bars": self.median_bars,
            "top5pct_profit_share": self.top5pct_profit_share,
            "hour_homogeneity_p": self.hour_homogeneity_p,
            "tables": {
                name: [asdict(row) for row in rows] for name, rows in self.tables.items()
            },
        }


def build_report(
    trades: Sequence[Trade],
    tables: Mapping[str, Sequence[Bucket]],
    *,
    span: tuple[datetime, datetime],
    p_value: float,
) -> Report:
    """汇总交易序列；样本为空时抛 ValueError。"""
    if not trades:
        raise ValueError("没有产生任何交易，无法汇总")
    nets = [row.net for row in trades]
    wins = [row for row in trades if row.is_win]
    losses = [row for row in trades if not row.is_win]
    dist = summarize(nets, _STATS)
    gross_win = sum(row.net for row in wins)
    gross_loss = abs(sum(row.net for row in losses))
    ordered = sorted(nets, reverse=True)
    top_cut = max(1, int(len(ordered) * 0.05))
    gross_win_all = sum(row for row in ordered if row > 0)
    return Report(
        start=span[0].isoformat(),
        end=span[1].isoformat(),
        trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        win_rate=len(wins) / len(trades),
        mean_net=dist.mean,
        median_net=dist.median,
        ci_low=dist.ci_low,
        ci_high=dist.ci_high,
        total_net=float(sum(nets)),
        profit_factor=gross_win / gross_loss if gross_loss else float("inf"),
        avg_bars=float(np.mean([row.bars for row in trades])),
        median_bars=float(np.median([row.bars for row in trades])),
        top5pct_profit_share=sum(ordered[:top_cut]) / gross_win_all if gross_win_all else 0.0,
        hour_homogeneity_p=p_value,
        tables={name: tuple(rows) for name, rows in tables.items()},
    )


def _markdown(report: Report) -> str:
    lines = [
        "# is_breakout 翻转策略 5m 回测",
        "",
        f"- 区间：{report.start} → {report.end}",
        f"- 成本：单边 {(_FEE + _SLIPPAGE) * 100:.2f}%（往返 {_COST * 100:.2f}%）",
        f"- 交易数：{report.trades}，盈利 {report.wins}，亏损 {report.losses}",
        f"- 胜率：{report.win_rate:.2%}",
        (
            f"- 每笔均值：{report.mean_net * 100:+.3f}%"
            f"（95% CI {report.ci_low * 100:+.3f}% ~ {report.ci_high * 100:+.3f}%）"
        ),
        f"- 累计：{report.total_net * 100:+.2f}%（单利加总，不复利）",
        f"- 盈亏比：{report.profit_factor:.2f}",
        f"- 平均持仓：{report.avg_bars:.1f} 根（中位 {report.median_bars:.0f} 根）",
        f"- 净收益最高的 5% 交易 → 占全部盈利交易利润：{report.top5pct_profit_share:.1%}",
        f"- 盈利交易小时分布置换检验 p：{report.hour_homogeneity_p:.3f}",
        "",
    ]
    for name, rows in report.tables.items():
        lines += [
            f"## {name}",
            "",
            "| 分桶 | 笔数 | 盈利 | 胜率 | 均值 | 合计 | 盈利占比 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in rows:
            lines.append(
                f"| {row.label} | {row.trades} | {row.wins} | {row.win_rate:.1%} | "
                f"{row.mean_net * 100:+.3f}% | {row.total_net * 100:+.2f}% | "
                f"{row.share_wins:.1%} |"
            )
        lines.append("")
    return "\n".join(lines)


def _window(start: str, end: datetime) -> tuple[datetime, datetime]:
    return datetime.fromisoformat(start).replace(tzinfo=UTC), end


def main(
    symbols: Iterable[str] = SYMBOLS,
    *,
    start: str = _START,
    end: datetime | None = None,
    cache_dir: Path = _CACHE_DIR,
    invert: bool = False,
    min_bars: int = 0,
) -> None:
    end_at = end or datetime.now(tz=UTC)
    span = _window(start, end_at)
    all_trades: list[Trade] = []
    for symbol in symbols:
        before = time_module.perf_counter()
        frame = load_5m(symbol, *span, cache_dir=cache_dir)
        trades = build_trades(symbol, frame, invert=invert, min_bars=min_bars)
        all_trades.extend(trades)
        print(
            f"{symbol:<10} bars={len(frame):>7} trades={len(trades):>5} "
            f"net={sum(t.net for t in trades) * 100:+.2f}% "
            f"({time_module.perf_counter() - before:.1f}s)"
        )

    tables = {
        "盈利交易的入场小时（UTC）": hour_table(all_trades),
        "盈利交易的入场星期（UTC）": weekday_table(all_trades),
        "持仓时长": duration_table(all_trades),
        "方向": direction_table(all_trades),
        "入场年份": year_table(all_trades),
        "品种": symbol_table(all_trades),
    }
    p_value = hour_permutation_p(all_trades, seed=_BOOT_SEED)
    report = build_report(all_trades, tables, span=span, p_value=p_value)

    for title, rows in tables.items():
        _print_bucket_table(title, rows)
    print(f"\n小时分布置换检验 p={p_value:.3f}")
    print(
        f"每笔均值 {report.mean_net * 100:+.3f}% "
        f"CI [{report.ci_low * 100:+.3f}%, {report.ci_high * 100:+.3f}%] "
        f"胜率 {report.win_rate:.2%}"
    )

    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = "ALPHA_BREAKOUT_5M"
    if invert:
        stem += "_INVERT"
    if min_bars:
        stem += f"_MIN{min_bars}"
    (path := _OUTPUT_DIR / f"{stem}.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    path.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    print(f"written: {path}")


def _cli_args(argv: Sequence[str]) -> tuple[bool, int]:
    """解析 `--invert` / `--min-bars N`。"""
    invert = "--invert" in argv
    min_bars = 0
    if "--min-bars" in argv:
        position = list(argv).index("--min-bars")
        if position + 1 >= len(argv):
            raise SystemExit("--min-bars 需要一个整数参数")
        min_bars = int(argv[position + 1])
    return invert, min_bars


if __name__ == "__main__":
    _invert, _min_bars = _cli_args(sys.argv[1:])
    main(invert=_invert, min_bars=_min_bars)
