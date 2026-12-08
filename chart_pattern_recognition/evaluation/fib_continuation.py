"""`fib-continuation-v1`：浅回撤延续交易的可证伪口径。

预注册见 `.memory/48-preregistration-fib-continuation.md`。

本模块只做四件事，不读行情、不渲染报告：

1. 把 Fib 回撤事件折成"确认根收盘入场 + 结构止损 + 固定 2R + 时间屏障"的计划；
2. 用几何匹配（同方向、同绝对风险）的随机入场做对照；
3. 按事件时间块做 bootstrap，给出配对超额 R 的区间；
4. 按预注册判据给出 ``SURVIVES / KILLED / INSUFFICIENT``。

它不写台账、不产出交易信号。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.fib_retrace_stats import FibRetraceEvent

FAMILY = "fib_retrace"
VERSION = "fib-continuation-v1"
HYPOTHESIS_ID = "R-FIB-CONT-001"

__all__ = [
    "FAMILY",
    "HYPOTHESIS_ID",
    "VERSION",
    "ContinuationSpec",
    "Plan",
    "StrategyFrame",
    "Summary",
    "TradeRow",
    "block_bootstrap_draws",
    "block_bootstrap_mean",
    "contrast_events",
    "control_mean",
    "evaluate_rows",
    "fingerprint",
    "plan_for_event",
    "summarize",
    "treatment_events",
    "verdict",
]


@dataclass(frozen=True, slots=True)
class ContinuationSpec:
    """冻结参数；任何改动都会改变 ``fingerprint``。"""

    version: str = VERSION
    treatment_max_ratio: float = 0.5
    contrast_min_ratio: float = 1.0
    stop_buffer_atr: float = 0.25
    stop_floor_atr: float = 1.0
    target_r: float = 2.0
    max_hold_bars: int = 60
    fee: float = 0.0005
    slippage: float = 0.0002
    control_ratio: int = 10
    control_window: int = 3000
    block_bars: int = 100
    bootstrap_reps: int = 2000
    seed: int = 20261209
    sesoi: float = 0.10
    min_n: int = 100
    min_symbols: int = 4
    min_positive_symbols: int = 6

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.treatment_max_ratio <= 0.0:
            raise ValueError("treatment_max_ratio 必须为正")
        if self.contrast_min_ratio <= self.treatment_max_ratio:
            raise ValueError("contrast_min_ratio 必须高于 treatment_max_ratio")
        if self.stop_buffer_atr < 0.0 or self.stop_floor_atr <= 0.0:
            raise ValueError("止损缓冲不能为负、下限必须为正")
        if self.target_r <= 0.0:
            raise ValueError("target_r 必须为正")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")
        if self.control_ratio < 1:
            raise ValueError("control_ratio 必须 >= 1")
        if self.control_window < 1:
            raise ValueError("control_window 必须 >= 1")
        if self.block_bars < 1:
            raise ValueError("block_bars 必须 >= 1")
        if self.bootstrap_reps < 1:
            raise ValueError("bootstrap_reps 必须 >= 1")
        if self.min_n < 1 or self.min_symbols < 1 or self.min_positive_symbols < 1:
            raise ValueError("min_* 必须 >= 1")


DEFAULT_CONTINUATION_SPEC = ContinuationSpec()


@dataclass(frozen=True, slots=True)
class StrategyFrame:
    """一个品种的数组视图；所有字段等长。"""

    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]
    times: NDArray[np.int64]


@dataclass(frozen=True, slots=True)
class Plan:
    """一笔交易的四价与风险单位。"""

    direction: int
    entry: float
    stop: float
    target: float
    risk: float
    cost_r: float


@dataclass(frozen=True, slots=True)
class TradeRow:
    """一笔实际信号与其中位对照的组合。"""

    symbol: str
    segment: str
    arm: str
    direction: int
    ratio: float
    time: int
    net: float
    control: float
    kind: str

    @property
    def excess(self) -> float:
        return self.net - self.control


@dataclass(frozen=True, slots=True)
class Summary:
    """一个单元（品种 × 分段 × 口径）的汇总。"""

    symbol: str
    segment: str
    arm: str
    n: int
    mean: float
    control_mean: float
    excess: float
    ci_low: float
    ci_high: float
    win_rate: float
    p_value: float


def fingerprint(spec: ContinuationSpec = DEFAULT_CONTINUATION_SPEC) -> str:
    """规则指纹：同参数同哈希。"""
    payload = {
        "version": spec.version,
        "treatment_max_ratio": spec.treatment_max_ratio,
        "contrast_min_ratio": spec.contrast_min_ratio,
        "stop_buffer_atr": spec.stop_buffer_atr,
        "stop_floor_atr": spec.stop_floor_atr,
        "target_r": spec.target_r,
        "max_hold_bars": spec.max_hold_bars,
        "fee": spec.fee,
        "slippage": spec.slippage,
        "control_ratio": spec.control_ratio,
        "control_window": spec.control_window,
        "block_bars": spec.block_bars,
        "bootstrap_reps": spec.bootstrap_reps,
        "seed": spec.seed,
        "entry": "confirm_bar_close",
        "stop": "retrace_extreme_plus_buffer_floored",
        "controls": "same_direction_matched_risk",
        "segments": "train_holdout_by_entry_time",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


def plan_for_event(
    event: FibRetraceEvent,
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    spec: ContinuationSpec,
) -> Plan | None:
    """把事件折成计划；数据不足或 ATR 无效时返回 None。"""
    index = int(event.confirm_index)
    if index < 0 or index >= close.shape[0] - 1:
        return None
    a = float(atr[index])
    entry = float(close[index])
    if not (isfinite(a) and a > 0.0 and isfinite(entry)):
        return None
    direction = int(event.direction)
    if direction not in (-1, 1):
        return None
    structural = float(event.retrace_end_price) - direction * spec.stop_buffer_atr * a
    risk = direction * (entry - structural)
    floor = spec.stop_floor_atr * a
    if risk < floor:
        stop = entry - direction * floor
        risk = floor
    else:
        stop = structural
    if not (isfinite(risk) and risk > 0.0):
        return None
    target = entry + direction * spec.target_r * risk
    cost_r = entry * (2.0 * spec.fee + 2.0 * spec.slippage) / risk
    return Plan(
        direction=direction,
        entry=entry,
        stop=stop,
        target=target,
        risk=risk,
        cost_r=cost_r,
    )


def treatment_events(
    events: Sequence[FibRetraceEvent], spec: ContinuationSpec
) -> tuple[FibRetraceEvent, ...]:
    """浅回撤组：``ratio < treatment_max_ratio``。"""
    return tuple(e for e in events if e.ratio < spec.treatment_max_ratio)


def contrast_events(
    events: Sequence[FibRetraceEvent], spec: ContinuationSpec
) -> tuple[FibRetraceEvent, ...]:
    """对照描述组：``ratio >= contrast_min_ratio``；不参与判定。"""
    return tuple(e for e in events if e.ratio >= spec.contrast_min_ratio)


def _barrier_spec(spec: ContinuationSpec) -> BarrierSpec:
    return BarrierSpec(
        max_hold_bars=spec.max_hold_bars,
        fee=spec.fee,
        slippage=spec.slippage,
    )


def control_mean(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    *,
    trigger_index: int,
    plan: Plan,
    spec: ContinuationSpec,
    rng: np.random.Generator,
) -> float | None:
    """同方向、同绝对风险的随机入场均值；无有效样本时返回 None。"""
    n = int(close.shape[0])
    lo = max(0, trigger_index - spec.control_window)
    hi = min(n - spec.max_hold_bars - 2, trigger_index + spec.control_window)
    if hi <= lo:
        return None
    barrier = _barrier_spec(spec)
    values: list[float] = []
    for _ in range(spec.control_ratio):
        index = int(rng.integers(lo, hi))
        entry = float(close[index])
        stop = entry - plan.direction * plan.risk
        target = entry + plan.direction * spec.target_r * plan.risk
        outcome = simulate_barrier_arrays(
            high,
            low,
            close,
            trigger_index=index,
            direction=plan.direction,
            entry=entry,
            stop=stop,
            target=target,
            spec=barrier,
        )
        if outcome.kind is BarrierKind.OPEN or outcome.r_net is None:
            continue
        values.append(outcome.r_net)
    if not values:
        return None
    return float(np.mean(values))


def _seed_for(symbol: str, index: int, spec: ContinuationSpec) -> int:
    digest = hashlib.sha256(f"{symbol}:{index}".encode()).hexdigest()
    return (spec.seed + int(digest[:8], 16)) % (2**32)


def evaluate_rows(
    frames: Mapping[str, StrategyFrame],
    events: Mapping[str, Sequence[FibRetraceEvent]],
    spec: ContinuationSpec = DEFAULT_CONTINUATION_SPEC,
    *,
    holdout_start: int,
) -> tuple[TradeRow, ...]:
    """把每个品种的事件跑成实际交易 + 对照；不足前向根数的整笔丢弃。"""
    required = spec.max_hold_bars + 1
    rows: list[TradeRow] = []
    for symbol, frame in frames.items():
        for event in events.get(symbol, ()):
            index = int(event.confirm_index)
            if index + required >= frame.close.shape[0]:
                continue
            plan = plan_for_event(event, frame.close, frame.atr, spec)
            if plan is None:
                continue
            outcome = simulate_barrier_arrays(
                frame.high,
                frame.low,
                frame.close,
                trigger_index=index,
                direction=plan.direction,
                entry=plan.entry,
                stop=plan.stop,
                target=plan.target,
                spec=_barrier_spec(spec),
            )
            if outcome.kind is BarrierKind.OPEN or outcome.r_net is None:
                continue
            control = control_mean(
                frame.high,
                frame.low,
                frame.close,
                trigger_index=index,
                plan=plan,
                spec=spec,
                rng=np.random.default_rng(_seed_for(symbol, index, spec)),
            )
            if control is None:
                continue
            time = int(frame.times[index])
            arm = (
                "treatment"
                if event.ratio < spec.treatment_max_ratio
                else "contrast"
                if event.ratio >= spec.contrast_min_ratio
                else "middle"
            )
            if arm == "middle":
                continue
            rows.append(
                TradeRow(
                    symbol=symbol,
                    segment="holdout" if time >= holdout_start else "train",
                    arm=arm,
                    direction=plan.direction,
                    ratio=event.ratio,
                    time=time,
                    net=outcome.r_net,
                    control=control,
                    kind=outcome.kind.value,
                )
            )
    return tuple(rows)


def block_bootstrap_draws(
    values: NDArray[np.float64],
    times: NDArray[np.int64],
    block_span_seconds: int,
    reps: int,
    seed: int,
) -> NDArray[np.float64]:
    """按时间块重采样的均值分布；同输入同输出。"""
    if values.size == 0:
        raise ValueError("bootstrap 至少需要一个样本")
    if values.shape != times.shape:
        raise ValueError("values / times 长度必须一致")
    if block_span_seconds <= 0:
        raise ValueError("block_span_seconds 必须为正")
    block_id = times // block_span_seconds
    unique, inverse = np.unique(block_id, return_inverse=True)
    counts = np.bincount(inverse, minlength=unique.size).astype(np.float64)
    sums = np.bincount(inverse, weights=values, minlength=unique.size)
    rng = np.random.default_rng(seed)
    draws = np.empty(reps, dtype=np.float64)
    for position in range(reps):
        pick = rng.integers(0, unique.size, size=unique.size)
        draws[position] = float(sums[pick].sum() / counts[pick].sum())
    return draws


def block_bootstrap_mean(
    values: NDArray[np.float64],
    times: NDArray[np.int64],
    block_span_seconds: int,
    reps: int,
    seed: int,
) -> tuple[float, float, float]:
    """按时间块重采样的均值区间；返回 ``(mean, low, high)``。"""
    draws = block_bootstrap_draws(
        values, times, block_span_seconds, reps, seed
    )
    low, high = np.percentile(draws, [2.5, 97.5])
    return float(values.mean()), float(low), float(high)


def summarize(
    *,
    symbol: str,
    segment: str,
    arm: str,
    net: NDArray[np.float64],
    control: NDArray[np.float64],
    times: NDArray[np.int64],
    spec: ContinuationSpec = DEFAULT_CONTINUATION_SPEC,
) -> Summary:
    """汇总一组交易；超额区间按 ``net - control`` 的配对差重采样。"""
    if net.size == 0:
        raise ValueError("没有可汇总的交易")
    if net.shape != control.shape or net.shape != times.shape:
        raise ValueError("net / control / times 长度必须一致")
    excess = net - control
    draws = block_bootstrap_draws(
        excess,
        times,
        spec.block_bars * 3600,
        spec.bootstrap_reps,
        spec.seed,
    )
    low, high = np.percentile(draws, [2.5, 97.5])
    return Summary(
        symbol=symbol,
        segment=segment,
        arm=arm,
        n=int(net.size),
        mean=float(net.mean()),
        control_mean=float(control.mean()),
        excess=float(excess.mean()),
        ci_low=float(low),
        ci_high=float(high),
        win_rate=float((net > 0.0).mean()),
        p_value=float((draws <= 0.0).mean()),
    )


def verdict(
    *,
    n: int,
    symbols: int,
    positive_symbols: int,
    excess: float,
    low: float,
    high: float,
    spec: ContinuationSpec | None = None,
) -> str:
    """预注册判据：先看样本量，再看区间与 SESOI，最后看品种一致性。"""
    resolved = spec or DEFAULT_CONTINUATION_SPEC
    if n < resolved.min_n or symbols < resolved.min_symbols:
        return "INSUFFICIENT"
    if (
        excess >= resolved.sesoi
        and low > 0.0
        and high > 0.0
        and positive_symbols >= resolved.min_positive_symbols
    ):
        return "SURVIVES"
    return "KILLED"
