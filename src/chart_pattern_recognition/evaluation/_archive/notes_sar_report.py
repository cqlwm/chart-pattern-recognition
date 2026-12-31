"""交易心得 C07–C10 AlphaValue + SAR 验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_SAR.md/.json`
- `evidence/notes_sar.json`
- 追加 `evidence/trials.jsonl`

口径见 `.memory/67-preregistration-notes-sar.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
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
from ..notes_bracket import COST, SYMBOLS, Trade, analyze_trades, exit_reason_counts
from ..notes_claims import tier_for
from ..notes_sar import (
    SAR_ARMS,
    parabolic_sar,
    run_sar_strategy,
    sar_spec,
    sar_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-sar"
_VERSION = "notes-sar-v1"
_FAMILY_BUDGET = 20

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())

_ARM_RULES: dict[str, tuple[str, str]] = {
    "alpha_break_plain": ("alpha_break_sar_ok", "plain_sar_flip"),
    "alpha_break_doc_exit": ("alpha_break_sar_ok", "doc_c09_c10"),
    "sar_break_plain": ("sar_break_alpha_ok", "plain_sar_flip"),
    "sar_break_doc_exit": ("sar_break_alpha_ok", "doc_c09_c10"),
}


@dataclass(frozen=True, slots=True)
class _SarArm:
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


def _load_5m(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    frame = alpha_trend_indicator(frame, atr_multiple=1.0, period=8)
    _, sar_dir = parabolic_sar(
        np.asarray(frame["high"], dtype=np.float64),
        np.asarray(frame["low"], dtype=np.float64),
        np.asarray(frame["close"], dtype=np.float64),
    )
    frame["sar_dir"] = sar_dir
    frame = frame[
        (frame["time"] >= _WINDOW_START) & (frame["time"] < _WINDOW_END)
    ]
    return frame.reset_index(drop=True)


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


def _run_arm(frames: Mapping[str, pd.DataFrame], arm: str) -> _SarArm:
    entry_rule, exit_rule = _ARM_RULES[arm]
    all_trades: list[Trade] = []
    unresolved = 0
    by_symbol: dict[str, dict[str, object]] = {}
    for symbol in SYMBOLS:
        frame = frames[symbol]
        trades, skipped = run_sar_strategy(
            np.asarray(frame["open"], dtype=np.float64),
            np.asarray(frame["high"], dtype=np.float64),
            np.asarray(frame["low"], dtype=np.float64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["alpha_value"], dtype=np.float64),
            np.asarray(frame["sar_dir"], dtype=np.int64),
            symbol=symbol,
            entry_rule=entry_rule,
            exit_rule=exit_rule,
        )
        all_trades.extend(trades)
        unresolved += skipped
        by_symbol[symbol] = _symbol_stats(trades)
    summary = analyze_trades(
        all_trades,
        split_ts=_SPLIT_TS,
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
    return _SarArm(
        arm=arm,
        spec_hash=sar_spec_hash(arm),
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
    )


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    frames = {symbol: _load_5m(data_dir, symbol) for symbol in SYMBOLS}
    outcomes = [_run_arm(frames, arm) for arm in SAR_ARMS]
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
        extras: dict[str, object] = {
            "by_symbol": item.by_symbol,
            "exit_counts": item.exit_counts,
            "unresolved": item.unresolved,
            "cost_round_trip": COST,
            "spec": sar_spec(item.arm),
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-SAR-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason="",
            spec_hash=item.spec_hash,
            data_start=_DATA_START,
            data_end=_DATA_END,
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
            extras=extras,
        )
        record = replace(
            record,
            reason=(
                f"n={item.n}; unresolved={item.unresolved}; "
                f"net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={item.train_mean:+.4%}; "
                f"holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}; exits={item.exit_counts}"
            ),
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


def _exit_text(counts: Mapping[str, int]) -> str:
    total = sum(counts.values())
    if total == 0:
        return "—"
    return " / ".join(
        f"{key}:{value / total:.1%}" for key, value in sorted(counts.items())
    )


def _render_markdown(
    outcomes: Sequence[_SarArm],
    records: Sequence[EvidenceRecord],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C07–C10 AlphaValue + SAR",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 5m 执行；AlphaTrend `period=8, atr_multiple=1.0`；SAR `step=0.02, max=0.2`；单仓；最长 288 根；成本 14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | n | 未平仓 | 净均值 | 中位 | 胜率 | 95% CI | p_adj | train / holdout | 正品种 | Tier | 出场分布 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        lines.append(
            f"| {item.arm} | {item.n} | {item.unresolved} | {_pct(item.mean_net)} | "
            f"{_pct(item.median_net)} | {item.win_rate:.1%} | "
            f"[{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} | "
            f"{_exit_text(item.exit_counts)} |"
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
            mean_txt = (
                _pct(float(mean_net))
                if isinstance(mean_net, (int, float))
                else "—"
            )
            win_txt = (
                f"{float(win_rate):.1%}"
                if isinstance(win_rate, (int, float))
                else "—"
            )
            reason_text = (
                _exit_text(cast(dict[str, int], reasons))
                if isinstance(reasons, dict)
                else "—"
            )
            lines.append(
                f"| {symbol} | {stats.get('n')} | {mean_txt} | "
                f"{win_txt} | {reason_text} |"
            )
        lines.append("")
    by_arm = {item.arm: item for item in outcomes}
    lines.extend(
        [
            "## 增量检验（描述性）：doc_exit − plain（同入场）",
            "",
            f"- `alpha_break`: {_pct(by_arm['alpha_break_doc_exit'].mean_net - by_arm['alpha_break_plain'].mean_net)} / 笔",
            f"- `sar_break`: {_pct(by_arm['sar_break_doc_exit'].mean_net - by_arm['sar_break_plain'].mean_net)} / 笔",
            "",
            "## 结论",
            "",
        ]
    )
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
    outcomes = cast(list[_SarArm], result["outcomes"])
    records = cast(list[EvidenceRecord], result["records"])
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
    save_evidence(evidence_dir / "notes_sar.json", evidence)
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
    (output_dir / "NOTES_SAR.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_SAR.md").write_text(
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
                    "sar_step": 0.02,
                    "sar_max": 0.2,
                    "max_hold_bars": 288.0,
                },
                note="notes sar preregistered; R-NOTES-SAR-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C07–C10 AlphaValue + SAR 验证")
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
            f"[{record.hypothesis_id}] n={record.n} "
            f"mean={_pct(record.mean)} tier={record.tier.value}"
        )
    print(f"notes_sar: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
