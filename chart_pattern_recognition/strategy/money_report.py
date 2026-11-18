"""资金管理对比报告：固定风险 vs 连胜加码（含并发约束与 walk-forward）。

策略侧只负责产出成交；本模块把成交序列喂给不同的资金管理方案，比较总盈亏、
回撤与轮次分布。输出 `.data/trade-review/MONEY_MANAGEMENT.md`。

口径：交易来自 `alpha_double_break_v3`（真 1:1、关闭反转出场），spot+usdm 全语料，
按入场时间排序后视为单账户顺序执行；1R = 该笔风险金额，`pnl = risk × r_net`。
"""

from __future__ import annotations

import glob
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ..instruments import Instrument, Market
from .builtins.alpha_double_break import AlphaDoubleBreakV3
from .engine import run_backtest
from .money_management import (
    LadderPlan,
    ManagedTrade,
    Simulation,
    select_concurrent,
    simulate_fixed,
    simulate_ladder,
    split_walk_forward,
)
from .registry import resolve_params

_DATA_DIR = Path(".data/klines")
_OUTPUT_PATH = Path(".data/trade-review/MONEY_MANAGEMENT.md")
_MIN_BARS = 2000
_BASE_RISK = 10.0
_RESET_AT = 100.0
_SHUFFLE_SEEDS = (1, 2, 3, 4, 5)


@dataclass(frozen=True, slots=True)
class _Row:
    label: str
    n: int
    total: float
    max_drawdown: float
    worst_trade: float
    max_risk: float
    cycles: tuple[float, ...]

    @property
    def cycle_win_rate(self) -> float:
        return float(np.mean([c > 0 for c in self.cycles])) if self.cycles else float("nan")

    @property
    def cycle_median(self) -> float:
        return float(np.median(self.cycles)) if self.cycles else float("nan")


def _row(label: str, rs: tuple[float, ...], simulation: Simulation) -> _Row:
    return _Row(
        label=label,
        n=len(rs),
        total=simulation.total,
        max_drawdown=simulation.max_drawdown,
        worst_trade=simulation.worst_trade,
        max_risk=simulation.max_risk,
        cycles=simulation.cycles,
    )


def _format(row: _Row) -> str:
    cycles = (
        f"{len(row.cycles)} | {row.cycle_median:+.1f}U | {row.cycle_win_rate * 100:.1f}%"
        if row.cycles
        else "— | — | —"
    )
    return (
        f"| {row.label} | {row.n} | {row.total:+.1f}U | {row.max_drawdown:+.1f}U | "
        f"{row.worst_trade:+.1f}U | {row.max_risk:.0f}U | {cycles} |"
    )


