"""收敛内破未破外层低点：1:1 屏障成交与胜率统计。

口径见 `analysis/convergent_spring.py`：

- 结构 = 外层上升笔 + 至少 2 个递减高点 / 2 个递增低点的收敛结构 +
  跌破最近内部低点但仍高于外层低点的终低点 `LL`。
- 入场 = 终低点 `confirm_index` 那根 K 线的收盘价（确认根）。
- 止损 = 终低点价格；目标 = 入场 + reward_r × (入场 - 止损)，默认 1:1。
- 从确认根后一根开始逐根判定；同根同时触及止损与目标按止损；无时间屏障，
  数据结束仍未触发记 `open`，不进入胜率分母。
- 成本默认单边 5bp 手续费 + 2bp 滑点，往返 14bp；胜率是毛口径（目标是否先到），
  净均值 R 扣成本。

只做描述性统计：不写 evidence、不追加台账、不注册策略、不改变任何 Tier。

输出：`.data/trade-review/CONVERGENT_SPRING_{market}_{interval}[_R{reward_r}].md/.json`。
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from ..analysis.barriers import (
    DEFAULT_BARRIER_SPEC,
    BarrierKind,
    BarrierSpec,
    simulate_barrier_arrays,
)
from ..analysis.convergent_spring import (
    DEFAULT_CONVERGENT_SPRING_SPEC,
    ConvergentSpringSpec,
    detect_convergent_springs,
    spec_hash,
)
from ..atr import atr_series
from ..instruments import Market
from ..zigzag import ZigzagPivot, zigzag_indicator
from .corpus import market_path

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
_TRADE_COLUMNS = ("time", "high", "low", "close")
_REQUIRED_COLUMNS = ("time", "high", "low", "close", "volume")
_MIN_CONCLUSION_N = 30


@dataclass(frozen=True, slots=True)
class SpringTrade:
    """一次结构 × 1:1 屏障成交。"""

    symbol: str
    market: str
    interval: str
    pattern_id: str
    outer_low_index: int
    outer_low_time: int
    outer_low_price: float
    outer_high_index: int
    outer_high_time: int
    outer_high_price: float
    internal_high_count: int
    internal_low_count: int
    final_low_index: int
    final_low_time: int
    final_low_price: float
    confirm_index: int
    confirm_time: int
    entry: float
    stop: float
    target: float
    risk: float
    risk_pct: float
    risk_atr: float | None
    cost_r: float
    outcome: BarrierKind
    exit_index: int
    exit_time: int
    exit_price: float
    r_gross: float | None
    r_net: float | None
    bars_held: int


@dataclass(frozen=True, slots=True)
class SpringScan:
    """一个品种的检测与成交结果。"""

    events: int
    skipped_nonpositive_risk: int
    trades: tuple[SpringTrade, ...]


@dataclass(frozen=True, slots=True)
class SymbolCoverage:
    """一个品种的行情覆盖与结构计数。"""

    symbol: str
    bars: int
    start_time: int
    end_time: int
    confirmed_pivots: int
    events: int
    trades: int
    skipped_nonpositive_risk: int


@dataclass(frozen=True, slots=True)
class SpringSummary:
    """一组成交的胜率与风险摘要。"""

    symbol: str
    events: int
    resolved: int
    wins: int
    open: int
    win_rate: float | None
    ci_low: float | None
    ci_high: float | None
    mean_r_gross: float | None
    mean_r_net: float | None
    median_r_net: float | None
    mean_cost_r: float | None
    mean_risk_atr: float | None
    mean_risk_pct: float | None


def build_spring_scan(
    symbol: str,
    pivots: Sequence[ZigzagPivot],
    bars: pd.DataFrame,
    atr: ArrayLike,
    *,
    market: str,
    interval: str,
    settled_index: int,
    spec: ConvergentSpringSpec = DEFAULT_CONVERGENT_SPRING_SPEC,
    barrier_spec: BarrierSpec = DEFAULT_BARRIER_SPEC,
    reward_r: float = 1.0,
) -> SpringScan:
    """检测结构并按 `reward_r : 1` 屏障模拟成交。

    `barrier_spec.max_hold_bars` 会被替换为行情长度，表示**无时间屏障**：
    只等止损或目标，数据结束仍未触发记 `open`。

    Raises
    ------
    ValueError
        行情缺列、为空，ATR 长度与行情不一致，或 `reward_r <= 0`。
    """
    if not math.isfinite(reward_r) or reward_r <= 0.0:
        raise ValueError("reward_r 必须为有限正数")
    missing = [name for name in _TRADE_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")

    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    if high.shape != low.shape or high.shape != close.shape:
        raise ValueError("high/low/close 长度必须一致")
    if atr_arr.shape[0] != high.shape[0]:
        raise ValueError("ATR 长度必须与行情一致")

    events = detect_convergent_springs(
        pivots,
        settled_index=settled_index,
        spec=spec,
    )
    barrier = BarrierSpec(
        max_hold_bars=int(high.shape[0]),
        fee=barrier_spec.fee,
        slippage=barrier_spec.slippage,
    )

    trades: list[SpringTrade] = []
    skipped = 0
    for event in events:
        entry_index = event.entry_index
        entry = float(close[entry_index])
        stop = event.stop_price
        risk = entry - stop
        if not math.isfinite(risk) or risk <= 0.0:
            skipped += 1
            continue
        target = entry + reward_r * risk
        outcome = simulate_barrier_arrays(
            high,
            low,
            close,
            trigger_index=entry_index,
            direction=1,
            entry=entry,
            stop=stop,
            target=target,
            spec=barrier,
        )
        scale = float(atr_arr[entry_index])
        risk_atr = risk / scale if math.isfinite(scale) and scale > 0.0 else None
        trades.append(
            SpringTrade(
                symbol=symbol,
                market=market,
                interval=interval,
                pattern_id=event.pattern_id,
                outer_low_index=event.outer_low.index,
                outer_low_time=int(times[event.outer_low.index]),
                outer_low_price=event.outer_low.price,
                outer_high_index=event.outer_high.index,
                outer_high_time=int(times[event.outer_high.index]),
                outer_high_price=event.outer_high.price,
                internal_high_count=len(event.internal_highs),
                internal_low_count=len(event.internal_lows),
                final_low_index=event.final_low.index,
                final_low_time=int(times[event.final_low.index]),
                final_low_price=event.final_low.price,
                confirm_index=event.confirm_index,
                confirm_time=int(times[event.confirm_index]),
                entry=entry,
                stop=stop,
                target=target,
                risk=risk,
                risk_pct=risk / entry,
                risk_atr=risk_atr,
                cost_r=outcome.cost_r,
                outcome=outcome.kind,
                exit_index=outcome.exit_index,
                exit_time=int(times[outcome.exit_index]),
                exit_price=outcome.exit_price,
                r_gross=outcome.r_gross,
                r_net=outcome.r_net,
                bars_held=outcome.bars_held,
            )
        )
    return SpringScan(events=len(events), skipped_nonpositive_risk=skipped, trades=tuple(trades))


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    *,
    market: str,
    interval: str,
    spec: ConvergentSpringSpec = DEFAULT_CONVERGENT_SPRING_SPEC,
    barrier_spec: BarrierSpec = DEFAULT_BARRIER_SPEC,
    reward_r: float = 1.0,
) -> tuple[SpringScan, SymbolCoverage]:
    """计算 zigzag / ATR 并扫描一个品种；只读本地行情。"""
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")

    ordered = bars.sort_values("time").reset_index(drop=True)
    result = zigzag_indicator(ordered)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    settled_index = len(ordered) - 2
    scan = build_spring_scan(
        symbol,
        result.pivots,
        ordered,
        atr,
        market=market,
        interval=interval,
        settled_index=settled_index,
        spec=spec,
        barrier_spec=barrier_spec,
        reward_r=reward_r,
    )
    coverage = SymbolCoverage(
        symbol=symbol,
        bars=len(ordered),
        start_time=int(ordered["time"].iloc[0]),
        end_time=int(ordered["time"].iloc[-1]),
        confirmed_pivots=sum(1 for pivot in result.pivots if pivot.confirmed),
        events=scan.events,
        trades=len(scan.trades),
        skipped_nonpositive_risk=scan.skipped_nonpositive_risk,
    )
    return scan, coverage


def summarize_trades(
    trades: Sequence[SpringTrade],
    *,
    symbol: str,
) -> SpringSummary:
    """汇总一组成交；胜率分母只含已判定（target / stop / timeout）。"""
    resolved = [trade for trade in trades if trade.r_net is not None]
    wins = sum(1 for trade in trades if trade.outcome is BarrierKind.TARGET)
    open_count = sum(1 for trade in trades if trade.outcome is BarrierKind.OPEN)
    win_rate = wins / len(resolved) if resolved else None
    interval = wilson_interval(wins, len(resolved))
    mean_r_gross = _mean([trade.r_gross for trade in resolved])
    mean_r_net = _mean([trade.r_net for trade in resolved])
    median_r_net = _median([trade.r_net for trade in resolved])
    mean_cost_r = _mean([trade.cost_r for trade in resolved])
    mean_risk_atr = _mean([trade.risk_atr for trade in trades])
    mean_risk_pct = _mean([trade.risk_pct for trade in trades])
    return SpringSummary(
        symbol=symbol,
        events=len(trades),
        resolved=len(resolved),
        wins=wins,
        open=open_count,
        win_rate=win_rate,
        ci_low=None if interval is None else interval[0],
        ci_high=None if interval is None else interval[1],
        mean_r_gross=mean_r_gross,
        mean_r_net=mean_r_net,
        median_r_net=median_r_net,
        mean_cost_r=mean_cost_r,
        mean_risk_atr=mean_risk_atr,
        mean_risk_pct=mean_risk_pct,
    )


def net_breakeven_win_rate(
    summary: SpringSummary,
    *,
    reward_r: float = 1.0,
) -> float | None:
    """`reward_r : 1` 的净保本胜率 = (1 + 平均成本/R) / (1 + reward_r)。"""
    if not math.isfinite(reward_r) or reward_r <= 0.0:
        raise ValueError("reward_r 必须为有限正数")
    if summary.mean_cost_r is None:
        return None
    return (1.0 + summary.mean_cost_r) / (1.0 + reward_r)


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """Wilson 得分区间；样本重叠时只作离散度参考，不是显著性检验。"""
    if total <= 0:
        return None
    p = successes / total
    denominator = 1.0 + z * z / total
    center = (p + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt(p * (1.0 - p) / total + z * z / (4.0 * total * total))
        / denominator
    )
    return (max(0.0, center - half), min(1.0, center + half))


def load_bars(
    data_dir: Path,
    symbol: str,
    interval: str,
    market: Market,
) -> pd.DataFrame | None:
    """只读本地 parquet；缺缓存返回 None，不触网。"""
    path = market_path(symbol, interval, market, data_dir=data_dir)
    if not path.exists():
        return None
    return pd.read_parquet(path).reset_index(drop=True)


def render_markdown(
    *,
    market: str,
    interval: str,
    generated_at: str,
    spec: ConvergentSpringSpec,
    fingerprint: str,
    coverages: Sequence[SymbolCoverage],
    by_symbol: Sequence[SpringSummary],
    overall: SpringSummary,
    by_year: Sequence[SpringSummary],
    recent_trades: Sequence[SpringTrade],
    reward_r: float,
) -> str:
    """渲染 Markdown 报告。"""
    breakout_scope = (
        "全部内部低点"
        if spec.require_break_below_all_internal_lows
        else "最近内部低点"
    )
    ratio = _ratio_label(reward_r)
    gross_breakeven = 1.0 / (1.0 + reward_r)
    lines: list[str] = [
        f"# 收敛内破未破外层低点：{ratio} 胜率（{market} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则版本：`{spec.version}`，指纹 `{fingerprint}`",
        (
            f"- 参数：内部高点 ≥ {spec.min_internal_highs}，内部低点 ≥ "
            f"{spec.min_internal_lows}；突破范围 = {breakout_scope}；"
            f"盈亏比 = {ratio}"
        ),
        (
            "- 成本：单边手续费 5bp + 滑点 2bp，往返 14bp；胜率为毛口径，"
            "净均值 R 已扣成本"
        ),
        "",
        (
            "> 描述性统计：不写 evidence、不追加台账、不注册策略。"
            "结构由用户给出的 ETH 示例提出，ETH 样本属于同一观察窗口，"
            "跨品种与跨年份结果只用于判断稳定性。"
        ),
        "",
        "## 规则（冻结）",
        "",
        "1. 外层上升笔 `L0 -> H1`，`H1 > L0`；",
        (
            "2. 收敛结构至少包含 2 个严格递减的高点与 2 个严格递增的低点，"
            "所有高点低于 `H1`，所有低点高于 `L0`；"
        ),
        f"3. 收敛后的终低点 `LL` 跌破{breakout_scope}，但仍高于 `L0`；",
        (
            f"4. `LL` 的 `confirm_index` 那根收盘做多，止损 `LL`，"
            f"目标 {ratio}；同根双触按止损。"
        ),
        "",
        "## 主结果",
        "",
    ]
    rows = list(by_symbol) + [overall]
    lines.extend(_summary_table(rows, show_symbol=True))
    lines.extend(
        [
            "",
            (
                "合计行包含全部品种；`样本` 是成交数，检测数、成交数与跳过数见数据覆盖表；"
                "`未决` 是数据结束仍未触发屏障。"
            ),
            "",
            "## 按年份",
            "",
        ]
    )
    lines.extend(_summary_table(by_year, show_symbol=False))
    lines.extend(
        [
            "",
            "## 数据覆盖",
            "",
            "| 品种 | K 线 | 起 | 止 | 已确认折点 | 结构 | 成交 | 跳过 |",
            "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for coverage in coverages:
        lines.append(
            f"| {coverage.symbol} | {coverage.bars} | "
            f"{_format_time(coverage.start_time)} | {_format_time(coverage.end_time)} | "
            f"{coverage.confirmed_pivots} | {coverage.events} | "
            f"{coverage.trades} | {coverage.skipped_nonpositive_risk} |"
        )
    lines.extend(
        [
            "",
            "## 最近 10 笔",
            "",
            "| 品种 | 终低点 | 确认时间 | 入场 | 止损 | 风险 ATR | 结果 | 净 R |",
            "| --- | --- | --- | ---: | ---: | ---: | --- | ---: |",
        ]
    )
    for trade in recent_trades:
        lines.append(
            f"| {trade.symbol} | {_format_time(trade.final_low_time)} | "
            f"{_format_time(trade.confirm_time)} | {trade.entry:.2f} | "
            f"{trade.stop:.2f} | {_num(trade.risk_atr)} | {trade.outcome.value} | "
            f"{_num(trade.r_net)} |"
        )
    lines.extend(
        [
            "",
            "## 读法与限制",
            "",
            (
                f"1. `n < {_MIN_CONCLUSION_N}` 的品种只给计数，不单独下结论；"
                "胜率区间是 Wilson 95%，样本重叠时低估真实不确定性。"
            ),
            (
                f"2. {ratio} 的毛胜率平衡点是 {gross_breakeven * 100:.1f}%；"
                f"净期望平衡点 = (1 + 平均成本/R) / {1.0 + reward_r:g}，"
                "小止损结构会被成本显著抬高门槛。"
            ),
            (
                "3. 入场发生在终低点确认根收盘，价格通常已离开低点；"
                "止损距离与 ATR 的比值因此决定成本占比，低 ATR 结构最脆弱。"
            ),
            (
                "4. 同一终低点只保留最近外层低点；不同结构可能共享折点，"
                "成交并不完全独立，不做二项显著性检验。"
            ),
            (
                "5. 本报告不是策略证据；若要把该形态转为策略，必须先按项目规范"
                "重新预注册，并在独立样本上验证。"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="收敛内破未破外层低点的屏障胜率（盈亏比可配置）"
    )
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="5m")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default=",".join(_DEFAULT_SYMBOLS))
    parser.add_argument(
        "--reward-r",
        type=float,
        default=1.0,
        help="目标盈亏比（2 表示 2:1，默认 1:1）",
    )
    parser.add_argument(
        "--strict-break",
        action="store_true",
        help="要求终低点跌破全部内部低点（稳健性对照）",
    )
    args = parser.parse_args(argv)
    if args.reward_r <= 0.0:
        parser.error("--reward-r 必须 > 0")

    market = Market(args.market)
    symbols = [
        item.strip().upper()
        for item in str(args.symbols).split(",")
        if item.strip()
    ]
    spec = ConvergentSpringSpec(
        require_break_below_all_internal_lows=bool(args.strict_break)
    )
    barrier_spec = BarrierSpec()

    all_trades: list[SpringTrade] = []
    coverages: list[SymbolCoverage] = []
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {market.value}")
            continue
        scan, coverage = scan_symbol(
            symbol,
            bars,
            market=market.value,
            interval=args.interval,
            spec=spec,
            barrier_spec=barrier_spec,
            reward_r=args.reward_r,
        )
        all_trades.extend(scan.trades)
        coverages.append(coverage)

    if not coverages:
        print("没有可统计的行情")
        return 0

    by_symbol = [
        summarize_trades(
            tuple(trade for trade in all_trades if trade.symbol == coverage.symbol),
            symbol=coverage.symbol,
        )
        for coverage in coverages
    ]
    overall = summarize_trades(tuple(all_trades), symbol="ALL")
    by_year = _summaries_by_year(all_trades)
    recent = sorted(all_trades, key=lambda trade: trade.confirm_time)[-10:]

    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    fingerprint = spec_hash(spec)
    markdown = render_markdown(
        market=market.value,
        interval=args.interval,
        generated_at=generated_at,
        spec=spec,
        fingerprint=fingerprint,
        coverages=coverages,
        by_symbol=by_symbol,
        overall=overall,
        by_year=by_year,
        recent_trades=recent,
        reward_r=args.reward_r,
    )

    payload = {
        "generated_at": generated_at,
        "spec": asdict(spec),
        "spec_hash": fingerprint,
        "market": market.value,
        "interval": args.interval,
        "reward_r": args.reward_r,
        "barrier": {
            "reward_r": args.reward_r,
            "max_hold_bars": "none",
            "fee": barrier_spec.fee,
            "slippage": barrier_spec.slippage,
            "same_bar": "stop_first",
        },
        "coverage": [asdict(item) for item in coverages],
        "by_symbol": [asdict(item) for item in by_symbol],
        "overall": asdict(overall),
        "by_year": [asdict(item) for item in by_year],
        "trades": [asdict(trade) for trade in all_trades],
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"CONVERGENT_SPRING_{market.value}_{args.interval}"
    if args.reward_r != 1.0:
        stem += f"_R{args.reward_r:g}"
    if args.strict_break:
        stem += "_STRICT"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"收敛内破统计已写入 {markdown_path} 与 {json_path}")
    return 0


def _summaries_by_year(
    trades: Sequence[SpringTrade],
) -> tuple[SpringSummary, ...]:
    grouped: dict[int, list[SpringTrade]] = {}
    for trade in trades:
        year = datetime.fromtimestamp(trade.confirm_time, tz=UTC).year
        grouped.setdefault(year, []).append(trade)
    return tuple(
        summarize_trades(tuple(grouped[year]), symbol=str(year))
        for year in sorted(grouped)
    )


def _summary_table(
    summaries: Sequence[SpringSummary],
    *,
    show_symbol: bool,
) -> list[str]:
    label = "品种" if show_symbol else "年份"
    lines = [
        (
            f"| {label} | 样本 | 已判定 | 止盈 | 止损 | 未决 | 胜率 | Wilson 95% | "
            "毛均值 R | 净均值 R | 净中位 R | 成本/R | 风险 ATR |"
        ),
        (
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | "
            "---: | ---: | ---: | ---: | ---: |"
        ),
    ]
    for summary in summaries:
        losses = summary.resolved - summary.wins
        lines.append(
            f"| {summary.symbol} | {summary.events} | {summary.resolved} | "
            f"{summary.wins} | {losses} | {summary.open} | "
            f"{_pct(summary.win_rate)} | {_ci(summary)} | "
            f"{_num(summary.mean_r_gross)} | {_num(summary.mean_r_net)} | "
            f"{_num(summary.median_r_net)} | {_num(summary.mean_cost_r)} | "
            f"{_num(summary.mean_risk_atr)} |"
        )
    return lines


def _mean(values: Sequence[float | None]) -> float | None:
    present: list[float] = []
    for value in values:
        if value is not None:
            present.append(value)
    if not present:
        return None
    return float(np.mean(np.asarray(present, dtype=np.float64)))


def _median(values: Sequence[float | None]) -> float | None:
    present: list[float] = []
    for value in values:
        if value is not None:
            present.append(value)
    if not present:
        return None
    return float(statistics.median(present))


def _ratio_label(reward_r: float) -> str:
    return f"{reward_r:g}:1"


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}"


def _ci(summary: SpringSummary) -> str:
    if summary.ci_low is None or summary.ci_high is None:
        return "—"
    return f"{summary.ci_low * 100:.1f}–{summary.ci_high * 100:.1f}%"


def _format_time(value: int) -> str:
    return datetime.fromtimestamp(int(value), tz=UTC).strftime("%Y-%m-%d %H:%M")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
