"""AlphaTrend 突破翻转 × 三线无重叠：2×2 诊断报告。

四个臂只改两个开关：

- `f1`：正向（跟随新段）+ 三线无重叠过滤（主假设）；
- `f0`：正向 + 关闭过滤（base `alpha_breakout_flip(invert=0)` 的对照）；
- `i1`：反向 + 过滤（镜像诊断）；
- `i0`：反向 + 关闭过滤（镜像对照）。

主检验：8 个 spot majors、1h、2024-11-01 → 2026-11-01、150 天预热、往返 14bp。
确认窗口：同品种、1h、2021-01-01 → 2024-11-01、14bp（未参与规则选择）。
1m 零成本诊断：2026-05-18 → 2026-11-18，只为与用户示例/既有 1m 线对齐。

产物：`.data/trade-review/ALPHA_BREAKOUT_NO_OVERLAP_V2*.md/.json`；不写 evidence、不写台账。
口径见 `.memory/22-preregistration-alpha-breakout-no-overlap-v2.md`。
v2 出场：最近确认折点极值止损 + 可配置盈亏比止盈（本报告固定 3R）；
v1 产物保留、不覆盖。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.evidence import spec_hash_of
from ..strategy.builtins.alpha_breakout_no_overlap import AlphaBreakoutNoOverlap
from ..strategy.contracts import CostModel, ExitKind, Strategy, StrategyTrade
from ..strategy.data import load_corpus
from ..strategy.engine import run_backtest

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
_N_BOOT = 4000
_N_PERM = 2000
_SEED = 7
_MIN_SAMPLES = 100
_MIN_DIRECTION_SAMPLES = 30
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_NAME = "ALPHA_BREAKOUT_NO_OVERLAP_V2"
_ARMS: tuple[tuple[str, int, int], ...] = (
    ("f1", 0, 1),
    ("f0", 0, 0),
    ("i1", 1, 1),
    ("i0", 1, 0),
)
_BASE_PARAMS: dict[str, float] = {
    "atr_period": 8.0,
    "atr_multiple": 1.0,
    "risk_reward": 3.0,
}


@dataclass(frozen=True, slots=True)
class NetSummary:
    """净收益的一维摘要；CI 按入场日聚类。"""

    n: int
    mean: float
    median: float
    win_rate: float
    ci_low: float
    ci_high: float
    total: float


@dataclass(frozen=True, slots=True)
class SymbolNet:
    """单品种净收益摘要。"""

    symbol: str
    n: int
    mean_net: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ArmSummary:
    """一个实验臂的完整摘要。"""

    name: str
    invert: int
    require_no_overlap: int
    entries: int
    net: NetSummary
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
    exit_stop: int
    exit_target: int
    exit_reverse: int
    exit_signal: int
    exit_timeout: int
    open_entries: int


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
    sufficient: bool


@dataclass(frozen=True, slots=True)
class Study:
    """一次 2×2 诊断的全部结果。"""

    spec_hash: str
    start: str
    end: str
    interval: str
    warmup_days: int
    symbols: tuple[str, ...]
    fee: float
    slippage: float
    arms: tuple[ArmSummary, ...]
    effects: tuple[EffectSummary, ...]
    status: Mapping[str, str]
    verdict: str
    verdict_reason: str


@dataclass(frozen=True, slots=True)
class ArmRun:
    """一个品种、一个臂在统计窗口内的成交、入场信号与帧末持仓计数。"""

    trades: tuple[StrategyTrade, ...]
    entries: int
    open_entries: int


def run_arm(
    strategy: Strategy,
    frame: DataFrame,
    symbol: str,
    *,
    invert: int,
    require_no_overlap: int,
    cost: CostModel,
    start_ts: int,
    end_ts: int,
) -> ArmRun:
    """跑一个臂；计数只统计窗口内的信号与成交。"""
    params = {
        **_BASE_PARAMS,
        "invert": float(invert),
        "require_no_overlap": float(require_no_overlap),
    }
    signals = strategy.signals(frame, params)
    times = frame["time"].to_numpy(dtype=np.int64)
    in_window = (times >= start_ts) & (times <= end_ts)
    entries = int(
        np.count_nonzero((signals.entry_long | signals.entry_short) & in_window)
    )
    outcome = run_backtest(
        frame, signals, Instrument(Market.SPOT, symbol), cost=cost
    )
    trades = tuple(
        trade for trade in outcome.trades
        if start_ts <= trade.entry_time <= end_ts
    )
    open_entries = sum(
        1 for position in outcome.open_positions
        if start_ts <= position.entry_time <= end_ts
    )
    return ArmRun(trades=trades, entries=entries, open_entries=open_entries)


def summarize_arm(
    name: str,
    *,
    invert: int,
    require_no_overlap: int,
    runs: Sequence[ArmRun],
    split_time: int,
) -> ArmSummary:
    """把多个品种的 ArmRun 汇总成预注册要求的字段。"""
    trades = tuple(trade for run in runs for trade in run.trades)
    net = summarize_net(trades)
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
        invert=invert,
        require_no_overlap=require_no_overlap,
        entries=sum(run.entries for run in runs),
        net=net,
        avg_bars=float(np.mean([trade.bars for trade in trades])) if trades else 0.0,
        median_bars=(
            float(np.median([trade.bars for trade in trades])) if trades else 0.0
        ),
        n_long=len(long_nets),
        n_short=len(short_nets),
        mean_net_long=float(np.mean(long_nets)) if long_nets else 0.0,
        mean_net_short=float(np.mean(short_nets)) if short_nets else 0.0,
        positive_symbols=sum(1 for row in symbol_rows if row.mean_net > 0.0),
        symbols=symbol_rows,
        train_n=len(train_nets),
        train_mean_net=float(np.mean(train_nets)) if train_nets else 0.0,
        holdout_n=len(holdout_nets),
        holdout_mean_net=float(np.mean(holdout_nets)) if holdout_nets else 0.0,
        exit_stop=sum(1 for t in trades if t.exit_kind is ExitKind.STOP),
        exit_target=sum(1 for t in trades if t.exit_kind is ExitKind.TARGET),
        exit_reverse=sum(1 for t in trades if t.exit_kind is ExitKind.REVERSE),
        exit_signal=sum(1 for t in trades if t.exit_kind is ExitKind.SIGNAL),
        exit_timeout=sum(1 for t in trades if t.exit_kind is ExitKind.TIMEOUT),
        open_entries=sum(run.open_entries for run in runs),
    )


def summarize_net(trades: Sequence[StrategyTrade]) -> NetSummary:
    """净收益摘要；空样本返回零值，CI 用入场日聚类 bootstrap。"""
    if not trades:
        return NetSummary(
            n=0,
            mean=0.0,
            median=0.0,
            win_rate=0.0,
            ci_low=0.0,
            ci_high=0.0,
            total=0.0,
        )
    values = np.array([trade.net for trade in trades], dtype=np.float64)
    dates = [_entry_date(trade.entry_time) for trade in trades]
    ci_low, ci_high = _cluster_bootstrap_ci(dates, values)
    return NetSummary(
        n=int(values.size),
        mean=float(values.mean()),
        median=float(np.median(values)),
        win_rate=float(np.count_nonzero(values > 0.0) / values.size),
        ci_low=ci_low,
        ci_high=ci_high,
        total=float(values.sum()),
    )


def _entry_date(seconds: int) -> str:
    return datetime.fromtimestamp(int(seconds), tz=UTC).strftime("%Y-%m-%d")


def _cluster_bootstrap_ci(
    dates: Sequence[str],
    values: NDArray[np.float64],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED,
) -> tuple[float, float]:
    """按入场日聚类 bootstrap 的 95% 均值区间。

    同一天、跨品种、重叠持仓的交易高度相关；以「日」为重采样单位，
    比对逐笔重采样更保守，也避免 1m 大样本的巨型索引数组。
    """
    if values.size == 0:
        return 0.0, 0.0
    if len(dates) != int(values.size):
        raise ValueError(f"日期与数值长度不一致：{len(dates)} vs {values.size}")

    unique_days = sorted(set(dates))
    day_index = {day: index for index, day in enumerate(unique_days)}
    sums = np.zeros(len(unique_days), dtype=np.float64)
    counts = np.zeros(len(unique_days), dtype=np.int64)
    for day, value in zip(dates, values, strict=True):
        index = day_index[day]
        sums[index] += float(value)
        counts[index] += 1

    if len(unique_days) == 1:
        mean = float(values.mean())
        return mean, mean

    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(unique_days), size=(n_boot, len(unique_days)))
    means = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def arm_effect(
    name: str,
    on_trades: Sequence[StrategyTrade],
    off_trades: Sequence[StrategyTrade],
) -> EffectSummary:
    """`on - off` 的均值差、独立 bootstrap CI 与置换 p。"""
    on = np.array([trade.net for trade in on_trades], dtype=np.float64)
    off = np.array([trade.net for trade in off_trades], dtype=np.float64)
    if on.size < 2 or off.size < 2:
        return EffectSummary(
            name=name,
            n_on=int(on.size),
            n_off=int(off.size),
            mean_on=float(on.mean()) if on.size else 0.0,
            mean_off=float(off.mean()) if off.size else 0.0,
            lift=0.0,
            ci_low=float("nan"),
            ci_high=float("nan"),
            p_value=1.0,
            sufficient=False,
        )
    ci_low, ci_high = _bootstrap_diff(on, off)
    return EffectSummary(
        name=name,
        n_on=int(on.size),
        n_off=int(off.size),
        mean_on=float(on.mean()),
        mean_off=float(off.mean()),
        lift=float(on.mean() - off.mean()),
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=_permutation_p(on, off),
        sufficient=min(on.size, off.size) >= _MIN_DIRECTION_SAMPLES,
    )


def _bootstrap_diff(
    on: NDArray[np.float64],
    off: NDArray[np.float64],
    *,
    n_boot: int = 2000,
    seed: int = _SEED,
) -> tuple[float, float]:
    """两组独立样本均值差的 bootstrap 95% CI。"""
    if on.size < 2 or off.size < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    diffs = np.empty(n_boot, dtype=np.float64)
    for index in range(n_boot):
        diffs[index] = float(
            rng.choice(on, on.size).mean() - rng.choice(off, off.size).mean()
        )
    return float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def _permutation_p(
    on: NDArray[np.float64],
    off: NDArray[np.float64],
    *,
    n_perm: int = _N_PERM,
    seed: int = _SEED,
) -> float:
    """两组均值差的双侧置换 p；不构造分布摘要，避免大样本内存开销。"""
    pooled = np.concatenate([on, off])
    observed = abs(float(on.mean() - off.mean()))
    n_on = int(on.size)
    rng = np.random.default_rng(seed + 1)
    hits = 0
    for _ in range(n_perm):
        permuted = rng.permutation(pooled)
        diff = abs(float(permuted[:n_on].mean()) - float(permuted[n_on:].mean()))
        if diff >= observed - 1e-12:
            hits += 1
    return (hits + 1) / (n_perm + 1)


def classify_arm(arm: ArmSummary) -> tuple[str, str]:
    """按预注册判据给出状态。"""
    if arm.net.n < _MIN_SAMPLES:
        return "INSUFFICIENT", f"n={arm.net.n} < {_MIN_SAMPLES}"
    if arm.net.mean <= 0.0:
        return "REJECTED", f"净均值 {arm.net.mean * 100:+.3f}% <= 0"
    conditions = [
        (arm.net.ci_low > 0.0, "CI 下界"),
        (arm.holdout_mean_net > 0.0, "holdout"),
        (arm.positive_symbols >= 5, "正品种>=5/8"),
    ]
    failed = [label for ok, label in conditions if not ok]
    if not failed:
        return "A", "全部预注册条件满足"
    return "B", "未满足：" + "、".join(failed)


def hypothesis_verdict(
    arms: Sequence[ArmSummary], effects: Sequence[EffectSummary]
) -> tuple[str, str]:
    """主假设 = f1 绝对值为 A 且过滤效应为正、CI 下界 > 0。"""
    primary = _arm(arms, "f1")
    tier, reason = classify_arm(primary)
    if tier != "A":
        return tier, f"f1 未达 A：{reason}"
    effect = next(item for item in effects if item.name == "filter (f1 - f0)")
    if effect.lift <= 0.0 or effect.ci_low <= 0.0:
        return "B", (
            f"f1 绝对值为 A，但过滤效应 {effect.lift * 100:+.3f}% "
            f"CI [{effect.ci_low * 100:+.3f}, {effect.ci_high * 100:+.3f}] 不为正"
        )
    return "A", "f1 为 A 且过滤效应显著为正"


def spec_hash(
    *,
    start: str,
    end: str,
    interval: str,
    symbols: Sequence[str],
    cost: CostModel,
    warmup_days: int,
) -> str:
    """冻结 spec 的可复现指纹。"""
    return spec_hash_of(
        {
            "kind": "alpha_breakout_no_overlap_2x2",
            "version": "2.0.0",
            "matching": "close-fill-v1",
            "strategy": {
                "id": "alpha_breakout_no_overlap",
                "params": {**_BASE_PARAMS, "legs": 3},
                "range": "pivot-to-pivot",
            },
            "exit": {
                "stop": "latest-opposite-confirmed-pivot",
                "reward_risk": _BASE_PARAMS["risk_reward"],
                "reverse_exit": False,
            },
            "arms": [
                {
                    "name": name,
                    "invert": invert,
                    "require_no_overlap": require_no_overlap,
                }
                for name, invert, require_no_overlap in _ARMS
            ],
            "symbols": list(symbols),
            "start": start,
            "end": end,
            "interval": interval,
            "warmup_days": warmup_days,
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
    warmup_days: int = WARMUP_DAYS,
    data_dir: Path = _DATA_DIR,
) -> Study:
    """加载品种，跑四个臂并汇总。"""
    start_dt = _parse_day(start)
    end_dt = _parse_day(end)
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    split_time = int(start_ts + 0.7 * (end_ts - start_ts))
    warmup = start_dt - timedelta(days=warmup_days)
    strategy = AlphaBreakoutNoOverlap()
    runs: dict[str, list[ArmRun]] = {name: [] for name, _, _ in _ARMS}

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
        counts: list[str] = []
        for name, invert, require_no_overlap in _ARMS:
            run = run_arm(
                strategy,
                frame,
                symbol,
                invert=invert,
                require_no_overlap=require_no_overlap,
                cost=cost,
                start_ts=start_ts,
                end_ts=end_ts,
            )
            runs[name].append(run)
            counts.append(f"{name}={len(run.trades)}")
        print(f"{symbol:<10} bars={len(frame):>7} " + " ".join(counts))

    summaries = tuple(
        summarize_arm(
            name,
            invert=invert,
            require_no_overlap=require_no_overlap,
            runs=runs[name],
            split_time=split_time,
        )
        for name, invert, require_no_overlap in _ARMS
    )
    trades_by_arm = {
        name: tuple(trade for run in runs[name] for trade in run.trades)
        for name, _, _ in _ARMS
    }
    effects = (
        arm_effect(
            "filter (f1 - f0)",
            trades_by_arm["f1"],
            trades_by_arm["f0"],
        ),
        arm_effect(
            "mirror filter (i1 - i0)",
            trades_by_arm["i1"],
            trades_by_arm["i0"],
        ),
    )
    status = {
        arm.name: f"{tier}：{reason}"
        for arm in summaries
        for tier, reason in [classify_arm(arm)]
    }
    verdict, verdict_reason = hypothesis_verdict(summaries, effects)
    return Study(
        spec_hash=spec_hash(
            start=start,
            end=end,
            interval=interval,
            symbols=symbols,
            cost=cost,
            warmup_days=warmup_days,
        ),
        start=start,
        end=end,
        interval=interval,
        warmup_days=warmup_days,
        symbols=tuple(symbols),
        fee=cost.fee,
        slippage=cost.slippage,
        arms=summaries,
        effects=effects,
        status=status,
        verdict=verdict,
        verdict_reason=verdict_reason,
    )


def render_markdown(study: Study) -> str:
    """渲染 2×2 诊断报告。"""
    round_trip = 2.0 * (study.fee + study.slippage)
    f1 = _arm(study.arms, "f1")
    f0 = _arm(study.arms, "f0")
    i1 = _arm(study.arms, "i1")
    filter_effect = next(
        item for item in study.effects if item.name == "filter (f1 - f0)"
    )
    pass_share = (f1.entries / f0.entries) if f0.entries else 0.0
    gross_f1 = f1.net.mean + round_trip
    cost_multiple = (round_trip / gross_f1) if gross_f1 > 0.0 else float("inf")

    lines = [
        "# AlphaTrend 突破翻转 × 三线无重叠：2×2 诊断",
        "",
        f"- 规则指纹：`{study.spec_hash}`",
        (f"- 窗口：{study.start} → {study.end}（{study.interval}，预热 "
         f"{study.warmup_days} 天）"),
        f"- 品种：{', '.join(study.symbols)}",
        (f"- 成本：往返 {round_trip * 100:.2f}%；折点极值止损 + "
         f"{_BASE_PARAMS['risk_reward']:g}R 止盈，主口径为净百分比；"
         "CI 按入场日聚类 bootstrap"),
        "",
        "## 四臂",
        "",
        ("| 臂 | 方向 | 过滤 | n | 入场信号 | 胜率 | 均值 | 中位 | "
         "95% CI（按日） | 总净 | 中位持仓 | 正品种 | holdout | 状态 |"),
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for arm in study.arms:
        lines.append(
            f"| {arm.name} | {'反向' if arm.invert else '正向'} | "
            f"{arm.require_no_overlap} | {arm.net.n} | {arm.entries} | "
            f"{arm.net.win_rate:.1%} | {arm.net.mean:+.3%} | "
            f"{arm.net.median:+.3%} | "
            f"[{arm.net.ci_low:+.3%}, {arm.net.ci_high:+.3%}] | "
            f"{arm.net.total:+.1%} | {arm.median_bars:.0f} | "
            f"{arm.positive_symbols}/{len(arm.symbols)} | "
            f"{arm.holdout_mean_net:+.3%} | {study.status[arm.name]} |"
        )

    lines += [
        "",
        "## 出场构成",
        "",
        "| 臂 | 止损 | 止盈 | 反手 | 信号 | 超时 | 帧末持仓 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in study.arms:
        lines.append(
            f"| {arm.name} | {arm.exit_stop} | {arm.exit_target} | "
            f"{arm.exit_reverse} | {arm.exit_signal} | {arm.exit_timeout} | "
            f"{arm.open_entries} |"
        )

    lines += [
        "",
        "## 过滤器效应",
        "",
        "| 效应 | n_on | n_off | mean_on | mean_off | lift | 95% CI | p | 充分 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for effect in study.effects:
        lines.append(
            f"| {effect.name} | {effect.n_on} | {effect.n_off} | "
            f"{effect.mean_on:+.3%} | {effect.mean_off:+.3%} | {effect.lift:+.3%} | "
            f"[{effect.ci_low:+.3%}, {effect.ci_high:+.3%}] | "
            f"{effect.p_value:.4f} | {'是' if effect.sufficient else '否'} |"
        )

    f1_by_symbol = {row.symbol: row for row in f1.symbols}
    f0_by_symbol = {row.symbol: row for row in f0.symbols}
    symbols = sorted(set(f1_by_symbol) | set(f0_by_symbol))
    lines += [
        "",
        "## 逐品种（f1 vs f0）",
        "",
        "| 品种 | f1 n | f1 均值 | f1 胜率 | f0 n | f0 均值 | f0 胜率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for symbol in symbols:
        one_text = _symbol_cells(f1_by_symbol.get(symbol))
        zero_text = _symbol_cells(f0_by_symbol.get(symbol))
        lines.append(f"| {symbol} | {one_text} | {zero_text} |")

    if f0.net.n:
        pass_text = (
            f"- 过滤器只放行 **{f1.entries} / {f0.entries} = {pass_share:.1%}** "
            f"的确认信号；f1 的 {f1.net.n} 笔已平仓成交是 f0 的 "
            f"{f1.net.n / f0.net.n:.1%}。"
        )
    else:
        pass_text = "- f0 没有成交，无法计算放行比例。"

    if gross_f1 > 0.0:
        gross_text = (
            f"- f1 的零成本毛均值约 **{gross_f1:+.3%}/笔**；"
            f"往返成本是它的 **{cost_multiple:.2f} 倍**。"
        )
    else:
        gross_text = (
            f"- f1 的零成本毛均值约 **{gross_f1:+.3%}/笔**，扣成本前已经为负。"
        )

    lines += [
        "",
        "## 读法",
        "",
        pass_text,
        (f"- f1 净均值 **{f1.net.mean:+.3%}**（CI "
         f"[{f1.net.ci_low:+.3%}, {f1.net.ci_high:+.3%}]），"
         f"f0 净均值 **{f0.net.mean:+.3%}**；过滤效应 "
         f"**{filter_effect.lift:+.3%}**（CI "
         f"[{filter_effect.ci_low:+.3%}, {filter_effect.ci_high:+.3%}]，"
         f"p={filter_effect.p_value:.4f}）。"),
        (f"- 主假设判定：**{study.verdict}** — {study.verdict_reason}。"),
        gross_text,
        (f"- i1 净均值 **{i1.net.mean:+.3%}**。它是同一入场时点的镜像："
         "f1 毛收益取反后再扣同样的往返成本，因此 i1 为正只表示"
         "“反着做这批强趋势确认”为正，不是过滤器发现了顺势头 edge；"
         "不能拿 i1 救 f1 的主假设。"),
        "",
        "> 1m 零成本诊断与 1h/14bp 主检验必须分开读；1m 的正毛均值不等于可交易。",
        "",
        "## 复现",
        "",
        "```bash",
        "uv run python -m chart_pattern_recognition.evaluation.alpha_breakout_no_overlap_report",
        "```",
        "",
        ("确认窗口：`--start 2021-01-01 --end 2024-11-01 "
         "--output-name ALPHA_BREAKOUT_NO_OVERLAP_V2_2021_2024`。"),
        "",
        ("1m 零成本：`--interval 1m --start 2026-05-18 --end 2026-11-18 "
         "--fee 0 --slippage 0 --warmup-days 0 --data-dir .data/klines-halfyear "
         "--output-name ALPHA_BREAKOUT_NO_OVERLAP_V2_1M`。"),
        "",
    ]
    return "\n".join(lines)


def _symbol_cells(row: SymbolNet | None) -> str:
    """逐品种表格的三列；缺行时用破折号。"""
    if row is None:
        return "— | — | —"
    return f"{row.n} | {row.mean_net * 100:+.3f}% | {row.win_rate:.1%}"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AlphaTrend 突破翻转 × 三线无重叠诊断")
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--interval", default=INTERVAL)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--fee", type=float, default=COST.fee)
    parser.add_argument("--slippage", type=float, default=COST.slippage)
    parser.add_argument("--warmup-days", type=int, default=WARMUP_DAYS)
    parser.add_argument("--output-name", default=_OUTPUT_NAME)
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
        warmup_days=args.warmup_days,
        data_dir=args.data_dir,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(study)
    payload = {
        "spec_hash": study.spec_hash,
        "start": study.start,
        "end": study.end,
        "interval": study.interval,
        "warmup_days": study.warmup_days,
        "symbols": list(study.symbols),
        "cost": {"fee": study.fee, "slippage": study.slippage},
        "arms": [asdict(arm) for arm in study.arms],
        "effects": [asdict(effect) for effect in study.effects],
        "status": dict(study.status),
        "verdict": study.verdict,
        "verdict_reason": study.verdict_reason,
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


def _arm(arms: Sequence[ArmSummary], name: str) -> ArmSummary:
    return next(item for item in arms if item.name == name)


def _parse_day(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


if __name__ == "__main__":
    main()
