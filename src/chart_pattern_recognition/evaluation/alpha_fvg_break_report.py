"""AlphaTrend FVG 破线反转 v2（5m 执行 + 1d HTF）探索性回测。

用户指定的周期组合：5m 低周期、1d 高周期（`htf_minutes=1440`）。与预注册
`.memory/60-preregistration-alpha-fvg-break-htf-v2.md` 的主检验（1h/4h）不同，
本报告只作探索性诊断，不改冻结规则与参数。

样本分两组：8 个 USDT 永续主流币 + 8 个低市值币（按 `.data/market_cap` 快照
挑选、上市满 1 年且本地/可补齐 5m 与 1d 历史）。成本沿用项目默认 14bp 往返。
产物：`.data/trade-review/ALPHA_FVG_BREAK_5M_1D.md/.json`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci
from ..strategy.builtins.alpha_fvg_break import AlphaFvgBreak
from ..strategy.contracts import CostModel, ExitKind, StrategyTrade
from ..strategy.data import load_corpus, split_index
from ..strategy.engine import run_backtest
from ..strategy.registry import resolve_params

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
LOW_CAPS: tuple[str, ...] = (
    "BIGTIMEUSDT",
    "1000LUNCUSDT",
    "MEMEUSDT",
    "DODOXUSDT",
    "SQDUSDT",
    "INITUSDT",
    "AGTUSDT",
    "FIGHTUSDT",
)
INTERVAL = "5m"
HTF_INTERVAL = "1d"
START = "2025-01-01"
END = "2026-12-19"
COST = CostModel(fee=0.0005, slippage=0.0002)
BLOCK_SECONDS = 86_400
TRAIN_SHARE = 0.7
BASE_PARAMS: dict[str, float] = {
    "atr_period": 8.0,
    "atr_multiple": 1.0,
    "min_gap_atr": 0.25,
    "htf_minutes": 1440.0,
}
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_MIN_BARS_5M = 60
_MIN_BARS_1D = 30


@dataclass(frozen=True, slots=True)
class SymbolResult:
    """单品种回测摘要。"""

    symbol: str
    group: str
    bars: int
    first_time: int
    last_time: int
    n: int
    n_long: int
    n_short: int
    mean_r: float
    median_r: float
    total_r: float
    win_rate: float
    ci_low: float
    ci_high: float
    n_stop: int
    n_signal: int
    train_n: int
    train_mean_r: float
    holdout_n: int
    holdout_mean_r: float
    max_drawdown_r: float
    mean_r_long: float
    mean_r_short: float


@dataclass(frozen=True, slots=True)
class GroupSummary:
    """一组品种（主流 / 低市值）的合并摘要。"""

    name: str
    n_symbols: int
    n: int
    n_long: int
    n_short: int
    mean_r: float
    median_r: float
    total_r: float
    win_rate: float
    ci_low: float
    ci_high: float
    positive_symbols: int
    n_stop: int
    n_signal: int
    train_n: int
    train_mean_r: float
    holdout_n: int
    holdout_mean_r: float
    max_drawdown_r: float


@dataclass(frozen=True, slots=True)
class Study:
    """一次 5m + 1d 探索性回测的全部结果。"""

    spec_hash: str
    start: str
    end: str
    params: Mapping[str, float]
    symbols: tuple[str, ...]
    results: tuple[SymbolResult, ...]
    groups: tuple[GroupSummary, ...]


def _r_values(trades: Sequence[StrategyTrade]) -> list[float]:
    return [float(trade.r_net) for trade in trades if trade.r_net is not None]


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _median(values: Sequence[float]) -> float:
    return float(np.median(values)) if values else 0.0


def _max_drawdown_r(trades: Sequence[StrategyTrade]) -> float:
    equity = 0.0
    peak = 0.0
    worst = 0.0
    for trade in sorted(trades, key=lambda item: item.exit_time):
        if trade.r_net is None:
            continue
        equity += float(trade.r_net)
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def _block_ci(trades: Sequence[StrategyTrade]) -> tuple[float, float]:
    stamped = [
        (int(trade.entry_time), float(trade.r_net))
        for trade in trades
        if trade.r_net is not None
    ]
    if not stamped:
        return (0.0, 0.0)
    low, high = block_bootstrap_ci(
        stamped,
        block_seconds=BLOCK_SECONDS,
        n_boot=2000,
        seed=7,
    )
    return (float(low), float(high))


def summarize_symbol(
    symbol: str,
    group: str,
    frame: DataFrame,
    trades: Sequence[StrategyTrade],
) -> SymbolResult:
    """把单品种成交汇总成报告行；空样本返回零值。"""
    times = frame["time"].to_numpy(dtype=np.int64)
    split_at = split_index(int(times.shape[0]), TRAIN_SHARE)
    split_time = int(times[split_at]) if times.shape[0] > 0 else 0
    r_values = _r_values(trades)
    train_r = [
        float(trade.r_net)
        for trade in trades
        if trade.entry_time < split_time and trade.r_net is not None
    ]
    holdout_r = [
        float(trade.r_net)
        for trade in trades
        if trade.entry_time >= split_time and trade.r_net is not None
    ]
    long_r = [
        float(trade.r_net)
        for trade in trades
        if trade.direction > 0 and trade.r_net is not None
    ]
    short_r = [
        float(trade.r_net)
        for trade in trades
        if trade.direction < 0 and trade.r_net is not None
    ]
    ci_low, ci_high = _block_ci(trades)
    return SymbolResult(
        symbol=symbol,
        group=group,
        bars=int(times.shape[0]),
        first_time=int(times[0]) if times.shape[0] > 0 else 0,
        last_time=int(times[-1]) if times.shape[0] > 0 else 0,
        n=len(trades),
        n_long=len(long_r),
        n_short=len(short_r),
        mean_r=_mean(r_values),
        median_r=_median(r_values),
        total_r=float(sum(r_values)),
        win_rate=(
            float(np.count_nonzero(np.asarray(r_values) > 0.0) / len(r_values))
            if r_values
            else 0.0
        ),
        ci_low=ci_low,
        ci_high=ci_high,
        n_stop=sum(1 for trade in trades if trade.exit_kind is ExitKind.STOP),
        n_signal=sum(1 for trade in trades if trade.exit_kind is ExitKind.SIGNAL),
        train_n=len(train_r),
        train_mean_r=_mean(train_r),
        holdout_n=len(holdout_r),
        holdout_mean_r=_mean(holdout_r),
        max_drawdown_r=_max_drawdown_r(trades),
        mean_r_long=_mean(long_r),
        mean_r_short=_mean(short_r),
    )


def summarize_group(
    name: str,
    results: Sequence[SymbolResult],
    trades_by_symbol: Mapping[str, Sequence[StrategyTrade]],
    split_times: Mapping[str, int],
) -> GroupSummary:
    """合并一组品种的成交；train/holdout 按各品种自己的切点归属。"""
    pooled: list[StrategyTrade] = []
    for result in results:
        pooled.extend(trades_by_symbol.get(result.symbol, ()))
    r_values = _r_values(pooled)
    train_r: list[float] = []
    holdout_r: list[float] = []
    for trade in pooled:
        if trade.r_net is None:
            continue
        split_time = split_times.get(trade.symbol, 0)
        if trade.entry_time < split_time:
            train_r.append(float(trade.r_net))
        else:
            holdout_r.append(float(trade.r_net))
    long_r = [
        float(trade.r_net)
        for trade in pooled
        if trade.direction > 0 and trade.r_net is not None
    ]
    short_r = [
        float(trade.r_net)
        for trade in pooled
        if trade.direction < 0 and trade.r_net is not None
    ]
    ci_low, ci_high = _block_ci(pooled)
    return GroupSummary(
        name=name,
        n_symbols=len(results),
        n=len(pooled),
        n_long=len(long_r),
        n_short=len(short_r),
        mean_r=_mean(r_values),
        median_r=_median(r_values),
        total_r=float(sum(r_values)),
        win_rate=(
            float(np.count_nonzero(np.asarray(r_values) > 0.0) / len(r_values))
            if r_values
            else 0.0
        ),
        ci_low=ci_low,
        ci_high=ci_high,
        positive_symbols=sum(
            1 for result in results if result.n > 0 and result.mean_r > 0.0
        ),
        n_stop=sum(1 for trade in pooled if trade.exit_kind is ExitKind.STOP),
        n_signal=sum(1 for trade in pooled if trade.exit_kind is ExitKind.SIGNAL),
        train_n=len(train_r),
        train_mean_r=_mean(train_r),
        holdout_n=len(holdout_r),
        holdout_mean_r=_mean(holdout_r),
        max_drawdown_r=_max_drawdown_r(pooled),
    )


def spec_hash(
    params: Mapping[str, float],
    symbols: Sequence[str],
    start: str,
    end: str,
) -> str:
    """冻结本次探索性回测口径的可复现指纹。"""
    return spec_hash_of(
        {
            "kind": "alpha_fvg_break_5m_1d",
            "strategy": {
                "id": "alpha_fvg_break",
                "version": "2.0.0",
                "params": {name: float(value) for name, value in sorted(params.items())},
            },
            "interval": INTERVAL,
            "htf_interval": HTF_INTERVAL,
            "symbols": list(symbols),
            "start": start,
            "end": end,
            "cost": {"fee": COST.fee, "slippage": COST.slippage},
        }
    )


def _split_time(frame: DataFrame) -> int:
    times = frame["time"].to_numpy(dtype=np.int64)
    split_at = split_index(int(times.shape[0]), TRAIN_SHARE)
    return int(times[split_at]) if times.shape[0] > 0 else 0


def _run_symbol(
    strategy: AlphaFvgBreak,
    params: Mapping[str, float],
    symbol: str,
    group: str,
    frame: DataFrame,
    htf: DataFrame,
) -> tuple[SymbolResult, tuple[StrategyTrade, ...]]:
    instrument = Instrument(Market.USDM, symbol)
    signals = strategy.signals(frame, params, htf=htf)
    trades = run_backtest(frame, signals, instrument, cost=COST).trades
    return summarize_symbol(symbol, group, frame, trades), trades


def run_study(
    *,
    start: str = START,
    end: str = END,
    majors: Sequence[str] = MAJORS,
    low_caps: Sequence[str] = LOW_CAPS,
    data_dir: Path = _DATA_DIR,
) -> Study:
    """加载 5m 与 1d 语料，逐品种回测并汇总两组结果。"""
    strategy = AlphaFvgBreak()
    params = resolve_params(strategy, BASE_PARAMS)
    groups: tuple[tuple[str, Sequence[str]], ...] = (
        ("majors", tuple(majors)),
        ("low_caps", tuple(low_caps)),
    )
    results: list[SymbolResult] = []
    trades_by_symbol: dict[str, list[StrategyTrade]] = {}
    split_times: dict[str, int] = {}
    ordered_symbols: list[str] = []

    for group_name, symbols in groups:
        for symbol in symbols:
            instrument = Instrument(Market.USDM, symbol)
            frame = load_corpus(instrument, INTERVAL, data_dir=data_dir)
            htf = load_corpus(instrument, HTF_INTERVAL, data_dir=data_dir)
            if frame.empty or htf.empty:
                print(f"{symbol:<14} 跳过：5m={len(frame)} 1d={len(htf)}")
                continue
            if len(frame) < _MIN_BARS_5M or len(htf) < _MIN_BARS_1D:
                print(
                    f"{symbol:<14} 跳过：5m={len(frame)} 1d={len(htf)}"
                    f"（需要 5m>={_MIN_BARS_5M}, 1d>={_MIN_BARS_1D}）"
                )
                continue
            result, trades = _run_symbol(
                strategy, params, symbol, group_name, frame, htf
            )
            results.append(result)
            trades_by_symbol[symbol] = list(trades)
            split_times[symbol] = _split_time(frame)
            ordered_symbols.append(symbol)
            print(
                f"{symbol:<14} {group_name:<8} 5m={len(frame):>7} "
                f"n={result.n:>5} meanR={result.mean_r:+.3f} "
                f"win={result.win_rate:.1%}",
                flush=True,
            )

    summaries: list[GroupSummary] = []
    for group_name, _ in groups:
        group_results = [item for item in results if item.group == group_name]
        summaries.append(
            summarize_group(group_name, group_results, trades_by_symbol, split_times)
        )

    return Study(
        spec_hash=spec_hash(params, ordered_symbols, start, end),
        start=start,
        end=end,
        params=params,
        symbols=tuple(ordered_symbols),
        results=tuple(results),
        groups=tuple(summaries),
    )


def _format_day(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")


def _symbol_rows(results: Sequence[SymbolResult]) -> list[str]:
    lines = [
        "| 品种 | 5m 根数 | 窗口 | n | 净R均值 | 中位R | 胜率 | 总R | 95% CI(块) | 多/空 | 止损/翻转 | train / holdout | 最大回撤R |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | ---: |",
    ]
    for result in results:
        lines.append(
            f"| {result.symbol} | {result.bars} | "
            f"{_format_day(result.first_time)}→{_format_day(result.last_time)} | "
            f"{result.n} | {result.mean_r:+.3f} | {result.median_r:+.3f} | "
            f"{result.win_rate:.1%} | {result.total_r:+.1f} | "
            f"[{result.ci_low:+.3f}, {result.ci_high:+.3f}] | "
            f"{result.n_long}/{result.n_short} | "
            f"{result.n_stop}/{result.n_signal} | "
            f"{result.train_n}笔 {result.train_mean_r:+.3f} / "
            f"{result.holdout_n}笔 {result.holdout_mean_r:+.3f} | "
            f"{result.max_drawdown_r:+.1f} |"
        )
    return lines


def render_markdown(study: Study) -> str:
    """渲染探索性回测报告。"""
    lines = [
        "# AlphaTrend FVG 破线反转 v2：5m + 1d HTF 探索性回测",
        "",
        f"- 规则指纹：`{study.spec_hash}`",
        f"- 名义窗口：{study.start} → {study.end}（实际窗口按各品种 5m 连续缓存）",
        f"- 周期：执行 {INTERVAL}，HTF {HTF_INTERVAL}（`htf_minutes=1440`）",
        f"- 参数：{', '.join(f'{key}={value:g}' for key, value in sorted(study.params.items()))}",
        (
            f"- 成本：单边手续费 {COST.fee:.2%} + 滑点 {COST.slippage:.2%}，"
            f"往返 {COST.round_trip * 100:.2f}%"
        ),
        "- 数据：Binance USDM 永续；1d 从 2024-01-01 起预热",
        (
            "- 性质：**探索性诊断**，非预注册主检验（预注册主检验为 1h/4h，"
            "见 `.memory/60-preregistration-alpha-fvg-break-htf-v2.md`）；不改冻结规则"
        ),
        "",
        "## 分组总表",
        "",
        "| 组 | 品种 | n | 净R均值 | 中位R | 胜率 | 总R | 95% CI(块) | 正品种 | 止损/翻转 | train / holdout | 最大回撤R |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- | ---: |",
    ]
    for group in study.groups:
        lines.append(
            f"| {group.name} | {group.n_symbols} | {group.n} | "
            f"{group.mean_r:+.3f} | {group.median_r:+.3f} | {group.win_rate:.1%} | "
            f"{group.total_r:+.1f} | [{group.ci_low:+.3f}, {group.ci_high:+.3f}] | "
            f"{group.positive_symbols}/{group.n_symbols} | "
            f"{group.n_stop}/{group.n_signal} | "
            f"{group.train_n}笔 {group.train_mean_r:+.3f} / "
            f"{group.holdout_n}笔 {group.holdout_mean_r:+.3f} | "
            f"{group.max_drawdown_r:+.1f} |"
        )

    if not study.results:
        lines += ["", "无可用成交（所有品种均被跳过或没有产生交易）。", ""]
        return "\n".join(lines)

    for group in study.groups:
        group_results = [item for item in study.results if item.group == group.name]
        if not group_results:
            continue
        lines += ["", f"## {group.name} 分品种", ""]
        lines += _symbol_rows(group_results)

    lines += [
        "",
        "## 口径说明",
        "",
        "- R 口径：`r_net` 已扣除往返成本；无止损交易不会出现（本策略每笔均有段极值止损）。",
        (
            "- 95% CI：按 1 天时间块对 `r_net` 做块重采样（2000 次，seed=7）；"
            "单笔或单块样本 CI 退化为点值。"
        ),
        (
            "- 翻转：`ExitKind.SIGNAL`，即下一次反向 AlphaTrend 翻转根收盘离场；"
            "止损：`ExitKind.STOP`。"
        ),
        "- train / holdout：每个品种按 5m 根数前 70% / 后 30% 切分，按入场时间归属。",
        (
            "- 低市值组按 `.data/market_cap` 快照挑选：USDT 永续、上市满 1 年、"
            "市值约 $10M–$210M，且补齐 5m/1d 历史。"
        ),
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="alpha_fvg_break 5m + 1d 探索性回测")
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--majors", default=",".join(MAJORS))
    parser.add_argument("--low-caps", default=",".join(LOW_CAPS))
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    majors = tuple(part.strip() for part in args.majors.split(",") if part.strip())
    low_caps = tuple(part.strip() for part in args.low_caps.split(",") if part.strip())
    study = run_study(
        start=args.start,
        end=args.end,
        majors=majors,
        low_caps=low_caps,
        data_dir=args.data_dir,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(study)
    payload = {
        "spec_hash": study.spec_hash,
        "start": study.start,
        "end": study.end,
        "params": {key: float(value) for key, value in study.params.items()},
        "symbols": list(study.symbols),
        "cost": {"fee": COST.fee, "slippage": COST.slippage},
        "results": [asdict(item) for item in study.results],
        "groups": [asdict(item) for item in study.groups],
    }
    md_path = args.output_dir / "ALPHA_FVG_BREAK_5M_1D.md"
    json_path = args.output_dir / "ALPHA_FVG_BREAK_5M_1D.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(markdown)
    print(f"written: {md_path}")
    print(f"written: {json_path}")


if __name__ == "__main__":
    main()