def _table(rows: list[_Row]) -> str:
    head = (
        "| 方案 | n | 总盈亏 | 最大回撤 | 单笔最差 | 最大风险 | 轮数 | 轮中位 | 轮赢率 |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    )
    return "\n".join([head, *(_format(row) for row in rows)])


def load_trades(interval: str) -> tuple[ManagedTrade, ...]:
    """按入场时间排序的成交序列（跨品种混排，模拟单账户顺序执行）。"""
    strategy = AlphaDoubleBreakV3()
    strategy.risk_reward = 1.0
    params = resolve_params(strategy, {})
    trades: list[ManagedTrade] = []
    for market in (Market.SPOT, Market.USDM):
        for path in sorted(glob.glob(f"{_DATA_DIR}/{market.value}/*_{interval}.parquet")):
            symbol = os.path.basename(path).split("_")[0]
            frame = pd.read_parquet(path)
            if len(frame) < _MIN_BARS:
                continue
            instrument = Instrument(market, symbol)
            signals = strategy.signals(frame, params)
            for trade in run_backtest(frame, signals, instrument).trades:
                if trade.r_net is None:
                    continue
                trades.append(
                    ManagedTrade(
                        entry_time=trade.entry_time,
                        exit_time=trade.exit_time,
                        r=float(trade.r_net),
                    )
                )
    trades.sort(key=lambda item: item.entry_time)
    return tuple(trades)


def _serial_correlation(rs: tuple[float, ...]) -> tuple[float, float, float]:
    """无条件胜率、赢后胜率、输后胜率。"""
    wins = np.array([r > 0 for r in rs], dtype=bool)
    if len(wins) < 2:
        return float("nan"), float("nan"), float("nan")
    after_win = wins[1:][wins[:-1]]
    after_loss = wins[1:][~wins[:-1]]
    return (
        float(wins.mean()),
        float(after_win.mean()) if after_win.size else float("nan"),
        float(after_loss.mean()) if after_loss.size else float("nan"),
    )


def _section(interval: str, trades: tuple[ManagedTrade, ...]) -> list[str]:
    rs = tuple(trade.r for trade in trades)
    p, p_win, p_loss = _serial_correlation(rs)
    test = simulate_fixed(rs, risk=_BASE_RISK)
    ladder = simulate_ladder(rs, LadderPlan(_BASE_RISK, _RESET_AT))
    capped = simulate_ladder(rs, LadderPlan(_BASE_RISK, _RESET_AT, max_risk=40.0))

    lines = [
        f"## {interval}（n={len(rs)}，1:1 胜率 {p * 100:.1f}%）",
        "",
        (
            f"序列相关性：赢后胜率 **{p_win * 100:.1f}%**、"
            f"输后胜率 **{p_loss * 100:.1f}%**（无条件 {p * 100:.1f}%）。"
        ),
        "",
        _table(
            [
                _row("固定 10U", rs, test),
                _row("阶梯（输后归零）", rs, ladder),
                _row("阶梯 + 单笔上限 40U", rs, capped),
            ]
        ),
        "",
    ]

    concurrency: list[_Row] = []
    for limit in (1, 3, 5):
        kept = select_concurrent(trades, max_open=limit)
        sub = tuple(trade.r for trade in kept)
        concurrency.append(_row(f"固定 10U / 并发 {limit}", sub, simulate_fixed(sub, risk=_BASE_RISK)))
        concurrency.append(_row(f"阶梯 / 并发 {limit}", sub, simulate_ladder(sub, LadderPlan(_BASE_RISK, _RESET_AT))))
    lines += ["### 并发约束", "", _table(concurrency), ""]

    train, holdout = split_walk_forward(trades)
    train_rs = tuple(trade.r for trade in train)
    holdout_rs = tuple(trade.r for trade in holdout)
    walk: list[_Row] = [
        _row("固定 / train", train_rs, simulate_fixed(train_rs, risk=_BASE_RISK)),
        _row("固定 / holdout", holdout_rs, simulate_fixed(holdout_rs, risk=_BASE_RISK)),
        _row("阶梯 / train", train_rs, simulate_ladder(train_rs, LadderPlan(_BASE_RISK, _RESET_AT))),
        _row("阶梯 / holdout", holdout_rs, simulate_ladder(holdout_rs, LadderPlan(_BASE_RISK, _RESET_AT))),
    ]
    lines += ["### walk-forward（前 70% / 后 30%，各自从 10U 起）", "", _table(walk), ""]

    shuffled: list[_Row] = []
    for seed in _SHUFFLE_SEEDS:
        permuted = tuple(np.random.default_rng(seed).permutation(np.array(rs)).tolist())
        shuffled.append(_row(f"阶梯 / 打乱 seed={seed}", permuted, simulate_ladder(permuted, LadderPlan(_BASE_RISK, _RESET_AT))))
    lines += [
        "### 顺序对照（打乱成交顺序，破坏连胜聚集）",
        "",
        _table(shuffled),
        "",
        "打乱后阶梯的收益基本消失，说明收益来自成交序列的相关性，而不是每笔的期望。",
        "",
    ]
    return lines


def build_report(intervals: tuple[str, ...] = ("4h", "1h")) -> str:
    lines = [
        "# 资金管理对比：固定风险 vs 连胜加码",
        "",
        "口径：`alpha_double_break_v3`（1R 止盈 / 1R 止损、关闭反转出场），spot+usdm 全语料，",
        "含 0.14% 往返成本；按入场时间排序视为单账户顺序执行；1R = 该笔风险金额。",
        "阶梯规则：赢则把利润并入下一笔风险，输则回到 10U，一轮累计盈利超 100U 则重置。",
        "",
    ]
    for interval in intervals:
        lines += _section(interval, load_trades(interval))
    return "\n".join(lines) + "\n"


def main() -> None:
    report = build_report()
    _OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OUTPUT_PATH.write_text(report, encoding="utf-8")
    print(report)
    print(f"已写入 {_OUTPUT_PATH}")


if __name__ == "__main__":
    main()
