"""交易心得 C41 每日极值时间与突破时间统计报告。

只读 `.data/klines/usdm/{symbol}_{1d,5m}.parquet`，写：

- `.data/trade-review/NOTES_TIME_STATS.md/.json`
- `evidence/notes_time_stats.json`
- 追加 `evidence/trials.jsonl`（4 行）

口径见 `.memory/82-preregistration-notes-time-stats.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ...core.evidence_tier import EvidenceTier
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_alpha_shared import (
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    WINDOW_END,
    WINDOW_START,
)
from ..notes_time_stats import (
    BUCKETS,
    EVENT_TYPES,
    N_SIM,
    SEED,
    TimeStatsSummary,
    analyze_event_type,
    extract_day_events,
    time_stats_spec,
    time_stats_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-time-stats"
_VERSION = "notes-time-stats-v1"
_FAMILY_BUDGET = 10


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    per_event: dict[str, list[int]] = {event: [] for event in EVENT_TYPES}
    for symbol in SYMBOLS:
        f5 = pd.read_parquet(
            data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
        ).sort_values("time")
        f5 = f5[(f5["time"] >= WINDOW_START) & (f5["time"] < WINDOW_END)]
        f1 = pd.read_parquet(
            data_dir / "klines" / "usdm" / f"{symbol}_1d.parquet"
        ).sort_values("time")
        events = extract_day_events(
            np.asarray(f5["time"], dtype=np.int64),
            np.asarray(f5["high"], dtype=np.float64),
            np.asarray(f5["low"], dtype=np.float64),
            np.asarray(f1["time"], dtype=np.int64),
            np.asarray(f1["high"], dtype=np.float64),
            np.asarray(f1["low"], dtype=np.float64),
        )
        for event in EVENT_TYPES:
            per_event[event].extend(events[event])

    summaries: dict[str, TimeStatsSummary] = {
        event: analyze_event_type(
            per_event[event], event=event, split_ts=SPLIT_TS, n_sim=N_SIM, seed=SEED
        )
        for event in EVENT_TYPES
    }
    pvalues = {event: summaries[event].p_value for event in EVENT_TYPES}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = {event: time_stats_spec_hash(event) for event in EVENT_TYPES}
    fresh = [h for h in hashes.values() if not ledger.has_spec(h)]
    total_m = max(len(EVENT_TYPES), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    arms_json: list[dict[str, object]] = []
    for event in EVENT_TYPES:
        summary = summaries[event]
        p_adj = float(adjusted[event])
        if summary.n < 30:
            tier = "INSUFFICIENT"
        elif (
            p_adj < 0.05
            and summary.top_ratio >= 1.5
            and summary.overlap_top3 >= 2
        ):
            tier = "C"
        else:
            tier = "REJECTED"
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-TIME-STATS-001:{event}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=EvidenceTier(tier),
            reason=(
                f"n={summary.n}; top_hour={summary.top_hour:02d} UTC; "
                f"top_share={summary.top_share:.2%} (ratio {summary.top_ratio:.2f}, uniform 4.17%); "
                f"top3={summary.top3_hours} share={summary.top3_share:.2%}; "
                f"chi2={summary.chi2:.1f}; p={summary.p_value:.4f}; p_adj={p_adj:.4f}; "
                f"train_top3={summary.train_top3}; holdout_top3={summary.holdout_top3}; "
                f"overlap={summary.overlap_top3}/3"
            ),
            spec_hash=hashes[event],
            data_start=DATA_START,
            data_end=DATA_END,
            n=summary.n,
            mean=summary.top_share,
            median=summary.top3_share,
            win_rate=summary.top_share,
            ci_low=summary.wilson_low,
            ci_high=summary.wilson_high,
            baseline_n=summary.n,
            baseline_mean=1.0 / BUCKETS,
            lift=summary.top_share - 1.0 / BUCKETS,
            p_value=summary.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=None,
            holdout_mean=None,
            positive_symbols=None,
            total_symbols=None,
            timeframe_consistent=None,
            extras={
                "event_definition": time_stats_spec(event)["event_definition"],
                "top_hour": summary.top_hour,
                "top_ratio": summary.top_ratio,
                "top3_hours": list(summary.top3_hours),
                "train_top3": list(summary.train_top3),
                "holdout_top3": list(summary.holdout_top3),
                "overlap_top3": summary.overlap_top3,
                "counts": list(summary.counts),
                "chi2": summary.chi2,
                "spec": time_stats_spec(event),
            },
        )
        records.append(record)
        arms_json.append(
            {
                "event": event,
                "spec_hash": hashes[event],
                "tier": tier,
                "n": summary.n,
                "top_hour": summary.top_hour,
                "top_share": summary.top_share,
                "top_ratio": summary.top_ratio,
                "top3_hours": list(summary.top3_hours),
                "top3_share": summary.top3_share,
                "chi2": summary.chi2,
                "p_value": summary.p_value,
                "p_adjusted": p_adj,
                "wilson": [summary.wilson_low, summary.wilson_high],
                "train_top3": list(summary.train_top3),
                "holdout_top3": list(summary.holdout_top3),
                "overlap_top3": summary.overlap_top3,
                "counts": list(summary.counts),
            }
        )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summaries": summaries,
        "records": records,
        "arms": arms_json,
    }


def _pct(value: float) -> str:
    return f"{value:.2%}"


def _render_markdown(
    arms: Sequence[dict[str, object]],
    records: Sequence[EvidenceRecord],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C41 每日极值时间与突破时间统计（描述性）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 仅完整 UTC 日（288 根 5m）；UTC 24 小时桶；零假设=均匀；Monte Carlo 2000 次；BH-FDR",
        f"- 多重检验 M：{m}（4 类事件 × 1 个假设）",
        "",
        "| 事件 | n | top 小时 (UTC) | top 占比 | 相对均匀 | Wilson 95% CI | top-3 小时 | χ² | p | p_adj | train / holdout top-3 | 交集 | Tier |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for arm in arms:
        wilson = cast(list[float], arm["wilson"])
        lines.append(
            f"| {arm['event']} | {arm['n']} | {int(cast(int, arm['top_hour'])):02d} | "
            f"{_pct(float(cast(float, arm['top_share'])))} | "
            f"{float(cast(float, arm['top_ratio'])):.2f}x | "
            f"[{_pct(wilson[0])}, {_pct(wilson[1])}] | {arm['top3_hours']} | "
            f"{float(cast(float, arm['chi2'])):.1f} | "
            f"{float(cast(float, arm['p_value'])):.4f} | "
            f"{float(cast(float, arm['p_adjusted'])):.4f} | "
            f"{arm['train_top3']} / {arm['holdout_top3']} | "
            f"{arm['overlap_top3']}/3 | {arm['tier']} |"
        )
    lines.extend(["", "## 小时分布（事件计数）", ""])
    for arm in arms:
        counts = cast(list[int], arm["counts"])
        lines.append(f"### {arm['event']}")
        lines.append("")
        lines.append("| 小时 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21 | 22 | 23 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        lines.append("| 次数 | " + " | ".join(str(c) for c in counts) + " |")
        lines.append("")
    lines.extend(["## 结论", ""])
    for record in records:
        event = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{event}` → **{record.tier.value}**：{record.reason}")
    lines.extend(
        [
            "",
            "> 判定规则：`n>=30` 且 `p_adj<0.05` 且 top-bin 占比 ≥ 1.5×均匀 且 train/holdout top-3 交集≥2 → `C`（描述性集中规律，不给 A/B）；否则 `REJECTED`。",
        ]
    )
    return lines


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    records = cast(list[EvidenceRecord], result["records"])
    arms = cast(list[dict[str, object]], result["arms"])
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": True, "note": "descriptive C41; no A/B"},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_time_stats.json", evidence)
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_TIME_STATS.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_TIME_STATS.md").write_text(
        "\n".join(_render_markdown(arms, records, m, generated_at)) + "\n",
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
                params={"n_sim": 2000.0, "buckets": 24.0, "min_samples": 30.0},
                note="notes time-stats descriptive; R-NOTES-TIME-STATS-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C41 时间统计验证")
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
            f"[{record.hypothesis_id}] n={record.n} top={record.mean:.2%} "
            f"tier={record.tier.value}"
        )
    print(f"notes_time_stats: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
