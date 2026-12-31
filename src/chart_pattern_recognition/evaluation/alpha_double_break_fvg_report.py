"""AlphaTrend 二次跌破 × 4h FVG 的 2×2 预注册回测。

四个臂只改两个开关：

- `fvg_off_3r`：V3 原样（15m 二次跌破 + 段极值止损 + 3R）；
- `fvg_on_3r`：只保留落在同向 4h FVG 内的入场；
- `fvg_off_none`：关 FVG、去掉固定止盈；
- `fvg_on_none`：开 FVG、去掉固定止盈。

数据：8 个 spot majors，5m 缓存重采样为 15m；4h 缓存做 FVG 与 ATR warmup。
产物：`.data/trade-review/ALPHA_DOUBLE_BREAK_FVG.md/.json`。

口径见 `.memory/18-preregistration-alpha-double-break-fvg.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.evidence import spec_hash_of
from ..research.stats import StatsConfig, compare, summarize
from ..strategy.builtins.alpha_double_break_fvg import AlphaDoubleBreakFvg
from ..strategy.contracts import CostModel, ExitKind, StrategyTrade
from ..strategy.data import load_corpus
from ..strategy.engine import run_backtest
from ..strategy.registry import resolve_params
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
START = "2025-01-01"
END = "2026-11-01"
WARMUP_DAYS = 150
COST = CostModel(fee=0.0005, slippage=0.0002)
STATS = StatsConfig(block_size=1, n_boot=4000, n_perm=4000, seed=7, min_samples=30)
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_ARMS: tuple[tuple[str, int, float], ...] = (
    ("fvg_off_3r", 0, 3.0),
    ("fvg_on_3r", 1, 3.0),
    ("fvg_off_none", 0, 0.0),
    ("fvg_on_none", 1, 0.0),
)
_BASE_PARAMS: dict[str, float] = {
    "atr_period": 8.0,
    "atr_multiple": 1.0,
    "htf_minutes": 240.0,
    "min_gap_atr": 0.25,
    "max_age_bars": 100.0,
}


@dataclass(frozen=True, slots=True)
class SymbolSummary:
    """单品种净 R 摘要。"""

    symbol: str
    n: int
    mean_r: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ArmSummary:
    """一个实验臂的完整摘要。"""

    name: str
    fvg_enabled: int
    target_rr: float
    n: int
    target_rate: float
    stop_rate: float
    reverse_rate: float
    win_rate: float
    mean_r: float
    median_r: float
    ci_low: float
    ci_high: float
    total_r: float
    mean_net: float
    cost_r_median: float
    risk_pct_median: float
    avg_bars: float
    median_bars: float
    n_long: int
    n_short: int
    mean_r_long: float
    mean_r_short: float
    positive_symbols: int
    symbols: tuple[SymbolSummary, ...]
    train_n: int
    train_mean_r: float
    holdout_n: int
    holdout_mean_r: float
    overlap_share: float


@dataclass(frozen=True, slots=True)
class EffectSummary:
    """同一止盈口径下 FVG 开 vs 关的差值。"""

    exit_name: str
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
    """一次 2×2 的全部结果。"""

    spec_hash: str
    start: str
    end: str
    symbols: tuple[str, ...]
    arms: tuple[ArmSummary, ...]
    effects: tuple[EffectSummary, ...]
    status: Mapping[str, str]


def resample_5m_to_15m(frame: DataFrame) -> DataFrame:
    """把 5m OHLCV 聚合为完整 15m 根（只保留 3 根 5m 齐全的桶）。"""
    if frame.empty:
        return frame.loc[:, ["time", "open", "high", "low", "close", "volume"]].copy()
    work = frame.copy()
    work["dt"] = pd.to_datetime(work["time"], unit="s", utc=True)
    work = work.set_index("dt").sort_index()
    counts = work.resample("15min").size()
    agg = work.resample("15min").agg(
        {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }
    )
    agg = agg.loc[counts == 3].dropna()
    agg = agg.reset_index()
    epoch = pd.Timestamp("1970-01-01", tz="UTC")
    agg["time"] = ((agg["dt"] - epoch).dt.total_seconds()).astype("int64")
    return agg.loc[:, ["time", "open", "high", "low", "close", "volume"]].reset_index(
        drop=True
    )


def load_15m(
    symbol: str, start: datetime, end: datetime, *, data_dir: Path = _DATA_DIR
) -> DataFrame:
    """读 5m 缓存并重采样为 15m；不触网。"""
    frame = load_corpus(
        Instrument(Market.SPOT, symbol), "5m", start=start, end=end, data_dir=data_dir
    )
    return resample_5m_to_15m(frame)


def load_4h(
    symbol: str, start: datetime, end: datetime, *, data_dir: Path = _DATA_DIR
) -> DataFrame:
    """读 4h 缓存，含 `WARMUP_DAYS` 天预热。"""
    warmup = start - timedelta(days=WARMUP_DAYS)
    return load_corpus(
        Instrument(Market.SPOT, symbol), "4h", start=warmup, end=end, data_dir=data_dir
    )


def run_arm(
    strategy: AlphaDoubleBreakFvg,
    frame: DataFrame,
    htf: DataFrame,
    symbol: str,
    *,
    fvg_enabled: int,
    target_rr: float,
) -> tuple[StrategyTrade, ...]:
    """跑一个臂；信号与撮合都走现有引擎。"""
    params = resolve_params(
        strategy,
        {
            **_BASE_PARAMS,
            "fvg_enabled": float(fvg_enabled),
            "target_rr": float(target_rr),
        },
    )
    signals = strategy.signals(frame, params, htf=htf)
    return run_backtest(
        frame, signals, Instrument(Market.SPOT, symbol), cost=COST
    ).trades


def summarize_arm(
    name: str,
    *,
    fvg_enabled: int,
    target_rr: float,
    trades: Sequence[StrategyTrade],
    split_time: int,
) -> ArmSummary:
    """把一个臂的成交汇总成预注册要求的字段。"""
    stats = summarize_trades(trades, cost=COST)
    r_values = [trade.r_net for trade in trades if trade.r_net is not None]
    dist = summarize(r_values, STATS) if r_values else None
    n = len(trades)
    costs = [
        trade.entry_price * COST.round_trip / trade.risk
        for trade in trades
        if trade.risk is not None and trade.risk > 0.0
    ]
    risks = [
        trade.risk / trade.entry_price
        for trade in trades
        if trade.risk is not None and trade.risk > 0.0
    ]
    by_symbol: dict[str, list[float]] = {}
    for trade in trades:
        if trade.r_net is not None:
            by_symbol.setdefault(trade.symbol, []).append(trade.r_net)
    symbol_rows = tuple(
        SymbolSummary(
            symbol=symbol,
            n=len(values),
            mean_r=float(np.mean(values)),
            win_rate=float(np.count_nonzero(np.asarray(values) > 0.0) / len(values)),
        )
        for symbol, values in sorted(by_symbol.items())
    )
    positive_symbols = sum(1 for row in symbol_rows if row.mean_r > 0.0)
    long_r = [trade.r_net for trade in trades if trade.direction > 0 and trade.r_net is not None]
    short_r = [trade.r_net for trade in trades if trade.direction < 0 and trade.r_net is not None]
    train_r = [
        trade.r_net
        for trade in trades
        if trade.entry_time < split_time and trade.r_net is not None
    ]
    holdout_r = [
        trade.r_net
        for trade in trades
        if trade.entry_time >= split_time and trade.r_net is not None
    ]
    ordered = sorted(trades, key=lambda trade: trade.entry_time)
    max_exit = -1
    overlaps = 0
    for trade in ordered:
        if trade.entry_time < max_exit:
            overlaps += 1
        max_exit = max(max_exit, trade.exit_time)

    return ArmSummary(
        name=name,
        fvg_enabled=fvg_enabled,
        target_rr=target_rr,
        n=n,
        target_rate=(stats.n_target / n) if n else 0.0,
        stop_rate=(stats.n_stop / n) if n else 0.0,
        reverse_rate=(
            sum(1 for trade in trades if trade.exit_kind is ExitKind.REVERSE) / n
            if n
            else 0.0
        ),
        win_rate=stats.win_rate,
        mean_r=float(dist.mean) if dist is not None else 0.0,
        median_r=float(dist.median) if dist is not None else 0.0,
        ci_low=float(dist.ci_low) if dist is not None else 0.0,
        ci_high=float(dist.ci_high) if dist is not None else 0.0,
        total_r=float(sum(r_values)),
        mean_net=stats.mean_net,
        cost_r_median=float(np.median(costs)) if costs else 0.0,
        risk_pct_median=float(np.median(risks)) if risks else 0.0,
        avg_bars=stats.avg_bars,
        median_bars=float(np.median([trade.bars for trade in trades])) if trades else 0.0,
        n_long=stats.n_long,
        n_short=stats.n_short,
        mean_r_long=float(np.mean(long_r)) if long_r else 0.0,
        mean_r_short=float(np.mean(short_r)) if short_r else 0.0,
        positive_symbols=positive_symbols,
        symbols=symbol_rows,
        train_n=len(train_r),
        train_mean_r=float(np.mean(train_r)) if train_r else 0.0,
        holdout_n=len(holdout_r),
        holdout_mean_r=float(np.mean(holdout_r)) if holdout_r else 0.0,
        overlap_share=(overlaps / n) if n else 0.0,
    )


def fvg_effect(
    exit_name: str,
    on_trades: Sequence[StrategyTrade],
    off_trades: Sequence[StrategyTrade],
) -> EffectSummary:
    """同一止盈口径下 `fvg_on − fvg_off` 的均值差、独立 bootstrap CI 与置换 p。"""
    on_r = [trade.r_net for trade in on_trades if trade.r_net is not None]
    off_r = [trade.r_net for trade in off_trades if trade.r_net is not None]
    if len(on_r) < 2 or len(off_r) < 2:
        return EffectSummary(
            exit_name=exit_name,
            n_on=len(on_r),
            n_off=len(off_r),
            mean_on=float(np.mean(on_r)) if on_r else 0.0,
            mean_off=float(np.mean(off_r)) if off_r else 0.0,
            lift=0.0,
            ci_low=float("nan"),
            ci_high=float("nan"),
            p_value=1.0,
            p_adjusted=1.0,
            sufficient=False,
        )
    report = compare(on_r, off_r, STATS)
    ci_low, ci_high = _bootstrap_diff(on_r, off_r)
    return EffectSummary(
        exit_name=exit_name,
        n_on=len(on_r),
        n_off=len(off_r),
        mean_on=report.pattern.mean,
        mean_off=report.baseline.mean,
        lift=report.lift,
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=report.p_value,
        p_adjusted=report.p_value,
        sufficient=report.sufficient,
    )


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
        diffs[index] = float(rng.choice(a, a.size).mean() - rng.choice(b, b.size).mean())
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


def classify_arm(
    arm: ArmSummary, effect: EffectSummary | None
) -> tuple[str, str]:
    """按预注册判据给出状态；基线臂不要求 FVG 效应。"""
    if arm.n < 100:
        return "INSUFFICIENT", f"n={arm.n} < 100"
    if arm.mean_r <= 0.0:
        return "REJECTED", f"净 R 均值 {arm.mean_r:+.3f} <= 0"
    if effect is not None and (effect.lift <= 0.0 or not np.isfinite(effect.ci_low)):
        return "REJECTED", f"FVG 效应 {effect.lift:+.3f} 不为正"
    conditions = [
        (arm.ci_low > 0.0, "CI 下界"),
        (arm.holdout_mean_r > 0.0, "holdout"),
        (arm.positive_symbols >= 5, "正品种>=5/8"),
    ]
    if arm.target_rr > 0.0:
        conditions.append((arm.target_rate > 0.25, "3R 止盈率>25%"))
    if effect is not None:
        conditions.append((effect.ci_low > 0.0, "FVG 效应 CI 下界"))
    failed = [name for ok, name in conditions if not ok]
    if not failed:
        return "A", "全部预注册条件满足"
    return "B", "未满足：" + "、".join(failed)


def spec_hash(
    *,
    start: str,
    end: str,
    symbols: Sequence[str],
) -> str:
    """冻结 spec 的可复现指纹。"""
    return spec_hash_of(
        {
            "kind": "alpha_double_break_fvg_2x2",
            "version": "1.0.0",
            "strategy": {
                "id": "alpha_double_break_fvg",
                "base": "alpha_double_break_v3",
                "params": _BASE_PARAMS,
            },
            "arms": [
                {"name": name, "fvg_enabled": fvg, "target_rr": target}
                for name, fvg, target in _ARMS
            ],
            "symbols": list(symbols),
            "start": start,
            "end": end,
            "cost": {"fee": COST.fee, "slippage": COST.slippage},
        }
    )


def run_study(
    *,
    start: str = START,
    end: str = END,
    symbols: Sequence[str] = SYMBOLS,
    data_dir: Path = _DATA_DIR,
) -> Study:
    """加载 8 个品种，跑四个臂并汇总。"""
    start_dt = _parse_day(start)
    end_dt = _parse_day(end)
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    split_time = int(start_ts + 0.7 * (end_ts - start_ts))
    strategy = AlphaDoubleBreakFvg()
    trades_by_arm: dict[str, list[StrategyTrade]] = {name: [] for name, _, _ in _ARMS}

    for symbol in symbols:
        frame = load_15m(symbol, start_dt, end_dt, data_dir=data_dir)
        htf = load_4h(symbol, start_dt, end_dt, data_dir=data_dir)
        if len(frame) < 100 or len(htf) < 120:
            print(
                f"{symbol:<10} 跳过：15m={len(frame)} 4h={len(htf)}（需要 15m>=100, 4h>=120）"
            )
            continue
        counts: list[str] = []
        for name, fvg_enabled, target_rr in _ARMS:
            trades = run_arm(
                strategy,
                frame,
                htf,
                symbol,
                fvg_enabled=fvg_enabled,
                target_rr=target_rr,
            )
            trades_by_arm[name].extend(trades)
            counts.append(f"{name}={len(trades)}")
        print(f"{symbol:<10} 15m={len(frame):>6} 4h={len(htf):>5} " + " ".join(counts))

    summaries = tuple(
        summarize_arm(
            name,
            fvg_enabled=fvg_enabled,
            target_rr=target_rr,
            trades=trades_by_arm[name],
            split_time=split_time,
        )
        for name, fvg_enabled, target_rr in _ARMS
    )
    effects = (
        fvg_effect("3r", trades_by_arm["fvg_on_3r"], trades_by_arm["fvg_off_3r"]),
        fvg_effect(
            "none", trades_by_arm["fvg_on_none"], trades_by_arm["fvg_off_none"]
        ),
    )
    adjusted = _bh_adjust([effect.p_value for effect in effects], m=4)
    effects = tuple(
        replace(effect, p_adjusted=p_value)
        for effect, p_value in zip(effects, adjusted, strict=True)
    )
    effect_by_exit = {effect.exit_name: effect for effect in effects}
    status: dict[str, str] = {}
    for arm in summaries:
        exit_name = "3r" if arm.target_rr > 0.0 else "none"
        effect = effect_by_exit[exit_name] if arm.fvg_enabled else None
        tier, reason = classify_arm(arm, effect)
        status[arm.name] = f"{tier}：{reason}"
    return Study(
        spec_hash=spec_hash(start=start, end=end, symbols=symbols),
        start=start,
        end=end,
        symbols=tuple(symbols),
        arms=summaries,
        effects=effects,
        status=status,
    )


def render_markdown(study: Study) -> str:
    """渲染预注册报告。"""
    lines = [
        "# AlphaTrend 二次跌破 × 4h FVG：2×2 预注册回测",
        "",
        f"- 规则指纹：`{study.spec_hash}`",
        f"- 窗口：{study.start} → {study.end}",
        f"- 品种：{', '.join(study.symbols)}",
        f"- 成本：往返 {COST.round_trip * 100:.2f}%",
        "- 数据：5m 缓存重采样 15m；4h 缓存做 FVG/ATR，预热 150 天",
        "",
        "## 总表",
        "",
        "| 臂 | FVG | 止盈 | n | 止盈率 | 止损率 | 反向率 | 胜率 | 净R均值 | 95% CI | 中位R | 总R | risk% | cost/R | 持仓中位 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in study.arms:
        lines.append(
            f"| `{arm.name}` | {arm.fvg_enabled} | "
            f"{'3R' if arm.target_rr > 0 else '无'} | {arm.n} | "
            f"{arm.target_rate:.1%} | {arm.stop_rate:.1%} | {arm.reverse_rate:.1%} | "
            f"{arm.win_rate:.1%} | {arm.mean_r:+.3f} | "
            f"[{arm.ci_low:+.3f}, {arm.ci_high:+.3f}] | {arm.median_r:+.3f} | "
            f"{arm.total_r:+.1f} | {arm.risk_pct_median * 100:.2f}% | "
            f"{arm.cost_r_median:.3f} | {arm.median_bars:.0f} |"
        )
    lines += [
        "",
        "## 分方向与时间",
        "",
        "| 臂 | 多 n / 均值 | 空 n / 均值 | train n / 均值 | holdout n / 均值 | 正品种 | 重叠 |",
        "| --- | --- | --- | --- | --- | ---: | ---: |",
    ]
    for arm in study.arms:
        lines.append(
            f"| `{arm.name}` | {arm.n_long} / {arm.mean_r_long:+.3f} | "
            f"{arm.n_short} / {arm.mean_r_short:+.3f} | "
            f"{arm.train_n} / {arm.train_mean_r:+.3f} | "
            f"{arm.holdout_n} / {arm.holdout_mean_r:+.3f} | "
            f"{arm.positive_symbols}/{len(study.symbols)} | {arm.overlap_share:.1%} |"
        )
    lines += [
        "",
        "## 分品种（净 R 均值 / n）",
        "",
        "| 臂 | " + " | ".join(study.symbols) + " |",
        "| --- | " + " | ".join("---:" for _ in study.symbols) + " |",
    ]
    for arm in study.arms:
        cells = {row.symbol: f"{row.mean_r:+.3f} / {row.n}" for row in arm.symbols}
        lines.append(
            f"| `{arm.name}` | "
            + " | ".join(cells.get(symbol, "—") for symbol in study.symbols)
            + " |"
        )
    lines += [
        "",
        "## FVG 效应（同一止盈口径，on − off）",
        "",
        "| 止盈 | n_on | n_off | on 均值 | off 均值 | lift | 95% CI | p | p_adj | 样本足够 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    for effect in study.effects:
        lines.append(
            f"| {effect.exit_name} | {effect.n_on} | {effect.n_off} | "
            f"{effect.mean_on:+.3f} | {effect.mean_off:+.3f} | {effect.lift:+.3f} | "
            f"[{effect.ci_low:+.3f}, {effect.ci_high:+.3f}] | "
            f"{effect.p_value:.3f} | {effect.p_adjusted:.3f} | "
            f"{'是' if effect.sufficient else '否'} |"
        )
    lines += ["", "## 状态", ""]
    for name, text in study.status.items():
        lines.append(f"- `{name}`：{text}")
    lines += [
        "",
        "## 读法",
        "",
        "- 3R 盈亏平衡（不含成本）25%；含 14bp 成本约 27–29%，止盈率低于该线时净 R 为负是算术结果。",
        "- FVG 效应是嵌套子集比较，不是独立样本；`p` 只作参考，不能替代绝对净期望。",
        "- 首轮只写诊断，不写 evidence/台账；不根据结果调 FVG 定义或二次跌破规则。",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AlphaTrend 二次跌破 × 4h FVG 回测")
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    symbols = tuple(part.strip() for part in args.symbols.split(",") if part.strip())
    study = run_study(
        start=args.start,
        end=args.end,
        symbols=symbols,
        data_dir=args.data_dir,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(study)
    payload = {
        "spec_hash": study.spec_hash,
        "start": study.start,
        "end": study.end,
        "symbols": list(study.symbols),
        "cost": {"fee": COST.fee, "slippage": COST.slippage},
        "arms": [asdict(arm) for arm in study.arms],
        "effects": [asdict(effect) for effect in study.effects],
        "status": dict(study.status),
    }
    md_path = args.output_dir / "ALPHA_DOUBLE_BREAK_FVG.md"
    json_path = args.output_dir / "ALPHA_DOUBLE_BREAK_FVG.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(markdown)
    print(f"written: {md_path}")
    print(f"written: {json_path}")


def _parse_day(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


if __name__ == "__main__":
    main()
