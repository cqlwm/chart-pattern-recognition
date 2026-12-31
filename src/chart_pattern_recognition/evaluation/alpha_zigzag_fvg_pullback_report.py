"""AlphaTrend 段 × FVG 回撤限价：四臂预注册诊断报告。

四个臂只改两个开关：

- `e0x0`：段确认后市价入场，无 FVG 止盈（base `invert=1` 的对照）；
- `e1x0`：段内首个同向 FVG 近端限价入场，无止盈；
- `e1x1`：FVG 限价入场 + 回调段首个反向 FVG 止盈（完整策略）；
- `e0x1`：市价入场 + 当根可用的反向 FVG 止盈（退化对照，目标多为 NaN）。

数据：8 个 spot majors、1h、含 150 天预热；只统计窗口内入场的成交。
产物：`.data/trade-review/ALPHA_ZIGZAG_FVG_PULLBACK.md/.json`；不写 evidence、不写台账。

口径见 `.memory/19-preregistration-alpha-zigzag-fvg-pullback.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.evidence import spec_hash_of
from ..research.stats import StatsConfig, compare
from ..strategy.builtins.alpha_zigzag_fvg_pullback import (
    PreparedSignals,
    plan_signals,
    prepare,
)
from ..strategy.contracts import CostModel, StrategyTrade
from ..strategy.data import load_corpus
from ..strategy.engine import run_backtest
from ..strategy.stats import summarize_trades

SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
START = "2024-11-01"
END = "2026-11-01"
INTERVAL = "1h"
WARMUP_DAYS = 150
COST = CostModel(fee=0.0005, slippage=0.0002)
STATS = StatsConfig(block_size=1, n_boot=4000, n_perm=4000, seed=7, min_samples=30)
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_ARMS: tuple[tuple[str, int, int], ...] = (
    ("e0x0", 0, 0),
    ("e1x0", 1, 0),
    ("e1x1", 1, 1),
    ("e0x1", 0, 1),
)
_BASE_PARAMS: dict[str, float] = {
    "atr_period": 8.0,
    "atr_multiple": 1.0,
}


@dataclass(frozen=True, slots=True)
class SymbolNet:
    """单品种净收益摘要。"""

    symbol: str
    n: int
    mean_net: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ArmSummary:
    """一个实验臂的完整摘要；无价格止损，主口径是净百分比。"""

    name: str
    entry_fvg: int
    exit_fvg: int
    n: int
    limit_fills: int
    market_entries: int
    fill_rate: float
    target_available: int
    target_rate: float
    signal_rate: float
    win_rate: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    total_net: float
    avg_bars: float
    median_bars: float
    n_long: int
    n_short: int
    mean_net_long: float
    mean_net_short: float
    positive_symbols: int
    symbols: tuple[SymbolNet, ...]
    train_n: int
    train_mean_net: float
    holdout_n: int
    holdout_mean_net: float


@dataclass(frozen=True, slots=True)
class EffectSummary:
    """两个臂的均值差、独立 bootstrap CI 与置换 p。"""

    name: str
    n_on: int
    n_off: int
    mean_on: float
    mean_off: float
    lift: float
    ci_low: float
    ci_high: float
    p_value: float
    p_adjusted: float
    sufficient: bool


@dataclass(frozen=True, slots=True)
class Study:
    """一次四臂诊断的全部结果。"""

    spec_hash: str
    start: str
    end: str
    interval: str
    fee: float
    slippage: float
    symbols: tuple[str, ...]
    arms: tuple[ArmSummary, ...]
    effects: tuple[EffectSummary, ...]
    status: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class ArmRun:
    """一个品种、一个臂在统计窗口内的成交与下单计数。"""

    trades: tuple[StrategyTrade, ...]
    limit_fills: int
    market_entries: int
    target_available: int


def run_arm(
    prepared: PreparedSignals,
    frame: DataFrame,
    symbol: str,
    *,
    entry_fvg: int,
    exit_fvg: int,
    cost: CostModel,
    start_ts: int,
    end_ts: int,
) -> ArmRun:
    """跑一个臂；计数只统计窗口内的信号与成交。"""
    signals = plan_signals(
        prepared.segments,
        prepared.fvgs,
        prepared.high,
        prepared.low,
        prepared.close,
        entry_fvg=bool(entry_fvg),
        exit_fvg=bool(exit_fvg),
    )
    times = frame["time"].to_numpy(dtype=np.int64)
    trades = tuple(
        trade
        for trade in run_backtest(
            frame, signals, Instrument(Market.SPOT, symbol), cost=cost
        ).trades
        if start_ts <= trade.entry_time <= end_ts
    )

    limit_fills = 0
    if signals.limits is not None:
        limit_fills = _count_in_window(
            signals.limits.long | signals.limits.short, times, start_ts, end_ts
        )
    market_entries = _count_in_window(
        signals.entry_long | signals.entry_short, times, start_ts, end_ts
    )
    target_available = 0
    if signals.barriers is not None:
        target_available = sum(
            1
            for trade in trades
            if np.isfinite(signals.barriers.target[trade.entry_index])
        )
    return ArmRun(
        trades=trades,
        limit_fills=limit_fills,
        market_entries=market_entries,
        target_available=target_available,
    )


def summarize_arm(
    name: str,
    *,
    entry_fvg: int,
    exit_fvg: int,
    runs: Sequence[ArmRun],
    split_time: int,
    cost: CostModel,
) -> ArmSummary:
    """把多个品种的 ArmRun 汇总成预注册要求的字段。"""
    trades = tuple(trade for run in runs for trade in run.trades)
    limit_fills = sum(run.limit_fills for run in runs)
    market_entries = sum(run.market_entries for run in runs)
    target_available = sum(run.target_available for run in runs)
    orders = limit_fills + market_entries
    stats = summarize_trades(trades, cost=cost)
    n = len(trades)

    by_symbol: dict[str, list[float]] = {}
    for trade in trades:
        by_symbol.setdefault(trade.symbol, []).append(trade.net)
    symbol_rows = tuple(
        SymbolNet(
            symbol=symbol,
            n=len(values),
            mean_net=float(np.mean(values)),
            win_rate=float(np.count_nonzero(np.asarray(values) > 0.0) / len(values)),
        )
        for symbol, values in sorted(by_symbol.items())
    )
    long_nets = [trade.net for trade in trades if trade.direction > 0]
    short_nets = [trade.net for trade in trades if trade.direction < 0]
    train_nets = [trade.net for trade in trades if trade.entry_time < split_time]
    holdout_nets = [trade.net for trade in trades if trade.entry_time >= split_time]

    return ArmSummary(
        name=name,
        entry_fvg=entry_fvg,
        exit_fvg=exit_fvg,
        n=n,
        limit_fills=limit_fills,
        market_entries=market_entries,
        fill_rate=(limit_fills / orders) if orders else 0.0,
        target_available=target_available,
        target_rate=(target_available / n) if n else 0.0,
        signal_rate=((n - stats.n_target) / n) if n else 0.0,
        win_rate=stats.win_rate,
        mean_net=stats.mean_net,
        median_net=stats.median_net,
        ci_low=stats.ci_low,
        ci_high=stats.ci_high,
        total_net=stats.total_net,
        avg_bars=stats.avg_bars,
        median_bars=(
            float(np.median([trade.bars for trade in trades])) if trades else 0.0
        ),
        n_long=stats.n_long,
        n_short=stats.n_short,
        mean_net_long=float(np.mean(long_nets)) if long_nets else 0.0,
        mean_net_short=float(np.mean(short_nets)) if short_nets else 0.0,
        positive_symbols=sum(1 for row in symbol_rows if row.mean_net > 0.0),
        symbols=symbol_rows,
        train_n=len(train_nets),
        train_mean_net=float(np.mean(train_nets)) if train_nets else 0.0,
        holdout_n=len(holdout_nets),
        holdout_mean_net=float(np.mean(holdout_nets)) if holdout_nets else 0.0,
    )


def arm_effect(
    name: str,
    on_trades: Sequence[StrategyTrade],
    off_trades: Sequence[StrategyTrade],
) -> EffectSummary:
    """`on - off` 的均值差、独立 bootstrap CI 与置换 p。"""
    on = [trade.net for trade in on_trades]
    off = [trade.net for trade in off_trades]
    if len(on) < 2 or len(off) < 2:
        return EffectSummary(
            name=name,
            n_on=len(on),
            n_off=len(off),
            mean_on=float(np.mean(on)) if on else 0.0,
            mean_off=float(np.mean(off)) if off else 0.0,
            lift=0.0,
            ci_low=float("nan"),
            ci_high=float("nan"),
            p_value=1.0,
            p_adjusted=1.0,
            sufficient=False,
        )
    report = compare(on, off, STATS)
    ci_low, ci_high = _bootstrap_diff(on, off)
    return EffectSummary(
        name=name,
        n_on=len(on),
        n_off=len(off),
        mean_on=report.pattern.mean,
        mean_off=report.baseline.mean,
        lift=report.lift,
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=report.p_value,
        p_adjusted=report.p_value,
        sufficient=report.sufficient,
    )


def classify_arm(arm: ArmSummary) -> tuple[str, str]:
    """按预注册判据给出状态；无止损口径，门槛看净百分比。"""
    if arm.n < 100:
        return "INSUFFICIENT", f"n={arm.n} < 100"
    if arm.mean_net <= 0.0:
        return "REJECTED", f"净均值 {arm.mean_net * 100:+.3f}% <= 0"
    conditions = [
        (arm.ci_low > 0.0, "CI 下界"),
        (arm.holdout_mean_net > 0.0, "holdout"),
        (arm.positive_symbols >= 5, "正品种>=5/8"),
    ]
    if arm.exit_fvg:
        conditions.append((arm.target_rate > 0.25, "止盈可用率>25%"))
    failed = [label for ok, label in conditions if not ok]
    if not failed:
        return "A", "全部预注册条件满足"
    return "B", "未满足：" + "、".join(failed)


def spec_hash(
    *,
    start: str,
    end: str,
    interval: str,
    symbols: Sequence[str],
    cost: CostModel,
) -> str:
    """冻结 spec 的可复现指纹；撮合版本显式入哈希。"""
    return spec_hash_of(
        {
            "kind": "alpha_zigzag_fvg_pullback_2x2",
            "version": "1.0.0",
            "matching": "limit-fill-v1",
            "strategy": {
                "id": "alpha_zigzag_fvg_pullback",
                "params": _BASE_PARAMS,
            },
            "arms": [
                {"name": name, "entry_fvg": entry, "exit_fvg": exit}
                for name, entry, exit in _ARMS
            ],
            "symbols": list(symbols),
            "start": start,
            "end": end,
            "interval": interval,
            "cost": {"fee": cost.fee, "slippage": cost.slippage},
        }
    )


def run_study(
    *,
    start: str = START,
    end: str = END,
    interval: str = INTERVAL,
    symbols: Sequence[str] = SYMBOLS,
    cost: CostModel = COST,
    data_dir: Path = _DATA_DIR,
) -> Study:
    """加载品种，跑四个臂并汇总。"""
    start_dt = _parse_day(start)
    end_dt = _parse_day(end)
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    split_time = int(start_ts + 0.7 * (end_ts - start_ts))
    runs: dict[str, list[ArmRun]] = {name: [] for name, _, _ in _ARMS}

    warmup = start_dt - timedelta(days=WARMUP_DAYS)
    for symbol in symbols:
        frame = load_corpus(
            Instrument(Market.SPOT, symbol),
            interval,
            start=warmup,
            end=end_dt,
            data_dir=data_dir,
        )
        if len(frame) < 300:
            print(f"{symbol:<10} 跳过：bars={len(frame)}（需要 >=300）")
            continue
        prepared = prepare(
            frame,
            period=int(_BASE_PARAMS["atr_period"]),
            multiple=float(_BASE_PARAMS["atr_multiple"]),
        )
        counts: list[str] = []
        for name, entry_fvg, exit_fvg in _ARMS:
            run = run_arm(
                prepared,
                frame,
                symbol,
                entry_fvg=entry_fvg,
                exit_fvg=exit_fvg,
                cost=cost,
                start_ts=start_ts,
                end_ts=end_ts,
            )
            runs[name].append(run)
            counts.append(f"{name}={len(run.trades)}")
        print(f"{symbol:<10} bars={len(frame):>6} " + " ".join(counts))

    summaries = tuple(
        summarize_arm(
            name,
            entry_fvg=entry_fvg,
            exit_fvg=exit_fvg,
            runs=runs[name],
            split_time=split_time,
            cost=cost,
        )
        for name, entry_fvg, exit_fvg in _ARMS
    )
    trades_by_arm = {
        name: tuple(trade for run in runs[name] for trade in run.trades)
        for name, _, _ in _ARMS
    }
    effects = (
        arm_effect(
            "entry_fvg (e1x0 - e0x0)", trades_by_arm["e1x0"], trades_by_arm["e0x0"]
        ),
        arm_effect(
            "exit_fvg (e1x1 - e1x0)", trades_by_arm["e1x1"], trades_by_arm["e1x0"]
        ),
    )
    adjusted = _bh_adjust([effect.p_value for effect in effects], m=2)
    effects = tuple(
        replace(effect, p_adjusted=p_value)
        for effect, p_value in zip(effects, adjusted, strict=True)
    )
    status = {
        arm.name: f"{tier}：{reason}"
        for arm in summaries
        for tier, reason in [classify_arm(arm)]
    }
    return Study(
        spec_hash=spec_hash(
            start=start,
            end=end,
            interval=interval,
            symbols=symbols,
            cost=cost,
        ),
        start=start,
        end=end,
        interval=interval,
        fee=cost.fee,
        slippage=cost.slippage,
        symbols=tuple(symbols),
        arms=summaries,
        effects=effects,
        status=status,
    )


def render_markdown(study: Study) -> str:
    """渲染预注册诊断报告。"""
    round_trip = 2.0 * (study.fee + study.slippage)
    lines = [
        "# AlphaTrend 段 × FVG 回撤限价：四臂诊断",
        "",
        f"- 规则指纹：`{study.spec_hash}`",
        f"- 窗口：{study.start} → {study.end}（{study.interval}，预热 {WARMUP_DAYS} 天）",
        f"- 品种：{', '.join(study.symbols)}",
        f"- 成本：往返 {round_trip * 100:.2f}%；无价格止损，主口径为净百分比",
        "",
        "## 四臂",
        "",
        "| 臂 | entry | exit | n | 限价成交 | 市价入场 | 成交率 | 止盈可用 | 止盈可用率 | 止盈出场率 | 信号出场率 | 胜率 | 均值 | 中位 | CI | 总净 | holdout | 状态 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    for arm in study.arms:
        lines.append(
            f"| {arm.name} | {arm.entry_fvg} | {arm.exit_fvg} | {arm.n} | "
            f"{arm.limit_fills} | {arm.market_entries} | {arm.fill_rate:.1%} | "
            f"{arm.target_available} | {arm.target_rate:.1%} | "
            f"{1.0 - arm.signal_rate:.1%} | {arm.signal_rate:.1%} | "
            f"{arm.win_rate:.1%} | {arm.mean_net:+.3%} | {arm.median_net:+.3%} | "
            f"[{arm.ci_low:+.3%}, {arm.ci_high:+.3%}] | {arm.total_net:+.1%} | "
            f"{arm.holdout_mean_net:+.3%} | {study.status[arm.name]} |"
        )

    lines += [
        "",
        "## 效应",
        "",
        "| 效应 | n_on | n_off | mean_on | mean_off | lift | 95% CI | p | p_adj | 充分 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    for effect in study.effects:
        lines.append(
            "| {name} | {n_on} | {n_off} | {on:+.3%} | {off:+.3%} | {lift:+.3%} | "
            "[{ci_low:+.3%}, {ci_high:+.3%}] | {p:.4f} | {p_adj:.4f} | {ok} |".format(
                name=effect.name,
                n_on=effect.n_on,
                n_off=effect.n_off,
                on=effect.mean_on,
                off=effect.mean_off,
                lift=effect.lift,
                ci_low=effect.ci_low,
                ci_high=effect.ci_high,
                p=effect.p_value,
                p_adj=effect.p_adjusted,
                ok="是" if effect.sufficient else "否",
            )
        )

    lines += [
        "",
        "## 逐品种（完整策略 e1x1）",
        "",
        "| 品种 | n | 均值 | 胜率 |",
        "| --- | ---: | ---: | ---: |",
    ]
    full = next(arm for arm in study.arms if arm.name == "e1x1")
    for row in full.symbols:
        lines.append(
            f"| {row.symbol} | {row.n} | {row.mean_net * 100:+.3f}% | {row.win_rate:.1%} |"
        )
    lines += [
        "",
        "> n 为已平仓成交；限价/市价计数是窗口内下单事件，含帧末未平仓，可能略多于 n。",
        "> e0x1 的市价入场发生在确认根，止盈只取决于当根形成的反向 FVG；",
        "> 它与 e1x1 的成交集合不同，只作退化对照，不作配对解释。",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AlphaTrend 段 × FVG 回撤限价诊断")
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--interval", default=INTERVAL)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--fee", type=float, default=COST.fee)
    parser.add_argument("--slippage", type=float, default=COST.slippage)
    parser.add_argument("--output-name", default="ALPHA_ZIGZAG_FVG_PULLBACK")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    symbols = tuple(part.strip() for part in args.symbols.split(",") if part.strip())
    cost = CostModel(fee=args.fee, slippage=args.slippage)
    study = run_study(
        start=args.start,
        end=args.end,
        interval=args.interval,
        symbols=symbols,
        cost=cost,
        data_dir=args.data_dir,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(study)
    payload = {
        "spec_hash": study.spec_hash,
        "start": study.start,
        "end": study.end,
        "interval": study.interval,
        "symbols": list(study.symbols),
        "cost": {"fee": study.fee, "slippage": study.slippage},
        "arms": [asdict(arm) for arm in study.arms],
        "effects": [asdict(effect) for effect in study.effects],
        "status": dict(study.status),
    }
    md_path = args.output_dir / f"{args.output_name}.md"
    json_path = args.output_dir / f"{args.output_name}.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(markdown)
    print(f"written: {md_path}")
    print(f"written: {json_path}")


def _count_in_window(
    mask: np.ndarray, times: np.ndarray, start_ts: int, end_ts: int
) -> int:
    indices = np.flatnonzero(mask)
    if indices.size == 0:
        return 0
    return int(np.count_nonzero((times[indices] >= start_ts) & (times[indices] <= end_ts)))


def _bootstrap_diff(
    on: Sequence[float], off: Sequence[float], *, n_boot: int = 2000, seed: int = 7
) -> tuple[float, float]:
    """两组独立样本均值差的 bootstrap 95% CI。"""
    a = np.asarray(on, dtype=np.float64)
    b = np.asarray(off, dtype=np.float64)
    if a.size < 2 or b.size < 2:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    diffs = np.empty(n_boot, dtype=np.float64)
    for index in range(n_boot):
        diffs[index] = float(
            rng.choice(a, a.size).mean() - rng.choice(b, b.size).mean()
        )
    return float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def _bh_adjust(p_values: Sequence[float], *, m: int) -> tuple[float, ...]:
    """Benjamini-Hochberg 校正；`m` 是同一批检验的总数。"""
    if m < 1:
        raise ValueError(f"m 必须 >= 1，实际 {m}")
    indexed = sorted(enumerate(p_values), key=lambda item: item[1])
    adjusted = [1.0] * len(p_values)
    running = 1.0
    for rank in range(len(indexed), 0, -1):
        index, p_value = indexed[rank - 1]
        value = min(1.0, p_value * m / rank)
        running = min(running, value)
        adjusted[index] = running
    return tuple(adjusted)


def _parse_day(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


if __name__ == "__main__":
    main()
