"""交易心得 C37 趋势段内 AlphaValue 回调/再突破验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_REBREAK.md/.json`
- `evidence/notes_rebreak.json`
- 追加 `evidence/trials.jsonl`（2 行）

口径见 `.memory/77-preregistration-notes-rebreak.md`。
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

from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_alpha_shared import (
    COST,
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    load_alpha_5m,
)
from ..notes_claims import tier_for
from ..notes_rebreak import (
    REBREAK_ARMS,
    ContrastSummary,
    DayDiff,
    SegmentRec,
    analyze_contrast,
    arm1_day_rows,
    arm2_day_rows,
    rebreak_spec,
    rebreak_spec_hash,
    segment_records,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-rebreak"
_VERSION = "notes-rebreak-v1"
_FAMILY_BUDGET = 15
_FAST_INTERVAL_BARS = 6


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    spec_hash: str
    summary: ContrastSummary
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int
    event_stats: dict[str, object]


def _by_symbol(rows: Sequence[DayDiff]) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for symbol in SYMBOLS:
        items = [item.diff for item in rows if item.symbol == symbol]
        if not items:
            out[symbol] = {"n_days": 0, "mean_diff": None, "n_items": 0}
            continue
        out[symbol] = {
            "n_days": len(items),
            "mean_diff": float(np.mean(items)),
            "n_items": int(sum(item.n_items for item in rows if item.symbol == symbol)),
        }
    return out


def _positive(by_symbol: dict[str, dict[str, object]]) -> int:
    return sum(
        1
        for stats in by_symbol.values()
        if isinstance(stats.get("mean_diff"), float)
        and float(cast(float, stats["mean_diff"])) > 0.0
    )


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_recs: list[SegmentRec] = []
    for symbol in SYMBOLS:
        frame = load_alpha_5m(data_dir, symbol)
        recs = segment_records(
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["alpha_value"], dtype=np.float64),
            np.asarray(frame["trend"], dtype=np.int64),
            symbol=symbol,
        )
        all_recs.extend(recs)

    rows1 = arm1_day_rows(all_recs)
    rows2 = arm2_day_rows(all_recs, fast_interval_bars=_FAST_INTERVAL_BARS)
    both = [
        item
        for item in all_recs
        if item.trade1 is not None and item.trade2 is not None
    ]
    second_resolved = [
        item for item in all_recs if item.trade2 is not None and item.gap is not None
    ]
    fast = [item for item in second_resolved if item.gap is not None and item.gap <= _FAST_INTERVAL_BARS]
    slow = [item for item in second_resolved if item.gap is not None and item.gap > _FAST_INTERVAL_BARS]

    def _mean(values: Sequence[float]) -> float | None:
        return float(np.mean(values)) if values else None

    event_stats: dict[str, object] = {
        "n_segments_with_recross": len(all_recs),
        "n_paired_segments_both_resolved": len(both),
        "mean_net1_paired": _mean(
            [item.trade1[0] for item in both if item.trade1 is not None]
        ),
        "mean_net2_paired": _mean(
            [item.trade2[0] for item in both if item.trade2 is not None]
        ),
        "n_second_resolved": len(second_resolved),
        "n_fast": len(fast),
        "n_slow": len(slow),
        "mean_net2_fast": _mean(
            [item.trade2[0] for item in fast if item.trade2 is not None]
        ),
        "mean_net2_slow": _mean(
            [item.trade2[0] for item in slow if item.trade2 is not None]
        ),
        "gap_median": (
            float(np.median([item.gap for item in second_resolved if item.gap is not None]))
            if second_resolved
            else None
        ),
    }

    summaries = {
        "rebreak2_minus_rebreak1": analyze_contrast(
            rows1, split_ts=SPLIT_TS, block_seconds=30 * 86_400, n_boot=2000, seed=0
        ),
        "rebreak2_fast_minus_slow": analyze_contrast(
            rows2, split_ts=SPLIT_TS, block_seconds=30 * 86_400, n_boot=2000, seed=0
        ),
    }
    rows_by_arm = {
        "rebreak2_minus_rebreak1": rows1,
        "rebreak2_fast_minus_slow": rows2,
    }

    pvalues = {arm: summaries[arm].p_value for arm in REBREAK_ARMS}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = {arm: rebreak_spec_hash(arm) for arm in REBREAK_ARMS}
    fresh = [h for h in hashes.values() if not ledger.has_spec(h)]
    total_m = max(len(REBREAK_ARMS), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    outcomes: list[_ArmOutcome] = []
    records: list[EvidenceRecord] = []
    for arm in REBREAK_ARMS:
        summary = summaries[arm]
        by_symbol = _by_symbol(rows_by_arm[arm])
        positive = _positive(by_symbol)
        p_adj = float(adjusted[arm])
        tier = tier_for(
            n=summary.n,
            mean_net=summary.mean_diff,
            ci_low=summary.ci_low,
            lift=summary.mean_diff,
            p_adj=p_adj,
            train_mean=summary.train_mean,
            holdout_mean=summary.holdout_mean,
            positive_symbols=positive,
            total_symbols=len(SYMBOLS),
        )
        win_rate_days = float(
            np.mean([item.diff > 0.0 for item in rows_by_arm[arm]])
        )
        arm_events: dict[str, object] = {
            "n_days": summary.n,
            "paired_segments": event_stats["n_paired_segments_both_resolved"],
            "mean_net1_paired": event_stats["mean_net1_paired"],
            "mean_net2_paired": event_stats["mean_net2_paired"],
            "n_fast": event_stats["n_fast"],
            "n_slow": event_stats["n_slow"],
            "mean_net2_fast": event_stats["mean_net2_fast"],
            "mean_net2_slow": event_stats["mean_net2_slow"],
            "by_symbol": by_symbol,
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-REBREAK-001:{arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n_days={summary.n}; mean_diff={summary.mean_diff:+.4%}; "
                f"CI=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
                f"holdout={summary.holdout_mean:+.4%}; pos={positive}/{len(SYMBOLS)}"
            ),
            spec_hash=hashes[arm],
            data_start=DATA_START,
            data_end=DATA_END,
            n=summary.n,
            mean=summary.mean_diff,
            median=summary.median_diff,
            win_rate=win_rate_days,
            ci_low=summary.ci_low,
            ci_high=summary.ci_high,
            baseline_n=summary.n,
            baseline_mean=0.0,
            lift=summary.mean_diff,
            p_value=summary.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=summary.train_mean,
            holdout_mean=summary.holdout_mean,
            positive_symbols=positive,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras={
                "events": arm_events,
                "share_days_diff_positive": win_rate_days,
                "cost_round_trip": COST,
                "spec": rebreak_spec(arm),
            },
        )
        records.append(record)
        outcomes.append(
            _ArmOutcome(
                arm=arm,
                spec_hash=hashes[arm],
                summary=summary,
                by_symbol=by_symbol,
                positive_symbols=positive,
                event_stats=arm_events,
            )
        )

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "event_stats": event_stats,
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    event_stats: dict[str, object],
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C37 趋势段内 AlphaValue 回调/再突破次数",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 趋势段=`sign(trend)` 连续区间；再突破=段内 close 按趋势方向穿越 alpha_value；事件根收盘入场；反向翻转或 24h 收盘出场；14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 对比臂 | n_symbol_days | mean_diff | median | 95% CI | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        p_adj = record.p_adjusted if record.p_adjusted is not None else float("nan")
        lines.append(
            f"| {item.arm} | {s.n} | {_pct(s.mean_diff)} | {_pct(s.median_diff)} | "
            f"[{_pct(s.ci_low)}, {_pct(s.ci_high)}] | {p_adj:.4f} | "
            f"{_pct(s.train_mean)} / {_pct(s.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    lines.extend(
        [
            "",
            "## 事件层描述",
            "",
            (
                f"- 有再突破的趋势段：{event_stats.get('n_segments_with_recross')}；"
                f"前 2 次再突破均可解析的配对段："
                f"{event_stats.get('n_paired_segments_both_resolved')}"
            ),
            (
                f"- 配对段 mean(net1)="
                f"{_pct(cast(float | None, event_stats.get('mean_net1_paired')))}，"
                f"mean(net2)="
                f"{_pct(cast(float | None, event_stats.get('mean_net2_paired')))}"
            ),
            (
                f"- 第 2 次再突破可解析事件：fast n={event_stats.get('n_fast')}，"
                f"mean={_pct(cast(float | None, event_stats.get('mean_net2_fast')))}；"
                f"slow n={event_stats.get('n_slow')}，"
                f"mean={_pct(cast(float | None, event_stats.get('mean_net2_slow')))}；"
                f"间隔中位数={event_stats.get('gap_median')} 根"
            ),
            "",
            "## 分品种",
            "",
        ]
    )
    for item in outcomes:
        lines.extend(
            [
                f"### {item.arm}",
                "",
                "| 品种 | 日数 | 事件数 | diff 均值 |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for symbol in SYMBOLS:
            stats = item.by_symbol[symbol]
            lines.append(
                f"| {symbol} | {stats['n_days']} | {stats['n_items']} | "
                f"{_pct(cast(float | None, stats['mean_diff']))} |"
            )
        lines.append("")
    lines.extend(["## 结论", ""])
    for record in records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{arm}` → **{record.tier.value}**：{record.reason}")
    lines.extend(
        [
            "",
            "> 注：diff > 0 只表示“第 2 次再突破入场优于第 1 次”（或 fast 优于 slow）；",
            "> 若事件绝对净收益为负，对比显著也不等于可交易。",
        ]
    )
    return lines


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    outcomes = cast(list[_ArmOutcome], result["outcomes"])
    records = cast(list[EvidenceRecord], result["records"])
    event_stats = cast(dict[str, object], result["event_stats"])
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": False, "event_stats": event_stats},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_rebreak.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n_days": s.n,
                "mean_diff": s.mean_diff,
                "median_diff": s.median_diff,
                "ci": [s.ci_low, s.ci_high],
                "p_value": s.p_value,
                "p_adjusted": record.p_adjusted,
                "train_mean": s.train_mean,
                "holdout_mean": s.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "events": item.event_stats,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms_json,
        "event_stats": event_stats,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_REBREAK.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_REBREAK.md").write_text(
        "\n".join(_render_markdown(outcomes, records, m, event_stats, generated_at)) + "\n",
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
                    "max_hold_bars": 288.0,
                    "fast_interval_bars": 6.0,
                },
                note="notes rebreak preregistered; R-NOTES-REBREAK-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C37 AlphaValue 再突破验证")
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
            f"[{record.hypothesis_id}] n_days={record.n} diff={record.mean:+.4%} "
            f"tier={record.tier.value}"
        )
    print(f"notes_rebreak: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
