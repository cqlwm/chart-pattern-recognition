"""纽约开盘区间突破（ORB-NY）诊断报告。

预注册见 `.memory/54-preregistration-orb-ny.md`。

- 8 个 USDT 永续 5m，2025-01 → 2026-12；
- 主时段 NY 09:30 ET，安慰剂 05:30 / 13:30 / 伦敦 03:00 ET；
- 同一套冻结规则；输出胜率、净均值 R、季度 block bootstrap CI、广度、
  2025/2026 分层与 NY 对安慰剂的 lift；
- 只做诊断：不写 evidence、不追加台账、不注册策略。

输出：`.data/trade-review/ORB_NY_{market}_5m.md/.json`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind
from ..analysis.session_range import (
    DEFAULT_ORB_SPEC,
    OrbTrade,
    SessionRangeSpec,
    detect_session_ranges,
    find_breakout,
    local_session,
    simulate_orb_trade,
)
from ..core.atr import atr_series
from ..core.instruments import Market
from .corpus import market_path

__all__ = [
    "OrbCoverage",
    "OrbGate",
    "OrbLift",
    "OrbSummary",
    "decide_verdict",
    "evaluate_gate",
    "load_bars",
    "main",
    "placebo_lift",
    "quarterly_bootstrap_ci",
    "render_markdown",
    "scan_symbol",
    "summarize_trades",
]

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_DEFAULT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_REQUIRED_COLUMNS = ("time", "high", "low", "close")
_REWARDS = (1.0, 2.0, 3.0)
_PLACEBO_SESSIONS = ("pre_ny", "post_ny", "london")
_SESSION_SPECS: tuple[SessionRangeSpec, ...] = (
    DEFAULT_ORB_SPEC,
    replace(DEFAULT_ORB_SPEC, label="pre_ny", start_minute=330),
    replace(DEFAULT_ORB_SPEC, label="post_ny", start_minute=810),
    replace(DEFAULT_ORB_SPEC, label="london", start_minute=180),
)
_SESSION_LABELS = {
    "ny": "NY 09:30",
    "pre_ny": "安慰剂 05:30",
    "post_ny": "安慰剂 13:30",
    "london": "安慰剂 03:00（伦敦）",
}


@dataclass(frozen=True, slots=True)
class OrbCoverage:
    """一个时段 × 品种的区间与入场覆盖。"""

    session: str
    symbol: str
    days: int
    ranges: int
    entries: int


@dataclass(frozen=True, slots=True)
class OrbSummary:
    """一个时段 × 目标倍数的结果摘要。"""

    session: str
    reward_r: float
    n: int
    wins: int
    win_rate: float | None
    mean_r_net: float | None
    mean_cost_r: float | None
    ci_low: float | None
    ci_high: float | None
    breadth: int
    symbols: int
    y2025_n: int
    y2025_win_rate: float | None
    y2025_mean_r: float | None
    y2026_n: int
    y2026_win_rate: float | None
    y2026_mean_r: float | None


@dataclass(frozen=True, slots=True)
class OrbLift:
    """NY 与三个安慰剂时段平均值的差。"""

    reward_r: float
    ny_mean_r_net: float | None
    placebo_mean_r_net: float | None
    mean_r_lift: float | None
    ny_win_rate: float | None
    placebo_win_rate: float | None
    win_rate_lift: float | None


@dataclass(frozen=True, slots=True)
class OrbGate:
    """2R 主判据的升级闸门。"""

    reward_r: float
    n_ok: bool
    mean_positive: bool
    ci_positive: bool
    breadth_ok: bool
    beats_placebo: bool
    sign_consistent: bool
    passed: bool


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    *,
    sessions: Sequence[SessionRangeSpec] = _SESSION_SPECS,
    atr_period: int = 8,
    rewards: Sequence[float] = _REWARDS,
) -> tuple[tuple[OrbTrade, ...], tuple[OrbCoverage, ...]]:
    """扫描一个品种的四个时段，返回 1R/2R/3R 成交与覆盖。"""
    if not sessions:
        raise ValueError("sessions 不能为空")
    if not rewards:
        raise ValueError("rewards 不能为空")
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")
    if atr_period <= 0:
        raise ValueError("atr_period 必须 > 0")

    ordered = bars.sort_values("time").reset_index(drop=True)
    times = ordered["time"].to_numpy(dtype=np.int64)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=atr_period)

    dates, _ = local_session(times, spec=sessions[0])
    days = int(np.unique(dates).size) if dates.size else 0

    trades: list[OrbTrade] = []
    coverages: list[OrbCoverage] = []
    for spec in sessions:
        ranges = detect_session_ranges(times, high, low, spec=spec)
        entries = 0
        for session_range in ranges:
            breakout = find_breakout(session_range, times, close, atr, spec=spec)
            if breakout is None:
                continue
            entries += 1
            for reward in rewards:
                trades.append(
                    simulate_orb_trade(
                        symbol,
                        breakout,
                        times,
                        high,
                        low,
                        close,
                        reward_r=reward,
                        spec=spec,
                    )
                )
        coverages.append(
            OrbCoverage(
                session=spec.label,
                symbol=symbol,
                days=days,
                ranges=len(ranges),
                entries=entries,
            )
        )
    return tuple(trades), tuple(coverages)


def summarize_trades(
    trades: Sequence[OrbTrade],
    *,
    session: str,
    reward_r: float,
    breadth_min_n: int = 10,
    n_boot: int = 2000,
    seed: int = 7,
) -> OrbSummary:
    """汇总一个时段 × 目标倍数；只统计已判定交易。"""
    if breadth_min_n < 1:
        raise ValueError("breadth_min_n 必须 >= 1")
    rows = [
        trade
        for trade in trades
        if trade.session == session
        and math.isclose(trade.reward_r, reward_r)
        and trade.r_net is not None
    ]
    values = [trade.r_net for trade in rows if trade.r_net is not None]
    wins = sum(1 for trade in rows if trade.outcome is BarrierKind.TARGET)
    win_rate = wins / len(rows) if rows else None
    mean_r_net = (
        float(np.mean(np.asarray(values, dtype=np.float64))) if values else None
    )
    mean_cost_r = (
        float(
            np.mean(
                np.asarray([trade.cost_r for trade in rows], dtype=np.float64)
            )
        )
        if rows
        else None
    )

    by_symbol: dict[str, list[float]] = defaultdict(list)
    for trade in rows:
        assert trade.r_net is not None
        by_symbol[trade.symbol].append(trade.r_net)
    breadth = sum(
        1
        for symbol_values in by_symbol.values()
        if len(symbol_values) >= breadth_min_n
        and float(np.mean(np.asarray(symbol_values, dtype=np.float64))) > 0.0
    )

    y2025 = [trade for trade in rows if trade.breakout.range.session_date.year == 2025]
    y2026 = [trade for trade in rows if trade.breakout.range.session_date.year == 2026]
    ci_low, ci_high = quarterly_bootstrap_ci(rows, n_boot=n_boot, seed=seed)
    return OrbSummary(
        session=session,
        reward_r=reward_r,
        n=len(rows),
        wins=wins,
        win_rate=win_rate,
        mean_r_net=mean_r_net,
        mean_cost_r=mean_cost_r,
        ci_low=ci_low,
        ci_high=ci_high,
        breadth=breadth,
        symbols=len(by_symbol),
        y2025_n=len(y2025),
        y2025_win_rate=_win_rate(y2025),
        y2025_mean_r=_mean_r(y2025),
        y2026_n=len(y2026),
        y2026_win_rate=_win_rate(y2026),
        y2026_mean_r=_mean_r(y2026),
    )


def quarterly_bootstrap_ci(
    trades: Sequence[OrbTrade],
    *,
    n_boot: int = 2000,
    seed: int = 7,
) -> tuple[float | None, float | None]:
    """按季度聚类重采样净 R 均值的 95% 区间。"""
    if n_boot < 1:
        raise ValueError("n_boot 必须 >= 1")
    groups: dict[tuple[int, int], list[float]] = defaultdict(list)
    for trade in trades:
        if trade.r_net is None:
            continue
        moment = trade.breakout.range.session_date
        groups[(moment.year, (moment.month - 1) // 3 + 1)].append(trade.r_net)
    if not groups:
        return None, None
    keys = sorted(groups)
    sums = np.asarray(
        [math.fsum(groups[key]) for key in keys], dtype=np.float64
    )
    counts = np.asarray([len(groups[key]) for key in keys], dtype=np.float64)
    if len(keys) == 1:
        value = float(sums[0] / counts[0])
        return value, value
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for index in range(n_boot):
        picks = rng.integers(0, len(keys), len(keys))
        draws[index] = float(sums[picks].sum() / counts[picks].sum())
    low, high = np.percentile(draws, [2.5, 97.5])
    return float(low), float(high)


def placebo_lift(
    summaries: Sequence[OrbSummary],
    *,
    reward_r: float,
    ny_session: str = "ny",
    placebo_sessions: Sequence[str] = _PLACEBO_SESSIONS,
) -> OrbLift:
    """NY 与安慰剂时段平均净 R / 胜率之差。"""
    by_session = {
        summary.session: summary
        for summary in summaries
        if math.isclose(summary.reward_r, reward_r)
    }
    ny = by_session.get(ny_session)
    placebos = [
        by_session[name] for name in placebo_sessions if name in by_session
    ]
    ny_mean = ny.mean_r_net if ny is not None else None
    ny_win = ny.win_rate if ny is not None else None
    placebo_means = [
        summary.mean_r_net
        for summary in placebos
        if summary.mean_r_net is not None
    ]
    placebo_wins = [
        summary.win_rate for summary in placebos if summary.win_rate is not None
    ]
    placebo_mean = (
        float(np.mean(np.asarray(placebo_means, dtype=np.float64)))
        if placebo_means
        else None
    )
    placebo_win = (
        float(np.mean(np.asarray(placebo_wins, dtype=np.float64)))
        if placebo_wins
        else None
    )
    return OrbLift(
        reward_r=reward_r,
        ny_mean_r_net=ny_mean,
        placebo_mean_r_net=placebo_mean,
        mean_r_lift=(
            ny_mean - placebo_mean
            if ny_mean is not None and placebo_mean is not None
            else None
        ),
        ny_win_rate=ny_win,
        placebo_win_rate=placebo_win,
        win_rate_lift=(
            ny_win - placebo_win
            if ny_win is not None and placebo_win is not None
            else None
        ),
    )


def evaluate_gate(
    ny: OrbSummary,
    lift: OrbLift,
    *,
    min_n: int = 200,
    min_breadth: int = 5,
) -> OrbGate:
    """按预注册的 6 条升级门槛逐项检查。"""
    n_ok = ny.n >= min_n
    mean_positive = ny.mean_r_net is not None and ny.mean_r_net > 0.0
    ci_positive = ny.ci_low is not None and ny.ci_low > 0.0
    breadth_ok = ny.breadth >= min_breadth
    beats_placebo = lift.mean_r_lift is not None and lift.mean_r_lift > 0.0
    y2025 = ny.y2025_mean_r
    y2026 = ny.y2026_mean_r
    sign_consistent = (
        y2025 is not None
        and y2026 is not None
        and y2025 != 0.0
        and y2026 != 0.0
        and (y2025 > 0.0) == (y2026 > 0.0)
    )
    passed = all(
        (
            n_ok,
            mean_positive,
            ci_positive,
            breadth_ok,
            beats_placebo,
            sign_consistent,
        )
    )
    return OrbGate(
        reward_r=ny.reward_r,
        n_ok=n_ok,
        mean_positive=mean_positive,
        ci_positive=ci_positive,
        breadth_ok=breadth_ok,
        beats_placebo=beats_placebo,
        sign_consistent=sign_consistent,
        passed=passed,
    )


def decide_verdict(
    ny: OrbSummary,
    lift: OrbLift,
    gate: OrbGate,
) -> str:
    """按预注册顺序给出诊断结论；旧样本通过也只算 PASS，不是晋级。"""
    if ny.n == 0:
        return "NO SAMPLE（无交易）"
    if lift.mean_r_lift is None or lift.mean_r_lift <= 0.0:
        return "KILLED（NY 未优于安慰剂）"
    if ny.mean_r_net is None or ny.mean_r_net <= 0.0:
        return "KILLED（2R 净均值 ≤ 0）"
    if ny.ci_low is None or ny.ci_low <= 0.0:
        return "KILLED（季度 bootstrap CI 下界 ≤ 0）"
    if not (gate.n_ok and gate.breadth_ok and gate.sign_consistent):
        return "HOLD（样本量 / 广度 / 年度一致性不足）"
    return "PASS（旧样本诊断；需 forward 确认）"


def load_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
    market: Market,
) -> pd.DataFrame | None:
    """只读本地 parquet；缺缓存返回 None。"""
    path = market_path(symbol, interval, market, data_dir=data_dir)
    if not path.exists():
        return None
    return pd.read_parquet(path).reset_index(drop=True)


def render_markdown(
    *,
    market: str,
    generated_at: str,
    sessions: Sequence[SessionRangeSpec],
    coverages: Sequence[OrbCoverage],
    summaries: Sequence[OrbSummary],
    lifts: Sequence[OrbLift],
    gates: Sequence[OrbGate],
    verdict_text: str,
) -> str:
    """渲染诊断报告。"""
    lines: list[str] = [
        f"# 纽约开盘区间突破（ORB-NY，5m，{market}）",
        "",
        f"- 生成时间：{generated_at}",
        "- 规则版本：`orb-ny-v1`（预注册 `.memory/54-preregistration-orb-ny.md`）",
        "- 区间：09:30–10:30 ET 的 5m 最高 / 最低；不足 12 根或区间有缺口则跳过",
        "- 入场：10:30–12:00 ET 首个 5m 收盘突破；入场 = 突破根收盘",
        "- 止损：对侧区间边界；风险 0.5–3 ATR(8)；2R 主判据",
        "- 时间屏障：60 根 5m 或当日 16:00 ET 取早；同根双触按止损；14bp 往返",
        "- 安慰剂：05:30 / 13:30 / 伦敦 03:00 ET 的同规则 60 分钟区间",
        "",
        (
            "> 旧样本（2025-01 → 2026-12）诊断，不是证据；"
            "冻结日 2026-12-10 后才计入 forward。"
        ),
        "",
        "## 覆盖",
        "",
        "| 时段 | 品种数 | 交易日 | 有效区间 | 入场 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for spec in sessions:
        rows = [
            coverage
            for coverage in coverages
            if coverage.session == spec.label
        ]
        lines.append(
            f"| {_session_label(spec.label)} | {len(rows)} | "
            f"{rows[0].days if rows else 0} | "
            f"{sum(item.ranges for item in rows)} | "
            f"{sum(item.entries for item in rows)} |"
        )

    lines.extend(
        [
            "",
            "## 结果（1R / 2R / 3R）",
            "",
            (
                "| 时段 | 目标 | n | 胜率 | 净均值 R | 成本/R | 季度 95% CI | "
                "广度 | 2025 n / 胜率 / 净R | 2026 n / 胜率 / 净R |"
            ),
            "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- |",
        ]
    )
    for summary in summaries:
        lines.append(_summary_row(summary))

    lines.extend(
        [
            "",
            "## NY vs 安慰剂",
            "",
            (
                "| 目标 | NY 净R | 安慰剂均值 | 净R lift | NY 胜率 | "
                "安慰剂胜率 | 胜率 lift |"
            ),
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for lift in lifts:
        lines.append(
            f"| {lift.reward_r:g}R | {_num(lift.ny_mean_r_net)} | "
            f"{_num(lift.placebo_mean_r_net)} | {_num(lift.mean_r_lift)} | "
            f"{_pct(lift.ny_win_rate)} | {_pct(lift.placebo_win_rate)} | "
            f"{_pct(lift.win_rate_lift)} |"
        )

    ny_2r = _find_summary(summaries, "ny", 2.0)
    lift_2r = _find_lift(lifts, 2.0)
    gate_2r = _find_gate(gates, 2.0)
    lines.extend(
        [
            "",
            "## 升级门槛（2R 主判据）",
            "",
            f"- {_check(gate_2r.n_ok)} n ≥ 200：n = {ny_2r.n}",
            (
                f"- {_check(gate_2r.mean_positive)} 2R 净均值 > 0："
                f"{_num(ny_2r.mean_r_net)}"
            ),
            (
                f"- {_check(gate_2r.ci_positive)} 季度 bootstrap 95% CI 下界 > 0："
                f"{_num(ny_2r.ci_low)}"
            ),
            (
                f"- {_check(gate_2r.breadth_ok)} 广度 ≥ 5/8："
                f"{ny_2r.breadth}/{ny_2r.symbols}"
            ),
            (
                f"- {_check(gate_2r.beats_placebo)} NY 2R 净均值 > 安慰剂平均："
                f"lift = {_num(lift_2r.mean_r_lift)}"
            ),
            (
                f"- {_check(gate_2r.sign_consistent)} 2025/2026 同号："
                f"{_num(ny_2r.y2025_mean_r)} / {_num(ny_2r.y2026_mean_r)}"
            ),
            "",
            f"**判定**：{verdict_text}",
            "",
            "## 读法与限制",
            "",
            "1. 旧样本诊断，不是证据；预注册冻结参数未调。",
            "2. 入场只用 5m 收盘突破，不使用盘中触价。",
            "3. 未加趋势 / 波动 / 成交量过滤器；第一版只测纯 ORB。",
            "4. 周末与节假日未剔除（crypto 24/7）；预注册未规定剔除。",
            "5. 安慰剂 lift 是主判据；没有 lift 的正净值可能只是 beta。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="纽约开盘区间突破（ORB-NY，5m）诊断"
    )
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default=",".join(_DEFAULT_SYMBOLS))
    args = parser.parse_args(argv)

    market = Market(args.market)
    symbols = [
        item.strip().upper()
        for item in str(args.symbols).split(",")
        if item.strip()
    ]
    trades: list[OrbTrade] = []
    coverages: list[OrbCoverage] = []
    missing: list[str] = []
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, "5m", market)
        if bars is None:
            missing.append(symbol)
            continue
        symbol_trades, symbol_coverages = scan_symbol(symbol, bars)
        trades.extend(symbol_trades)
        coverages.extend(symbol_coverages)
    if not coverages:
        print("没有可用行情")
        return 0

    summaries = tuple(
        summarize_trades(trades, session=spec.label, reward_r=reward)
        for spec in _SESSION_SPECS
        for reward in _REWARDS
    )
    lifts = tuple(
        placebo_lift(summaries, reward_r=reward) for reward in _REWARDS
    )
    gates = tuple(
        evaluate_gate(
            _find_summary(summaries, "ny", reward),
            _find_lift(lifts, reward),
        )
        for reward in _REWARDS
    )
    verdict_text = decide_verdict(
        _find_summary(summaries, "ny", 2.0),
        _find_lift(lifts, 2.0),
        _find_gate(gates, 2.0),
    )
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        market=market.value,
        generated_at=generated_at,
        sessions=_SESSION_SPECS,
        coverages=coverages,
        summaries=summaries,
        lifts=lifts,
        gates=gates,
        verdict_text=verdict_text,
    )
    payload = {
        "generated_at": generated_at,
        "market": market.value,
        "spec": asdict(DEFAULT_ORB_SPEC),
        "sessions": [asdict(spec) for spec in _SESSION_SPECS],
        "missing_symbols": missing,
        "coverage": [asdict(item) for item in coverages],
        "summaries": [asdict(item) for item in summaries],
        "lifts": [asdict(item) for item in lifts],
        "gates": [asdict(item) for item in gates],
        "verdict": verdict_text,
        "trades": [_trade_payload(trade) for trade in trades],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"ORB_NY_{market.value}_5m"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"ORB-NY 诊断已写入 {markdown_path} 与 {json_path}")
    return 0


def _win_rate(trades: Sequence[OrbTrade]) -> float | None:
    if not trades:
        return None
    return sum(1 for trade in trades if trade.outcome is BarrierKind.TARGET) / len(
        trades
    )


def _mean_r(trades: Sequence[OrbTrade]) -> float | None:
    values = [trade.r_net for trade in trades if trade.r_net is not None]
    if not values:
        return None
    return float(np.mean(np.asarray(values, dtype=np.float64)))


def _find_summary(
    summaries: Sequence[OrbSummary],
    session: str,
    reward_r: float,
) -> OrbSummary:
    for summary in summaries:
        if summary.session == session and math.isclose(summary.reward_r, reward_r):
            return summary
    raise ValueError(f"缺少 summary：{session} / {reward_r}R")


def _find_lift(lifts: Sequence[OrbLift], reward_r: float) -> OrbLift:
    for lift in lifts:
        if math.isclose(lift.reward_r, reward_r):
            return lift
    raise ValueError(f"缺少 lift：{reward_r}R")


def _find_gate(gates: Sequence[OrbGate], reward_r: float) -> OrbGate:
    for gate in gates:
        if math.isclose(gate.reward_r, reward_r):
            return gate
    raise ValueError(f"缺少 gate：{reward_r}R")


def _trade_payload(trade: OrbTrade) -> dict[str, object]:
    return {
        "symbol": trade.symbol,
        "session": trade.session,
        "session_date": trade.breakout.range.session_date.isoformat(),
        "direction": trade.breakout.direction,
        "entry_time": trade.breakout.entry_time,
        "entry_price": trade.breakout.entry_price,
        "stop_price": trade.breakout.stop_price,
        "risk": trade.breakout.risk,
        "risk_atr": trade.breakout.risk_atr,
        "range_upper": trade.breakout.range.upper,
        "range_lower": trade.breakout.range.lower,
        "reward_r": trade.reward_r,
        "outcome": trade.outcome.value,
        "exit_time": trade.exit_time,
        "exit_price": trade.exit_price,
        "r_gross": trade.r_gross,
        "r_net": trade.r_net,
        "cost_r": trade.cost_r,
        "bars_held": trade.bars_held,
    }


def _summary_row(summary: OrbSummary) -> str:
    ci = "—"
    if summary.ci_low is not None and summary.ci_high is not None:
        ci = f"[{summary.ci_low:+.3f}, {summary.ci_high:+.3f}]"
    return (
        f"| {_session_label(summary.session)} | {summary.reward_r:g}R | "
        f"{summary.n} | {_pct(summary.win_rate)} | "
        f"{_num(summary.mean_r_net)} | {_num(summary.mean_cost_r)} | {ci} | "
        f"{summary.breadth}/{summary.symbols} | "
        f"{summary.y2025_n} / {_pct(summary.y2025_win_rate)} / "
        f"{_num(summary.y2025_mean_r)} | "
        f"{summary.y2026_n} / {_pct(summary.y2026_win_rate)} / "
        f"{_num(summary.y2026_mean_r)} |"
    )


def _session_label(session: str) -> str:
    return _SESSION_LABELS.get(session, session)


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.3f}"


def _check(value: bool) -> str:
    return "[x]" if value else "[ ]"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
