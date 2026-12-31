"""交易心得 C34 限价止盈 vs 收盘确认止盈验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_LIMIT_TP.md/.json`
- `evidence/notes_limit_tp.json`
- 追加 `evidence/trials.jsonl`（1 行）

口径见 `.memory/69-preregistration-notes-limit-tp.md`。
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

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_claims import tier_for
from ..notes_limit_tp import (
    COST,
    SYMBOLS,
    DayObs,
    LimitTpSummary,
    SignalPair,
    aggregate_days,
    analyze_limit_tp,
    limit_tp_spec,
    limit_tp_spec_hash,
    reason_counts,
    simulate_all_pairs,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-limit-tp"
_VERSION = "notes-limit-tp-v1"
_FAMILY_BUDGET = 10

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())


@dataclass(frozen=True, slots=True)
class _SymbolResult:
    symbol: str
    summary: LimitTpSummary
    events: int


def _load_5m(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    frame = alpha_trend_indicator(frame, atr_multiple=1.0, period=8)
    frame = frame[
        (frame["time"] >= _WINDOW_START) & (frame["time"] < _WINDOW_END)
    ]
    return frame.reset_index(drop=True)


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_pairs: list[SignalPair] = []
    all_days: list[DayObs] = []
    per_symbol: dict[str, list[DayObs]] = {}
    event_counts: dict[str, int] = {}
    for symbol in SYMBOLS:
        frame = _load_5m(data_dir, symbol)
        pairs = simulate_all_pairs(
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["high"], dtype=np.float64),
            np.asarray(frame["low"], dtype=np.float64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["is_breakout"], dtype=bool),
            np.asarray(frame["trend"], dtype=np.int64),
            symbol=symbol,
        )
        days = aggregate_days(pairs)
        all_pairs.extend(pairs)
        all_days.extend(days)
        per_symbol[symbol] = days
        event_counts[symbol] = len(pairs)

    summary = analyze_limit_tp(all_days, split_ts=_SPLIT_TS)
    symbol_results: list[_SymbolResult] = []
    positive = 0
    for symbol in SYMBOLS:
        sym_summary = analyze_limit_tp(per_symbol[symbol], split_ts=_SPLIT_TS)
        symbol_results.append(
            _SymbolResult(
                symbol=symbol,
                summary=sym_summary,
                events=event_counts[symbol],
            )
        )
        if sym_summary.mean_diff > 0.0:
            positive += 1

    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = limit_tp_spec_hash()
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    adjusted = bh_adjust({"limit_vs_close": summary.p_value}, m=total_m)
    p_adj = float(adjusted["limit_vs_close"])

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
    limit_reasons = reason_counts(all_pairs, "limit")
    close_reasons = reason_counts(all_pairs, "close")
    events = len(all_pairs)
    by_symbol_json: list[dict[str, object]] = [
        {
            "symbol": item.symbol,
            "n_days": item.summary.n,
            "events": item.events,
            "mean_limit": item.summary.mean_limit,
            "mean_close": item.summary.mean_close,
            "mean_diff": item.summary.mean_diff,
        }
        for item in symbol_results
    ]
    record = EvidenceRecord(
        hypothesis_id="R-NOTES-LIMIT-TP-001:limit_vs_close_confirm_tp",
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=(
            f"n_days={summary.n}; events={events}; "
            f"limit={summary.mean_limit:+.4%}; close={summary.mean_close:+.4%}; "
            f"diff={summary.mean_diff:+.4%}; "
            f"CI_diff=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
            f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
            f"holdout={summary.holdout_mean:+.4%}; pos={positive}/{len(SYMBOLS)}"
        ),
        spec_hash=spec_hash,
        data_start=_DATA_START,
        data_end=_DATA_END,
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
            "n_events": events,
            "mean_limit": summary.mean_limit,
            "mean_close": summary.mean_close,
            "share_days_limit_better": win_rate_days,
            "limit_reasons": limit_reasons,
            "close_reasons": close_reasons,
            "by_symbol": by_symbol_json,
            "cost_round_trip": COST,
            "spec": limit_tp_spec(),
        },
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summary": summary,
        "symbol_results": symbol_results,
        "record": record,
        "events": events,
        "limit_reasons": limit_reasons,
        "close_reasons": close_reasons,
        "n_days": summary.n,
        "tier": tier.value,
        "p_adjusted": p_adj,
        "by_symbol": by_symbol_json,
        "win_rate_days": win_rate_days,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    record_obj = result["record"]
    assert isinstance(record_obj, EvidenceRecord)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False, "spec": limit_tp_spec()},
        records=(record_obj,),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_limit_tp.json", evidence)

    summary_obj = result["summary"]
    assert isinstance(summary_obj, LimitTpSummary)
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "n_days": result["n_days"],
        "n_events": result["events"],
        "tier": result["tier"],
        "mean_limit": summary_obj.mean_limit,
        "mean_close": summary_obj.mean_close,
        "mean_diff": summary_obj.mean_diff,
        "median_diff": summary_obj.median_diff,
        "ci_diff": [summary_obj.ci_low, summary_obj.ci_high],
        "p_value": summary_obj.p_value,
        "p_adjusted": result["p_adjusted"],
        "train_mean": summary_obj.train_mean,
        "holdout_mean": summary_obj.holdout_mean,
        "share_days_limit_better": result["win_rate_days"],
        "limit_reasons": result["limit_reasons"],
        "close_reasons": result["close_reasons"],
        "by_symbol": result["by_symbol"],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_LIMIT_TP.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# 交易心得验证：C34 限价止盈 vs 收盘确认止盈",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 5m AlphaTrend `is_breakout` 全部信号事件；3% 止盈/3% 止损/24h；配对比较；14bp",
        f"- 预注册 M：{m}",
        "",
        f"- 日聚合样本 n={summary_obj.n}（symbol-day），事件总数 {result['events']}",
        f"- 限价臂均值：{_pct(summary_obj.mean_limit)} / 笔",
        f"- 收盘确认臂均值：{_pct(summary_obj.mean_close)} / 笔",
        (
            f"- 配对差 mean(limit − close) = **{_pct(summary_obj.mean_diff)}**，"
            f"95% CI [{_pct(summary_obj.ci_low)}, {_pct(summary_obj.ci_high)}]，"
            f"p={summary_obj.p_value:.4f}，p_adj={result['p_adjusted']}"
        ),
        (
            f"- train / holdout（diff）：{_pct(summary_obj.train_mean)} / "
            f"{_pct(summary_obj.holdout_mean)}；"
            f"日级别限价更优占比：{float(str(result['win_rate_days'])):.1%}"
        ),
        f"- **Tier：{result['tier']}**",
        "",
        "## 出场分布（事件级）",
        "",
        f"- 限价臂：{result['limit_reasons']}",
        f"- 收盘确认臂：{result['close_reasons']}",
        "",
        "## 分品种",
        "",
        "| 品种 | 日数 | 事件数 | 限价臂均值 | 收盘臂均值 | diff 均值 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    by_symbol_raw = result["by_symbol"]
    assert isinstance(by_symbol_raw, list)
    by_symbol_rows = cast(list[dict[str, object]], by_symbol_raw)
    for row_obj in by_symbol_rows:
        lines.append(
            f"| {row_obj['symbol']} | {row_obj['n_days']} | {row_obj['events']} | "
            f"{_pct(float(str(row_obj['mean_limit'])))} | "
            f"{_pct(float(str(row_obj['mean_close'])))} | "
            f"{_pct(float(str(row_obj['mean_diff'])))} |"
        )
    lines.extend(
        [
            "",
            "## 结论",
            "",
            f"- `{record_obj.hypothesis_id}` → **{record_obj.tier.value}**：{record_obj.reason}",
            "",
            "> 即使相对差为正，也必须同时看两臂绝对均值：两臂皆为负时只能说明“相对少亏”，不是可交易优势。",
        ]
    )
    (output_dir / "NOTES_LIMIT_TP.md").write_text(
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
                    "tp_pct": 0.03,
                    "sl_pct": 0.03,
                    "time_stop_bars": 288.0,
                },
                note="notes limit-tp preregistered; R-NOTES-LIMIT-TP-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C34 限价止盈验证")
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
        f"[{record.hypothesis_id}] n_days={record.n} "
        f"diff={record.mean:+.4%} tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
