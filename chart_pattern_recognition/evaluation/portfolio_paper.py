"""L5 组合 paper：把已结算的信号流翻译成账户曲线。

只做纸面组合，不接 live、不写台账、不改信号：

- 单笔风险 = 当前权益 × `risk_pct` × 回撤节流系数；
- 名义 = 风险 / `stop_pct`，受 `max_notional_pct` 限制（缩减风险，不改止损）；
- 并发、全组合风险、同向风险三重上限；
- 只在 `exit_time` 结算，权益已实现复利；回撤是已实现回撤，低估真实回撤。

口径：`.memory/44-trading-system.md` 第五节；对象见 `.memory/02-domain-model.md`。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .perp_bos_funding_report import load_samples

__all__ = [
    "EquityPoint",
    "PaperResult",
    "PortfolioSpec",
    "PortfolioTrade",
    "Position",
    "load_trades",
    "main",
    "render_markdown",
    "run",
    "size_position",
    "throttle_factor",
    "write_report",
]

SCHEMA = "portfolio-paper-v1"
_EPS = 1e-9
OUTPUT_DIR = Path(".data/trade-review")
OUTPUT_STEM = "PORTFOLIO_PAPER"


@dataclass(frozen=True, slots=True)
class PortfolioTrade:
    """一笔已结算交易；`stop_pct` 是止损占价格的比例。"""

    symbol: str
    entry_time: int
    exit_time: int
    r_net: float
    stop_pct: float
    direction: int

    def __post_init__(self) -> None:
        if self.exit_time <= self.entry_time:
            raise ValueError(
                f"{self.symbol} 出场不晚于入场：{self.entry_time} → {self.exit_time}"
            )
        if not (math.isfinite(self.stop_pct) and self.stop_pct > 0.0):
            raise ValueError(f"{self.symbol} 的 stop_pct 必须为正")
        if not math.isfinite(self.r_net):
            raise ValueError(f"{self.symbol} 的 r_net 必须有限")
        if self.direction not in (-1, 1):
            raise ValueError(f"{self.symbol} 的 direction 必须是 ±1")


@dataclass(frozen=True, slots=True)
class PortfolioSpec:
    """冻结的组合规则；改动任一字段即新版本。"""

    initial_equity: float = 1000.0
    risk_pct: float = 0.01
    max_positions: int = 3
    max_total_risk: float = 0.03
    max_side_risk: float = 0.02
    max_notional_pct: float = 1.0
    throttle: tuple[float, float] = (0.10, 0.20)

    def __post_init__(self) -> None:
        if self.initial_equity <= 0.0:
            raise ValueError("initial_equity 必须为正")
        if not 0.0 < self.risk_pct <= 1.0:
            raise ValueError("risk_pct 必须在 (0,1]")
        if self.max_positions < 1:
            raise ValueError("max_positions 必须 >= 1")
        if not 0.0 < self.max_total_risk <= 10.0:
            raise ValueError("max_total_risk 必须在 (0,10]")
        if not 0.0 < self.max_side_risk <= 10.0:
            raise ValueError("max_side_risk 必须在 (0,10]")
        if self.max_notional_pct <= 0.0:
            raise ValueError("max_notional_pct 必须为正")
        half, stop = self.throttle
        if not 0.0 < half <= stop <= 1.0:
            raise ValueError("throttle 必须是 0 < 半仓阈值 <= 停仓阈值 <= 1")


@dataclass(frozen=True, slots=True)
class Position:
    """一个已开仓。"""

    trade: PortfolioTrade
    risk_amount: float
    notional: float
    effective_risk_pct: float


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """一次结算后的已实现权益。"""

    time: int
    equity: float
    drawdown: float


@dataclass(frozen=True, slots=True)
class PaperResult:
    """一次组合 paper 的结果。"""

    taken: int
    skipped: int
    skips_by_reason: dict[str, int]
    equity: tuple[EquityPoint, ...]
    final_equity: float
    max_drawdown: float


def throttle_factor(drawdown: float, thresholds: tuple[float, float]) -> float:
    """按已实现回撤返回仓位系数：0 / 0.5 / 1。"""
    half, stop = thresholds
    if drawdown >= stop - _EPS:
        return 0.0
    if drawdown >= half - _EPS:
        return 0.5
    return 1.0


def size_position(
    *,
    equity: float,
    risk_pct: float,
    stop_pct: float,
    max_notional_pct: float,
) -> tuple[float, float]:
    """返回 (风险金额, 名义仓位)；名义超限时缩减风险金额。"""
    if equity <= 0.0 or risk_pct <= 0.0 or stop_pct <= 0.0:
        raise ValueError("equity / risk_pct / stop_pct 必须为正")
    amount = equity * risk_pct
    notional = amount / stop_pct
    cap = equity * max_notional_pct
    if notional > cap:
        notional = cap
        amount = notional * stop_pct
    return amount, notional


def run(
    spec: PortfolioSpec, trades: Sequence[PortfolioTrade]
) -> PaperResult:
    """按入场时间顺序跑一遍；同一时刻按 symbol、方向排序，保证确定性。"""
    queue = sorted(
        trades, key=lambda item: (item.entry_time, item.symbol, item.direction)
    )
    open_positions: list[Position] = []
    equity = spec.initial_equity
    peak = equity
    points: list[EquityPoint] = []
    taken = 0
    skips: dict[str, int] = {}

    def settle_due(limit: int) -> None:
        nonlocal equity, peak
        due = [item for item in open_positions if item.trade.exit_time <= limit]
        due.sort(key=lambda item: (item.trade.exit_time, item.trade.symbol))
        for item in due:
            equity += item.risk_amount * item.trade.r_net
            drawdown = 1.0 - equity / peak if peak > 0.0 else 0.0
            peak = max(peak, equity)
            points.append(
                EquityPoint(
                    time=item.trade.exit_time,
                    equity=equity,
                    drawdown=drawdown,
                )
            )
            open_positions.remove(item)

    for trade in queue:
        settle_due(trade.entry_time)
        factor = throttle_factor(
            1.0 - equity / peak if peak > 0.0 else 0.0, spec.throttle
        )
        if factor == 0.0:
            _skip(skips, "throttle")
            continue
        if len(open_positions) >= spec.max_positions:
            _skip(skips, "slots")
            continue
        amount, notional = size_position(
            equity=equity,
            risk_pct=spec.risk_pct * factor,
            stop_pct=trade.stop_pct,
            max_notional_pct=spec.max_notional_pct,
        )
        total_risk = sum(item.risk_amount for item in open_positions)
        if total_risk + amount > equity * spec.max_total_risk + 1e-12:
            _skip(skips, "total_risk")
            continue
        side_risk = sum(
            item.risk_amount
            for item in open_positions
            if item.trade.direction == trade.direction
        )
        if side_risk + amount > equity * spec.max_side_risk + 1e-12:
            _skip(skips, "side_risk")
            continue
        open_positions.append(
            Position(
                trade=trade,
                risk_amount=amount,
                notional=notional,
                effective_risk_pct=spec.risk_pct * factor,
            )
        )
        taken += 1

    settle_due(1 << 62)
    final = points[-1].equity if points else spec.initial_equity
    max_drawdown = max((item.drawdown for item in points), default=0.0)
    return PaperResult(
        taken=taken,
        skipped=sum(skips.values()),
        skips_by_reason=dict(sorted(skips.items())),
        equity=tuple(points),
        final_equity=final,
        max_drawdown=max_drawdown,
    )


def load_trades(direction: int = -1) -> tuple[PortfolioTrade, ...]:
    """读永续 4h BOS 样本（含资金费），只保留指定方向。"""
    samples, _ = load_samples()
    return tuple(
        PortfolioTrade(
            symbol=item.symbol,
            entry_time=item.entry_time,
            exit_time=item.exit_time,
            r_net=item.r_net,
            stop_pct=item.risk_pct,
            direction=item.direction,
        )
        for item in samples
        if item.direction == direction and item.risk_pct > 0.0
    )


def render_markdown(
    constrained: PaperResult,
    baseline: PaperResult,
    spec: PortfolioSpec,
    *,
    n_trades: int,
    generated_at: str,
) -> str:
    """渲染 paper 报告；先写定位与限制，再给对照。"""
    lines = [
        "# L5 组合 paper（`portfolio-paper-v1`）",
        "",
        "- 口径：`.memory/44-trading-system.md` 第五节",
        "- 输入：USDT-M 4h BOS 空头样本（含 14bp 与真实资金费，来自 R-PERP-BOS-001）",
        "- **paper，不是证据**：不写台账、不接 live、不改任何信号定义",
        "- 结算只在出场时间发生：回撤是已实现回撤，低估真实回撤",
        f"- 生成于 {generated_at}",
        "",
        "## 规则（约束版）",
        "",
        (
            f"- 初始权益 ${spec.initial_equity:,.0f}；"
            f"单笔风险 {spec.risk_pct:.1%}"
        ),
        (
            f"- 并发 ≤ {spec.max_positions}；全组合风险 ≤ "
            f"{spec.max_total_risk:.0%}；同向风险 ≤ {spec.max_side_risk:.0%}"
        ),
        (
            f"- 名义 ≤ {spec.max_notional_pct:.0%} 权益；"
            "超限缩减风险，不改止损"
        ),
        (
            f"- 回撤 ≥ {spec.throttle[0]:.0%} 半仓、"
            f"≥ {spec.throttle[1]:.0%} 停新仓"
        ),
        "",
        "## 结果对照",
        "",
        "| 项 | 约束版 | 无约束（每笔 1% 风险） |",
        "| --- | ---: | ---: |",
        f"| 输入交易 | {n_trades} | {n_trades} |",
        f"| 实际开仓 | {constrained.taken} | {baseline.taken} |",
        f"| 跳过 | {constrained.skipped} | {baseline.skipped} |",
        (
            f"| 期末权益 | ${constrained.final_equity:,.2f} | "
            f"${baseline.final_equity:,.2f} |"
        ),
        (
            "| 总收益 | "
            f"{constrained.final_equity / spec.initial_equity - 1.0:+.2%} | "
            f"{baseline.final_equity / spec.initial_equity - 1.0:+.2%} |"
        ),
        (
            f"| 最大回撤 | {constrained.max_drawdown:.2%} | "
            f"{baseline.max_drawdown:.2%} |"
        ),
        "",
        "## 跳过原因（约束版）",
        "",
        "| 原因 | 次数 |",
        "| --- | ---: |",
    ]
    if constrained.skips_by_reason:
        for reason, count in constrained.skips_by_reason.items():
            lines.append(f"| {reason} | {count} |")
    else:
        lines.append("| — | 0 |")

    lines += [
        "",
        "## 判读",
        "",
        "- 约束版与无约束版的差额，就是风险预算的代价：它换来的是回撤与并发上限。",
        (
            "- 回撤 ≈ 单笔风险 × 10–15 倍：1% 风险对应的现实回撤就是 10–15%，"
            "不是 1%。"
        ),
        (
            "- 单方向样本里 `side_risk` 先于 `slots` 触发：三个仓位不是三次分散，"
            "而是同一笔空头风险的三份。"
        ),
        "- 样本只有 200 笔上下且高度重叠；期末权益的差异不能被读成策略优劣。",
        "- 未计保证金、强平、借币与滑点分布；`r_net` 已含 14bp 与资金费。",
        (
            "- 空头样本来自已看过的窗口，不是 OOS；本报告只验证"
            "“仓位层能不能跑通”，不验证 edge。"
        ),
    ]
    return "\n".join(lines) + "\n"


def write_report(
    constrained: PaperResult,
    baseline: PaperResult,
    spec: PortfolioSpec,
    *,
    n_trades: int,
    directory: Path = OUTPUT_DIR,
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(UTC).isoformat()
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(
        render_markdown(
            constrained,
            baseline,
            spec,
            n_trades=n_trades,
            generated_at=generated_at,
        ),
        encoding="utf-8",
    )
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "generated_at": generated_at,
                "n_trades": n_trades,
                "spec": {
                    "initial_equity": spec.initial_equity,
                    "risk_pct": spec.risk_pct,
                    "max_positions": spec.max_positions,
                    "max_total_risk": spec.max_total_risk,
                    "max_side_risk": spec.max_side_risk,
                    "max_notional_pct": spec.max_notional_pct,
                    "throttle": list(spec.throttle),
                },
                "constrained": _result_dict(constrained, spec.initial_equity),
                "baseline": _result_dict(baseline, spec.initial_equity),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main() -> None:
    spec = PortfolioSpec()
    loose = PortfolioSpec(
        max_positions=1_000,
        max_total_risk=10.0,
        max_side_risk=10.0,
        throttle=(1.0, 1.0),
    )
    trades = load_trades(direction=-1)
    constrained = run(spec, trades)
    baseline = run(loose, trades)
    path = write_report(
        constrained, baseline, spec, n_trades=len(trades)
    )
    print(f"written: {path}")
    for name, result in (("constrained", constrained), ("baseline", baseline)):
        print(
            f"{name:<12} taken {result.taken:<4} skipped {result.skipped:<4} "
            f"final ${result.final_equity:,.2f} "
            f"dd {result.max_drawdown:.1%} {result.skips_by_reason}"
        )


def _skip(skips: dict[str, int], reason: str) -> None:
    skips[reason] = skips.get(reason, 0) + 1


def _result_dict(
    result: PaperResult, initial_equity: float
) -> dict[str, object]:
    return {
        "taken": result.taken,
        "skipped": result.skipped,
        "skips_by_reason": result.skips_by_reason,
        "final_equity": result.final_equity,
        "total_return": result.final_equity / initial_equity - 1.0,
        "max_drawdown": result.max_drawdown,
        "equity": [
            {"time": item.time, "equity": item.equity, "drawdown": item.drawdown}
            for item in result.equity
        ],
    }


if __name__ == "__main__":
    main()
