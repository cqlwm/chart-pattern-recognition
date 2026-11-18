"""资金管理模拟：固定风险 vs 连胜加码阶梯（含并发约束与 walk-forward 切分）。

只做纯计算，不加载行情、不跑策略；输入是逐笔 R 净值序列或带时间戳的成交。
口径与 `strategy/engine.py` 一致：1R 就是这笔的风险金额，`pnl = risk × r_net`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LadderPlan:
    """连胜加码计划：赢则把利润并入下一笔风险，输则回到基础风险。

    `reset_at`：一轮累计盈利超过它就把风险重置为基础值（锁定这一轮的收益）。
    `max_risk`：单笔风险上限，None 表示不封顶。
    """

    base_risk: float = 10.0
    reset_at: float = 100.0
    max_risk: float | None = None

    def __post_init__(self) -> None:
        if self.base_risk <= 0.0:
            raise ValueError(f"base_risk 必须为正，实际 {self.base_risk}")
        if self.reset_at <= 0.0:
            raise ValueError(f"reset_at 必须为正，实际 {self.reset_at}")
        if self.max_risk is not None and self.max_risk < self.base_risk:
            raise ValueError(
                f"max_risk({self.max_risk}) 不能小于 base_risk({self.base_risk})"
            )


@dataclass(frozen=True, slots=True)
class ManagedTrade:
    """资金管理需要的最小成交视图。"""

    entry_time: int
    exit_time: int
    r: float


@dataclass(frozen=True, slots=True)
class Simulation:
    """一次资金管理模拟的结果（金额单位与 `LadderPlan` 一致）。"""

    total: float
    max_drawdown: float
    worst_trade: float
    max_risk: float
    avg_risk: float
    cycles: tuple[float, ...]
    equity: tuple[float, ...]


class _Ledger:
    """逐笔记账：权益曲线、回撤、单笔最差与风险序列。"""

    def __init__(self) -> None:
        self.total = 0.0
        self.max_drawdown = 0.0
        self.worst_trade = 0.0
        self.risks: list[float] = []
        self.equity: list[float] = [0.0]
        self._peak = 0.0

    def apply(self, risk: float, r: float) -> float:
        pnl = risk * r
        self.total += pnl
        self.equity.append(self.total)
        self._peak = max(self._peak, self.total)
        self.max_drawdown = min(self.max_drawdown, self.total - self._peak)
        self.worst_trade = min(self.worst_trade, pnl)
        self.risks.append(risk)
        return pnl

    def result(self, cycles: tuple[float, ...]) -> Simulation:
        return Simulation(
            total=self.total,
            max_drawdown=self.max_drawdown,
            worst_trade=self.worst_trade,
            max_risk=max(self.risks) if self.risks else 0.0,
            avg_risk=float(sum(self.risks) / len(self.risks)) if self.risks else 0.0,
            cycles=cycles,
            equity=tuple(self.equity),
        )


def simulate_fixed(rs: Sequence[float], *, risk: float = 10.0) -> Simulation:
    """每笔固定风险。"""
    if risk <= 0.0:
        raise ValueError(f"risk 必须为正，实际 {risk}")
    ledger = _Ledger()
    for r in rs:
        ledger.apply(risk, r)
    return ledger.result(())


@dataclass(frozen=True, slots=True)
class EquityFractionSimulation:
    """按当前权益固定比例下注的账户模拟。"""

    initial: float
    final: float
    low: float
    high: float
    max_drawdown: float
    total_return: float
    worst_trade: float
    n: int
    equity: tuple[float, ...]


def simulate_equity_fraction(
    trades: Sequence[tuple[int, float]],
    *,
    initial: float = 10_000.0,
    risk: float = 0.01,
) -> EquityFractionSimulation:
    """按 `当前权益 × risk × r` 逐笔复利；`trades` 为 `(exit_time, r_net)`。

    用于把 R 序列换算成账户资金曲线：每笔风险是当前权益的固定比例，
    因此亏损后下一笔下注变小、盈利后变大。
    """
    if initial <= 0.0:
        raise ValueError(f"initial 必须为正，实际 {initial}")
    if not 0.0 < risk < 1.0:
        raise ValueError(f"risk 必须在 (0,1) 内，实际 {risk}")

    ordered = sorted(trades, key=lambda item: item[0])
    equity = initial
    low = initial
    high = initial
    peak = initial
    max_drawdown = 0.0
    worst_trade = 0.0
    curve: list[float] = [initial]
    for _, r in ordered:
        pnl = equity * risk * r
        equity += pnl
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity - peak)
        low = min(low, equity)
        high = max(high, equity)
        worst_trade = min(worst_trade, pnl)
        curve.append(equity)

    return EquityFractionSimulation(
        initial=initial,
        final=equity,
        low=low,
        high=high,
        max_drawdown=max_drawdown,
        total_return=equity / initial - 1.0,
        worst_trade=worst_trade,
        n=len(ordered),
        equity=tuple(curve),
    )


def simulate_ladder(rs: Sequence[float], plan: LadderPlan) -> Simulation:
    """赢后把利润并入下一笔风险，输后回到基础风险，累计超阈值则重置。"""
    ledger = _Ledger()
    risk = plan.base_risk
    cycle = 0.0
    cycles: list[float] = []

    for r in rs:
        pnl = ledger.apply(risk, r)
        cycle += pnl
        if pnl <= 0.0 or cycle > plan.reset_at:
            cycles.append(cycle)
            cycle = 0.0
            risk = plan.base_risk
        else:
            risk += pnl
            if plan.max_risk is not None:
                risk = min(risk, plan.max_risk)

    if cycle:
        cycles.append(cycle)
    return ledger.result(tuple(cycles))


def select_concurrent(
    trades: Sequence[ManagedTrade], *, max_open: int
) -> tuple[ManagedTrade, ...]:
    """按时间顺序最多同时持有 `max_open` 笔；超出的成交直接跳过。"""
    if max_open < 1:
        raise ValueError(f"max_open 必须 >= 1，实际 {max_open}")
    open_exits: list[int] = []
    kept: list[ManagedTrade] = []
    for trade in sorted(trades, key=lambda item: item.entry_time):
        open_exits = [exit_at for exit_at in open_exits if exit_at > trade.entry_time]
        if len(open_exits) >= max_open:
            continue
        kept.append(trade)
        open_exits.append(trade.exit_time)
    return tuple(kept)


def split_walk_forward(
    trades: Sequence[ManagedTrade], *, fraction: float = 0.7
) -> tuple[tuple[ManagedTrade, ...], tuple[ManagedTrade, ...]]:
    """按入场时间切成前 `fraction` / 后 `1-fraction` 两段。"""
    if not 0.0 < fraction < 1.0:
        raise ValueError(f"fraction 必须在 (0,1) 内，实际 {fraction}")
    ordered = sorted(trades, key=lambda item: item.entry_time)
    cut = int(len(ordered) * fraction)
    return tuple(ordered[:cut]), tuple(ordered[cut:])
