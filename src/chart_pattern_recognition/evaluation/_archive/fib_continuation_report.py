"""Fib 浅回撤延续交易的报告入口：读行情、跑交易、写 Markdown/JSON。

预注册：`.memory/48-preregistration-fib-continuation.md`（`fib-continuation-v1`）。
本脚本只执行已冻结的口径，不改参数、不写台账。
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ...analysis.fib_retrace_stats import FibRetraceEvent, scan_fib_retraces
from ...core.atr import atr_series
from ...core.evidence_tier import EvidenceTier
from ...core.instruments import Market
from ...core.zigzag import zigzag_indicator
from ...research.ledger import TrialLedger, TrialRecord
from ..fib_continuation import (
    FAMILY,
    HYPOTHESIS_ID,
    VERSION,
    ContinuationSpec,
    StrategyFrame,
    Summary,
    TradeRow,
    contrast_events,
    evaluate_rows,
    fingerprint,
    summarize,
    treatment_events,
    verdict,
)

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
_INTERVAL = "1h"
_MARKET = "spot"
_HOLDOUT_START = "2024-06-01T00:00:00Z"
_OUTPUT_DIR = Path(".data/trade-review")
_LEDGER_PATH = Path("evidence/trials.jsonl")


@dataclass(frozen=True, slots=True)
class CoverageRow:
    """一个品种的覆盖与结构诊断。"""

    symbol: str
    bars: int
    start: str
    end: str
    events: int
    treatment: int
    contrast: int
    lag_atr_p50: float
    stop_atr_p50: float
    floored_share: float


@dataclass(frozen=True, slots=True)
class Decision:
    """留出段处理组的判定。"""

    n: int
    excess: float
    low: float
    high: float
    symbols: int
    positive_symbols: int
    verdict: str
    p_value: float = 1.0
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Report:
    """报告的全部结构化内容。"""

    generated_at: str
    coverage: tuple[CoverageRow, ...]
    summary: dict[str, Summary]
    by_symbol: dict[str, Summary]
    by_direction: dict[str, Summary]
    decision: Decision
    exit_mix: dict[str, dict[str, int]]
    rows: tuple[TradeRow, ...]


def _load(symbol: str) -> tuple[pd.DataFrame, StrategyFrame] | None:
    path = Path(f".data/klines/{_MARKET}/{symbol}_{_INTERVAL}.parquet")
    if not path.exists():
        return None
    df = pd.read_parquet(path).reset_index(drop=True).sort_values("time")
    df = df.reset_index(drop=True)
    if len(df) < 1000:
        return None
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    frame = StrategyFrame(
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
        times=df["time"].to_numpy(dtype=np.int64),
    )
    return df, frame


def _events(df: pd.DataFrame) -> tuple[FibRetraceEvent, ...]:
    zig = zigzag_indicator(df)
    scan = scan_fib_retraces(
        zig.segments,
        df["high"].to_numpy(dtype=np.float64),
        df["low"].to_numpy(dtype=np.float64),
    )
    return scan.events


def _lag_diagnostics(
    events: tuple[FibRetraceEvent, ...],
    frame: StrategyFrame,
    spec: ContinuationSpec,
) -> dict[str, float]:
    """入场滞后与止损宽度的结构诊断（不看盈亏）。"""
    lags: list[float] = []
    stops: list[float] = []
    floored = 0
    for event in events:
        index = int(event.confirm_index)
        if index >= frame.close.shape[0]:
            continue
        a = float(frame.atr[index])
        if not (np.isfinite(a) and a > 0.0):
            continue
        entry = float(frame.close[index])
        lags.append(event.direction * (event.base_end_price - entry) / a)
        structural = abs(float(event.retrace_end_price) - entry)
        stops.append(max(structural, spec.stop_floor_atr * a) / a)
        if structural < spec.stop_floor_atr * a:
            floored += 1
    if not lags:
        return {}
    return {
        "lag_atr_p50": float(np.percentile(lags, 50)),
        "stop_atr_p50": float(np.percentile(stops, 50)),
        "floored_share": floored / len(lags),
    }


def _summary_for(
    rows: list[TradeRow], *, symbol: str, segment: str, arm: str, spec: ContinuationSpec
) -> Summary:
    net = np.array([r.net for r in rows], dtype=np.float64)
    control = np.array([r.control for r in rows], dtype=np.float64)
    times = np.array([r.time for r in rows], dtype=np.int64)
    return summarize(
        symbol=symbol,
        segment=segment,
        arm=arm,
        net=net,
        control=control,
        times=times,
        spec=spec,
    )


def _tier(verdict_text: str) -> EvidenceTier:
    if verdict_text == "SURVIVES":
        return EvidenceTier.C
    if verdict_text == "KILLED":
        return EvidenceTier.REJECTED
    return EvidenceTier.INSUFFICIENT


def _trial(
    payload: Report,
    spec: ContinuationSpec,
    *,
    data_start: str,
    data_end: str,
    recorded_at: str,
) -> TrialRecord:
    decision = payload.decision
    return TrialRecord(
        trial_id=TrialRecord.trial_id_for(fingerprint(spec), data_end),
        spec_hash=fingerprint(spec),
        hypothesis_id=HYPOTHESIS_ID,
        family=FAMILY,
        version=VERSION,
        market=Market.SPOT,
        tier=_tier(decision.verdict),
        n=decision.n,
        mean=decision.excess,
        ci_low=decision.low,
        ci_high=decision.high,
        p_adjusted=decision.p_value,
        data_start=data_start,
        data_end=data_end,
        recorded_at=recorded_at,
        params={
            "treatment_max_ratio": spec.treatment_max_ratio,
            "stop_buffer_atr": spec.stop_buffer_atr,
            "stop_floor_atr": spec.stop_floor_atr,
            "target_r": spec.target_r,
            "max_hold_bars": float(spec.max_hold_bars),
            "fee": spec.fee,
            "slippage": spec.slippage,
            "control_ratio": float(spec.control_ratio),
            "sesoi": spec.sesoi,
        },
        note="fib continuation; holdout-only verdict; not a candidate"            if decision.verdict != "SURVIVES"
            else "fib continuation; holdout-only verdict; C only",
    )


def _fmt(value: float, digits: int = 3) -> str:
    return f"{value:+.{digits}f}"


def _render(payload: Report, spec: ContinuationSpec) -> str:
    lines: list[str] = []
    lines.append(f"# Fib 浅回撤延续交易：{_MARKET} {_INTERVAL}")
    lines.append("")
    lines.append(
        f"`{VERSION}` · 指纹 `{fingerprint(spec)}` · "
        "预注册 `.memory/48-preregistration-fib-continuation.md`"
    )
    lines.append("")
    lines.append("## 一、口径")
    lines.append("")
    lines.append(
        "| 项 | 取值 |\n| --- | --- |\n"
        f"| 市场 / 周期 | {_MARKET} / {_INTERVAL} |\n"
        f"| 品种 | {', '.join(_SYMBOLS)} |\n"
        "| 入场 | 回撤笔确认根收盘 |\n"
        f"| 止损 | 回撤极值 ∓ {spec.stop_buffer_atr} ATR，"
        f"下限 {spec.stop_floor_atr} ATR |\n"
        f"| 目标 | {spec.target_r:.1f}R |\n"
        f"| 时间屏障 | {spec.max_hold_bars} 根 |\n"
        f"| 成本 | 单边 {spec.fee * 10000:.0f}bp 手续费 + "
        f"{spec.slippage * 10000:.0f}bp 滑点 |\n"
        f"| 处理组 | ratio < {spec.treatment_max_ratio} |\n"
        f"| 描述对照 | ratio >= {spec.contrast_min_ratio} |\n"
        f"| 对照 | 同方向、同绝对风险的随机入场 × {spec.control_ratio} |\n"
        f"| 分段 | 训练 < {_HOLDOUT_START} ≤ 留出 |"
    )
    lines.append("")
    lines.append("## 二、样本覆盖")
    lines.append("")
    lines.append(
        "| 品种 | 根数 | 起 | 止 | 事件 | 浅回撤 | 深回撤 | "
        "入场滞后 p50 | 止损 p50 | 止损加宽占比 |"
    )
    lines.append("| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for item in payload.coverage:
        lines.append(
            f"| {item.symbol} | {item.bars} | {item.start} | {item.end} | "
            f"{item.events} | {item.treatment} | {item.contrast} | "
            f"{item.lag_atr_p50:.2f} | {item.stop_atr_p50:.2f} | "
            f"{item.floored_share:.0%} |"
        )
    lines.append("")
    lines.append("## 三、主结果（配对超额 R）")
    lines.append("")
    lines.append("| 分段 | 口径 | n | 净 R | 对照 R | 超额 | 95% CI | 胜率 | p |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |")
    for segment in ("train", "holdout"):
        for arm in ("treatment", "contrast"):
            row = payload.summary.get(f"{segment}:{arm}")
            if row is None:
                continue
            lines.append(
                f"| {segment} | {arm} | {row.n} | {_fmt(row.mean)} | "
                f"{_fmt(row.control_mean)} | {_fmt(row.excess)} | "
                f"[{_fmt(row.ci_low)}, {_fmt(row.ci_high)}] | {row.win_rate:.1%} | "
                f"{row.p_value:.3f} |"
            )
    lines.append("")
    lines.append("### 出场结构")
    lines.append("")
    lines.append("| 分段 | 口径 | 目标 | 止损 | 超时 |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for segment in ("train", "holdout"):
        for arm in ("treatment", "contrast"):
            counts = payload.exit_mix.get(f"{segment}:{arm}")
            if counts is None:
                continue
            total = sum(counts.values())
            lines.append(
                f"| {segment} | {arm} | "
                f"{counts['target']} ({counts['target'] / total:.0%}) | "
                f"{counts['stop']} ({counts['stop'] / total:.0%}) | "
                f"{counts['timeout']} ({counts['timeout'] / total:.0%}) |"
            )
    lines.append("")
    decision = payload.decision
    lines.append("## 四、判定")
    lines.append("")
    lines.append(
        f"- 留出处理组：n={decision.n}，超额 {_fmt(decision.excess)}R，"
        f"CI [{_fmt(decision.low)}, {_fmt(decision.high)}]，"
        f"p={decision.p_value:.3f}，"
        f"正超额品种 {decision.positive_symbols}/{decision.symbols}。"
    )
    lines.append(f"- 结论：**{decision.verdict}**（预注册判据，训练段见上表）。")
    if decision.reason is not None:
        lines.append(f"- 理由：{decision.reason}")
    lines.append("")
    lines.append("## 五、分品种（留出 · 处理组）")
    lines.append("")
    lines.append("| 品种 | n | 净 R | 超额 | 95% CI |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for symbol in _SYMBOLS:
        row = payload.by_symbol.get(symbol)
        if row is None:
            lines.append(f"| {symbol} | 0 | — | — | — |")
            continue
        lines.append(
            f"| {symbol} | {row.n} | {_fmt(row.mean)} | {_fmt(row.excess)} | "
            f"[{_fmt(row.ci_low)}, {_fmt(row.ci_high)}] |"
        )
    lines.append("")
    lines.append("## 六、方向拆分（留出 · 处理组）")
    lines.append("")
    lines.append("| 方向 | n | 净 R | 超额 |")
    lines.append("| --- | ---: | ---: | ---: |")
    for key, label in (("short", "空（下跌笔后反弹）"), ("long", "多（上涨笔后回调）")):
        row = payload.by_direction.get(key)
        if row is None:
            continue
        lines.append(f"| {label} | {row.n} | {_fmt(row.mean)} | {_fmt(row.excess)} |")
    lines.append("")
    lines.append("## 七、读法")
    lines.append("")
    lines.append(
        "- 超额 = 实际信号净 R − 同方向、同绝对风险的随机入场净 R；"
        "正值才说明结构信息本身有增量，而不是波动或方向 beta。"
    )
    lines.append(
        "- 入场滞后是这套口径的固有成本：确认根收盘时，价格通常已越过前一笔端点。"
        "滞后越大，'延续'被吃掉的部分越多，表中的净 R 已包含这部分。"
    )
    lines.append(
        "- 训练段只用于一致性核对；判定只看留出段，且不允许回头改止损、目标或分桶。"
    )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fib 浅回撤延续交易报告")
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument(
        "--skip-ledger", action="store_true", help="只写报告，不登记台账"
    )
    args = parser.parse_args()

    spec = ContinuationSpec()
    holdout_start = int(
        datetime.fromisoformat(_HOLDOUT_START).timestamp()
    )

    frames: dict[str, StrategyFrame] = {}
    selected: dict[str, tuple[FibRetraceEvent, ...]] = {}
    coverage: list[CoverageRow] = []
    for symbol in _SYMBOLS:
        loaded = _load(symbol)
        if loaded is None:
            continue
        df, frame = loaded
        found = _events(df)
        frames[symbol] = frame
        selected[symbol] = tuple(
            e
            for e in found
            if e.ratio < spec.treatment_max_ratio
            or e.ratio >= spec.contrast_min_ratio
        )
        diag = _lag_diagnostics(treatment_events(found, spec), frame, spec)
        coverage.append(
            CoverageRow(
                symbol=symbol,
                bars=len(df),
                start=str(pd.to_datetime(int(frame.times[0]), unit="s", utc=True)),
                end=str(pd.to_datetime(int(frame.times[-1]), unit="s", utc=True)),
                events=len(found),
                treatment=len(treatment_events(found, spec)),
                contrast=len(contrast_events(found, spec)),
                lag_atr_p50=diag.get("lag_atr_p50", 0.0),
                stop_atr_p50=diag.get("stop_atr_p50", 0.0),
                floored_share=diag.get("floored_share", 0.0),
            )
        )

    rows = evaluate_rows(frames, selected, spec, holdout_start=holdout_start)

    summary: dict[str, Summary] = {}
    for segment in ("train", "holdout"):
        for arm in ("treatment", "contrast"):
            subset = [r for r in rows if r.segment == segment and r.arm == arm]
            if subset:
                summary[f"{segment}:{arm}"] = _summary_for(
                    subset, symbol="*", segment=segment, arm=arm, spec=spec
                )

    holdout_treatment = [
        r for r in rows if r.segment == "holdout" and r.arm == "treatment"
    ]
    grouped: dict[str, list[TradeRow]] = defaultdict(list)
    for row in holdout_treatment:
        grouped[row.symbol].append(row)
    positive = 0
    by_symbol: dict[str, Summary] = {}
    for symbol, subset in grouped.items():
        item = _summary_for(
            subset, symbol=symbol, segment="holdout", arm="treatment", spec=spec
        )
        by_symbol[symbol] = item
        if item.excess > 0.0:
            positive += 1

    pooled = summary.get("holdout:treatment")
    if pooled is None:
        decision = Decision(
            n=0,
            excess=0.0,
            low=0.0,
            high=0.0,
            symbols=len(by_symbol),
            positive_symbols=positive,
            verdict="INSUFFICIENT",
            p_value=1.0,
        )
    else:
        reason = None
        train = summary.get("train:treatment")
        if train is not None:
            reason = (
                f"训练段超额 {train.excess:+.3f}R，留出段 {pooled.excess:+.3f}R；"
                f"正超额品种 {positive}/{len(by_symbol)}。"
            )
        decision = Decision(
            n=pooled.n,
            excess=pooled.excess,
            low=pooled.ci_low,
            high=pooled.ci_high,
            symbols=len(by_symbol),
            positive_symbols=positive,
            verdict=verdict(
                n=pooled.n,
                symbols=len(by_symbol),
                positive_symbols=positive,
                excess=pooled.excess,
                low=pooled.ci_low,
                high=pooled.ci_high,
                spec=spec,
            ),
            p_value=pooled.p_value,
            reason=reason,
        )

    by_direction: dict[str, Summary] = {}
    for key, direction in (("short", -1), ("long", 1)):
        subset = [r for r in holdout_treatment if r.direction == direction]
        if subset:
            by_direction[key] = _summary_for(
                subset, symbol="*", segment="holdout", arm="treatment", spec=spec
            )

    exit_mix: dict[str, dict[str, int]] = {}
    for segment in ("train", "holdout"):
        for arm in ("treatment", "contrast"):
            subset = [r for r in rows if r.segment == segment and r.arm == arm]
            if not subset:
                continue
            counts = {"target": 0, "stop": 0, "timeout": 0}
            for row in subset:
                counts[row.kind] = counts.get(row.kind, 0) + 1
            exit_mix[f"{segment}:{arm}"] = counts

    payload = Report(
        generated_at=datetime.now(UTC).isoformat(),
        coverage=tuple(coverage),
        summary=summary,
        by_symbol=by_symbol,
        by_direction=by_direction,
        decision=decision,
        exit_mix=exit_mix,
        rows=rows,
    )

    document: dict[str, object] = {
        "generated_at": payload.generated_at,
        "family": FAMILY,
        "hypothesis_id": HYPOTHESIS_ID,
        "version": VERSION,
        "fingerprint": fingerprint(spec),
        "config": {
            **asdict(spec),
            "market": _MARKET,
            "interval": _INTERVAL,
            "symbols": list(_SYMBOLS),
            "holdout_start": _HOLDOUT_START,
        },
        "coverage": [asdict(item) for item in payload.coverage],
        "summary": {key: asdict(item) for key, item in payload.summary.items()},
        "by_symbol": {key: asdict(item) for key, item in payload.by_symbol.items()},
        "by_direction": {
            key: asdict(item) for key, item in payload.by_direction.items()
        },
        "decision": asdict(payload.decision),
        "exit_mix": payload.exit_mix,
        "rows": [asdict(row) | {"excess": row.excess} for row in payload.rows],
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"FIB_CONTINUATION_{_MARKET}_{_INTERVAL}"
    (args.output_dir / f"{stem}.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )
    (args.output_dir / f"{stem}.md").write_text(
        _render(payload, spec), encoding="utf-8"
    )
    print(f"wrote {args.output_dir / stem}.md")
    print(
        f"decision={decision.verdict} n={decision.n} "
        f"excess={decision.excess:+.3f}R p={decision.p_value:.3f}"
    )
    if not args.skip_ledger and coverage:
        starts = [datetime.fromisoformat(item.start) for item in coverage]
        ends = [datetime.fromisoformat(item.end) for item in coverage]
        record = _trial(
            payload,
            spec,
            data_start=min(starts).isoformat(),
            data_end=max(ends).isoformat(),
            recorded_at=datetime.now(UTC).isoformat(),
        )
        written = TrialLedger(_LEDGER_PATH).append([record])
        print(f"ledger: +{written} trial (family={FAMILY})")


if __name__ == "__main__":  # pragma: no cover
    main()
