"""PR-1 / PR-2 的冻结评估：HTF AlphaTrend 回调金字塔。

预注册见 `.memory/17-preregistration-htf-pyramid-oos.md`。本脚本**只做测量**，
所有规则、参数、品种、窗口与成本都由预注册写死；任何改动都会改变 spec 指纹。

口径
----
- 每层固定 100U 名义，单品种 1000U；往返成本 14bp（0.0014）在出场时扣一次。
- 逐根按收盘价市值计价；同一轮所有层在 HTF 翻转的收盘一起平仓。
- 独立单位是**轮**（同一品种、同一方向、同一出场根），不是层；层之间高度相关。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_htf_pyramid_oos
```
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.stats import StatsConfig, summarize
from ..strategy.builtins.alpha_htf_pyramid import AlphaHtfPyramid
from ..strategy.contracts import CostModel, StrategyTrade
from ..strategy.data import load_corpus
from ..strategy.engine import run_backtest
from ..strategy.errors import CorpusNotFoundError
from ..strategy.registry import resolve_params

_STRATEGY = AlphaHtfPyramid()
_PARAMS = resolve_params(_STRATEGY, {})
_COST_RT = 0.0014
_LAYER_USD = 100.0
_INITIAL_USD = 1000.0
_STATS = StatsConfig(min_samples=30)
_NO_COST = CostModel(fee=0.0, slippage=0.0)
_OUTPUT = Path(".data/trade-review")

MAJORS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)

# 2026-11-17 冻结：现货 USDT 对、≥15,000 根 1h（自 2024-11-01）、
# 排除原始 8 个，按最近 90 天平均每小时报价成交额排序取前 21。
ALTS: tuple[str, ...] = (
    "ENAUSDT",
    "SUIUSDT",
    "UNIUSDT",
    "WLDUSDT",
    "TRUMPUSDT",
    "QNTUSDT",
    "TAOUSDT",
    "AVAXUSDT",
    "ARBUSDT",
    "LSKUSDT",
    "FILUSDT",
    "AAVEUSDT",
    "ONDOUSDT",
    "BCHUSDT",
    "LTCUSDT",
    "STRKUSDT",
    "PENGUUSDT",
    "INJUSDT",
    "XLMUSDT",
    "XMRUSDT",
    "DOTUSDT",
)


@dataclass(frozen=True, slots=True)
class Cycle:
    """一轮：同一品种、同一方向、同一出场根的全部层。"""

    symbol: str
    direction: int
    end_time: int
    layers: tuple[StrategyTrade, ...]

    @property
    def net(self) -> float:
        return sum(_LAYER_USD * (trade.gross - _COST_RT) for trade in self.layers)


@dataclass(frozen=True, slots=True)
class SymbolResult:
    symbol: str
    cycles: tuple[Cycle, ...]
    trades: tuple[StrategyTrade, ...]
    curve_times: NDArray[np.int64]
    curve: NDArray[np.float64]

    @property
    def net(self) -> float:
        return float(self.curve[-1])


@dataclass(frozen=True, slots=True)
class Headline:
    cycles: int
    layers: int
    symbols: int
    positive_symbols: int
    gross: float
    net: float
    mean_cycle: float
    median_cycle: float
    cycle_win_rate: float
    ci_low: float
    ci_high: float
    max_drawdown: float
    final_equity: float

    @property
    def breadth(self) -> float:
        return self.positive_symbols / self.symbols if self.symbols else 0.0


def resample_ohlcv(frame: DataFrame, factor: int) -> DataFrame:
    """按固定倍数聚合 OHLCV：open 首、high 最大、low 最小、close 末、volume 求和。"""
    if factor <= 1:
        raise ValueError(f"factor 必须 >= 2，实际 {factor}")
    times = frame["time"].to_numpy(dtype=np.int64)
    step = int(times[1] - times[0]) if len(times) > 1 else 0
    if step <= 0:
        raise ValueError("行情时间步长非法")
    buckets = times // (step * factor)
    unique = np.unique(buckets)
    starts = np.searchsorted(buckets, unique, side="left")
    ends = np.searchsorted(buckets, unique, side="right")
    opens = frame["open"].to_numpy(dtype=np.float64)
    highs = frame["high"].to_numpy(dtype=np.float64)
    lows = frame["low"].to_numpy(dtype=np.float64)
    closes = frame["close"].to_numpy(dtype=np.float64)
    volumes = frame["volume"].to_numpy(dtype=np.float64)
    rows = unique.shape[0]
    out_open = np.empty(rows, dtype=np.float64)
    out_high = np.empty(rows, dtype=np.float64)
    out_low = np.empty(rows, dtype=np.float64)
    out_close = np.empty(rows, dtype=np.float64)
    out_volume = np.empty(rows, dtype=np.float64)
    for row, (start, end) in enumerate(
        zip(starts.tolist(), ends.tolist(), strict=True)
    ):
        out_open[row] = opens[start]
        out_high[row] = highs[start:end].max()
        out_low[row] = lows[start:end].min()
        out_close[row] = closes[end - 1]
        out_volume[row] = volumes[start:end].sum()
    return DataFrame(
        {
            "time": unique * (step * factor),
            "open": out_open,
            "high": out_high,
            "low": out_low,
            "close": out_close,
            "volume": out_volume,
        }
    )


def load_pair(
    symbol: str,
    ltf_interval: str,
    factor: int,
    *,
    start: datetime,
    end: datetime | None,
) -> tuple[DataFrame, DataFrame] | None:
    """读 LTF 语料并重采样出 HTF；缺语料返回 None。"""
    instrument = Instrument(Market.SPOT, symbol)
    try:
        frame = load_corpus(
            instrument, ltf_interval, start=start, end=end, data_dir=Path(".data/klines")
        )
    except CorpusNotFoundError:
        return None
    if len(frame) < 300:
        return None
    return frame, resample_ohlcv(frame, factor)


def run_symbol(
    symbol: str,
    frame: DataFrame,
    htf: DataFrame,
) -> SymbolResult:
    signals = _STRATEGY.signals(frame, _PARAMS, htf=htf)
    trades = run_backtest(
        frame, signals, Instrument(Market.SPOT, symbol), cost=_NO_COST
    ).trades
    close = frame["close"].to_numpy(dtype=np.float64)
    times = frame["time"].to_numpy(dtype=np.int64)
    n = len(close)
    weight_delta = np.zeros(n, dtype=np.float64)
    cost_step = np.zeros(n, dtype=np.float64)
    groups: dict[tuple[int, int], list[StrategyTrade]] = {}
    for trade in trades:
        groups.setdefault((trade.direction, trade.exit_index), []).append(trade)
        weight = _LAYER_USD * trade.direction / trade.entry_price
        if trade.entry_index + 1 < n:
            weight_delta[trade.entry_index + 1] += weight
        if trade.exit_index + 1 < n:
            weight_delta[trade.exit_index + 1] -= weight
        cost_step[min(trade.exit_index, n - 1)] -= _LAYER_USD * _COST_RT
    weight = np.cumsum(weight_delta)
    delta = np.zeros(n, dtype=np.float64)
    delta[1:] = weight[1:] * np.diff(close)
    curve = np.cumsum(delta) + np.cumsum(cost_step)
    cycles = tuple(
        Cycle(
            symbol=symbol,
            direction=direction,
            end_time=int(times[rows[-1].exit_index]),
            layers=tuple(sorted(rows, key=lambda trade: trade.entry_index)),
        )
        for (direction, _), rows in groups.items()
    )
    return SymbolResult(
        symbol=symbol, cycles=cycles, trades=tuple(trades), curve_times=times, curve=curve
    )


def _align(
    grid: NDArray[np.int64],
    times: NDArray[np.int64],
    curve: NDArray[np.float64],
) -> NDArray[np.float64]:
    aligned = np.full(len(grid), np.nan, dtype=np.float64)
    aligned[np.searchsorted(grid, times)] = curve
    known = np.flatnonzero(~np.isnan(aligned))
    if known.size == 0:
        return np.zeros(len(grid), dtype=np.float64)
    aligned[: int(known[0])] = 0.0
    index = np.maximum.accumulate(
        np.where(~np.isnan(aligned), np.arange(len(aligned)), 0)
    )
    return aligned[index]


def _grid(results: Sequence[SymbolResult], step: int) -> NDArray[np.int64]:
    start = min(int(result.curve_times[0]) for result in results)
    end = max(int(result.curve_times[-1]) for result in results)
    return np.arange(start, end + step, step, dtype=np.int64)


def summarize_results(
    results: Sequence[SymbolResult],
    *,
    step: int,
) -> Headline:
    cycles = [cycle for result in results for cycle in result.cycles]
    if not cycles:
        return Headline(0, 0, len(results), 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    nets = np.asarray([cycle.net for cycle in cycles], dtype=np.float64)
    dist = summarize(nets.tolist(), _STATS)
    grid = _grid(results, step)
    total = np.zeros(len(grid), dtype=np.float64)
    for result in results:
        total += _align(grid, result.curve_times, result.curve)
    equity = _INITIAL_USD * len(results) + total
    peak = np.maximum.accumulate(equity)
    return Headline(
        cycles=len(cycles),
        layers=sum(len(result.trades) for result in results),
        symbols=len(results),
        positive_symbols=sum(1 for result in results if result.net > 0.0),
        gross=sum(
            _LAYER_USD * trade.gross
            for result in results
            for trade in result.trades
        ),
        net=float(total[-1]),
        mean_cycle=dist.mean,
        median_cycle=dist.median,
        cycle_win_rate=dist.win_rate,
        ci_low=dist.ci_low,
        ci_high=dist.ci_high,
        max_drawdown=float((equity - peak).min()),
        final_equity=float(equity[-1]),
    )


def run_universe(
    symbols: Sequence[str],
    *,
    ltf_interval: str,
    factor: int,
    start: datetime,
    end: datetime | None,
) -> tuple[list[SymbolResult], list[str]]:
    results: list[SymbolResult] = []
    missing: list[str] = []
    for symbol in symbols:
        pair = load_pair(
            symbol, ltf_interval, factor, start=start, end=end
        )
        if pair is None:
            missing.append(symbol)
            continue
        frame, htf = pair
        results.append(run_symbol(symbol, frame, htf))
        print(
            f"{symbol:<12} bars={len(frame):>6} layers={len(results[-1].trades):>4} "
            f"net={results[-1].net:+8.1f}U"
        )
    return results, missing


def _markdown(title: str, head: Headline, missing: Sequence[str]) -> str:
    return "\n".join(
        [
            f"# {title}",
            "",
            f"- 品种：{head.symbols}（缺失 {len(missing)}）",
            f"- 轮次：{head.cycles}，层数：{head.layers}",
            (
                f"- 每轮净：均值 {head.mean_cycle:+.2f}U，"
                f"中位 {head.median_cycle:+.2f}U，胜率 {head.cycle_win_rate:.1%}，"
                f"95% CI [{head.ci_low:+.2f}, {head.ci_high:+.2f}]U"
            ),
            (
                f"- 毛利：{head.gross:+.1f}U；净利：{head.net:+.1f}U；"
                f"最大回撤：{head.max_drawdown:+.1f}U"
            ),
            (
                f"- 品种广度：{head.positive_symbols}/{head.symbols}"
                f"（{head.breadth:.0%}）"
            ),
            "",
        ]
    )


def _write(stem: str, title: str, head: Headline, missing: Sequence[str]) -> None:
    _OUTPUT.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT / f"{stem}.json"
    payload = {
        "cycles": head.cycles,
        "layers": head.layers,
        "symbols": head.symbols,
        "positive_symbols": head.positive_symbols,
        "gross": head.gross,
        "net": head.net,
        "mean_cycle": head.mean_cycle,
        "median_cycle": head.median_cycle,
        "cycle_win_rate": head.cycle_win_rate,
        "ci_low": head.ci_low,
        "ci_high": head.ci_high,
        "max_drawdown": head.max_drawdown,
        "final_equity": head.final_equity,
        "missing": list(missing),
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    path.with_suffix(".md").write_text(
        _markdown(title, head, missing), encoding="utf-8"
    )
    print(f"written: {path}")


def main() -> None:
    print("== PR-2：1h/4h，21 个流动 alt（截面 OOS） ==")
    alts, missing = run_universe(
        ALTS,
        ltf_interval="1h",
        factor=4,
        start=datetime(2024, 11, 1, tzinfo=UTC),
        end=None,
    )
    head = summarize_results(alts, step=3600)
    print(_markdown("PR-2 截面 OOS", head, missing))
    _write("ALPHA_HTF_PYRAMID_PR2", "PR-2 截面 OOS", head, missing)

    print("== PR-1：5m/1h，8 majors（前向，起点 2026-11-18） ==")
    forward, missing_f = run_universe(
        MAJORS,
        ltf_interval="5m",
        factor=12,
        start=datetime(2026, 11, 18, tzinfo=UTC),
        end=None,
    )
    fhead = summarize_results(forward, step=300)
    print(_markdown("PR-1 前向", fhead, missing_f))
    _write("ALPHA_HTF_PYRAMID_PR1", "PR-1 前向", fhead, missing_f)


if __name__ == "__main__":
    main()
