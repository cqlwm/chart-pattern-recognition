"""交易心得 C52 被套时 24h 平仓验证报告（v1 反向翻转基准 + v2 固定 30 天基准）。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_TIME_LOSS_CUT.md/.json`
- `evidence/notes_time_loss_cut.json`
- 追加 `evidence/trials.jsonl`（v2 新增 1 行）

口径见 `.memory/73-preregistration-notes-time-loss-cut.md` 与
`.memory/75-preregistration-notes-time-loss-cut-v2.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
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
from ..notes_time_loss_cut import (
    COST,
    SYMBOLS,
    CutSummary,
    DayObs,
    EventPair,
    aggregate_days,
    analyze_cut,
    simulate_all_events,
    time_loss_cut_spec,
    time_loss_cut_spec_hash,
    time_loss_cut_v2_spec,
    time_loss_cut_v2_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-time-loss-cut"
_VERSION = "notes-time-loss-cut-v1"
_FAMILY_BUDGET = 10

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())


@dataclass(frozen=True, slots=True)
class _Variant:
    key: str
    label: str
    base_mode: str
    base_exit_label: str
    spec_fn: Callable[[], dict[str, object]]
    hash_fn: Callable[[], str]


@dataclass(frozen=True, slots=True)
class _VariantOutcome:
    variant: _Variant
    summary: CutSummary
    events: int
    by_symbol: list[dict[str, object]]
    positive_symbols: int
    base_reasons: dict[str, int]
    cut_reasons: dict[str, int]
    win_rate_days: float
    symbol_results: list[dict[str, object]]


_VARIANTS: tuple[_Variant, ...] = (
    _Variant(
        key="v1_opposite_flip",
        label="V1 · 基准=持有到反向 AlphaTrend 翻转",
        base_mode="opposite_flip",
        base_exit_label="opposite_flip",
        spec_fn=time_loss_cut_spec,
        hash_fn=time_loss_cut_spec_hash,
    ),
    _Variant(
        key="v2_fixed_30d",
        label="V2 · 基准=固定持满 30 天",
        base_mode="fixed_30d",
        base_exit_label="fixed_30d_hold_at_close",
        spec_fn=time_loss_cut_v2_spec,
        hash_fn=time_loss_cut_v2_spec_hash,
    ),
)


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


def _reason_counts(pairs: Sequence[EventPair], attr: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in pairs:
        reason = item.base_reason if attr == "base" else item.cut_reason
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def _run_variant(
    frames: dict[str, pd.DataFrame], variant: _Variant
) -> _VariantOutcome:
    all_pairs: list[EventPair] = []
    all_days: list[DayObs] = []
    per_symbol_days: dict[str, list[DayObs]] = {}
    for symbol in SYMBOLS:
        frame = frames[symbol]
        pairs = simulate_all_events(
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["is_breakout"], dtype=bool),
            np.asarray(frame["trend"], dtype=np.int64),
            symbol=symbol,
            base_mode=variant.base_mode,
        )
        days = aggregate_days(pairs)
        all_pairs.extend(pairs)
        all_days.extend(days)
        per_symbol_days[symbol] = days
    summary = analyze_cut(
        all_days,
        split_ts=_SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )
    by_symbol: list[dict[str, object]] = []
    symbol_results: list[dict[str, object]] = []
    positive = 0
    for symbol in SYMBOLS:
        sym_summary = analyze_cut(
            per_symbol_days[symbol],
            split_ts=_SPLIT_TS,
            block_seconds=30 * 86_400,
            n_boot=500,
            seed=0,
        )
        if sym_summary.mean_diff > 0.0:
            positive += 1
        by_symbol.append(
            {
                "symbol": symbol,
                "n_days": sym_summary.n,
                "mean_base": sym_summary.mean_base,
                "mean_cut": sym_summary.mean_cut,
                "mean_diff": sym_summary.mean_diff,
            }
        )
        symbol_results.append({"symbol": symbol, "summary": sym_summary})
    return _VariantOutcome(
        variant=variant,
        summary=summary,
        events=len(all_pairs),
        by_symbol=by_symbol,
        positive_symbols=positive,
        base_reasons=_reason_counts(all_pairs, "base"),
        cut_reasons=_reason_counts(all_pairs, "cut"),
        win_rate_days=float(np.mean([item.diff_mean > 0.0 for item in all_days])),
        symbol_results=symbol_results,
    )


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    frames = {symbol: _load_5m(data_dir, symbol) for symbol in SYMBOLS}
    outcomes = [_run_variant(frames, variant) for variant in _VARIANTS]

    pvalues = {item.variant.key: item.summary.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [item.variant.hash_fn() for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(hashes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    arms_json: list[dict[str, object]] = []
    for item in outcomes:
        summary = item.summary
        variant = item.variant
        p_adj = float(adjusted[variant.key])
        tier = tier_for(
            n=summary.n,
            mean_net=summary.mean_diff,
            ci_low=summary.ci_low,
            lift=summary.mean_diff,
            p_adj=p_adj,
            train_mean=summary.train_mean,
            holdout_mean=summary.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
        )
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-TIME-LOSS-CUT-001:{variant.key}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n_days={summary.n}; events={item.events}; "
                f"base={summary.mean_base:+.4%}; cut={summary.mean_cut:+.4%}; "
                f"diff={summary.mean_diff:+.4%}; "
                f"CI_diff=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
                f"holdout={summary.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}"
            ),
            spec_hash=variant.hash_fn(),
            data_start=_DATA_START,
            data_end=_DATA_END,
            n=summary.n,
            mean=summary.mean_diff,
            median=summary.median_diff,
            win_rate=item.win_rate_days,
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
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras={
                "variant": variant.key,
                "base_exit": variant.base_exit_label,
                "n_days": summary.n,
                "n_events": item.events,
                "mean_base": summary.mean_base,
                "mean_cut": summary.mean_cut,
                "share_days_cut_better": item.win_rate_days,
                "base_reasons": item.base_reasons,
                "cut_reasons": item.cut_reasons,
                "by_symbol": item.by_symbol,
                "cost_round_trip": COST,
                "spec": variant.spec_fn(),
            },
        )
        records.append(record)
        arms_json.append(
            {
                "variant": variant.key,
                "label": variant.label,
                "spec_hash": record.spec_hash,
                "tier": tier.value,
                "n_days": summary.n,
                "n_events": item.events,
                "mean_base": summary.mean_base,
                "mean_cut": summary.mean_cut,
                "mean_diff": summary.mean_diff,
                "median_diff": summary.median_diff,
                "ci_diff": [summary.ci_low, summary.ci_high],
                "p_value": summary.p_value,
                "p_adjusted": p_adj,
                "train_mean": summary.train_mean,
                "holdout_mean": summary.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "share_days_cut_better": item.win_rate_days,
                "base_reasons": item.base_reasons,
                "cut_reasons": item.cut_reasons,
                "by_symbol": item.by_symbol,
            }
        )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "arms": arms_json,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_VariantOutcome],
    records: Sequence[EvidenceRecord],
    arms_json: Sequence[dict[str, object]],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C52 被套时持仓 24 小时后平仓",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 事件：5m AlphaTrend `is_breakout` 每个信号独立配对；C52=24h 时若浮亏则收盘平仓，否则按基准持有；14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 版本 | 基准 | 日样本 n | 事件数 | 基准均值 | C52 均值 | 配对差 | 95% CI(diff) | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |",
    ]
    for outcome, record in zip(outcomes, records, strict=True):
        s = outcome.summary
        p_adj = record.p_adjusted if record.p_adjusted is not None else float("nan")
        lines.append(
            f"| {outcome.variant.key} | {outcome.variant.base_exit_label} | {s.n} | "
            f"{outcome.events} | {_pct(s.mean_base)} | {_pct(s.mean_cut)} | "
            f"{_pct(s.mean_diff)} | [{_pct(s.ci_low)}, {_pct(s.ci_high)}] | "
            f"{p_adj:.4f} | {_pct(s.train_mean)} / {_pct(s.holdout_mean)} | "
            f"{outcome.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    for outcome, record in zip(outcomes, records, strict=True):
        s = outcome.summary
        lines.extend(
            [
                "",
                f"## {outcome.variant.label}",
                "",
                f"- 出场分布：基准 {outcome.base_reasons}；C52 {outcome.cut_reasons}",
                f"- 日级别 C52 更优占比：{outcome.win_rate_days:.1%}",
                "",
                "| 品种 | 日数 | 基准均值 | C52 均值 | diff 均值 |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in outcome.by_symbol:
            lines.append(
                f"| {row['symbol']} | {row['n_days']} | "
                f"{_pct(float(cast(float, row['mean_base'])))} | "
                f"{_pct(float(cast(float, row['mean_cut'])))} | "
                f"{_pct(float(cast(float, row['mean_diff'])))} |"
            )
        lines.extend(["", f"- 结论：`{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}"])
    lines.extend(
        [
            "",
            "> 注：V1 中 24h 时点从未有持仓（基准全部在 24h 前反向翻转离场），C52 规则触发 0 次，属不具约束力测试。",
            "> 即使 diff > 0，若 C52 臂绝对均值为负，也只能算“相对少亏”，不是可交易策略。",
        ]
    )
    return lines


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    outcomes_obj = result["outcomes"]
    records_obj = result["records"]
    arms_obj = result["arms"]
    assert isinstance(outcomes_obj, list) and isinstance(records_obj, list) and isinstance(arms_obj, list)
    outcomes = cast(list[_VariantOutcome], outcomes_obj)
    records = cast(list[EvidenceRecord], records_obj)
    arms_json = cast(list[dict[str, object]], arms_obj)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_time_loss_cut.json", evidence)
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_TIME_LOSS_CUT.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_TIME_LOSS_CUT.md").write_text(
        "\n".join(_render_markdown(outcomes, records, arms_json, m, generated_at)) + "\n",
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
                    "time_cut_bars": 288.0,
                    "max_eval_bars": 8640.0,
                },
                note="notes time-loss-cut preregistered; R-NOTES-TIME-LOSS-CUT-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C52 被套 24h 平仓验证")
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
    print(f"notes_time_loss_cut: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
