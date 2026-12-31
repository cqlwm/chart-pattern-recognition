"""交易心得 C95 / C96 FVG / OB 共振验证报告。

只读 `.data/klines/usdm/{symbol}_{1h,4h}.parquet`，写：

- `.data/trade-review/NOTES_FVG_OB.md/.json`
- `evidence/notes_fvg_ob.json`
- 追加 `evidence/trials.jsonl`（3 行）

口径见 `.memory/85-preregistration-notes-fvg-ob.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ...analysis.fvg import detect_fvgs
from ...analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    detect_order_block_events,
)
from ...core.alpha_trend_indicator import alpha_trend_indicator
from ...core.atr import atr_series
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_alpha_pullback import EntryEvent, simulate_events
from ..notes_alpha_shared import (
    COST,
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    WINDOW_END,
    WINDOW_START,
)
from ..notes_bracket import Trade, analyze_trades, exit_reason_counts
from ..notes_claims import tier_for
from ..notes_fvg_ob import (
    ATR_PERIOD,
    FVG_MAX_AGE_BARS,
    FVG_MIN_GAP_ATR,
    FVG_OB_ARMS,
    HtfZone,
    LtfObEvent,
    build_fvg_zone,
    build_htf_ob_zone,
    fvg_ob_spec,
    fvg_ob_spec_hash,
    select_resonant,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-fvg-ob-resonance"
_VERSION = "notes-fvg-ob-v1"
_FAMILY_BUDGET = 15

_ARM_GATE: dict[str, str] = {
    "ltf_ob_all": "all",
    "c95_htf_fvg_ltf_ob": "c95",
    "c96_htf_ob_ltf_ob": "c96",
}


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    spec_hash: str
    n_events: int
    n_trades: int
    unresolved: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float
    by_symbol: dict[str, dict[str, object]]
    exit_counts: dict[str, int]
    positive_symbols: int
    events_by_symbol: dict[str, int]


def _load_frame(data_dir: Path, symbol: str, interval: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    return pd.read_parquet(path).sort_values("time").reset_index(drop=True)


def _symbol_stats(trades: Sequence[Trade]) -> dict[str, object]:
    if not trades:
        return {"n": 0, "mean_net": None, "win_rate": None, "exit_reasons": {}}
    nets = np.asarray([item.net_return for item in trades], dtype=np.float64)
    return {
        "n": len(trades),
        "mean_net": float(np.mean(nets)),
        "win_rate": float(np.mean(nets > 0.0)),
        "exit_reasons": exit_reason_counts(trades),
    }


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    per_arm_events: dict[str, list[tuple[str, LtfObEvent]]] = {
        arm: [] for arm in FVG_OB_ARMS
    }
    raw_ltf_counts: dict[str, int] = {}
    fvg_zone_counts: dict[str, int] = {}
    ob_zone_counts: dict[str, int] = {}
    per_arm_trades: dict[str, list[Trade]] = {arm: [] for arm in FVG_OB_ARMS}
    per_arm_unresolved: dict[str, int] = {arm: 0 for arm in FVG_OB_ARMS}
    per_arm_by_symbol: dict[str, dict[str, dict[str, object]]] = {
        arm: {} for arm in FVG_OB_ARMS
    }
    per_arm_events_by_symbol: dict[str, dict[str, int]] = {
        arm: {} for arm in FVG_OB_ARMS
    }

    for symbol in SYMBOLS:
        f1h = _load_frame(data_dir, symbol, "1h")
        f4h = _load_frame(data_dir, symbol, "4h")
        t1 = np.asarray(f1h["time"], dtype=np.int64)
        h1 = np.asarray(f1h["high"], dtype=np.float64)
        l1 = np.asarray(f1h["low"], dtype=np.float64)
        c1 = np.asarray(f1h["close"], dtype=np.float64)
        t4 = np.asarray(f4h["time"], dtype=np.int64)
        h4 = np.asarray(f4h["high"], dtype=np.float64)
        l4 = np.asarray(f4h["low"], dtype=np.float64)
        c4 = np.asarray(f4h["close"], dtype=np.float64)
        atr1 = atr_series(h1, l1, c1, ATR_PERIOD)
        atr4 = atr_series(h4, l4, c4, ATR_PERIOD)
        f1h_alpha = alpha_trend_indicator(f1h, atr_multiple=1.0, period=8)
        trend1 = np.asarray(f1h_alpha["trend"], dtype=np.int64)

        fvgs = detect_fvgs(
            h4, l4, c4, atr4,
            min_gap_atr=FVG_MIN_GAP_ATR, max_age_bars=FVG_MAX_AGE_BARS,
        )
        fvg_zones: list[HtfZone] = [
            build_fvg_zone(
                formed_index=fvg.formed_index,
                expires_index=fvg.expires_index,
                side=int(fvg.side),
                low=fvg.gap_low,
                high=fvg.gap_high,
                times4=t4,
            )
            for fvg in fvgs
        ]
        ob4_events, _ = detect_order_block_events(
            f4h, atr4, symbol=symbol, interval="4h", spec=DEFAULT_ORDER_BLOCK_SPEC
        )
        ob_zones: list[HtfZone] = []
        for event in ob4_events:
            block = event.block
            zone = build_htf_ob_zone(
                break_index=block.break_index,
                zone_low=block.zone_low,
                zone_high=block.zone_high,
                direction=block.direction,
                times4=t4,
                closes4=c4,
                max_age_bars=100,
            )
            if zone is not None:
                ob_zones.append(zone)
        ob1_events, _ = detect_order_block_events(
            f1h, atr1, symbol=symbol, interval="1h", spec=DEFAULT_ORDER_BLOCK_SPEC
        )
        ltf_events: list[LtfObEvent] = []
        for event in ob1_events:
            block = event.block
            if not (WINDOW_START <= block.trigger_time < WINDOW_END):
                continue
            ltf_events.append(
                LtfObEvent(
                    index=block.trigger_index,
                    trigger_time=block.trigger_time,
                    direction=block.direction,
                    zone_low=block.zone_low,
                    zone_high=block.zone_high,
                    symbol=symbol,
                )
            )
        raw_ltf_counts[symbol] = len(ltf_events)
        fvg_zone_counts[symbol] = len(fvg_zones)
        ob_zone_counts[symbol] = len(ob_zones)

        for arm in FVG_OB_ARMS:
            gate = _ARM_GATE[arm]
            selected = select_resonant(
                ltf_events, gate=gate, fvg_zones=fvg_zones, ob_zones=ob_zones
            )
            per_arm_events[arm].extend((symbol, item) for item in selected)
            per_arm_events_by_symbol[arm][symbol] = len(selected)
            entry_events = [
                EntryEvent(
                    index=item.index,
                    timestamp=item.trigger_time,
                    symbol=symbol,
                    direction=item.direction,
                    setup=arm,
                )
                for item in selected
            ]
            trades, unresolved = simulate_events(
                entry_events,
                t1,
                c1,
                np.sign(trend1).astype(np.int64),
                symbol=symbol,
                max_hold_bars=24,
                cost=COST,
            )
            per_arm_trades[arm].extend(trades)
            per_arm_unresolved[arm] += unresolved
            per_arm_by_symbol[arm][symbol] = _symbol_stats(trades)

    outcomes: list[_ArmOutcome] = []
    for arm in FVG_OB_ARMS:
        trades = per_arm_trades[arm]
        summary = analyze_trades(
            trades,
            split_ts=SPLIT_TS,
            block_seconds=30 * 86_400,
            n_boot=2000,
            seed=0,
        )
        by_symbol = per_arm_by_symbol[arm]
        positive = sum(
            1
            for stats in by_symbol.values()
            if isinstance(stats.get("mean_net"), float)
            and cast(float, stats["mean_net"]) > 0.0
        )
        outcomes.append(
            _ArmOutcome(
                arm=arm,
                spec_hash=fvg_ob_spec_hash(arm),
                n_events=len(per_arm_events[arm]),
                n_trades=summary.n,
                unresolved=per_arm_unresolved[arm],
                mean_net=summary.mean_net,
                median_net=summary.median_net,
                win_rate=summary.win_rate,
                ci_low=summary.ci_low,
                ci_high=summary.ci_high,
                p_value=summary.p_value,
                train_mean=summary.train_mean,
                holdout_mean=summary.holdout_mean,
                by_symbol=by_symbol,
                exit_counts=exit_reason_counts(trades),
                positive_symbols=positive,
                events_by_symbol=per_arm_events_by_symbol[arm],
            )
        )

    pvalues = {item.arm: item.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [item.spec_hash for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(outcomes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    for item in outcomes:
        p_adj = float(adjusted[item.arm])
        tier = tier_for(
            n=item.n_trades,
            mean_net=item.mean_net,
            ci_low=item.ci_low,
            lift=item.mean_net,
            p_adj=p_adj,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
        )
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-FVG-OB-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n_trades={item.n_trades}; n_events={item.n_events}; "
                f"unresolved={item.unresolved}; net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={item.train_mean:+.4%}; "
                f"holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}; exits={item.exit_counts}"
            ),
            spec_hash=item.spec_hash,
            data_start=DATA_START,
            data_end=DATA_END,
            n=item.n_trades,
            mean=item.mean_net,
            median=item.median_net,
            win_rate=item.win_rate,
            ci_low=item.ci_low,
            ci_high=item.ci_high,
            baseline_n=item.n_trades,
            baseline_mean=0.0,
            lift=item.mean_net,
            p_value=item.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras={
                "n_events": item.n_events,
                "unresolved": item.unresolved,
                "events_by_symbol": item.events_by_symbol,
                "exit_counts": item.exit_counts,
                "by_symbol": item.by_symbol,
                "raw_ltf_ob_counts": raw_ltf_counts,
                "htf_fvg_zone_counts": fvg_zone_counts,
                "htf_ob_zone_counts": ob_zone_counts,
                "cost_round_trip": COST,
                "spec": fvg_ob_spec(item.arm),
            },
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "raw_ltf_ob_counts": raw_ltf_counts,
        "htf_fvg_zone_counts": fvg_zone_counts,
        "htf_ob_zone_counts": ob_zone_counts,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    raw_counts: dict[str, int],
    fvg_counts: dict[str, int],
    ob_counts: dict[str, int],
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C95 / C96 高时间框架 FVG / OB 与低时间框架 OB 共振",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- HTF=4h、LTF=1h；FVG=`analysis.fvg.detect_fvgs(min_gap_atr=0.25,max_age_bars=100)`；OB=`detect_order_block_events(DEFAULT_ORDER_BLOCK_SPEC/ smc-ob-v1)`；区间闭区间重叠=共振；1h OB 触发根收盘入场，单仓，1h AlphaTrend 反向或 24 根出场，14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | 过滤 | 事件数 | 成交数 | 未平仓 | 净均值 | 中位 | 胜率 | 95% CI | p_adj | train / holdout | 正品种 | Tier | 出场分布 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | --- |",
    ]
    filters = {
        "ltf_ob_all": "none（基线）",
        "c95_htf_fvg_ltf_ob": "4h FVG 同向重叠",
        "c96_htf_ob_ltf_ob": "4h OB 同向重叠",
    }
    for item, record in zip(outcomes, records, strict=True):
        lines.append(
            f"| {item.arm} | {filters[item.arm]} | {item.n_events} | {item.n_trades} | "
            f"{item.unresolved} | {_pct(item.mean_net)} | {_pct(item.median_net)} | "
            f"{item.win_rate:.1%} | [{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} | "
            f"{item.exit_counts} |"
        )
    lines.extend(
        [
            "",
            "## 漏斗与分品种",
            "",
            f"- 1h OB 事件（窗口内，按品种）：{raw_counts}",
            f"- 4h FVG zone 数（按品种）：{fvg_counts}；4h OB zone 数：{ob_counts}",
            "",
        ]
    )
    for item, record in zip(outcomes, records, strict=True):
        lines.extend(
            [
                f"### {item.arm} → {record.tier.value}",
                "",
                "选中事件按品种：" + str(item.events_by_symbol),
                "",
                "| 品种 | n | 净均值 | 胜率 | 出场分布 |",
                "| --- | ---: | ---: | ---: | --- |",
            ]
        )
        for symbol in SYMBOLS:
            stats = item.by_symbol[symbol]
            mean_net = stats.get("mean_net")
            win_rate = stats.get("win_rate")
            reasons = stats.get("exit_reasons")
            lines.append(
                f"| {symbol} | {stats.get('n')} | "
                f"{_pct(float(mean_net)) if isinstance(mean_net, (int, float)) else '—'} | "
                f"{f'{float(win_rate):.1%}' if isinstance(win_rate, (int, float)) else '—'} | "
                f"{reasons if isinstance(reasons, dict) else '—'} |"
            )
        lines.append("")
    lines.extend(["## 结论", ""])
    for record in records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{arm}` → **{record.tier.value}**：{record.reason}")
    return lines


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    outcomes = cast(list[_ArmOutcome], result["outcomes"])
    records = cast(list[EvidenceRecord], result["records"])
    raw_counts = cast(dict[str, int], result["raw_ltf_ob_counts"])
    fvg_counts = cast(dict[str, int], result["htf_fvg_zone_counts"])
    ob_counts = cast(dict[str, int], result["htf_ob_zone_counts"])
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={
            "m": m,
            "exploratory": False,
            "raw_ltf_ob_counts": raw_counts,
            "htf_fvg_zone_counts": fvg_counts,
            "htf_ob_zone_counts": ob_counts,
        },
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_fvg_ob.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n_events": item.n_events,
                "n_trades": item.n_trades,
                "unresolved": item.unresolved,
                "mean_net": item.mean_net,
                "median_net": item.median_net,
                "win_rate": item.win_rate,
                "ci": [item.ci_low, item.ci_high],
                "p_value": item.p_value,
                "p_adjusted": record.p_adjusted,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "exit_counts": item.exit_counts,
                "events_by_symbol": item.events_by_symbol,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "raw_ltf_ob_counts": raw_counts,
        "htf_fvg_zone_counts": fvg_counts,
        "htf_ob_zone_counts": ob_counts,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_FVG_OB.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_FVG_OB.md").write_text(
        "\n".join(
            _render_markdown(outcomes, records, m, raw_counts, fvg_counts, ob_counts, generated_at)
        )
        + "\n",
        encoding="utf-8",
    )
    return evidence


def _append_trials(evidence: EvidenceFile, trials_path: Path = _TRIALS_PATH) -> int:
    ledger = TrialLedger(trials_path)
    fresh: list[EvidenceRecord] = []
    for record in evidence.records:
        if ledger.has_spec(record.spec_hash):
            continue
        ledger.guard_new_attempt(record.spec_hash, _FAMILY, budget=_FAMILY_BUDGET)
        fresh.append(record)
    if not fresh:
        return 0
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params={
                    "cost_round_trip": COST,
                    "fvg_min_gap_atr": 0.25,
                    "fvg_max_age_bars": 100.0,
                    "max_hold_bars": 24.0,
                },
                note="notes fvg-ob preregistered; R-NOTES-FVG-OB-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C95/C96 FVG/OB 共振验证")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    result = build_result(args.data_dir)
    evidence = _write(result, output_dir=args.output_dir, evidence_dir=args.evidence_dir)
    written = 0 if args.no_ledger else _append_trials(evidence)
    for record in evidence.records:
        print(
            f"[{record.hypothesis_id}] n={record.n} mean={_pct(record.mean)} "
            f"tier={record.tier.value}"
        )
    print(f"notes_fvg_ob: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
