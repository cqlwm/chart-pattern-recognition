"""MTF 回抽诊断：1h 回调机会 × 15m 结构入场/出场。

样本单位是 H3 的 1h 回调机会（`zone-entry-v1`），只替换入场与出场：

- A：15m CHoCH 确认入场，止损 = 15m swing low - 0.25 ATR；
- B：同上，但止损有 0.75×1h ATR 下限，避免成本/R 过高；
- C：H3 原始 1h 入场/1.5 ATR 止损，作为对照；
- 出场：固定 2R、固定 3R、15m 结构退出（收盘跌破最后一个 HL）。

只写 `.data/trade-review/`，不写 `evidence/`、不追加台账、不改变 Tier。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.labels import PivotLabel
from ..analysis.setups import DEFAULT_SETUP_SPEC
from ..analysis.snapshot import PivotFact
from ..core.atr import atr_series
from ..core.zigzag import PivotKind, zigzag_indicator
from ..research.episodes import DEFAULT_EPISODE_CONFIG
from ..research.setup_samples import facts_until, precompute_facts
from .corpus import spot_path
from .trade_review import ReviewFrame
from .zone_entry_report import ZoneRecord, evaluate_symbol

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_SAMPLE_PATH = Path("evidence/samples/H3_ZONE_ENTRY.jsonl")
_MAX_WAIT_BARS = 96
_MAX_HOLD_BARS = 96
_STOP_BUFFER_ATR = 0.25
_STOP_FLOOR_1H_ATR = 0.75


class EntryMode(StrEnum):
    """15m 入场变体。"""

    MTF_RAW = "A_15m_raw"
    MTF_FLOOR = "B_15m_floor"
    MTF_RETEST = "D_15m_retest"
    MTF_RETEST_FLOOR = "E_15m_retest_floor"
    H3 = "C_h3_1h"


class ExitMode(StrEnum):
    """出场变体。"""

    FIXED_2R = "fixed_2r"
    FIXED_3R = "fixed_3r"
    MTF_STRUCTURE = "15m_structure"


@dataclass(frozen=True, slots=True)
class MtfSpec:
    """诊断参数；预注册前不得调参。"""

    max_wait_bars: int = _MAX_WAIT_BARS
    max_hold_bars: int = _MAX_HOLD_BARS
    stop_buffer_atr: float = _STOP_BUFFER_ATR
    stop_floor_1h_atr: float = _STOP_FLOOR_1H_ATR

    def __post_init__(self) -> None:
        if self.max_wait_bars <= 0 or self.max_hold_bars <= 0:
            raise ValueError("max_wait_bars / max_hold_bars 必须为正")
        if self.stop_buffer_atr < 0.0:
            raise ValueError("stop_buffer_atr 不能为负")
        if self.stop_floor_1h_atr <= 0.0:
            raise ValueError("stop_floor_1h_atr 必须为正")


DEFAULT_MTF_SPEC = MtfSpec()


@dataclass(frozen=True, slots=True)
class Opportunity:
    """一个 1h 回调机会（H3 触发），以及 15m 数据。"""

    record: ZoneRecord
    atr_1h: float
    frame: ReviewFrame
    atr_15m: NDArray[np.float64]
    facts: tuple[PivotFact, ...]
    confirm: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class MtfTrade:
    """一个入场 × 出场的结果；R 以入场风险距离归一。"""

    symbol: str
    entry_mode: EntryMode
    exit_mode: ExitMode
    entry_time: int
    entry: float
    stop: float
    risk_atr: float
    risk_pct: float
    cost_r: float
    exit_time: int | None
    exit_price: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float
    rr: float | None


@dataclass(frozen=True, slots=True)
class MtfSummary:
    """一个变体的聚合。"""

    entry_mode: EntryMode
    exit_mode: ExitMode
    opportunities: int
    filled: int
    mean_r: float | None
    median_r: float | None
    win_rate: float | None
    train_mean: float | None
    holdout_mean: float | None
    mean_risk_atr: float | None
    mean_cost_r: float | None
    mean_rr: float | None
    stops: int
    targets: int
    timeouts: int
    structures: int


@dataclass(frozen=True, slots=True)
class MtfStudy:
    """全部机会 × 变体。"""

    trades: tuple[MtfTrade, ...]
    summaries: tuple[MtfSummary, ...]
    opportunities: int
    spec: MtfSpec


def prepare_symbol(
    symbol: str,
    data_dir: Path,
) -> list[Opportunity]:
    """读取 1h/4h/15m，生成 H3 机会与 15m 事实。"""
    path1 = spot_path(symbol, "1h", data_dir=data_dir)
    path4 = spot_path(symbol, "4h", data_dir=data_dir)
    path15 = spot_path(symbol, "15m", data_dir=data_dir)
    for path in (path1, path4, path15):
        if not path.exists():
            raise FileNotFoundError(f"缺少行情缓存：{path}")

    df1h = pd.read_parquet(path1).reset_index(drop=True)
    df4h = pd.read_parquet(path4).reset_index(drop=True)
    df15 = pd.read_parquet(path15).reset_index(drop=True)
    records = evaluate_symbol(symbol, df1h, df4h)
    if not records:
        return []

    atr1h = atr_series(
        df1h["high"].to_numpy(dtype=np.float64),
        df1h["low"].to_numpy(dtype=np.float64),
        df1h["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    z15 = zigzag_indicator(df15)
    enriched15 = z15.df
    atr15 = atr_series(
        enriched15["high"],
        enriched15["low"],
        enriched15["close"],
        period=8,
    )
    frame15 = ReviewFrame(
        interval="15m",
        bars=enriched15,
        pivots=tuple(z15.pivots),
        atr=np.asarray(atr15, dtype=np.float64),
        ema=np.full(len(enriched15), np.nan, dtype=np.float64),
    )
    facts, confirm = precompute_facts(
        z15.pivots,
        enriched15,
        np.asarray(atr15, dtype=np.float64),
        DEFAULT_SETUP_SPEC,
    )
    return [
        Opportunity(
            record=record,
            atr_1h=float(atr1h[record.trigger_index]),
            frame=frame15,
            atr_15m=np.asarray(atr15, dtype=np.float64),
            facts=facts,
            confirm=confirm,
        )
        for record in records
    ]


def find_entry(
    opportunity: Opportunity,
    spec: MtfSpec = DEFAULT_MTF_SPEC,
) -> tuple[int, float, float, float] | None:
    """寻找 15m CHoCH 多头入场；返回 (index, entry, raw_stop, floor_stop)。"""
    frame = opportunity.frame
    times = frame.bars["time"].to_numpy(dtype=np.int64)
    start_time = opportunity.record.trigger_time + 3600
    start = int(np.searchsorted(times, start_time, side="left"))
    if start >= times.size:
        return None
    end = min(times.size - 1, start + spec.max_wait_bars)
    low = frame.bars["low"].to_numpy(dtype=np.float64)
    close = frame.bars["close"].to_numpy(dtype=np.float64)
    leg_low = opportunity.record.leg_low

    for index in range(start, end + 1):
        if float(low[index]) < leg_low:
            return None
        facts = facts_until(opportunity.facts, opportunity.confirm, index)
        choch = _bullish_choch(facts, float(close[index]))
        if choch is None:
            continue
        swing_low, last_high = choch
        atr = float(opportunity.atr_15m[index])
        if not isfinite(atr) or atr <= 0.0:
            continue
        entry = float(close[index])
        raw_stop = swing_low - spec.stop_buffer_atr * atr
        floor_stop = entry - spec.stop_floor_1h_atr * opportunity.atr_1h
        stop = min(raw_stop, floor_stop)
        risk = entry - stop
        if risk <= 0.0:
            continue
        del last_high
        return index, entry, raw_stop, stop

    return None


def find_retest_entry(
    opportunity: Opportunity,
    spec: MtfSpec = DEFAULT_MTF_SPEC,
) -> tuple[int, float, float, float] | None:
    """15m HL 回抽确认入场；返回 (index, entry, raw_stop, floor_stop)。

    与 CHoCH 突破入场的区别：这里等价格回到最后一个 HL 附近，并要求收盘
    重新站上 HL；止损就在 HL 下方，风险通常远小于突破追价。
    """
    frame = opportunity.frame
    times = frame.bars["time"].to_numpy(dtype=np.int64)
    start_time = opportunity.record.trigger_time + 3600
    start = int(np.searchsorted(times, start_time, side="left"))
    if start >= times.size:
        return None
    end = min(times.size - 1, start + spec.max_wait_bars)
    low = frame.bars["low"].to_numpy(dtype=np.float64)
    close = frame.bars["close"].to_numpy(dtype=np.float64)
    leg_low = opportunity.record.leg_low

    for index in range(start, end + 1):
        if float(low[index]) < leg_low:
            return None
        facts = facts_until(opportunity.facts, opportunity.confirm, index)
        lows = [
            fact
            for fact in facts
            if fact.kind is PivotKind.LOW
            and fact.label in (PivotLabel.HL, PivotLabel.EQL)
        ]
        if not lows:
            continue
        last_low = lows[-1]
        atr = float(opportunity.atr_15m[index])
        if not isfinite(atr) or atr <= 0.0:
            continue
        tolerance = spec.stop_buffer_atr * atr
        if float(low[index]) > last_low.price + tolerance:
            continue
        if float(close[index]) <= last_low.price:
            continue
        entry = float(close[index])
        raw_stop = last_low.price - spec.stop_buffer_atr * atr
        floor_stop = entry - spec.stop_floor_1h_atr * opportunity.atr_1h
        stop = min(raw_stop, floor_stop)
        if entry - stop <= 0.0:
            continue
        return index, entry, raw_stop, stop

    return None


def simulate(
    opportunity: Opportunity,
    entry_index: int,
    entry: float,
    stop: float,
    exit_mode: ExitMode,
    *,
    spec: MtfSpec = DEFAULT_MTF_SPEC,
) -> tuple[str, int, float, float, int]:
    """返回 (reason, exit_index, exit_price, r_net, bars_held)。"""
    frame = opportunity.frame
    high = frame.bars["high"].to_numpy(dtype=np.float64)
    low = frame.bars["low"].to_numpy(dtype=np.float64)
    close = frame.bars["close"].to_numpy(dtype=np.float64)
    risk = entry - stop
    target_r = 2.0 if exit_mode is ExitMode.FIXED_2R else 3.0
    target = entry + target_r * risk
    end = min(len(frame.bars) - 1, entry_index + spec.max_hold_bars)

    for index in range(entry_index + 1, end + 1):
        if float(low[index]) <= stop:
            return "stop", index, stop, -1.0 - _cost_r(entry, risk), index - entry_index
        if exit_mode in (ExitMode.FIXED_2R, ExitMode.FIXED_3R):
            if float(high[index]) >= target:
                return (
                    "target",
                    index,
                    target,
                    target_r - _cost_r(entry, risk),
                    index - entry_index,
                )
        else:
            facts = facts_until(
                opportunity.facts, opportunity.confirm, index
            )
            if _bearish_break(facts, float(close[index])):
                r = (float(close[index]) - entry) / risk
                return (
                    "structure",
                    index,
                    float(close[index]),
                    r - _cost_r(entry, risk),
                    index - entry_index,
                )
        if index == end:
            r = (float(close[index]) - entry) / risk
            return "timeout", index, float(close[index]), r - _cost_r(entry, risk), index - entry_index

    exit_price = float(close[entry_index])
    return "timeout", entry_index, exit_price, -_cost_r(entry, risk), 0


def run_symbol(
    symbol: str,
    opportunities: Sequence[Opportunity],
    *,
    spec: MtfSpec = DEFAULT_MTF_SPEC,
) -> list[MtfTrade]:
    """一个品种的全部入场 × 出场。"""
    trades: list[MtfTrade] = []
    entry_specs = (
        (EntryMode.MTF_RAW, find_entry, False),
        (EntryMode.MTF_FLOOR, find_entry, True),
        (EntryMode.MTF_RETEST, find_retest_entry, False),
        (EntryMode.MTF_RETEST_FLOOR, find_retest_entry, True),
    )
    for opportunity in opportunities:
        for entry_mode, finder, use_floor in entry_specs:
            found = finder(opportunity, spec)
            if found is None:
                continue
            index, entry, raw_stop, floor_stop = found
            stop_for_mode = floor_stop if use_floor else raw_stop
            risk = entry - stop_for_mode
            if risk <= 0.0:
                continue
            risk_atr = risk / float(opportunity.atr_15m[index])
            cost = _cost_r(entry, risk)
            for exit_mode in ExitMode:
                reason, exit_index, exit_price, r_net, bars = simulate(
                    opportunity,
                    index,
                    entry,
                    stop_for_mode,
                    exit_mode,
                    spec=spec,
                )
                trades.append(
                    MtfTrade(
                        symbol=symbol,
                        entry_mode=entry_mode,
                        exit_mode=exit_mode,
                        entry_time=int(
                            opportunity.frame.bars["time"].iloc[index]
                        ),
                        entry=entry,
                        stop=stop_for_mode,
                        risk_atr=risk_atr,
                        risk_pct=risk / entry,
                        cost_r=cost,
                        exit_time=(
                            int(opportunity.frame.bars["time"].iloc[exit_index])
                            if 0 <= exit_index < len(opportunity.frame.bars)
                            else None
                        ),
                        exit_price=exit_price,
                        exit_reason=reason,
                        bars_held=bars,
                        r_gross=(exit_price - entry) / risk,
                        r_net=r_net,
                        rr=(
                            2.0
                            if exit_mode is ExitMode.FIXED_2R
                            else 3.0
                            if exit_mode is ExitMode.FIXED_3R
                            else None
                        ),
                    )
                )
    return trades

def summarize(
    trades: Sequence[MtfTrade],
    opportunities: int,
    *,
    spec: MtfSpec = DEFAULT_MTF_SPEC,
) -> tuple[MtfSummary, ...]:
    """按 入场 × 出场 聚合；C 只保留 H3 原始 2R 对照。"""
    del spec
    summaries: list[MtfSummary] = []
    for entry_mode in (
        EntryMode.MTF_RAW,
        EntryMode.MTF_FLOOR,
        EntryMode.MTF_RETEST,
        EntryMode.MTF_RETEST_FLOOR,
    ):
        for exit_mode in ExitMode:
            selected = [
                trade
                for trade in trades
                if trade.entry_mode is entry_mode and trade.exit_mode is exit_mode
            ]
            summaries.append(
                _summary(entry_mode, exit_mode, selected, opportunities)
            )
    h3 = [trade for trade in trades if trade.entry_mode is EntryMode.H3]
    summaries.append(
        _summary(EntryMode.H3, ExitMode.FIXED_2R, h3, opportunities)
    )
    return tuple(summaries)


def _summary(
    entry_mode: EntryMode,
    exit_mode: ExitMode,
    selected: Sequence[MtfTrade],
    opportunities: int,
) -> MtfSummary:
    values = [trade.r_net for trade in selected]
    ordered = sorted(selected, key=lambda item: item.entry_time)
    train, holdout = _split([trade.r_net for trade in ordered])
    return MtfSummary(
        entry_mode=entry_mode,
        exit_mode=exit_mode,
        opportunities=opportunities,
        filled=len(selected),
        mean_r=_mean(values),
        median_r=_median(values),
        win_rate=_win(values),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        mean_risk_atr=_mean([trade.risk_atr for trade in selected]),
        mean_cost_r=_mean([trade.cost_r for trade in selected]),
        mean_rr=_mean([trade.rr for trade in selected if trade.rr is not None]),
        stops=sum(1 for trade in selected if trade.exit_reason == "stop"),
        targets=sum(1 for trade in selected if trade.exit_reason == "target"),
        timeouts=sum(1 for trade in selected if trade.exit_reason == "timeout"),
        structures=sum(
            1 for trade in selected if trade.exit_reason == "structure"
        ),
    )

def prepare_h3_control(
    opportunities: Sequence[Opportunity],
) -> list[MtfTrade]:
    """H3 原始结果转成风险-R，作为 C 对照。"""
    trades: list[MtfTrade] = []
    for opportunity in opportunities:
        record = opportunity.record
        risk = record.entry - record.stop
        if risk <= 0.0:
            continue
        atr = opportunity.atr_1h
        cost = _cost_r(record.entry, risk)
        trades.append(
            MtfTrade(
                symbol=record.symbol,
                entry_mode=EntryMode.H3,
                exit_mode=ExitMode.FIXED_2R,
                entry_time=record.trigger_time,
                entry=record.entry,
                stop=record.stop,
                risk_atr=risk / atr,
                risk_pct=risk / record.entry,
                cost_r=cost,
                exit_time=record.exit_time,
                exit_price=record.exit_price,
                exit_reason=record.outcome,
                bars_held=record.bars_held,
                r_gross=record.r_gross,
                r_net=record.r_gross / (risk / atr) - cost,
                rr=record.r_multiple,
            )
        )
    return trades


def render_markdown(
    study: MtfStudy,
    *,
    generated_at: str,
) -> str:
    """渲染诊断报告。"""
    lines = [
        "# MTF 回抽诊断（1h 机会 × 15m 入场/出场）",
        "",
        f"- 生成时间：{generated_at}",
        f"- H3 1h 机会：{study.opportunities} 条；样本单位 = 一个 1h 回调机会",
        f"- 15m 等待：{study.spec.max_wait_bars} 根；最长持有 {study.spec.max_hold_bars} 根",
        "- 成本：单边 0.05% 手续费 + 0.02% 滑点；R 以入场风险距离归一",
        "",
        "> 诊断，不写 evidence、不追加台账、不改变 Tier。",
        "",
        "## 汇总",
        "",
        "| 入场 | 出场 | 机会/成交 | 均值 R | 中位 R | 胜率 | train | holdout | risk ATR | cost/R |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in study.summaries:
        lines.append(
            f"| `{item.entry_mode.value}` | `{item.exit_mode.value}` | "
            f"{item.filled}/{item.opportunities} | {_signed(item.mean_r)} | "
            f"{_signed(item.median_r)} | {_pct(item.win_rate)} | "
            f"{_signed(item.train_mean)} | {_signed(item.holdout_mean)} | "
            f"{_number(item.mean_risk_atr)} | {_number(item.mean_cost_r)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- A 的止损是 15m swing low -0.25 ATR；B 额外要求风险 ≥0.75×1h ATR。",
            "- C 是 H3 原始 1h 入场/1.5 ATR 止损，作为对照。",
            "- `cost/R` >0.3 时，手续费已经显著侵蚀边缘；5m/1m 会更高。",
            "- 结构出场 = 15m 收盘跌破最后一个 HL；不是固定目标。",
        ]
    )
    return "\n".join(lines) + "\n"


def _bullish_choch(
    facts: Sequence[PivotFact],
    close: float,
) -> tuple[float, float] | None:
    """15m 多头结构反转：HL 后收盘突破其前一个 LH。"""
    lows = [fact for fact in facts if fact.kind is PivotKind.LOW]
    highs = [fact for fact in facts if fact.kind is PivotKind.HIGH]
    if len(lows) < 2 or not highs:
        return None
    last_low, prev_low = lows[-1], lows[-2]
    if last_low.price <= prev_low.price:
        return None
    earlier_highs = [fact for fact in highs if fact.index < last_low.index]
    if not earlier_highs:
        return None
    last_high = earlier_highs[-1]
    if last_high.label not in (PivotLabel.LH, PivotLabel.EQH):
        return None
    if close <= last_high.price:
        return None
    return last_low.price, last_high.price


def _bearish_break(facts: Sequence[PivotFact], close: float) -> bool:
    """15m 结构退出：先出现 LH（未能创新高），再收盘跌破最后一个 HL。"""
    lows = [fact for fact in facts if fact.kind is PivotKind.LOW]
    highs = [fact for fact in facts if fact.kind is PivotKind.HIGH]
    if not lows or not highs:
        return False
    last_low = lows[-1]
    if last_low.label not in (PivotLabel.HL, PivotLabel.EQL):
        return False
    later_highs = [fact for fact in highs if fact.index > last_low.index]
    if not later_highs:
        return False
    last_high = later_highs[-1]
    if last_high.label not in (PivotLabel.LH, PivotLabel.EQH):
        return False
    return close < last_low.price


def _cost_r(entry: float, risk: float) -> float:
    config = DEFAULT_EPISODE_CONFIG
    return entry * (2.0 * config.fee + 2.0 * config.slippage) / risk


def _split(values: Sequence[float]) -> tuple[list[float], list[float]]:
    clean = [value for value in values if isfinite(value)]
    if len(clean) < 2:
        return clean, []
    split = min(max(int(len(clean) * 0.7), 1), len(clean) - 1)
    return clean[:split], clean[split:]


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _win(values: Sequence[float]) -> float | None:
    return (
        float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
        if values
        else None
    )


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _number(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="MTF 回抽诊断")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    symbols = sorted(
        path.stem.rsplit("_", 1)[0]
        for path in args.data_dir.glob("*_1h.parquet")
    )
    opportunities: list[Opportunity] = []
    for symbol in symbols:
        opportunities.extend(prepare_symbol(symbol, args.data_dir))
    if not opportunities:
        print("没有 H3 机会")
        return

    trades: list[MtfTrade] = []
    for symbol in symbols:
        symbol_opps = [item for item in opportunities if item.record.symbol == symbol]
        trades.extend(run_symbol(symbol, symbol_opps))
    trades.extend(prepare_h3_control(opportunities))
    study = MtfStudy(
        trades=tuple(trades),
        summaries=summarize(trades, len(opportunities)),
        opportunities=len(opportunities),
        spec=DEFAULT_MTF_SPEC,
    )
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(study, generated_at=generated_at)
    payload = {
        "generated_at": generated_at,
        "opportunities": study.opportunities,
        "summaries": [
            {
                "entry_mode": item.entry_mode.value,
                "exit_mode": item.exit_mode.value,
                "filled": item.filled,
                "opportunities": item.opportunities,
                "mean_r": item.mean_r,
                "median_r": item.median_r,
                "win_rate": item.win_rate,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "mean_risk_atr": item.mean_risk_atr,
                "mean_cost_r": item.mean_cost_r,
                "stops": item.stops,
                "targets": item.targets,
                "timeouts": item.timeouts,
                "structures": item.structures,
            }
            for item in study.summaries
        ],
        "trades": [
            {
                "symbol": trade.symbol,
                "entry_mode": trade.entry_mode.value,
                "exit_mode": trade.exit_mode.value,
                "entry_time": trade.entry_time,
                "r_net": trade.r_net,
                "risk_atr": trade.risk_atr,
                "cost_r": trade.cost_r,
                "exit_reason": trade.exit_reason,
                "bars_held": trade.bars_held,
            }
            for trade in study.trades
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    md = args.output_dir / "MTF_PULLBACK.md"
    js = args.output_dir / "MTF_PULLBACK.json"
    _atomic_write(md, markdown)
    _atomic_write(js, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(markdown)
    print(f"MTF 诊断已写入 {md} 与 {js}")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
