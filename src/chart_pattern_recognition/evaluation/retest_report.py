"""回抽守住 level 的入场检验：配对、符号翻转、时间块 bootstrap、双结论。

预注册：`.memory/37-preregistration-retest-entry.md`（`retest-entry-v1`，
指纹 `b2cd69b0526006f5`）。本模块只执行预注册口径，不提供调参入口。

核心口径：
- 基线事件 = `structure_breakout.detect_structure_breaks` 的全部 level 破位；
- 回抽守住 = 影线触碰被破 level、收盘仍在破位方向（`analysis/retest.py`）；
- 主配对 = 同一事件上 `R_break(H)` 与 `R_retest(H − lag)`，同出场时点；
- 推断 = 分层符号翻转（5000）+ 时间块 bootstrap（2000）；
- 结论 = 入场改善与可交易性两套三态，分别判定。

产物：`.data/trade-review/RETEST_ENTRY.md` / `.json`。
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path
from zlib import crc32

import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierSpec, simulate_barrier_arrays
from ..analysis.retest import detect_retests
from ..analysis.structure_breakout import detect_structure_breaks
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from .corpus import spot_path
from .excess_r import Frame, Plan, bar_seconds, controls, horizon_bars
from .msf_break_report import Criterion
from .structure_breakout_report import excess, summarize

__all__ = [
    "BootResult",
    "ImprovementState",
    "ImprovementVerdict",
    "IntervalRow",
    "Pair",
    "PermResult",
    "Report",
    "Scan",
    "SeriesRow",
    "TradabilityState",
    "TradabilityVerdict",
    "block_bootstrap",
    "block_index",
    "build_scan",
    "evaluate",
    "main",
    "make_improvement_verdict",
    "make_tradability_verdict",
    "render_markdown",
    "same_exit_horizon",
    "sign_flip",
    "simulate_net_r",
]

SPEC_FINGERPRINT = "b2cd69b0526006f5"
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
_WINDOWS = {"1h": 20, "4h": 10}
_STOP_ATR = 1.0
_TARGET_ATR = 2.0
_FEE = 0.0005
_SLIPPAGE = 0.0002
_N_PERM = 5000
_N_BOOT = 2000
_SEED_PERM = 20261207
_SEED_BOOT = 20261208
_SEED_RANDOM = 20261209
_SESOI = 0.10
_MIN_PAIRS = 500
_MIN_FILL_RATE = 0.35
_MIN_SYMBOL_PAIRS = 20
_MIN_POSITIVE_SYMBOLS = 6
_CONTROL_RATIO = 5
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "RETEST_ENTRY"


class ImprovementState(StrEnum):
    """入场改善的三态。"""

    SUPPORTED = "supported"
    NO_IMPROVEMENT = "no_improvement"
    INCONCLUSIVE = "inconclusive"


class TradabilityState(StrEnum):
    """可交易性的三态。"""

    SUPPORTED = "supported"
    NO_EDGE = "no_edge"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Pair:
    """同一破位事件上的破位入场与回抽入场配对。"""

    interval: str
    symbol: str
    year: int
    direction: int
    kind: StructureEventKind
    break_bucket: str
    fill_index: int
    time: int
    lag: int
    entry_diff_atr: float | None
    r_break: float
    r_retest: float
    r_same_exit: float

    @property
    def d_se(self) -> float:
        """同出场时点的配对差。"""
        return self.r_same_exit - self.r_break

    @property
    def d_rule(self) -> float:
        """两条实际规则的配对差（含晚出场）。"""
        return self.r_retest - self.r_break

    @property
    def stratum(self) -> tuple[str, str, int, int, str]:
        """符号翻转检验的分层键。"""
        return (
            self.interval,
            self.symbol,
            self.year,
            self.direction,
            self.kind.value,
        )


@dataclass(frozen=True, slots=True)
class Scan:
    """一个品种 × 周期的扫描结果。"""

    interval: str
    symbol: str
    n_events: int
    n_fills: int
    pairs: tuple[Pair, ...]
    break_values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class PermResult:
    """分层符号翻转结果。"""

    mean: float
    p_value: float
    n_perm: int
    n: int


@dataclass(frozen=True, slots=True)
class BootResult:
    """时间块 bootstrap 结果。"""

    mean: float
    p_value: float
    low: float
    high: float
    n_boot: int


@dataclass(frozen=True, slots=True)
class ImprovementVerdict:
    """入场改善结论。"""

    state: ImprovementState
    checks: tuple[Criterion, ...]
    note: str


@dataclass(frozen=True, slots=True)
class TradabilityVerdict:
    """可交易性结论。"""

    state: TradabilityState
    checks: tuple[Criterion, ...]
    note: str


@dataclass(frozen=True, slots=True)
class IntervalRow:
    """分周期描述行。"""

    interval: str
    n_events: int
    n_fills: int
    n_pairs: int
    fill_rate: float
    mean_d_se: float
    mean_d_rule: float
    mean_r_break: float
    mean_r_retest: float


@dataclass(frozen=True, slots=True)
class SeriesRow:
    """分类型 / 分品种 / 分年描述行。"""

    dimension: str
    bucket: str
    n: int
    mean_d_se: float
    mean_d_rule: float
    mean_r_break: float
    mean_r_retest: float


@dataclass(frozen=True, slots=True)
class Report:
    """完整产物。"""

    n_events: int
    n_fills: int
    fill_rate: float
    n_pairs: int
    mean_d_se: float
    d_se_low: float
    d_se_high: float
    perm_p: float
    boot_p: float
    mean_d_rule: float
    mean_r_break: float
    mean_r_retest: float
    r_retest_low: float
    r_retest_high: float
    r_retest_boot_p: float
    random_mean: float
    excess_random: float
    excess_low: float
    excess_high: float
    interval_rows: tuple[IntervalRow, ...]
    kind_rows: tuple[SeriesRow, ...]
    symbol_rows: tuple[SeriesRow, ...]
    year_rows: tuple[SeriesRow, ...]
    improvement: ImprovementVerdict
    tradability: TradabilityVerdict
    median_lag: float
    mean_entry_diff_atr: float
    better_entry_share: float
    per_event_yield_retest: float
    per_event_yield_break: float
    generated_at: str


def same_exit_horizon(interval: str, lag: int) -> int:
    """回抽组为对齐出场时点应持有的根数：H − lag。"""
    horizon = horizon_bars(interval) - lag
    if horizon < 1:
        raise ValueError("lag 必须小于时间屏障")
    return horizon


def block_index(interval: str, time: int) -> int:
    """时间块序号：1h 200 根、4h 60 根。"""
    size = horizon_bars(interval) * bar_seconds(interval)
    return time // size


def simulate_net_r(
    frame: Frame,
    index: int,
    direction: int,
    horizon: int,
) -> float | None:
    """1 ATR 止损 / 2 ATR 目标 / 指定时间屏障的净 R。"""
    size = frame.close.shape[0]
    if not 0 <= index < size - 1 or horizon < 1:
        return None
    atr_value = float(frame.atr[index])
    if not (isfinite(atr_value) and atr_value > 0.0):
        return None
    entry = float(frame.close[index])
    risk = _STOP_ATR * atr_value
    result = simulate_barrier_arrays(
        frame.high,
        frame.low,
        frame.close,
        trigger_index=index,
        direction=direction,
        entry=entry,
        stop=entry - direction * risk,
        target=entry + direction * _TARGET_ATR * atr_value,
        spec=BarrierSpec(
            max_hold_bars=horizon,
            fee=_FEE,
            slippage=_SLIPPAGE,
        ),
    )
    return result.r_net


def sign_flip(
    pairs: Sequence[Pair],
    *,
    n_perm: int = _N_PERM,
    seed: int = _SEED_PERM,
) -> PermResult:
    """层内随机翻转 d_se 符号，返回均值与单侧 p。"""
    if not pairs:
        return PermResult(0.0, 1.0, n_perm, 0)
    groups: dict[tuple[str, str, int, int, str], list[float]] = defaultdict(
        list
    )
    for pair in pairs:
        groups[pair.stratum].append(pair.d_se)
    observed = float(np.mean([pair.d_se for pair in pairs]))
    rng = np.random.default_rng(seed)
    draws = np.empty(n_perm, dtype=np.float64)
    total_n = len(pairs)
    for repeat in range(n_perm):
        total = 0.0
        for values in groups.values():
            array = np.asarray(values, dtype=np.float64)
            signs = rng.integers(0, 2, size=array.size) * 2 - 1
            total += float(np.dot(signs, array))
        draws[repeat] = total / total_n
    hits = int(np.count_nonzero(draws >= observed - 1e-12))
    return PermResult(
        mean=observed,
        p_value=(1 + hits) / (1 + n_perm),
        n_perm=n_perm,
        n=total_n,
    )


def block_bootstrap(
    pairs: Sequence[Pair],
    pick: Callable[[Pair], float],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED_BOOT,
) -> BootResult:
    """按时间块重采样，返回均值、单侧 p 与 95% CI。"""
    if not pairs:
        return BootResult(0.0, 1.0, 0.0, 0.0, n_boot)
    mean = float(np.mean([pick(pair) for pair in pairs]))
    grouped: dict[str, dict[int, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for pair in pairs:
        grouped[pair.interval][block_index(pair.interval, pair.time)].append(
            pick(pair)
        )
    blocks: list[list[tuple[float, int]]] = []
    for interval in _INTERVALS:
        block_map = grouped.get(interval)
        if not block_map:
            continue
        blocks.append(
            [
                (float(np.sum(values)), len(values))
                for values in block_map.values()
            ]
        )
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for repeat in range(n_boot):
        total = 0.0
        count = 0
        for block_list in blocks:
            size = len(block_list)
            picks = rng.integers(0, size, size=size)
            for position in picks:
                block_sum, block_count = block_list[int(position)]
                total += block_sum
                count += block_count
        draws[repeat] = total / count if count else 0.0
    low, high = np.quantile(draws, [0.025, 0.975])
    hits = int(np.count_nonzero(draws <= 0.0))
    return BootResult(
        mean=mean,
        p_value=(1 + hits) / (1 + n_boot),
        low=float(low),
        high=float(high),
        n_boot=n_boot,
    )


def make_improvement_verdict(
    *,
    fill_rate: float,
    n_pairs: int,
    mean_d: float,
    perm_p: float,
    boot_p: float,
    boot_low: float,
    boot_high: float,
    interval_diffs: Mapping[str, float],
    kind_diffs: Mapping[str, float],
    positive_symbols: int,
) -> ImprovementVerdict:
    """按预注册的 8 条改善判据给出三态。"""
    interval_ok = len(interval_diffs) == 2 and all(
        value > 0.0 for value in interval_diffs.values()
    )
    kind_ok = len(kind_diffs) == 2 and all(
        value > 0.0 for value in kind_diffs.values()
    )
    checks = (
        Criterion(
            "fill>=35%", fill_rate >= _MIN_FILL_RATE, f"{fill_rate:.1%}"
        ),
        Criterion("pairs>=500", n_pairs >= _MIN_PAIRS, f"n={n_pairs}"),
        Criterion("d_se>=+0.10R", mean_d >= _SESOI, f"{mean_d:+.3f}"),
        Criterion("sign-flip p<0.05", perm_p < 0.05, f"p={perm_p:.3f}"),
        Criterion(
            "bootstrap p<0.05 & low>0",
            boot_p < 0.05 and boot_low > 0.0,
            f"p={boot_p:.3f}, low={boot_low:+.3f}",
        ),
        Criterion(
            "interval both>0",
            interval_ok,
            ", ".join(
                f"{key}{value:+.3f}"
                for key, value in sorted(interval_diffs.items())
            ),
        ),
        Criterion(
            "kind both>0",
            kind_ok,
            ", ".join(
                f"{key}{value:+.3f}"
                for key, value in sorted(kind_diffs.items())
            ),
        ),
        Criterion(
            "symbol breadth>=6",
            positive_symbols >= _MIN_POSITIVE_SYMBOLS,
            f"{positive_symbols}/8",
        ),
    )
    if all(item.passed for item in checks):
        return ImprovementVerdict(
            ImprovementState.SUPPORTED,
            checks,
            "通过预注册 8 条改善判据；仍需可交易性同时成立。",
        )
    if boot_high < _SESOI:
        return ImprovementVerdict(
            ImprovementState.NO_IMPROVEMENT,
            checks,
            f"d_se 的 95% CI 上界 {boot_high:+.3f} < +0.10R，"
            "大于 SESOI 的入场改善被排除。",
        )
    return ImprovementVerdict(
        ImprovementState.INCONCLUSIVE,
        checks,
        "样本或效应量不足以支持或排除 +0.10R 的入场改善。",
    )


def make_tradability_verdict(
    *,
    mean_r: float,
    boot_low: float,
    boot_high: float,
    excess_low: float,
) -> TradabilityVerdict:
    """按预注册的 3 条可交易性判据给出三态。"""
    checks = (
        Criterion("mean R>0", mean_r > 0.0, f"{mean_r:+.3f}"),
        Criterion("bootstrap low>0", boot_low > 0.0, f"low={boot_low:+.3f}"),
        Criterion(
            "excess vs random low>0",
            excess_low > 0.0,
            f"low={excess_low:+.3f}",
        ),
    )
    if all(item.passed for item in checks):
        return TradabilityVerdict(
            TradabilityState.SUPPORTED,
            checks,
            "回抽入场本身净 R 为正、CI 下界 >0，且优于同方向随机入场。",
        )
    if boot_high < 0.0:
        return TradabilityVerdict(
            TradabilityState.NO_EDGE,
            checks,
            f"回抽入场净 R 的 95% CI 上界 {boot_high:+.3f} < 0，"
            "无可观测 edge。",
        )
    return TradabilityVerdict(
        TradabilityState.INCONCLUSIVE,
        checks,
        f"mean R {mean_r:+.3f}、95% CI "
        f"[{boot_low:+.3f},{boot_high:+.3f}]，未满足全部可交易性判据。",
    )


def build_scan(
    interval: str,
    symbol: str,
    frame: Frame,
    pivots: Sequence[ZigzagPivot],
) -> Scan:
    """扫描一个品种 × 周期，返回配对与基线值。"""
    events = detect_structure_breaks(pivots, frame.close, frame.atr)
    retests = detect_retests(
        events,
        frame.high,
        frame.low,
        frame.close,
        frame.atr,
        window_bars=_WINDOWS[interval],
    )
    horizon = horizon_bars(interval)
    break_values: list[float] = []
    for event in events:
        value = simulate_net_r(frame, event.index, event.direction, horizon)
        if value is not None:
            break_values.append(value)

    pairs: list[Pair] = []
    for retest in retests:
        r_break = simulate_net_r(
            frame, retest.source.index, retest.source.direction, horizon
        )
        r_retest = simulate_net_r(
            frame, retest.index, retest.direction, horizon
        )
        r_same = simulate_net_r(
            frame,
            retest.index,
            retest.direction,
            same_exit_horizon(interval, retest.lag),
        )
        if r_break is None or r_retest is None or r_same is None:
            continue
        stamp = int(frame.times[retest.index])
        pairs.append(
            Pair(
                interval=interval,
                symbol=symbol,
                year=datetime.fromtimestamp(stamp, UTC).year,
                direction=retest.direction,
                kind=retest.kind,
                break_bucket=_break_bucket(
                    retest.source.break_distance_atr
                ),
                fill_index=retest.index,
                time=stamp,
                lag=retest.lag,
                entry_diff_atr=retest.entry_diff_atr,
                r_break=r_break,
                r_retest=r_retest,
                r_same_exit=r_same,
            )
        )
    return Scan(
        interval=interval,
        symbol=symbol,
        n_events=len(events),
        n_fills=len(retests),
        pairs=tuple(pairs),
        break_values=tuple(break_values),
    )


def evaluate() -> Report:
    """跑全部品种 × 周期，返回完整报告。"""
    scans: list[Scan] = []
    frames: dict[tuple[str, str], Frame] = {}
    for interval in _INTERVALS:
        for symbol in _SYMBOLS:
            loaded = _load(symbol, interval)
            if loaded is None:
                continue
            frame, pivots = loaded
            frames[(interval, symbol)] = frame
            scans.append(build_scan(interval, symbol, frame, pivots))

    pairs = [pair for scan in scans for pair in scan.pairs]
    n_events = sum(scan.n_events for scan in scans)
    n_fills = sum(scan.n_fills for scan in scans)
    fill_rate = n_fills / n_events if n_events else 0.0
    n_pairs = len(pairs)

    permutation = sign_flip(pairs)
    bootstrap = block_bootstrap(pairs, lambda pair: pair.d_se)
    retest_boot = block_bootstrap(pairs, lambda pair: pair.r_retest)

    control_values: list[float] = []
    for interval in _INTERVALS:
        rng = np.random.default_rng(_SEED_RANDOM + crc32(interval.encode()))
        for symbol in _SYMBOLS:
            frame = frames.get((interval, symbol))
            if frame is None:
                continue
            entries = [
                (pair.symbol, pair.fill_index, pair.direction, pair.time)
                for pair in pairs
                if pair.interval == interval and pair.symbol == symbol
            ]
            values = controls(
                frame,
                entries,
                Plan(interval=interval),
                ratio=_CONTROL_RATIO,
                rng=rng,
            )
            control_values.extend(float(value) for value in values)

    actual = summarize([pair.r_retest for pair in pairs])
    control = summarize(control_values)
    excess_value, excess_low, excess_high = excess(actual, control)

    interval_rows = tuple(
        _interval_row(interval, scans, [
            pair for pair in pairs if pair.interval == interval
        ])
        for interval in _INTERVALS
    )
    kind_rows = tuple(
        _series_row(
            "kind",
            kind.value,
            [pair for pair in pairs if pair.kind is kind],
        )
        for kind in (StructureEventKind.BOS, StructureEventKind.CHOCH)
    )
    symbol_rows = tuple(
        _series_row(
            "symbol", symbol, [pair for pair in pairs if pair.symbol == symbol]
        )
        for symbol in _SYMBOLS
    )
    year_rows = tuple(
        _series_row("year", str(year), [
            pair for pair in pairs if pair.year == year
        ])
        for year in sorted({pair.year for pair in pairs})
    )

    positive_symbols = sum(
        1
        for row in symbol_rows
        if row.n >= _MIN_SYMBOL_PAIRS and row.mean_d_se > 0.0
    )
    improvement = make_improvement_verdict(
        fill_rate=fill_rate,
        n_pairs=n_pairs,
        mean_d=permutation.mean,
        perm_p=permutation.p_value,
        boot_p=bootstrap.p_value,
        boot_low=bootstrap.low,
        boot_high=bootstrap.high,
        interval_diffs={
            row.interval: row.mean_d_se for row in interval_rows
        },
        kind_diffs={row.bucket: row.mean_d_se for row in kind_rows},
        positive_symbols=positive_symbols,
    )
    tradability = make_tradability_verdict(
        mean_r=retest_boot.mean,
        boot_low=retest_boot.low,
        boot_high=retest_boot.high,
        excess_low=excess_low,
    )

    diffs = [
        pair.entry_diff_atr
        for pair in pairs
        if pair.entry_diff_atr is not None
    ]
    break_values = [value for scan in scans for value in scan.break_values]
    return Report(
        n_events=n_events,
        n_fills=n_fills,
        fill_rate=fill_rate,
        n_pairs=n_pairs,
        mean_d_se=permutation.mean,
        d_se_low=bootstrap.low,
        d_se_high=bootstrap.high,
        perm_p=permutation.p_value,
        boot_p=bootstrap.p_value,
        mean_d_rule=float(np.mean([pair.d_rule for pair in pairs]))
        if pairs
        else 0.0,
        mean_r_break=float(np.mean([pair.r_break for pair in pairs]))
        if pairs
        else 0.0,
        mean_r_retest=actual.mean,
        r_retest_low=retest_boot.low,
        r_retest_high=retest_boot.high,
        r_retest_boot_p=retest_boot.p_value,
        random_mean=control.mean,
        excess_random=excess_value,
        excess_low=excess_low,
        excess_high=excess_high,
        interval_rows=interval_rows,
        kind_rows=kind_rows,
        symbol_rows=symbol_rows,
        year_rows=year_rows,
        improvement=improvement,
        tradability=tradability,
        median_lag=float(np.median([pair.lag for pair in pairs]))
        if pairs
        else 0.0,
        mean_entry_diff_atr=float(np.mean(diffs)) if diffs else 0.0,
        better_entry_share=float(np.mean([value < 0.0 for value in diffs]))
        if diffs
        else 0.0,
        per_event_yield_retest=fill_rate * actual.mean,
        per_event_yield_break=float(np.mean(break_values))
        if break_values
        else 0.0,
        generated_at=datetime.now(UTC).isoformat(),
    )


def render_markdown(report: Report) -> str:
    """把报告渲染成 Markdown。"""
    improvement_labels = {
        ImprovementState.SUPPORTED: "支持改善",
        ImprovementState.NO_IMPROVEMENT: "无可观测改善",
        ImprovementState.INCONCLUSIVE: "不确定",
    }
    tradability_labels = {
        TradabilityState.SUPPORTED: "支持可交易",
        TradabilityState.NO_EDGE: "无可观测 edge",
        TradabilityState.INCONCLUSIVE: "不确定",
    }
    lines = [
        "# 回抽守住 level 的入场检验",
        "",
        "- 预注册：`.memory/37-preregistration-retest-entry.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 基线：全部 level 破位（BOS + CHoCH）的破位根收盘入场",
        "- 处理：窗口内影线触碰被破 level、收盘守住后的回抽根收盘入场",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp 往返",
        "- 主配对：同一事件上 `R_break(H)` vs `R_retest(H − lag)`，同出场时点",
        f"- 生成于 {report.generated_at}",
        "",
        "## 主表",
        "",
        "| 事件 | fill | fill 率 | 配对 | d_se [95% CI] | d_rule | A R | B R [95% CI] | 随机 R | 超额 [95% CI] | sign-flip p | boot p |",
        "| ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | --- | ---: | ---: |",
        (
            f"| {report.n_events} | {report.n_fills} | {report.fill_rate:.1%} | "
            f"{report.n_pairs} | **{report.mean_d_se:+.3f}** "
            f"[{report.d_se_low:+.3f},{report.d_se_high:+.3f}] | "
            f"{report.mean_d_rule:+.3f} | {report.mean_r_break:+.3f} | "
            f"{report.mean_r_retest:+.3f} "
            f"[{report.r_retest_low:+.3f},{report.r_retest_high:+.3f}] | "
            f"{report.random_mean:+.3f} | {report.excess_random:+.3f} "
            f"[{report.excess_low:+.3f},{report.excess_high:+.3f}] | "
            f"{report.perm_p:.3f} | {report.boot_p:.3f} |"
        ),
        "",
        "## 入场改善",
        "",
        "| 检查 | 结果 | 数值 |",
        "| --- | --- | --- |",
    ]
    for item in report.improvement.checks:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | "
            f"{item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**入场改善结论：{improvement_labels[report.improvement.state]}**",
            "",
            report.improvement.note,
            "",
            "## 可交易性",
            "",
            "| 检查 | 结果 | 数值 |",
            "| --- | --- | --- |",
        ]
    )
    for item in report.tradability.checks:
        lines.append(
            f"| {item.name} | {'PASS' if item.passed else 'FAIL'} | "
            f"{item.detail} |"
        )
    lines.extend(
        [
            "",
            f"**可交易性结论：{tradability_labels[report.tradability.state]}**",
            "",
            report.tradability.note,
            "",
            "## 分周期",
            "",
            "| 周期 | 事件 | fill | fill 率 | 配对 | d_se | d_rule | A R | B R |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.interval_rows:
        lines.append(
            f"| {row.interval} | {row.n_events} | {row.n_fills} | "
            f"{row.fill_rate:.1%} | {row.n_pairs} | {row.mean_d_se:+.3f} | "
            f"{row.mean_d_rule:+.3f} | {row.mean_r_break:+.3f} | "
            f"{row.mean_r_retest:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分类型",
            "",
            "| 类型 | 配对 | d_se | d_rule | A R | B R |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.kind_rows:
        lines.append(
            f"| {row.bucket} | {row.n} | {row.mean_d_se:+.3f} | "
            f"{row.mean_d_rule:+.3f} | {row.mean_r_break:+.3f} | "
            f"{row.mean_r_retest:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 品种 | 配对 | d_se | d_rule | A R | B R |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.symbol_rows:
        lines.append(
            f"| {row.bucket} | {row.n} | {row.mean_d_se:+.3f} | "
            f"{row.mean_d_rule:+.3f} | {row.mean_r_break:+.3f} | "
            f"{row.mean_r_retest:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 年 | 配对 | d_se | d_rule | A R | B R |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.year_rows:
        lines.append(
            f"| {row.bucket} | {row.n} | {row.mean_d_se:+.3f} | "
            f"{row.mean_d_rule:+.3f} | {row.mean_r_break:+.3f} | "
            f"{row.mean_r_retest:+.3f} |"
        )
    lines.extend(
        [
            "",
            "## 诊断",
            "",
            f"- 中位回抽滞后：{report.median_lag:.1f} 根。",
            (
                f"- 回抽入场价差（ATR，负=更优）：均值 "
                f"{report.mean_entry_diff_atr:+.3f}，"
                f"更优占比 {report.better_entry_share:.1%}。"
            ),
            (
                f"- 每事件期望产出：回抽 {report.per_event_yield_retest:+.3f}R vs "
                f"破位 {report.per_event_yield_break:+.3f}R。"
            ),
            (
                "- `d_se` 已把回抽组的持有期缩短为 H − lag，与破位组同根出场；"
                "`d_rule` 是两条实际规则的差，含晚出场。"
            ),
            "",
            "## 判读",
            "",
            "- 这是条件选择检验，不是策略回测；回抽不是随机分配，p 值不是因果证明。",
            "- 主配对只回答“回抽发生时，等它是否更好”，不是“所有破位都应等回抽”。",
            "- 低 fill 率会让等待策略的总产出低于破位追单；必须同时看每事件期望产出。",
            "- spot、8 个存活品种、无资金费；结论不外推到永续或其他市场。",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = evaluate()
    path = _write(report)
    print(f"written: {path}")
    print(
        f"events {report.n_events} fills {report.n_fills} "
        f"fill_rate {report.fill_rate:.1%} pairs {report.n_pairs}"
    )
    print(
        f"d_se {report.mean_d_se:+.3f} "
        f"CI [{report.d_se_low:+.3f},{report.d_se_high:+.3f}] "
        f"perm p={report.perm_p:.4f} boot p={report.boot_p:.4f}"
    )
    print(
        f"B R {report.mean_r_retest:+.3f} "
        f"CI [{report.r_retest_low:+.3f},{report.r_retest_high:+.3f}] "
        f"random {report.random_mean:+.3f} "
        f"excess {report.excess_random:+.3f} "
        f"[{report.excess_low:+.3f},{report.excess_high:+.3f}]"
    )
    print(f"improvement: {report.improvement.state.value}")
    print(f"tradability: {report.tradability.state.value}")
    for item in report.improvement.checks:
        print(f"  {'PASS' if item.passed else 'FAIL'} {item.name}: {item.detail}")
    for item in report.tradability.checks:
        print(f"  {'PASS' if item.passed else 'FAIL'} {item.name}: {item.detail}")


def _load(
    symbol: str, interval: str
) -> tuple[Frame, tuple[ZigzagPivot, ...]] | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if len(raw) < 500:
        return None
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    frame = Frame(
        times=raw["time"].to_numpy(dtype=np.int64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )
    zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
    return frame, tuple(zigzag.pivots)


def _break_bucket(value: float) -> str:
    return "<0.5" if value < 0.5 else ">=0.5"


def _interval_row(
    interval: str,
    scans: Sequence[Scan],
    pairs: Sequence[Pair],
) -> IntervalRow:
    subset = [scan for scan in scans if scan.interval == interval]
    n_events = sum(scan.n_events for scan in subset)
    n_fills = sum(scan.n_fills for scan in subset)
    return IntervalRow(
        interval=interval,
        n_events=n_events,
        n_fills=n_fills,
        n_pairs=len(pairs),
        fill_rate=n_fills / n_events if n_events else 0.0,
        mean_d_se=_mean([pair.d_se for pair in pairs]),
        mean_d_rule=_mean([pair.d_rule for pair in pairs]),
        mean_r_break=_mean([pair.r_break for pair in pairs]),
        mean_r_retest=_mean([pair.r_retest for pair in pairs]),
    )


def _series_row(
    dimension: str,
    bucket: str,
    pairs: Sequence[Pair],
) -> SeriesRow:
    return SeriesRow(
        dimension=dimension,
        bucket=bucket,
        n=len(pairs),
        mean_d_se=_mean([pair.d_se for pair in pairs]),
        mean_d_rule=_mean([pair.d_rule for pair in pairs]),
        mean_r_break=_mean([pair.r_break for pair in pairs]),
        mean_r_retest=_mean([pair.r_retest for pair in pairs]),
    )


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _write(report: Report) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "preregistration": (
                    ".memory/37-preregistration-retest-entry.md"
                ),
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "n_events": report.n_events,
                "n_fills": report.n_fills,
                "fill_rate": report.fill_rate,
                "n_pairs": report.n_pairs,
                "d_se": {
                    "mean": report.mean_d_se,
                    "ci": [report.d_se_low, report.d_se_high],
                    "perm_p": report.perm_p,
                    "boot_p": report.boot_p,
                },
                "d_rule": report.mean_d_rule,
                "break": {
                    "mean": report.mean_r_break,
                    "per_event_yield": report.per_event_yield_break,
                },
                "retest": {
                    "mean": report.mean_r_retest,
                    "ci": [report.r_retest_low, report.r_retest_high],
                    "boot_p": report.r_retest_boot_p,
                    "per_event_yield": report.per_event_yield_retest,
                },
                "random": {
                    "mean": report.random_mean,
                    "excess": report.excess_random,
                    "ci": [report.excess_low, report.excess_high],
                },
                "intervals": [
                    {
                        "interval": row.interval,
                        "n_events": row.n_events,
                        "n_fills": row.n_fills,
                        "n_pairs": row.n_pairs,
                        "fill_rate": row.fill_rate,
                        "d_se": row.mean_d_se,
                        "d_rule": row.mean_d_rule,
                        "r_break": row.mean_r_break,
                        "r_retest": row.mean_r_retest,
                    }
                    for row in report.interval_rows
                ],
                "kinds": [
                    {
                        "kind": row.bucket,
                        "n": row.n,
                        "d_se": row.mean_d_se,
                        "d_rule": row.mean_d_rule,
                        "r_break": row.mean_r_break,
                        "r_retest": row.mean_r_retest,
                    }
                    for row in report.kind_rows
                ],
                "symbols": [
                    {
                        "symbol": row.bucket,
                        "n": row.n,
                        "d_se": row.mean_d_se,
                        "d_rule": row.mean_d_rule,
                        "r_break": row.mean_r_break,
                        "r_retest": row.mean_r_retest,
                    }
                    for row in report.symbol_rows
                ],
                "years": [
                    {
                        "year": row.bucket,
                        "n": row.n,
                        "d_se": row.mean_d_se,
                        "d_rule": row.mean_d_rule,
                        "r_break": row.mean_r_break,
                        "r_retest": row.mean_r_retest,
                    }
                    for row in report.year_rows
                ],
                "diagnostics": {
                    "median_lag": report.median_lag,
                    "mean_entry_diff_atr": report.mean_entry_diff_atr,
                    "better_entry_share": report.better_entry_share,
                },
                "improvement": {
                    "state": report.improvement.state.value,
                    "note": report.improvement.note,
                    "checks": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.improvement.checks
                    ],
                },
                "tradability": {
                    "state": report.tradability.state.value,
                    "note": report.tradability.note,
                    "checks": [
                        {
                            "name": item.name,
                            "passed": item.passed,
                            "detail": item.detail,
                        }
                        for item in report.tradability.checks
                    ],
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


if __name__ == "__main__":
    main()
