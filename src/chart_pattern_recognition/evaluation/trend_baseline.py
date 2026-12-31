"""趋势基线：EMA200 顺势 + 宽屏障（5 ATR 止损 / 50 ATR 目标）+ 资金费 + 块重采样。

这不是形态策略，而是一条**对照基线**：

- 方向：收盘价在 EMA200 上方做多、下方做空；
- 屏障：5×入场 ATR 止损、50×入场 ATR 止盈、1000 根时间屏障；
- 成本：手续费 + 滑点 + 永续资金费（按真实结算点累积）；
- 入场：平仓后下一根再进，同一品种同一时刻只有一仓（不同周期独立）。

同时跑两个对照：`contrarian`（方向取反）与 `random`（方向随机、固定种子），
用来区分"顺势方向"与"高盈亏比屏障"各自贡献了多少。

产物：`.data/trade-review/TREND_BASELINE.md` / `.json`；不写 evidence、不改 Tier。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.atr import atr_series, ema_series
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .corpus import spot_path
from .smc_ob_v2 import FundingSeries, load_funding

_DATA_DIR = Path(".data")
_OUTPUT_DIR = _DATA_DIR / "trade-review"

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
_BAR_SECONDS = {"1h": 3_600, "4h": 14_400}

_RISK_DOLLARS = 100.0
_FEE = 0.0005
_SLIPPAGE = 0.0002

VERSION = "trend-baseline-v1"
STOP_ATR = 5.0
TARGET_ATR = 50.0
MAX_HOLD = 1_000
EMA_PERIOD = 200

_MODES = ("trend", "contrarian", "random")

__all__ = [
    "BaselineSpec",
    "Report",
    "Trade",
    "build_report",
    "resolve_barriers",
    "run_symbol",
    "write_report",
]


@dataclass(frozen=True, slots=True)
class BaselineSpec:
    """基线参数；预注册后不得原地调整。"""

    version: str = VERSION
    stop_atr: float = STOP_ATR
    target_atr: float = TARGET_ATR
    max_hold: int = MAX_HOLD
    ema_period: int = EMA_PERIOD

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.stop_atr <= 0 or self.target_atr <= 0:
            raise ValueError("屏障倍数必须为正")
        if self.max_hold <= 0 or self.ema_period <= 0:
            raise ValueError("max_hold / ema_period 必须为正")


DEFAULT_SPEC = BaselineSpec()


@dataclass(frozen=True, slots=True)
class Trade:
    """一笔基线的美元账本（按 R 归一）。"""

    symbol: str
    interval: str
    mode: str
    direction: int
    entry_index: int
    entry_time: int
    exit_index: int
    exit_time: int
    kind: str
    bars: int
    net_r: float
    funding_r: float

    @property
    def year(self) -> int:
        return datetime.fromtimestamp(self.entry_time, tz=UTC).year


@dataclass(frozen=True, slots=True)
class Stats:
    """一个 mode × interval 的汇总。"""

    mode: str
    interval: str
    n: int
    win_rate: float
    target_share: float
    timeout_share: float
    mean_net: float
    mean_funding: float
    ci_analytic_low: float
    ci_analytic_high: float
    ci_block_low: float
    ci_block_high: float
    p_block: float
    median_bars: float
    max_streak: int
    max_drawdown: float
    by_year: tuple[tuple[int, float], ...]


@dataclass(frozen=True, slots=True)
class Report:
    """整份报告。"""

    version: str
    generated_at: str
    spec: BaselineSpec
    funding_start: dict[str, int]
    unfunded_dropped: int
    stats: dict[str, Stats]
    trades: list[Trade]


def _load_frame(symbol: str, interval: str) -> pd.DataFrame | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    frame = pd.read_parquet(path).reset_index(drop=True)
    start = int(pd.Timestamp(_START, tz="UTC").timestamp())
    return frame[frame["time"] >= start].reset_index(drop=True)


def resolve_barriers(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    start: int,
    end: int,
    direction: int,
    stop: float,
    target: float,
) -> tuple[str, float, int]:
    """先止损后止盈；都没触发则按屏障收盘价出场。"""
    seg_high = high[start : end + 1]
    seg_low = low[start : end + 1]
    hit_sl = seg_high >= stop if direction < 0 else seg_low <= stop
    hit_tp = seg_low <= target if direction < 0 else seg_high >= target
    sl_at = int(np.argmax(hit_sl)) if bool(hit_sl.any()) else None
    tp_at = int(np.argmax(hit_tp)) if bool(hit_tp.any()) else None
    if sl_at is not None and (tp_at is None or sl_at <= tp_at):
        return "stop", stop, start + sl_at
    if tp_at is not None:
        return "target", target, start + tp_at
    return "timeout", float((low[end] + high[end]) / 2.0), end


def _direction(mode: str, price: float, ema: float, rng: np.random.Generator) -> int:
    if mode == "random":
        return 1 if rng.random() < 0.5 else -1
    trend = 1 if price > ema else -1
    return trend if mode == "trend" else -trend


def run_symbol(
    symbol: str,
    interval: str,
    *,
    spec: BaselineSpec = DEFAULT_SPEC,
    mode: str = "trend",
    funding: FundingSeries | None = None,
    rng: np.random.Generator | None = None,
) -> list[Trade]:
    """按"平仓后再进"的顺序模拟一个品种；同一时刻只有一仓。"""
    frame = _load_frame(symbol, interval)
    if frame is None:
        return []
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)
    atr = atr_series(high, low, close, period=8)
    ema = ema_series(close, period=spec.ema_period)
    bar_seconds = _BAR_SECONDS[interval]
    generator = rng if rng is not None else np.random.default_rng(0)

    trades: list[Trade] = []
    i = spec.ema_period
    while i < len(close) - 1:
        a = float(atr[i])
        e = float(ema[i])
        if not (np.isfinite(a) and a > 0 and np.isfinite(e)):
            i += 1
            continue
        direction = _direction(mode, float(close[i]), e, generator)
        entry = float(close[i])
        risk = spec.stop_atr * a
        stop = entry - direction * risk
        target = entry + direction * spec.target_atr * a
        end = min(len(close) - 1, i + spec.max_hold)
        kind, exit_price, exit_index = resolve_barriers(high, low, i + 1, end, direction, stop, target)

        notional = _RISK_DOLLARS * entry / risk
        gross = direction * (exit_price - entry) / entry * notional
        fee = notional * (2.0 * _FEE + 2.0 * _SLIPPAGE)
        entry_time = int(times[i]) + bar_seconds
        exit_time = int(times[exit_index]) + bar_seconds
        funding_cost = (
            0.0
            if funding is None
            else funding.cost(
                entry_time=entry_time,
                exit_time=exit_time,
                direction=direction,
                notional=notional,
            )
        )
        trades.append(
            Trade(
                symbol=symbol,
                interval=interval,
                mode=mode,
                direction=direction,
                entry_index=i,
                entry_time=entry_time,
                exit_index=exit_index,
                exit_time=exit_time,
                kind=kind,
                bars=exit_index - i,
                net_r=(gross - fee - funding_cost) / _RISK_DOLLARS,
                funding_r=funding_cost / _RISK_DOLLARS,
            )
        )
        i = exit_index + 1
    return trades


def _streaks(trades: list[Trade]) -> tuple[int, float]:
    """最大连续亏损笔数与最大回撤（R）。"""
    ordered = sorted(trades, key=lambda t: t.entry_time)
    equity = 0.0
    peak = 0.0
    worst = 0.0
    streak = 0
    longest = 0
    for trade in ordered:
        equity += trade.net_r
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
        if trade.net_r <= 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    return longest, worst


def _summarize(trades: list[Trade], *, mode: str, interval: str) -> Stats:
    nets = np.asarray([t.net_r for t in trades], dtype=np.float64)
    mean = float(nets.mean())
    se = float(nets.std(ddof=1) / math.sqrt(nets.size)) if nets.size > 1 else 0.0
    block_seconds = max(int(np.median([t.bars for t in trades])) * _BAR_SECONDS[interval], 86_400)
    stamped = [(t.entry_time, t.net_r) for t in trades]
    low, high = block_bootstrap_ci(stamped, block_seconds=block_seconds)
    longest, drawdown = _streaks(trades)
    years: dict[int, list[float]] = {}
    for trade in trades:
        years.setdefault(trade.year, []).append(trade.net_r)
    return Stats(
        mode=mode,
        interval=interval,
        n=int(nets.size),
        win_rate=float((nets > 0).mean()),
        target_share=float(np.mean([t.kind == "target" for t in trades])),
        timeout_share=float(np.mean([t.kind == "timeout" for t in trades])),
        mean_net=mean,
        mean_funding=float(np.mean([t.funding_r for t in trades])),
        ci_analytic_low=mean - 1.96 * se,
        ci_analytic_high=mean + 1.96 * se,
        ci_block_low=low,
        ci_block_high=high,
        p_block=block_bootstrap_p(stamped, block_seconds=block_seconds),
        median_bars=float(np.median([t.bars for t in trades])),
        max_streak=longest,
        max_drawdown=drawdown,
        by_year=tuple((year, float(np.mean(values))) for year, values in sorted(years.items())),
    )


def build_report(*, refresh_funding: bool = False) -> Report:
    """跑三种方向模式，返回可序列化报告。"""
    funding: dict[str, FundingSeries] = {}
    funding_start: dict[str, int] = {}
    times: list[int] = []
    for symbol in _SYMBOLS:
        for interval in _INTERVALS:
            frame = _load_frame(symbol, interval)
            if frame is not None and len(frame):
                times.append(int(frame["time"].iloc[0]))
                times.append(int(frame["time"].iloc[-1]))

    for symbol in _SYMBOLS:
        series = load_funding(
            symbol,
            start=min(times),
            end=max(times) + 30 * 86_400,
            refresh=refresh_funding,
        )
        funding[symbol] = series
        if series.times.size:
            funding_start[symbol] = int(series.times[0])

    trades: list[Trade] = []
    dropped = 0
    for mode in _MODES:
        rng = np.random.default_rng(20261102)
        for symbol in _SYMBOLS:
            series = funding.get(symbol)
            for interval in _INTERVALS:
                produced = run_symbol(
                    symbol, interval, mode=mode, funding=series, rng=rng
                )
                kept = [
                    t
                    for t in produced
                    if t.entry_time >= funding_start.get(symbol, 0)
                ]
                dropped += len(produced) - len(kept)
                trades.extend(kept)

    stats: dict[str, Stats] = {}
    for mode in _MODES:
        for interval in _INTERVALS:
            subset = [t for t in trades if t.mode == mode and t.interval == interval]
            if subset:
                stats[f"{mode}:{interval}"] = _summarize(subset, mode=mode, interval=interval)

    return Report(
        version=VERSION,
        generated_at=datetime.now(UTC).isoformat(),
        spec=DEFAULT_SPEC,
        funding_start=funding_start,
        unfunded_dropped=dropped,
        stats=stats,
        trades=trades,
    )


def _fmt(value: float) -> str:
    return f"{value:+.3f}"


def write_report(report: Report) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 趋势基线：EMA200 顺势 + 5/50 ATR 屏障（含资金费与块重采样）",
        "",
        (
            f"- 规则：收盘价 > EMA{report.spec.ema_period} 做多、< 做空；"
            f"止损 {report.spec.stop_atr:g}×ATR、目标 {report.spec.target_atr:g}×ATR、"
            f"{report.spec.max_hold} 根时间屏障"
        ),
        f"- 成本：手续费 {_FEE:.2%} + 滑点 {_SLIPPAGE:.2%}（双边）+ 永续资金费（真实结算点累积）",
        "- 入场：平仓后下一根再进，同一品种同一时刻只有一仓；不同周期独立",
        f"- 剔除资金费起始前的交易：{report.unfunded_dropped:,} 笔",
        "- 对照：`contrarian` = 方向取反；`random` = 方向随机（固定种子 20261102）",
        "- 这是**基线对照**，不是形态证据；不写 evidence、不改 Tier",
        f"- 生成于 {report.generated_at}",
        "",
        "| mode:周期 | n | 胜率 | 目标率 | 超时率 | 净R | 资金费R | 解析 CI | 块 CI | p(块) | 最大连亏 | 最大回撤 | 中位持仓 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, item in report.stats.items():
        lines.append(
            f"| {key} | {item.n:,} | {item.win_rate:.1%} | {item.target_share:.1%} | "
            f"{item.timeout_share:.1%} | **${_fmt(item.mean_net)}** | ${_fmt(item.mean_funding)} | "
            f"[{item.ci_analytic_low:+.2f}, {item.ci_analytic_high:+.2f}] | "
            f"**[{item.ci_block_low:+.2f}, {item.ci_block_high:+.2f}]** | {item.p_block:.3f} | "
            f"{item.max_streak} | {item.max_drawdown:+.0f}R | {item.median_bars:.0f} 根 |"
        )

    lines += ["", "## 分年净 R（trend）", "", "| 周期 | " + " | ".join(str(y) for y in range(2018, 2027)) + " |",
              "| --- |" + " --- |" * 9]
    for interval in _INTERVALS:
        item = report.stats.get(f"trend:{interval}")
        if item is None:
            continue
        table = dict(item.by_year)
        cells = " | ".join(
            f"{table.get(y, float('nan')):+.2f}" if y in table else "—" for y in range(2018, 2027)
        )
        lines.append(f"| {interval} | {cells} |")

    path = _OUTPUT_DIR / "TREND_BASELINE.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {
        "version": report.version,
        "generated_at": report.generated_at,
        "spec": {
            "stop_atr": report.spec.stop_atr,
            "target_atr": report.spec.target_atr,
            "max_hold": report.spec.max_hold,
            "ema_period": report.spec.ema_period,
        },
        "funding_start": report.funding_start,
        "unfunded_dropped": report.unfunded_dropped,
        "stats": {
            key: {
                "mode": item.mode,
                "interval": item.interval,
                "n": item.n,
                "win_rate": item.win_rate,
                "target_share": item.target_share,
                "timeout_share": item.timeout_share,
                "mean_net": item.mean_net,
                "mean_funding": item.mean_funding,
                "ci_analytic": [item.ci_analytic_low, item.ci_analytic_high],
                "ci_block": [item.ci_block_low, item.ci_block_high],
                "p_block": item.p_block,
                "median_bars": item.median_bars,
                "max_streak": item.max_streak,
                "max_drawdown": item.max_drawdown,
                "by_year": dict(item.by_year),
            }
            for key, item in report.stats.items()
        },
    }
    path.with_suffix(".json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def main() -> None:
    report = build_report()
    path = write_report(report)
    print(f"written: {path}")
    for key, item in report.stats.items():
        print(
            f"{key:<18} n={item.n:<5} 净R={_fmt(item.mean_net)} "
            f"块CI=[{item.ci_block_low:+.2f},{item.ci_block_high:+.2f}] "
            f"p={item.p_block:.3f} 连亏={item.max_streak} 回撤={item.max_drawdown:+.0f}R"
        )


if __name__ == "__main__":
    main()
