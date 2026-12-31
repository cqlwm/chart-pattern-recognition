"""交易心得 C24 / C25 两种 AlphaValue 回调状态机验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_ALPHA_PULLBACK.md/.json`
- `evidence/notes_alpha_pullback.json`
- 追加 `evidence/trials.jsonl`（2 行）

口径见 `.memory/78-preregistration-notes-alpha-pullback-entry.md`。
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
from ..notes_alpha_pullback import (
    PULLBACK_ARMS,
    EntryEvent,
    build_events,
    pullback_spec,
    pullback_spec_hash,
    simulate_events,
)
from ..notes_alpha_shared import (
    COST,
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    load_alpha_5m,
)
from ..notes_bracket import Trade, analyze_trades, exit_reason_counts
from ..notes_claims import tier_for
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-alpha-pullback-entry"
_VERSION = "notes-alpha-pullback-entry-v1"
_FAMILY_BUDGET = 15


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    spec_hash: str
    n: int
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
    long_count: int
    short_count: int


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


def _run_arm(data_dir: Path, arm: str) -> _ArmOutcome:
    all_trades: list[Trade] = []
    all_events: list[EntryEvent] = []
    unresolved = 0
    by_symbol: dict[str, dict[str, object]] = {}
    for symbol in SYMBOLS:
        frame = load_alpha_5m(data_dir, symbol)
        times = np.asarray(frame["time"], dtype=np.int64)
        closes = np.asarray(frame["close"], dtype=np.float64)
        alpha = np.asarray(frame["alpha_value"], dtype=np.float64)
        trend = np.asarray(frame["trend"], dtype=np.int64)
        events = build_events(arm, times, closes, alpha, trend, symbol=symbol)
        trades, skipped = simulate_events(
            events,
            times,
            closes,
            np.sign(trend).astype(np.int64),
            symbol=symbol,
        )
        all_events.extend(events)
        all_trades.extend(trades)
        unresolved += skipped
        by_symbol[symbol] = _symbol_stats(trades)
    summary = analyze_trades(
        all_trades,
        split_ts=SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )
    positive = sum(
        1
        for stats in by_symbol.values()
        if isinstance(stats.get("mean_net"), float)
        and cast(float, stats["mean_net"]) > 0.0
    )
    return _ArmOutcome(
        arm=arm,
        spec_hash=pullback_spec_hash(arm),
        n=summary.n,
        unresolved=unresolved,
        mean_net=summary.mean_net,
        median_net=summary.median_net,
        win_rate=summary.win_rate,
        ci_low=summary.ci_low,
        ci_high=summary.ci_high,
        p_value=summary.p_value,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        by_symbol=by_symbol,
        exit_counts=exit_reason_counts(all_trades),
        positive_symbols=positive,
        long_count=sum(1 for item in all_events if item.direction == 1),
        short_count=sum(1 for item in all_events if item.direction == -1),
    )


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    outcomes = [_run_arm(data_dir, arm) for arm in PULLBACK_ARMS]
    pvalues = {item.arm: item.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [item.spec_hash for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(hashes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    for item in outcomes:
        p_adj = float(adjusted[item.arm])
        tier = tier_for(
            n=item.n,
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
            hypothesis_id=f"R-NOTES-ALPHA-PULLBACK-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n={item.n}; unresolved={item.unresolved}; "
                f"net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={item.train_mean:+.4%}; "
                f"holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}; "
                f"exits={item.exit_counts}; long/short={item.long_count}/{item.short_count}"
            ),
            spec_hash=item.spec_hash,
            data_start=DATA_START,
            data_end=DATA_END,
            n=item.n,
            mean=item.mean_net,
            median=item.median_net,
            win_rate=item.win_rate,
            ci_low=item.ci_low,
            ci_high=item.ci_high,
            baseline_n=item.n,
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
                "unresolved": item.unresolved,
                "exit_counts": item.exit_counts,
                "long_count": item.long_count,
                "short_count": item.short_count,
                "by_symbol": item.by_symbol,
                "cost_round_trip": COST,
                "spec": pullback_spec(item.arm),
            },
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C24 / C25 AlphaValue 回调入场状态机",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 共享 5m AlphaTrend 数据：前趋势方向与 AlphaValue 反向穿越入场（做反转）；单仓；反向翻转或 24h 出场；14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | n | 未平仓 | 净均值 | 中位 | 胜率 | 95% CI | p_adj | train / holdout | 正品种 | 多/空事件 | Tier | 出场分布 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | --- | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        lines.append(
            f"| {item.arm} | {item.n} | {item.unresolved} | {_pct(item.mean_net)} | "
            f"{_pct(item.median_net)} | {item.win_rate:.1%} | "
            f"[{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {item.long_count}/{item.short_count} | "
            f"{record.tier.value} | {item.exit_counts} |"
        )
    lines.extend(["", "## 分品种", ""])
    for item, record in zip(outcomes, records, strict=True):
        lines.extend(
            [
                f"### {item.arm} → {record.tier.value}",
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
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": False},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_alpha_pullback.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n": item.n,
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
                "long_count": item.long_count,
                "short_count": item.short_count,
                "exit_counts": item.exit_counts,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_ALPHA_PULLBACK.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_ALPHA_PULLBACK.md").write_text(
        "\n".join(_render_markdown(outcomes, records, m, generated_at)) + "\n",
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
                    "retest_window_bars": 288.0,
                    "max_hold_bars": 288.0,
                },
                note="notes alpha-pullback preregistered; R-NOTES-ALPHA-PULLBACK-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C24/C25 AlphaValue 回调状态机验证")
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
    print(f"notes_alpha_pullback: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
