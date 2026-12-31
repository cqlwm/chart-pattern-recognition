"""交易心得 C73 5m AlphaTrend 分批入场验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_PYRAMID.md/.json`
- `evidence/notes_pyramid.json`
- 追加 `evidence/trials.jsonl`（1 行）

口径见 `.memory/76-preregistration-notes-pyramid.md`。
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
from ..notes_pyramid import (
    CampaignObs,
    PyramidDay,
    PyramidSummary,
    aggregate_days,
    analyze_pyramid,
    pyramid_spec,
    pyramid_spec_hash,
    simulate_campaigns,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-pyramid"
_VERSION = "notes-pyramid-v1"
_FAMILY_BUDGET = 10


@dataclass(frozen=True, slots=True)
class _SymbolRow:
    symbol: str
    n_days: int
    n_campaigns: int
    single_mean: float
    split_mean: float
    diff_mean: float


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_obs: list[CampaignObs] = []
    all_days: list[PyramidDay] = []
    rows: list[_SymbolRow] = []
    fill_counts: dict[int, int] = {1: 0, 2: 0, 3: 0}
    positive = 0
    for symbol in SYMBOLS:
        frame = load_alpha_5m(data_dir, symbol)
        obs = simulate_campaigns(
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["is_breakout"], dtype=bool),
            np.asarray(frame["trend"], dtype=np.int64),
            symbol=symbol,
        )
        days = aggregate_days(obs)
        all_obs.extend(obs)
        all_days.extend(days)
        for item in obs:
            fill_counts[item.n_tranches] = fill_counts.get(item.n_tranches, 0) + 1
        sym = analyze_pyramid(days, split_ts=SPLIT_TS, n_boot=500, seed=0)
        if sym.mean_diff > 0.0:
            positive += 1
        rows.append(
            _SymbolRow(
                symbol=symbol,
                n_days=sym.n,
                n_campaigns=len(obs),
                single_mean=sym.mean_single,
                split_mean=sym.mean_split,
                diff_mean=sym.mean_diff,
            )
        )

    summary = analyze_pyramid(
        all_days,
        split_ts=SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )
    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = pyramid_spec_hash()
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    p_adj = float(bh_adjust({"pyramid": summary.p_value}, m=total_m)["pyramid"])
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
    win_rate_days = float(np.mean([item.diff_mean > 0.0 for item in all_days]))
    by_symbol_json: list[dict[str, object]] = [
        {
            "symbol": row.symbol,
            "n_days": row.n_days,
            "n_campaigns": row.n_campaigns,
            "single_mean": row.single_mean,
            "split_mean": row.split_mean,
            "diff_mean": row.diff_mean,
        }
        for row in rows
    ]
    record = EvidenceRecord(
        hypothesis_id="R-NOTES-PYRAMID-001:split_entry_24h_vs_single",
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=(
            f"n_days={summary.n}; campaigns={len(all_obs)}; "
            f"single={summary.mean_single:+.4%}; split={summary.mean_split:+.4%}; "
            f"diff={summary.mean_diff:+.4%}; "
            f"CI_diff=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
            f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
            f"holdout={summary.holdout_mean:+.4%}; pos={positive}/{len(SYMBOLS)}; "
            f"tranche_fill={fill_counts}"
        ),
        spec_hash=spec_hash,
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
            "n_days": summary.n,
            "n_campaigns": len(all_obs),
            "mean_single": summary.mean_single,
            "mean_split": summary.mean_split,
            "share_days_split_better": win_rate_days,
            "tranche_fill_counts": fill_counts,
            "by_symbol": by_symbol_json,
            "cost_round_trip": COST,
            "spec": pyramid_spec(),
        },
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summary": summary,
        "rows": rows,
        "record": record,
        "fill_counts": fill_counts,
        "tier": tier.value,
        "p_adjusted": p_adj,
        "by_symbol": by_symbol_json,
        "win_rate_days": win_rate_days,
        "n_campaigns": len(all_obs),
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    record = result["record"]
    assert isinstance(record, EvidenceRecord)
    summary_obj = result["summary"]
    assert isinstance(summary_obj, PyramidSummary)
    summary = summary_obj
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": False, "spec": pyramid_spec()},
        records=(record,),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_pyramid.json", evidence)

    s = summary
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "tier": result["tier"],
        "n_days": record.n,
        "n_campaigns": result["n_campaigns"],
        "mean_single": s.mean_single,
        "mean_split": s.mean_split,
        "mean_diff": s.mean_diff,
        "median_diff": s.median_diff,
        "ci_diff": [s.ci_low, s.ci_high],
        "p_value": s.p_value,
        "p_adjusted": result["p_adjusted"],
        "train_mean": s.train_mean,
        "holdout_mean": s.holdout_mean,
        "share_days_split_better": result["win_rate_days"],
        "tranche_fill_counts": result["fill_counts"],
        "by_symbol": result["by_symbol"],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_PYRAMID.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# 交易心得验证：C73 5m AlphaTrend 分批入场",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 首信号建仓，后续两个 5m AlphaTrend 信号各加 1/3（方向忽略），总敞口 1 单位，24h 全平；对比首信号一次性 1 单位；14bp/成交",
        f"- 多重检验 M：{m}",
        "",
        f"- n_days={record.n}（symbol-day），campaign 数 {result['n_campaigns']}",
        f"- single 均值：{_pct(s.mean_single)} / campaign",
        f"- split 均值：{_pct(s.mean_split)} / campaign",
        (
            f"- 配对差 mean(split − single) = **{_pct(s.mean_diff)}**，"
            f"95% CI [{_pct(s.ci_low)}, {_pct(s.ci_high)}]，"
            f"p={s.p_value:.4f}，p_adj={result['p_adjusted']}"
        ),
        (
            f"- train / holdout（diff）：{_pct(s.train_mean)} / {_pct(s.holdout_mean)}；"
            f"日级别 split 更优占比：{float(cast(float, result['win_rate_days'])):.1%}"
        ),
        f"- tranche 成交分布（1/2/3 个 tranche）：{result['fill_counts']}",
        f"- **Tier：{result['tier']}**",
        "",
        "## 分品种",
        "",
        "| 品种 | 日数 | campaign 数 | single 均值 | split 均值 | diff 均值 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row_obj in cast(list[dict[str, object]], result["by_symbol"]):
        lines.append(
            f"| {row_obj['symbol']} | {row_obj['n_days']} | {row_obj['n_campaigns']} | "
            f"{_pct(float(cast(float, row_obj['single_mean'])))} | "
            f"{_pct(float(cast(float, row_obj['split_mean'])))} | "
            f"{_pct(float(cast(float, row_obj['diff_mean'])))} |"
        )
    lines.extend(
        [
            "",
            "## 结论",
            "",
            f"- `{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}",
            "",
            "> 两臂绝对均值都为负时，`diff > 0` 只代表“分批相对少亏”，不是可交易优势。",
        ]
    )
    (output_dir / "NOTES_PYRAMID.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return evidence


def _append_trials(evidence: EvidenceFile, trials_path: Path = _TRIALS_PATH) -> int:
    ledger = TrialLedger(trials_path)
    record = evidence.records[0]
    if ledger.has_spec(record.spec_hash):
        return 0
    ledger.guard_new_attempt(record.spec_hash, _FAMILY, budget=_FAMILY_BUDGET)
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params={
                    "cost_round_trip": COST,
                    "horizon_bars": 288.0,
                    "tranche_count": 3.0,
                },
                note="notes pyramid preregistered; R-NOTES-PYRAMID-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C73 分批入场验证")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    result = build_result(args.data_dir)
    evidence = _write(result, output_dir=args.output_dir, evidence_dir=args.evidence_dir)
    written = 0 if args.no_ledger else _append_trials(evidence)
    record = evidence.records[0]
    print(
        f"[{record.hypothesis_id}] n_days={record.n} diff={record.mean:+.4%} "
        f"tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
