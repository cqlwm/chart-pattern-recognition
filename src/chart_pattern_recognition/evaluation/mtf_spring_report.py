"""1h 失败下破 × 5m 结构确认执行层：诊断报告。

预注册见 `.memory/52-preregistration-mtf-spring-5m.md`。

- 1h 上下文：`HIGH -> LOW(LL, >=8 ATR) -> HIGH(LH, 4-8 ATR)`；
- 1h 首次收盘跌破 P1 = sweep；
- 5m 主口径 CHoCH：收盘突破 sweep 前最后一个已确认摆动高点；
- 5m 备选 HL：sweep 后首个已确认 `LOW` 且标签 `HL`；
- 止损 = 5m 扫单低点 − 0.25 ATR；风险 0.5–3 ATR；2R 主判据；200 根 5m；14bp。

只做诊断：不写 evidence、不追加台账、不注册策略。旧样本结果不作为证据。

输出：`.data/trade-review/MTF_SPRING_{market}.md/.json`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind
from ..analysis.mtf_spring import (
    DEFAULT_MTF_SPRING_SPEC,
    MtfEntry,
    MtfSpringSpec,
    MtfTrade,
    detect_htf_contexts,
    find_choch_entry,
    find_hl_entry,
    find_post_sweep_choch_entry,
    find_sweep,
    simulate_entry,
)
from ..analysis.swings import DEFAULT_SWING_SPEC, detect_swings
from ..core.atr import atr_series
from ..core.instruments import Market
from ..core.zigzag import zigzag_indicator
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
_REQUIRED_COLUMNS = ("time", "high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class MtfCoverage:
    """一个品种的上下文 / 扫单 / 入场覆盖。"""

    symbol: str
    htf_contexts: int
    sweeps: int
    post_choch_entries: int
    choch_entries: int
    hl_entries: int


@dataclass(frozen=True, slots=True)
class MtfSummary:
    """一个 mode × reward_r 的胜率与风险摘要。"""

    mode: str
    reward_r: float
    n: int
    wins: int
    win_rate: float | None
    mean_r_net: float | None
    mean_cost_r: float | None
    breadth: int
    symbols: int
    y2025_n: int
    y2025_win_rate: float | None
    y2026_n: int
    y2026_win_rate: float | None


def scan_symbol(
    symbol: str,
    bars_1h: pd.DataFrame,
    bars_5m: pd.DataFrame,
    *,
    spec: MtfSpringSpec = DEFAULT_MTF_SPRING_SPEC,
) -> tuple[tuple[MtfTrade, ...], MtfCoverage]:
    """扫描一个品种的 1h 上下文、sweep 与 5m 入场。"""
    for label, bars in (("1h", bars_1h), ("5m", bars_5m)):
        missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
        if missing:
            raise ValueError(f"{symbol} {label} 缺少字段：{', '.join(missing)}")
        if bars.empty:
            raise ValueError(f"{symbol} {label} 行情为空")

    ordered_1h = bars_1h.sort_values("time").reset_index(drop=True)
    ordered_5m = bars_5m.sort_values("time").reset_index(drop=True)
    high_1h = ordered_1h["high"].to_numpy(dtype=np.float64)
    low_1h = ordered_1h["low"].to_numpy(dtype=np.float64)
    close_1h = ordered_1h["close"].to_numpy(dtype=np.float64)
    times_1h = ordered_1h["time"].to_numpy(dtype=np.int64)
    atr_1h = atr_series(high_1h, low_1h, close_1h, period=8)
    zig_1h = zigzag_indicator(ordered_1h)
    contexts = detect_htf_contexts(
        symbol,
        zig_1h.pivots,
        atr_1h,
        times_1h,
        settled_index=len(ordered_1h) - 2,
        spec=spec,
    )

    high_5m = ordered_5m["high"].to_numpy(dtype=np.float64)
    low_5m = ordered_5m["low"].to_numpy(dtype=np.float64)
    close_5m = ordered_5m["close"].to_numpy(dtype=np.float64)
    times_5m = ordered_5m["time"].to_numpy(dtype=np.int64)
    atr_5m = atr_series(high_5m, low_5m, close_5m, period=8)
    zig_5m = zigzag_indicator(ordered_5m)
    swings_5m = detect_swings(
        ordered_5m,
        atr_5m,
        spec=DEFAULT_SWING_SPEC,
    )

    trades: list[MtfTrade] = []
    sweeps = 0
    post_choch_entries = 0
    choch_entries = 0
    hl_entries = 0
    for context in contexts:
        sweep = find_sweep(context, close_1h, times_1h, spec=spec)
        if sweep is None:
            continue
        if sweep.ready_time < int(times_5m[0]):
            continue
        sweeps += 1
        post_choch = find_post_sweep_choch_entry(
            sweep,
            ordered_5m,
            swings_5m,
            atr_5m,
            spec=spec,
        )
        if post_choch is not None:
            post_choch_entries += 1
            trades.extend(_trades(post_choch, ordered_5m, times_5m, spec))
        choch = find_choch_entry(sweep, ordered_5m, swings_5m, atr_5m, spec=spec)
        if choch is not None:
            choch_entries += 1
            trades.extend(_trades(choch, ordered_5m, times_5m, spec))
        hl = find_hl_entry(sweep, ordered_5m, zig_5m.pivots, atr_5m, spec=spec)
        if hl is not None:
            hl_entries += 1
            trades.extend(_trades(hl, ordered_5m, times_5m, spec))
    coverage = MtfCoverage(
        symbol=symbol,
        htf_contexts=len(contexts),
        sweeps=sweeps,
        post_choch_entries=post_choch_entries,
        choch_entries=choch_entries,
        hl_entries=hl_entries,
    )
    return tuple(trades), coverage


def summarize_trades(
    trades: Sequence[MtfTrade],
    *,
    mode: str,
    reward_r: float,
    breadth_min_n: int = 10,
) -> MtfSummary:
    """按 mode × reward_r 汇总已判定交易。"""
    rows = [
        trade
        for trade in trades
        if trade.entry.trigger == mode
        and math.isclose(trade.reward_r, reward_r)
        and trade.r_net is not None
    ]
    wins = sum(1 for trade in rows if trade.outcome is BarrierKind.TARGET)
    win_rate = wins / len(rows) if rows else None
    mean_r_net = _mean([trade.r_net for trade in rows])
    mean_cost_r = _mean([trade.cost_r for trade in rows])
    by_symbol: dict[str, list[float]] = defaultdict(list)
    for trade in rows:
        assert trade.r_net is not None
        by_symbol[trade.symbol].append(trade.r_net)
    breadth = sum(
        1
        for values in by_symbol.values()
        if len(values) >= breadth_min_n and float(np.mean(values)) > 0.0
    )
    y2025 = [trade for trade in rows if _year(trade) == 2025]
    y2026 = [trade for trade in rows if _year(trade) == 2026]
    return MtfSummary(
        mode=mode,
        reward_r=reward_r,
        n=len(rows),
        wins=wins,
        win_rate=win_rate,
        mean_r_net=mean_r_net,
        mean_cost_r=mean_cost_r,
        breadth=breadth,
        symbols=len(by_symbol),
        y2025_n=len(y2025),
        y2025_win_rate=_win_rate(y2025),
        y2026_n=len(y2026),
        y2026_win_rate=_win_rate(y2026),
    )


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
    spec: MtfSpringSpec,
    coverages: Sequence[MtfCoverage],
    summaries: Sequence[MtfSummary],
) -> str:
    """渲染诊断报告。"""
    lines: list[str] = [
        f"# 1h 失败下破 × 5m 首个反弹高点突破（v2，{market}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则版本：`{spec.version} + post_choch`",
        (
            f"- 1h 上下文：LL ≥ {spec.htf_ll_min_atr} ATR，"
            f"LH {spec.htf_lh_min_atr}–{spec.htf_lh_max_atr} ATR；"
            f"sweep 后等 {spec.ltf_max_wait_bars} 根 5m"
        ),
        (
            f"- 止损：5m 扫单低点 − {spec.stop_buffer_atr} ATR；"
            f"风险 {spec.min_risk_atr}–{spec.max_risk_atr} ATR；"
            f"持有 {spec.ltf_max_hold_bars} 根 5m；14bp"
        ),
        "",
        (
            "> 诊断报告：旧样本（2025–2026）已被用于发现该结构，"
            "结果不是证据；冻结日后才计入 forward。"
        ),
        "",
        "## 覆盖",
        "",
        "| 品种 | 1h 上下文 | sweep | post-CHoCH 入场 | 旧 CHoCH | HL |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for coverage in coverages:
        lines.append(
            f"| {coverage.symbol} | {coverage.htf_contexts} | "
            f"{coverage.sweeps} | {coverage.post_choch_entries} | "
            f"{coverage.choch_entries} | {coverage.hl_entries} |"
        )
    lines.extend(
        [
            "",
            "## 主口径：post-CHoCH（sweep 后第一个反弹高点）",
            "",
            "| 目标 | n | 胜率 | 净均值 R | 成本/R | 广度 | 2025 胜率 | 2026 胜率 |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for summary in summaries:
        if summary.mode != "post_choch":
            continue
        lines.append(_summary_row(summary))
    lines.extend(
        [
            "",
            "## 对照：sweep 前高 CHoCH",
            "",
            "| 目标 | n | 胜率 | 净均值 R | 成本/R | 广度 | 2025 胜率 | 2026 胜率 |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for summary in summaries:
        if summary.mode != "choch":
            continue
        lines.append(_summary_row(summary))
    lines.extend(
        [
            "",
            "## 对照：HL",
            "",
            "| 目标 | n | 胜率 | 净均值 R | 成本/R | 广度 | 2025 胜率 | 2026 胜率 |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for summary in summaries:
        if summary.mode != "hl":
            continue
        lines.append(_summary_row(summary))
    lines.extend(
        [
            "",
            "## 读法与限制",
            "",
            "1. 旧样本诊断，不是证据；2025/2026 只用于看稳定性。",
            "2. 主口径是 post-CHoCH + 2R；旧 CHoCH 与 HL 只做对照，不晋级。",
            "3. sweep 到入场最多 200 根 5m；没有触发就跳过，fill rate = 入场/sweep。",
            "4. 若 fill rate < 10% 或净均值 ≤ 0，保持 REGISTERED，不进入 forward。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="1h 失败下破 × 5m 首个反弹高点突破（v2）诊断"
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
    spec = DEFAULT_MTF_SPRING_SPEC
    trades: list[MtfTrade] = []
    coverages: list[MtfCoverage] = []
    missing: list[str] = []
    for symbol in symbols:
        bars_1h = load_bars(args.data_dir, symbol, "1h", market)
        bars_5m = load_bars(args.data_dir, symbol, "5m", market)
        if bars_1h is None or bars_5m is None:
            missing.append(symbol)
            continue
        symbol_trades, coverage = scan_symbol(symbol, bars_1h, bars_5m, spec=spec)
        trades.extend(symbol_trades)
        coverages.append(coverage)
    if not coverages:
        print("没有可用行情")
        return 0

    summaries = tuple(
        summarize_trades(trades, mode=mode, reward_r=reward)
        for mode in ("post_choch", "choch", "hl")
        for reward in (1.0, 2.0, 3.0)
    )
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        market=market.value,
        generated_at=generated_at,
        spec=spec,
        coverages=coverages,
        summaries=summaries,
    )
    payload = {
        "generated_at": generated_at,
        "spec": asdict(spec),
        "market": market.value,
        "missing_symbols": missing,
        "coverage": [asdict(item) for item in coverages],
        "summaries": [asdict(item) for item in summaries],
        "trades": [
            {
                **asdict(trade),
                "entry": asdict(trade.entry),
                "outcome": trade.outcome.value,
            }
            for trade in trades
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"MTF_SPRING_{market.value}"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"MTF 执行层诊断已写入 {markdown_path} 与 {json_path}")
    return 0


def _trades(
    entry: MtfEntry,
    bars: pd.DataFrame,
    times: np.ndarray,
    spec: MtfSpringSpec,
) -> list[MtfTrade]:
    return [
        simulate_entry(entry, bars, times, reward_r=reward, spec=spec)
        for reward in (1.0, 2.0, 3.0)
    ]


def _summary_row(summary: MtfSummary) -> str:
    return (
        f"| {summary.reward_r:g}R | {summary.n} | {_pct(summary.win_rate)} | "
        f"{_num(summary.mean_r_net)} | {_num(summary.mean_cost_r)} | "
        f"{summary.breadth}/{summary.symbols} | {_pct(summary.y2025_win_rate)} "
        f"({summary.y2025_n}) | {_pct(summary.y2026_win_rate)} "
        f"({summary.y2026_n}) |"
    )


def _win_rate(trades: Sequence[MtfTrade]) -> float | None:
    if not trades:
        return None
    return sum(1 for trade in trades if trade.outcome is BarrierKind.TARGET) / len(
        trades
    )


def _year(trade: MtfTrade) -> int:
    return datetime.fromtimestamp(
        trade.entry.entry_time,
        tz=UTC,
    ).year


def _mean(values: Sequence[float | None]) -> float | None:
    present: list[float] = []
    for value in values:
        if value is not None:
            present.append(value)
    if not present:
        return None
    return float(np.mean(np.asarray(present, dtype=np.float64)))


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.3f}"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
