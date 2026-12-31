"""AlphaTrend + EMA200 顺势金字塔的 5m 诊断回测（不写 evidence）。

口径
----
- 策略：`strategy/builtins/alpha_ema200_pyramid.py`，5m 收盘价与 EMA200 定侧，
  `is_breakout` 每反转一次建一层，只在更有利的价格加仓，单边最多 10 层。
- 成本：**零**（用户要求先跑通理论，不算手续费与滑点）。
- 仓位：每层固定 100U 名义，单品种权益 1000U；满层 = 1.0 倍名义，不加杠杆。
- 记账：逐根按收盘价市值计价（mark-to-market），不是只看已平仓；
  每层独立持仓，同一轮所有层在同一次均线穿越的收盘价一起平仓。
- 账户：每个品种独立 1000U；跨品种只做算术汇总，不假设共用一份保证金。

输出
----
- `.data/trade-review/ALPHA_EMA200_PYRAMID.md` / `.json`

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_ema200_pyramid
```
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.stats import StatsConfig, summarize
from ..strategy.builtins.alpha_ema200_pyramid import AlphaEma200Pyramid
from ..strategy.contracts import CostModel, StrategyTrade
from ..strategy.data import load_corpus, split_index
from ..strategy.engine import run_backtest
from ..strategy.errors import CorpusNotFoundError
from ..strategy.registry import resolve_params

_INTERVAL = "5m"
_START = "2024-11-01"
_CACHE_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_STEM = "ALPHA_EMA200_PYRAMID"

_LAYER_USD = 100.0
_INITIAL_USD = 1000.0
_MAX_LAYERS = 10
_INTERVAL_SECONDS = 300

_SPOT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_USDM_SYMBOLS = ("BTCUSDT", "ETHUSDT")

_NO_COST = CostModel(fee=0.0, slippage=0.0)
_STRATEGY = AlphaEma200Pyramid()
_PARAMS = resolve_params(_STRATEGY, {})
_STATS = StatsConfig(min_samples=30)

_DIRECTION_NAMES = {1: "做多", -1: "做空"}


@dataclass(frozen=True, slots=True)
class Cycle:
    """一次均线穿越之间的全部层：同一品种、同一方向、同一出场根。"""

    symbol: str
    direction: int
    start_time: int
    end_time: int
    layers: tuple[StrategyTrade, ...]

    @property
    def pnl(self) -> float:
        return sum(_LAYER_USD * trade.gross for trade in self.layers)

    @property
    def layer_count(self) -> int:
        return len(self.layers)

    @property
    def is_win(self) -> bool:
        return self.pnl > 0.0


@dataclass(frozen=True, slots=True)
class SymbolResult:
    """单品种独立 1000U 账户的逐根权益。"""

    symbol: str
    market: Market
    cycles: tuple[Cycle, ...]
    trades: tuple[StrategyTrade, ...]
    curve_times: NDArray[np.int64]
    curve: NDArray[np.float64]
    max_drawdown: float
    min_equity: float

    @property
    def pnl(self) -> float:
        return float(self.curve[-1])

    @property
    def final_equity(self) -> float:
        return _INITIAL_USD + self.pnl


@dataclass(frozen=True, slots=True)
class Bucket:
    """一个分桶的统计。"""

    label: str
    cycles: int
    trades: int
    cycle_wins: int
    cycle_win_rate: float
    total_pnl: float
    mean_cycle_pnl: float
    mean_layer_pnl: float


@dataclass(frozen=True, slots=True)
class Headline:
    """汇总口径；单个数值全是 U，比例另列。"""

    cycles: int
    trades: int
    open_marks: int
    total_pnl: float
    final_equity: float
    mean_cycle_pnl: float
    median_cycle_pnl: float
    cycle_win_rate: float
    best_cycle: float
    worst_cycle: float
    mean_layer_pnl: float
    max_drawdown: float
    min_equity: float
    full_stack_cycles: int
    full_stack_share: float
    ci_low: float
    ci_high: float


def build_cycles(symbol: str, trades: Sequence[StrategyTrade]) -> tuple[Cycle, ...]:
    """把成交按 (方向, 出场根) 聚成轮；层内按入场顺序编号。"""
    groups: dict[tuple[int, int], list[StrategyTrade]] = {}
    for trade in trades:
        groups.setdefault((trade.direction, trade.exit_index), []).append(trade)

    cycles: list[Cycle] = []
    for (direction, _), rows in sorted(groups.items(), key=lambda item: item[0][1]):
        ordered = sorted(rows, key=lambda trade: trade.entry_index)
        cycles.append(
            Cycle(
                symbol=symbol,
                direction=direction,
                start_time=ordered[0].entry_time,
                end_time=ordered[-1].exit_time,
                layers=tuple(ordered),
            )
        )
    return tuple(cycles)


def symbol_pnl_curve(
    close: NDArray[np.float64],
    trades: Sequence[StrategyTrade],
) -> NDArray[np.float64]:
    """逐根的累计 PnL（U）：入场后按收盘市值计价，出场根自然落到已实现收益。"""
    n = len(close)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    weight_delta = np.zeros(n, dtype=np.float64)
    for trade in trades:
        weight = _LAYER_USD * trade.direction / trade.entry_price
        if trade.entry_index + 1 < n:
            weight_delta[trade.entry_index + 1] += weight
        if trade.exit_index + 1 < n:
            weight_delta[trade.exit_index + 1] -= weight
    weight = np.cumsum(weight_delta)
    delta = np.zeros(n, dtype=np.float64)
    delta[1:] = weight[1:] * np.diff(close)
    return np.cumsum(delta)


def drawdown(curve: NDArray[np.float64]) -> float:
    """相对初始 1000U 权益的最大回撤（负数，单位 U）。"""
    if curve.size == 0:
        return 0.0
    equity = _INITIAL_USD + curve
    peak = np.maximum.accumulate(equity)
    return float((equity - peak).min())


def _align(
    grid: NDArray[np.int64],
    times: NDArray[np.int64],
    curve: NDArray[np.float64],
) -> NDArray[np.float64]:
    """把单品种曲线前向填充到统一时间轴；首根之前视为 0。"""
    aligned = np.full(len(grid), np.nan, dtype=np.float64)
    positions = np.searchsorted(grid, times)
    aligned[positions] = curve
    known = np.flatnonzero(~np.isnan(aligned))
    if known.size == 0:
        return np.zeros(len(grid), dtype=np.float64)
    aligned[: int(known[0])] = 0.0
    index = np.where(
        ~np.isnan(aligned), np.arange(len(aligned)), 0
    )
    index = np.maximum.accumulate(index)
    return aligned[index]


def run_symbol(
    symbol: str,
    market: Market,
    frame: DataFrame,
) -> SymbolResult:
    """跑单品种并返回逐根权益曲线。"""
    instrument = Instrument(market, symbol)
    signals = _STRATEGY.signals(frame, _PARAMS)
    trades = run_backtest(frame, signals, instrument, cost=_NO_COST).trades
    close = frame["close"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)
    curve = symbol_pnl_curve(close, trades)
    return SymbolResult(
        symbol=symbol,
        market=market,
        cycles=build_cycles(symbol, trades),
        trades=tuple(trades),
        curve_times=times,
        curve=curve,
        max_drawdown=drawdown(curve),
        min_equity=float(_INITIAL_USD + curve.min()) if curve.size else _INITIAL_USD,
    )


def layer_rows(cycles: Sequence[Cycle]) -> list[tuple[int, StrategyTrade]]:
    """(层序号, 成交)，层序号从 1 开始。"""
    rows: list[tuple[int, StrategyTrade]] = []
    for cycle in cycles:
        for layer, trade in enumerate(cycle.layers, start=1):
            rows.append((layer, trade))
    return rows


def _bucket(
    label: str,
    cycles: Sequence[Cycle],
) -> Bucket:
    trades = [trade for cycle in cycles for trade in cycle.layers]
    cycle_pnls = [cycle.pnl for cycle in cycles]
    layer_pnls = [_LAYER_USD * trade.gross for trade in trades]
    wins = sum(1 for cycle in cycles if cycle.is_win)
    return Bucket(
        label=label,
        cycles=len(cycles),
        trades=len(trades),
        cycle_wins=wins,
        cycle_win_rate=wins / len(cycles) if cycles else 0.0,
        total_pnl=float(sum(cycle_pnls)),
        mean_cycle_pnl=float(np.mean(cycle_pnls)) if cycle_pnls else 0.0,
        mean_layer_pnl=float(np.mean(layer_pnls)) if layer_pnls else 0.0,
    )


def layer_table(cycles: Sequence[Cycle]) -> list[Bucket]:
    """按层序号分桶：检验「越加越赚」是否成立。"""
    rows: list[Bucket] = []
    for layer in range(1, _MAX_LAYERS + 1):
        picks = [
            cycle
            for cycle in cycles
            if any(
                index == layer
                for index, _ in enumerate(cycle.layers, start=1)
            )
        ]
        if not picks:
            continue
        selected = [
            trade
            for cycle in picks
            for index, trade in enumerate(cycle.layers, start=1)
            if index == layer
        ]
        pnls = [_LAYER_USD * trade.gross for trade in selected]
        wins = sum(1 for pnl in pnls if pnl > 0.0)
        rows.append(
            Bucket(
                label=f"第 {layer} 层",
                cycles=len(picks),
                trades=len(selected),
                cycle_wins=wins,
                cycle_win_rate=wins / len(selected) if selected else 0.0,
                total_pnl=float(sum(pnls)),
                mean_cycle_pnl=float(np.mean(pnls)) if pnls else 0.0,
                mean_layer_pnl=float(np.mean(pnls)) if pnls else 0.0,
            )
        )
    return rows


def year_table(cycles: Sequence[Cycle]) -> list[Bucket]:
    years = sorted({_utc(cycle.start_time).year for cycle in cycles})
    return [
        _bucket(
            str(year),
            [cycle for cycle in cycles if _utc(cycle.start_time).year == year],
        )
        for year in years
    ]


def direction_table(cycles: Sequence[Cycle]) -> list[Bucket]:
    return [
        _bucket(_DIRECTION_NAMES[1], [c for c in cycles if c.direction > 0]),
        _bucket(_DIRECTION_NAMES[-1], [c for c in cycles if c.direction < 0]),
    ]


def symbol_table(results: Sequence[SymbolResult]) -> list[Bucket]:
    return [_bucket(result.symbol, result.cycles) for result in results]


def _utc(seconds: int) -> datetime:
    return datetime.fromtimestamp(int(seconds), tz=UTC)


def headline(cycles: Sequence[Cycle], results: Sequence[SymbolResult]) -> Headline:
    """汇总；回撤按「每个品种独立 1000U」的合计权益计算。"""
    if not cycles or not results:
        raise ValueError("没有产生任何轮次，无法汇总")
    layer_pnls = [_LAYER_USD * trade.gross for cycle in cycles for trade in cycle.layers]
    cycle_pnls = [cycle.pnl for cycle in cycles]
    dist = summarize(cycle_pnls, _STATS)

    grid = _grid(results)
    total = np.zeros(len(grid), dtype=np.float64)
    for result in results:
        total += _align(grid, result.curve_times, result.curve)
    equity = _INITIAL_USD * len(results) + total
    peak = np.maximum.accumulate(equity)
    max_dd = float((equity - peak).min())
    full_stack = sum(1 for cycle in cycles if cycle.layer_count == _MAX_LAYERS)
    open_marks = sum(
        1
        for result in results
        for trade in result.trades
        if trade.exit_kind.value == "open"
    )

    return Headline(
        cycles=len(cycles),
        trades=sum(len(cycle.layers) for cycle in cycles),
        open_marks=open_marks,
        total_pnl=float(sum(cycle_pnls)),
        final_equity=_INITIAL_USD * len(results) + float(sum(cycle_pnls)),
        mean_cycle_pnl=dist.mean,
        median_cycle_pnl=dist.median,
        cycle_win_rate=dist.win_rate,
        best_cycle=float(max(cycle_pnls)),
        worst_cycle=float(min(cycle_pnls)),
        mean_layer_pnl=float(np.mean(layer_pnls)),
        max_drawdown=max_dd,
        min_equity=float(equity.min()),
        full_stack_cycles=full_stack,
        full_stack_share=full_stack / len(cycles),
        ci_low=dist.ci_low,
        ci_high=dist.ci_high,
    )


def _grid(results: Sequence[SymbolResult]) -> NDArray[np.int64]:
    start = min(int(result.curve_times[0]) for result in results)
    end = max(int(result.curve_times[-1]) for result in results)
    return np.arange(start, end + _INTERVAL_SECONDS, _INTERVAL_SECONDS, dtype=np.int64)


def _fmt(value: float) -> str:
    return f"{value:+.2f}"


def _print_buckets(title: str, rows: Sequence[Bucket]) -> None:
    print(f"\n{title}")
    print(f"{'分桶':<10}{'轮次':>7}{'层数':>7}{'胜率':>9}{'合计U':>11}{'轮均U':>10}{'层均U':>10}")
    for row in rows:
        print(
            f"{row.label:<10}{row.cycles:>7}{row.trades:>7}"
            f"{row.cycle_win_rate:>8.1%}{_fmt(row.total_pnl):>11}"
            f"{_fmt(row.mean_cycle_pnl):>10}{_fmt(row.mean_layer_pnl):>10}"
        )


def _markdown(headline_row: Headline, tables: Mapping[str, Sequence[Bucket]]) -> str:
    lines = [
        "# AlphaTrend + EMA200 顺势金字塔（5m 诊断）",
        "",
        f"- 成本：0（理论跑通），每层 100U，单品种 1000U，最多 {_MAX_LAYERS} 层",
        (
            f"- 轮次：{headline_row.cycles}，层数：{headline_row.trades}，"
            f"帧尾按最后收盘计价的层：{headline_row.open_marks}"
        ),
        (
            f"- 每轮：均值 {_fmt(headline_row.mean_cycle_pnl)}U，"
            f"中位 {_fmt(headline_row.median_cycle_pnl)}U，"
            f"胜率 {headline_row.cycle_win_rate:.1%}，"
            f"95% CI [{_fmt(headline_row.ci_low)}, {_fmt(headline_row.ci_high)}]U"
        ),
        (
            f"- 最好 / 最差一轮：{_fmt(headline_row.best_cycle)}U / "
            f"{_fmt(headline_row.worst_cycle)}U"
        ),
        f"- 每层均值：{_fmt(headline_row.mean_layer_pnl)}U",
        (
            f"- 合计：{_fmt(headline_row.total_pnl)}U，"
            f"合计权益 {headline_row.final_equity:.2f}U，"
            f"最大回撤 {_fmt(headline_row.max_drawdown)}U，"
            f"最低权益 {headline_row.min_equity:.2f}U"
        ),
        (
            f"- 满层轮次：{headline_row.full_stack_cycles} "
            f"（{headline_row.full_stack_share:.1%}）"
        ),
        "",
    ]
    for name, rows in tables.items():
        lines += [
            f"## {name}",
            "",
            "| 分桶 | 轮次 | 层数 | 胜率 | 合计U | 轮均U | 层均U |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in rows:
            lines.append(
                f"| {row.label} | {row.cycles} | {row.trades} | "
                f"{row.cycle_win_rate:.1%} | {_fmt(row.total_pnl)} | "
                f"{_fmt(row.mean_cycle_pnl)} | {_fmt(row.mean_layer_pnl)} |"
            )
        lines.append("")
    return "\n".join(lines)


def _to_dict(
    headline_row: Headline,
    tables: Mapping[str, Sequence[Bucket]],
) -> dict[str, object]:
    return {
        "interval": _INTERVAL,
        "cost": 0.0,
        "layer_usd": _LAYER_USD,
        "initial_usd": _INITIAL_USD,
        "max_layers": _MAX_LAYERS,
        "headline": {
            "cycles": headline_row.cycles,
            "trades": headline_row.trades,
            "open_marks": headline_row.open_marks,
            "total_pnl": headline_row.total_pnl,
            "final_equity": headline_row.final_equity,
            "mean_cycle_pnl": headline_row.mean_cycle_pnl,
            "median_cycle_pnl": headline_row.median_cycle_pnl,
            "cycle_win_rate": headline_row.cycle_win_rate,
            "ci_low": headline_row.ci_low,
            "ci_high": headline_row.ci_high,
            "best_cycle": headline_row.best_cycle,
            "worst_cycle": headline_row.worst_cycle,
            "mean_layer_pnl": headline_row.mean_layer_pnl,
            "max_drawdown": headline_row.max_drawdown,
            "min_equity": headline_row.min_equity,
            "full_stack_cycles": headline_row.full_stack_cycles,
            "full_stack_share": headline_row.full_stack_share,
        },
        "tables": {
            name: [
                {
                    "label": row.label,
                    "cycles": row.cycles,
                    "trades": row.trades,
                    "cycle_win_rate": row.cycle_win_rate,
                    "total_pnl": row.total_pnl,
                    "mean_cycle_pnl": row.mean_cycle_pnl,
                    "mean_layer_pnl": row.mean_layer_pnl,
                }
                for row in rows
            ]
            for name, rows in tables.items()
        },
    }


def _load(symbol: str, market: Market) -> DataFrame | None:
    start = datetime.fromisoformat(_START).replace(tzinfo=UTC)
    try:
        frame = load_corpus(
            Instrument(market, symbol),
            _INTERVAL,
            start=start,
            data_dir=_CACHE_DIR,
        )
    except CorpusNotFoundError as exc:
        print(f"{symbol}: 跳过（{exc}）")
        return None
    return frame if len(frame) > _MAX_LAYERS else None


def _run(
    symbols: Iterable[str],
    market: Market,
) -> list[SymbolResult]:
    results: list[SymbolResult] = []
    for symbol in symbols:
        frame = _load(symbol, market)
        if frame is None:
            continue
        before = datetime.now(tz=UTC)
        result = run_symbol(symbol, market, frame)
        elapsed = (datetime.now(tz=UTC) - before).total_seconds()
        print(
            f"{symbol:<10} bars={len(frame):>7} cycles={len(result.cycles):>5} "
            f"layers={len(result.trades):>6} pnl={_fmt(result.pnl):>10}U "
            f"dd={_fmt(result.max_drawdown):>9}U ({elapsed:.1f}s)"
        )
        results.append(result)
    return results


def _pooled_cycles(results: Sequence[SymbolResult]) -> tuple[list[Cycle], float]:
    """合并所有轮次，并给出 70/30 的切点时间（按统一时间轴）。"""
    cycles = [cycle for result in results for cycle in result.cycles]
    if not results:
        return cycles, 0.0
    grid = _grid(results)
    cut = split_index(len(grid))
    return cycles, float(grid[cut])


def main() -> None:
    print("== 现货 5m 8 majors（长样本） ==")
    spot = _run(_SPOT_SYMBOLS, Market.SPOT)
    if spot:
        cycles, cut_time = _pooled_cycles(spot)
        train = [cycle for cycle in cycles if cycle.end_time < cut_time]
        holdout = [cycle for cycle in cycles if cycle.start_time >= cut_time]
        tables = {
            "品种": symbol_table(spot),
            "方向": direction_table(cycles),
            "入场年份": year_table(cycles),
            "层序号（同一轮内）": layer_table(cycles),
            "train（70%）": [_bucket("train", train)],
            "holdout（30%）": [_bucket("holdout", holdout)],
        }
        head = headline(cycles, spot)
        for title, rows in tables.items():
            _print_buckets(title, rows)
        print(
            f"\n合计 {_fmt(head.total_pnl)}U，"
            f"最大回撤 {_fmt(head.max_drawdown)}U，"
            f"轮均 {_fmt(head.mean_cycle_pnl)}U，"
            f"胜率 {head.cycle_win_rate:.1%}"
        )
        _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = _OUTPUT_DIR / f"{_STEM}.json"
        path.write_text(
            json.dumps(_to_dict(head, tables), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        path.with_suffix(".md").write_text(_markdown(head, tables), encoding="utf-8")
        print(f"written: {path}")

    print("\n== 永续 5m（现有缓存，仅 BTC/ETH） ==")
    usdm = _run(_USDM_SYMBOLS, Market.USDM)
    if usdm:
        cycles = [cycle for result in usdm for cycle in result.cycles]
        rows = [_bucket(result.symbol, result.cycles) for result in usdm]
        for title, table in (
            ("品种", rows),
            ("方向", direction_table(cycles)),
            ("层序号（同一轮内）", layer_table(cycles)),
        ):
            _print_buckets(title, table)
        head = headline(cycles, usdm)
        print(
            f"\n合计 {_fmt(head.total_pnl)}U，"
            f"最大回撤 {_fmt(head.max_drawdown)}U，"
            f"轮均 {_fmt(head.mean_cycle_pnl)}U，"
            f"胜率 {head.cycle_win_rate:.1%}"
        )


if __name__ == "__main__":
    main()
