"""交易心得 C45 放量回落时入场验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_VOL_PULLBACK.md/.json`
- `evidence/notes_vol_pullback.json`
- 追加 `evidence/trials.jsonl`（2 行）

口径见 `.memory/71-preregistration-notes-vol-pullback.md`。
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

from ...core.atr import ema_series
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_claims import tier_for
from ..notes_vol_pullback import (
    COST,
    HORIZON_BARS,
    SYMBOLS,
    VOL_PULLBACK_ARMS,
    PullbackObs,
    PullbackSummary,
    analyze_pullback,
    baseline_long,
    pullback_events,
    vol_pullback_spec,
    vol_pullback_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-vol-pullback"
_VERSION = "notes-vol-pullback-v1"
_FAMILY_BUDGET = 15

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    spec_hash: str
    summary: PullbackSummary
    baseline_mean: float
    baseline_n: int
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int


def _load_5m(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    frame["ema200"] = ema_series(
        np.asarray(frame["close"], dtype=np.float64), 200
    )
    frame = frame[
        (frame["time"] >= _WINDOW_START) & (frame["time"] < _WINDOW_END)
    ]
    return frame.reset_index(drop=True)


def _symbol_stats(
    events: Sequence[PullbackObs], baseline_mean: float
) -> dict[str, object]:
    if not events:
        return {
            "n": 0,
            "event_mean": None,
            "mean_lift": None,
            "win_rate": None,
            "events_per_day": 0.0,
        }
    nets = np.asarray([item.net for item in events], dtype=np.float64)
    lifts = nets - baseline_mean
    days = len({int(item.timestamp) // 86_400 for item in events})
    return {
        "n": len(events),
        "event_mean": float(np.mean(nets)),
        "mean_lift": float(np.mean(lifts)),
        "win_rate": float(np.mean(nets > 0.0)),
        "active_days": days,
        "events_per_active_day": len(events) / days if days else 0.0,
    }


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    frames = {symbol: _load_5m(data_dir, symbol) for symbol in SYMBOLS}
    total_baseline_sum = 0.0
    total_baseline_n = 0
    for symbol in SYMBOLS:
        frame = frames[symbol]
        mean, count = baseline_long(
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["close"], dtype=np.float64),
        )
        if count > 0:
            total_baseline_sum += mean * count
            total_baseline_n += count
    baseline_mean = total_baseline_sum / total_baseline_n

    outcomes: list[_ArmOutcome] = []
    for arm in VOL_PULLBACK_ARMS:
        use_uptrend = arm == "vol_pullback_uptrend"
        all_events: list[PullbackObs] = []
        by_symbol: dict[str, dict[str, object]] = {}
        for symbol in SYMBOLS:
            frame = frames[symbol]
            events = pullback_events(
                np.asarray(frame["time"], dtype=np.int64),
                np.asarray(frame["open"], dtype=np.float64),
                np.asarray(frame["close"], dtype=np.float64),
                np.asarray(frame["volume"], dtype=np.float64),
                symbol=symbol,
                horizon=HORIZON_BARS,
                use_uptrend_filter=use_uptrend,
                ema=np.asarray(frame["ema200"], dtype=np.float64),
            )
            all_events.extend(events)
            by_symbol[symbol] = _symbol_stats(events, baseline_mean)
        summary = analyze_pullback(
            all_events,
            baseline_mean,
            split_ts=_SPLIT_TS,
            block_seconds=30 * 86_400,
            n_boot=2000,
            seed=0,
        )
        positive = sum(
            1
            for stats in by_symbol.values()
            if isinstance(stats.get("mean_lift"), (int, float))
            and float(cast(float, stats["mean_lift"])) > 0.0
        )
        outcomes.append(
            _ArmOutcome(
                arm=arm,
                spec_hash=vol_pullback_spec_hash(arm),
                summary=summary,
                baseline_mean=baseline_mean,
                baseline_n=total_baseline_n,
                by_symbol=by_symbol,
                positive_symbols=positive,
            )
        )

    pvalues = {item.arm: item.summary.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [item.spec_hash for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(hashes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    for item in outcomes:
        p_adj = float(adjusted[item.arm])
        summary = item.summary
        tier = tier_for(
            n=summary.n,
            mean_net=summary.lift,
            ci_low=summary.lift_ci_low,
            lift=summary.lift,
            p_adj=p_adj,
            train_mean=summary.train_lift,
            holdout_mean=summary.holdout_lift,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
        )
        extras: dict[str, object] = {
            "event_mean": summary.event_mean,
            "event_median": summary.event_median,
            "event_ci": [summary.event_ci_low, summary.event_ci_high],
            "baseline_mean": item.baseline_mean,
            "baseline_n": item.baseline_n,
            "by_symbol": item.by_symbol,
            "cost_round_trip": COST,
            "spec": vol_pullback_spec(item.arm),
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-VOL-PULLBACK-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n_events={summary.n}; event_mean={summary.event_mean:+.4%}; "
                f"baseline={item.baseline_mean:+.4%}; lift={summary.lift:+.4%}; "
                f"CI_lift=[{summary.lift_ci_low:+.4%},{summary.lift_ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train_lift={summary.train_lift:+.4%}; "
                f"holdout_lift={summary.holdout_lift:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}"
            ),
            spec_hash=item.spec_hash,
            data_start=_DATA_START,
            data_end=_DATA_END,
            n=summary.n,
            mean=summary.lift,
            median=summary.event_median - item.baseline_mean,
            win_rate=summary.event_win_rate,
            ci_low=summary.lift_ci_low,
            ci_high=summary.lift_ci_high,
            baseline_n=item.baseline_n,
            baseline_mean=0.0,
            lift=summary.lift,
            p_value=summary.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=summary.train_lift,
            holdout_mean=summary.holdout_lift,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras=extras,
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "baseline_mean": baseline_mean,
        "baseline_n": total_baseline_n,
        "outcomes": outcomes,
        "records": records,
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    baseline_mean: float,
    baseline_n: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C45 放量回落时入场",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 事件：5m 阴线（close < open）且成交量 ≥ 前 20 根均量的 2.0 倍；只做多；持有 12 根（1h）；非重叠；14bp",
        f"- 无条件基线（全根做多 12 根同成本）：mean {_pct(baseline_mean)}，n={baseline_n}",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | 事件 n | 事件均值 | 胜率 | 基线均值 | lift | 95% CI(lift) | p_adj | train / holdout (lift) | 正品种 | Tier |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        lines.append(
            f"| {item.arm} | {s.n} | {_pct(s.event_mean)} | {s.event_win_rate:.1%} | "
            f"{_pct(item.baseline_mean)} | {_pct(s.lift)} | "
            f"[{_pct(s.lift_ci_low)}, {_pct(s.lift_ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(s.train_lift)} / {_pct(s.holdout_lift)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    lines.extend(["", "## 分品种", ""])
    for item, record in zip(outcomes, records, strict=True):
        lines.extend(
            [
                f"### {item.arm} → {record.tier.value}",
                "",
                "| 品种 | 事件 n | 事件均值 | lift | 胜率 | 活跃日数 | 事件/活跃日 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for symbol in SYMBOLS:
            stats = item.by_symbol[symbol]
            event_mean = stats.get("event_mean")
            mean_lift = stats.get("mean_lift")
            win_rate = stats.get("win_rate")
            mean_txt = (
                _pct(float(event_mean))
                if isinstance(event_mean, (int, float))
                else "—"
            )
            lift_txt = (
                _pct(float(mean_lift))
                if isinstance(mean_lift, (int, float))
                else "—"
            )
            win_txt = (
                f"{float(win_rate):.1%}"
                if isinstance(win_rate, (int, float))
                else "—"
            )
            active = stats.get("active_days", 0)
            per_day = stats.get("events_per_active_day", 0.0)
            lines.append(
                f"| {symbol} | {stats.get('n')} | {mean_txt} | {lift_txt} | "
                f"{win_txt} | {active} | "
                f"{float(cast(float, per_day)):.2f} |"
            )
        lines.append("")
    lines.extend(["## 结论", ""])
    for record in records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{arm}` → **{record.tier.value}**：{record.reason}")
    lines.extend(
        [
            "",
            "> 注意：基线做多在 2025–2026 下行样本中为负；lift > 0 也可能只是“比基线少亏”。",
            "> 必须同时看事件均值绝对符号与 CI，只有 lift 显著且事件均值为正才可能进入 A/B。",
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
    assert isinstance(outcomes_obj, list) and isinstance(records_obj, list)
    outcomes = cast(list[_ArmOutcome], outcomes_obj)
    records = cast(list[EvidenceRecord], records_obj)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    baseline_mean = float(cast(float, result["baseline_mean"]))
    baseline_n = int(cast(int, result["baseline_n"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={
            "m": m,
            "exploratory": False,
            "baseline_mean": baseline_mean,
            "baseline_n": baseline_n,
        },
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_vol_pullback.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n_events": s.n,
                "event_mean": s.event_mean,
                "event_median": s.event_median,
                "event_win_rate": s.event_win_rate,
                "event_ci": [s.event_ci_low, s.event_ci_high],
                "baseline_mean": item.baseline_mean,
                "lift": s.lift,
                "lift_ci": [s.lift_ci_low, s.lift_ci_high],
                "p_value": s.p_value,
                "p_adjusted": record.p_adjusted,
                "train_lift": s.train_lift,
                "holdout_lift": s.holdout_lift,
                "positive_symbols": item.positive_symbols,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "baseline_mean": baseline_mean,
        "baseline_n": baseline_n,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_VOL_PULLBACK.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_VOL_PULLBACK.md").write_text(
        "\n".join(
            _render_markdown(outcomes, records, m, baseline_mean, baseline_n, generated_at)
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
                    "volume_ratio_min": 2.0,
                    "horizon_bars": 12.0,
                },
                note="notes vol-pullback preregistered; R-NOTES-VOL-PULLBACK-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C45 放量回落验证")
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
            f"lift={record.mean:+.4%} tier={record.tier.value}"
        )
    print(f"notes_vol_pullback: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
