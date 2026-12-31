"""交易心得 C44 多周期共振与最大共振周期验证报告。

只读 `.data/klines/usdm/{symbol}_{1d,4h,1h,5m}.parquet`，写：

- `.data/trade-review/NOTES_MTF_RESONANCE.md/.json`
- `evidence/notes_mtf_resonance.json`
- 追加 `evidence/trials.jsonl`（2 行）

口径见 `.memory/83-preregistration-notes-mtf-resonance.md`。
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
from ..notes_alpha_shared import (
    COST,
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    WINDOW_END,
    WINDOW_START,
)
from ..notes_claims import tier_for
from ..notes_mtf_resonance import (
    MTF_ARMS,
    MtfDayObs,
    SubsetObs,
    SubsetSummary,
    analyze_subset,
    build_day_obs,
    discord_obs,
    mtf_resonance_spec,
    mtf_resonance_spec_hash,
    resonance_obs,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-mtf-resonance"
_VERSION = "notes-mtf-resonance-v1"
_FAMILY_BUDGET = 10
_DAY_STARTS = tuple(range(WINDOW_START, WINDOW_END, 86_400))


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    spec_hash: str
    summary: SubsetSummary
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int
    win_rate_days: float


def _load_alpha(data_dir: Path, symbol: str, interval: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    return alpha_trend_indicator(frame, atr_multiple=1.0, period=8)


def _by_symbol(rows: Sequence[SubsetObs]) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for symbol in SYMBOLS:
        vals = [item.primary for item in rows if item.symbol == symbol]
        if not vals:
            out[symbol] = {"n_days": 0, "mean_primary": None, "win_rate": None}
            continue
        arr = np.asarray(vals, dtype=np.float64)
        out[symbol] = {
            "n_days": len(vals),
            "mean_primary": float(np.mean(arr)),
            "win_rate": float(np.mean(arr > 0.0)),
        }
    return out


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_obs: list[MtfDayObs] = []
    for symbol in SYMBOLS:
        f5 = pd.read_parquet(
            data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
        ).sort_values("time")
        f5 = f5[(f5["time"] >= WINDOW_START) & (f5["time"] < WINDOW_END)]
        f1d = _load_alpha(data_dir, symbol, "1d")
        f4h = _load_alpha(data_dir, symbol, "4h")
        f1h = _load_alpha(data_dir, symbol, "1h")
        obs = build_day_obs(
            np.asarray(f5["time"], dtype=np.int64),
            np.asarray(f5["open"], dtype=np.float64),
            np.asarray(f5["close"], dtype=np.float64),
            np.asarray(f1d["time"], dtype=np.int64),
            np.asarray(f1d["trend"], dtype=np.int64),
            np.asarray(f4h["time"], dtype=np.int64),
            np.asarray(f4h["trend"], dtype=np.int64),
            np.asarray(f1h["time"], dtype=np.int64),
            np.asarray(f1h["trend"], dtype=np.int64),
            _DAY_STARTS,
            symbol=symbol,
        )
        all_obs.extend(obs)

    rows_by_arm: dict[str, list[SubsetObs]] = {
        "discord_big_minus_small": discord_obs(all_obs),
        "resonance_follow": resonance_obs(all_obs),
    }
    summaries: dict[str, SubsetSummary] = {
        arm: analyze_subset(
            rows_by_arm[arm],
            split_ts=SPLIT_TS,
            block_seconds=30 * 86_400,
            n_boot=2000,
            seed=0,
        )
        for arm in MTF_ARMS
    }
    pvalues = {arm: summaries[arm].p_value for arm in MTF_ARMS}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = {arm: mtf_resonance_spec_hash(arm) for arm in MTF_ARMS}
    fresh = [h for h in hashes.values() if not ledger.has_spec(h)]
    total_m = max(len(MTF_ARMS), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    n_discord = len(rows_by_arm["discord_big_minus_small"])
    n_res = len(rows_by_arm["resonance_follow"])
    n_other = len(all_obs) - n_discord - n_res
    mean_ret = float(np.mean([item.ret for item in all_obs])) if all_obs else float("nan")

    outcomes: list[_ArmOutcome] = []
    records: list[EvidenceRecord] = []
    for arm in MTF_ARMS:
        summary = summaries[arm]
        by_symbol = _by_symbol(rows_by_arm[arm])
        positive = sum(
            1
            for stats in by_symbol.values()
            if isinstance(stats.get("mean_primary"), float)
            and cast(float, stats["mean_primary"]) > 0.0
        )
        p_adj = float(adjusted[arm])
        tier = tier_for(
            n=summary.n,
            mean_net=summary.mean_primary,
            ci_low=summary.ci_low,
            lift=summary.mean_primary,
            p_adj=p_adj,
            train_mean=summary.train_mean,
            holdout_mean=summary.holdout_mean,
            positive_symbols=positive,
            total_symbols=len(SYMBOLS),
        )
        win_rate_days = float(
            np.mean([item.primary > 0.0 for item in rows_by_arm[arm]])
        )
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-MTF-RESONANCE-001:{arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n_days={summary.n}; primary_mean={summary.mean_primary:+.4%}; "
                f"CI=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
                f"holdout={summary.holdout_mean:+.4%}; pos={positive}/{len(SYMBOLS)}; "
                f"big={summary.mean_big:+.4%}; small={summary.mean_small:+.4%}"
            ),
            spec_hash=hashes[arm],
            data_start=DATA_START,
            data_end=DATA_END,
            n=summary.n,
            mean=summary.mean_primary,
            median=summary.median_primary,
            win_rate=win_rate_days,
            ci_low=summary.ci_low,
            ci_high=summary.ci_high,
            baseline_n=summary.n,
            baseline_mean=0.0,
            lift=summary.mean_primary,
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
                "mean_big": summary.mean_big,
                "mean_small": summary.mean_small,
                "share_days_primary_positive": win_rate_days,
                "day_type_counts": {
                    "discord_1d_1h": n_discord,
                    "resonance_all_three": n_res,
                    "other": n_other,
                    "total_valid_days": len(all_obs),
                },
                "mean_unconditional_day_ret": mean_ret,
                "by_symbol": by_symbol,
                "cost_round_trip": COST,
                "spec": mtf_resonance_spec(arm),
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
                win_rate_days=win_rate_days,
            )
        )

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "day_type_counts": {
            "discord_1d_1h": n_discord,
            "resonance_all_three": n_res,
            "other": n_other,
            "total_valid_days": len(all_obs),
        },
        "mean_ret": mean_ret,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    day_counts: dict[str, int],
    mean_ret: float,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C44 多周期共振与最大共振周期",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 1d/4h/1h AlphaTrend trend 符号（最近已收盘 K）；UTC 日 00:00 开盘入场、23:55 收盘出场；14bp",
        f"- 多重检验 M：{m}",
        f"- 有效 symbol-day：{day_counts['total_valid_days']}（分歧 1d/1h：{day_counts['discord_1d_1h']}，三者共振：{day_counts['resonance_all_three']}，其它：{day_counts['other']}）；无条件日均收益 {_pct(mean_ret)}",
        "",
        "| 臂 | n_days | primary 均值 | 中位 | 95% CI | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        lines.append(
            f"| {item.arm} | {s.n} | {_pct(s.mean_primary)} | {_pct(s.median_primary)} | "
            f"[{_pct(s.ci_low)}, {_pct(s.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(s.train_mean)} / {_pct(s.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    lines.extend(["", "## 分品种", ""])
    for item, record in zip(outcomes, records, strict=True):
        lines.extend(
            [
                f"### {item.arm} → {record.tier.value}",
                "",
                "| 品种 | 日数 | primary 均值 | 胜率 |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for symbol in SYMBOLS:
            stats = item.by_symbol[symbol]
            mp = stats.get("mean_primary")
            wr = stats.get("win_rate")
            lines.append(
                f"| {symbol} | {stats.get('n_days')} | "
                f"{_pct(float(mp)) if isinstance(mp, (int, float)) else '—'} | "
                f"{f'{float(wr):.1%}' if isinstance(wr, (int, float)) else '—'} |"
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
    outcomes_obj = result["outcomes"]
    records_obj = result["records"]
    assert isinstance(outcomes_obj, list) and isinstance(records_obj, list)
    outcomes = cast(list[_ArmOutcome], outcomes_obj)
    records = cast(list[EvidenceRecord], records_obj)
    day_counts = cast(dict[str, int], result["day_type_counts"])
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": False, "day_type_counts": day_counts},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_mtf_resonance.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        s = item.summary
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n_days": s.n,
                "mean_primary": s.mean_primary,
                "mean_big": s.mean_big,
                "mean_small": s.mean_small,
                "median_primary": s.median_primary,
                "ci": [s.ci_low, s.ci_high],
                "p_value": s.p_value,
                "p_adjusted": record.p_adjusted,
                "train_mean": s.train_mean,
                "holdout_mean": s.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "day_type_counts": day_counts,
        "mean_ret": result["mean_ret"],
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_MTF_RESONANCE.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_MTF_RESONANCE.md").write_text(
        "\n".join(
            _render_markdown(
                outcomes, records, m, day_counts, float(cast(float, result["mean_ret"])), generated_at
            )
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
                params={"cost_round_trip": COST, "alpha_period": 8.0},
                note="notes mtf-resonance preregistered; R-NOTES-MTF-RESONANCE-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C44 多周期共振验证")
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
            f"[{record.hypothesis_id}] n_days={record.n} mean={_pct(record.mean)} "
            f"tier={record.tier.value}"
        )
    print(f"notes_mtf_resonance: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
