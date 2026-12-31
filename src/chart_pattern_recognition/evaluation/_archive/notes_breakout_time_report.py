"""交易心得 C42 突破时间胜率验证报告（UTC 24 小时桶）。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_BREAKOUT_TIME.md/.json`
- `evidence/notes_breakout_time.json`
- 追加 `evidence/trials.jsonl`（24 行）

口径见 `.memory/68-preregistration-notes-breakout-time.md`。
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
from ..notes_breakout_time import (
    COST,
    HOURS,
    SYMBOLS,
    TimeObs,
    analyze_time_bucket,
    breakout_time_spec,
    breakout_time_spec_hash,
    first_signal_per_hour_indices,
    forward_obs,
)
from ..notes_claims import tier_for
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-breakout-time"
_VERSION = "notes-breakout-time-v1"
_FAMILY_BUDGET = 30

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())


@dataclass(frozen=True, slots=True)
class _HourResult:
    hour: int
    spec_hash: str
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    p_value: float
    train_mean: float
    holdout_mean: float
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int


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


def _by_symbol_stats(obs: Sequence[TimeObs]) -> dict[str, dict[str, object]]:
    stats: dict[str, dict[str, object]] = {}
    for symbol in SYMBOLS:
        items = [item for item in obs if item.symbol == symbol]
        if not items:
            stats[symbol] = {"n": 0, "mean_net": None, "win_rate": None}
            continue
        nets = np.asarray([item.net for item in items], dtype=np.float64)
        stats[symbol] = {
            "n": len(items),
            "mean_net": float(np.mean(nets)),
            "win_rate": float(np.mean(nets > 0.0)),
        }
    return stats


def _positive(by_symbol: dict[str, dict[str, object]]) -> int:
    count = 0
    for stats in by_symbol.values():
        value = stats.get("mean_net")
        if isinstance(value, (int, float)) and float(value) > 0.0:
            count += 1
    return count


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    per_hour: dict[int, list[TimeObs]] = {hour: [] for hour in HOURS}
    for symbol in SYMBOLS:
        frame = _load_5m(data_dir, symbol)
        times = np.asarray(frame["time"], dtype=np.int64)
        breakout = np.asarray(frame["is_breakout"], dtype=bool)
        trend = np.asarray(frame["trend"], dtype=np.int64)
        closes = np.asarray(frame["close"], dtype=np.float64)
        indices = first_signal_per_hour_indices(times, breakout)
        obs = forward_obs(times, closes, trend, indices, symbol=symbol)
        for item in obs:
            per_hour[item.hour].append(item)

    outcomes: list[_HourResult] = []
    for hour in HOURS:
        items = per_hour[hour]
        if not items:
            continue
        summary = analyze_time_bucket(items, split_ts=_SPLIT_TS)
        by_symbol = _by_symbol_stats(items)
        outcomes.append(
            _HourResult(
                hour=hour,
                spec_hash=breakout_time_spec_hash(hour),
                n=summary.n,
                mean_net=summary.mean_net,
                median_net=summary.median_net,
                win_rate=summary.win_rate,
                ci_low=summary.ci_low,
                ci_high=summary.ci_high,
                p_value=summary.p_value,
                train_mean=summary.train_mean,
                holdout_mean=summary.holdout_mean,
                by_symbol=by_symbol,
                positive_symbols=_positive(by_symbol),
            )
        )

    pvalues = {f"hour_{item.hour:02d}": item.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [item.spec_hash for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(hashes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    for item in outcomes:
        key = f"hour_{item.hour:02d}"
        p_adj = float(adjusted[key])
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
            hypothesis_id=f"R-NOTES-BREAKOUT-TIME-001:{key}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n={item.n}; net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={item.train_mean:+.4%}; "
                f"holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}"
            ),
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
            extras={
                "hour_utc": item.hour,
                "by_symbol": item.by_symbol,
                "cost_round_trip": COST,
                "spec": breakout_time_spec(item.hour),
            },
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_HourResult],
    records: Sequence[EvidenceRecord],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C42 突破时间的胜率（UTC 小时桶）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 信号：5m AlphaTrend `is_breakout`，每个 UTC 小时首根；前向 1 小时（12 根）收盘出场；14bp",
        f"- 预注册扫描桶数 / 多重检验 M：24 / {m}",
        "",
        "| UTC 小时 | n | 净均值 | 中位 | 胜率 | 95% CI | p | p_adj | train / holdout | 正品种 | Tier |",
        "| ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        lines.append(
            f"| {item.hour:02d} | {item.n} | {_pct(item.mean_net)} | "
            f"{_pct(item.median_net)} | {item.win_rate:.1%} | "
            f"[{_pct(item.ci_low)}, {_pct(item.ci_high)}] | {item.p_value:.4f} | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    best = max(outcomes, key=lambda item: item.mean_net)
    lines.extend(
        [
            "",
            "## 描述性摘要",
            "",
            (
                f"- 净均值最高的小时桶：{best.hour:02d} UTC（{_pct(best.mean_net)}，"
                f"n={best.n}，CI [{_pct(best.ci_low)}, {_pct(best.ci_high)}]）；"
                f"仅作描述，经过 M={m} 校正后见上表 Tier。"
            ),
            (
                f"- 24 桶中 mean_net > 0 的个数："
                f"{sum(1 for item in outcomes if item.mean_net > 0)}；"
                f"Tier A/B 的个数："
                f"{sum(1 for record in records if record.tier.value in ('A', 'B'))}。"
            ),
            "",
            "> 任何单桶都不构成可交易优势；不得在未通过 BH-FDR 的桶上调阈值或换窗口继续拟合。",
            "",
            "## 结论",
            "",
        ]
    )
    for record in records:
        hour = record.extras.get("hour_utc")
        lines.append(f"- `hour {hour}` → **{record.tier.value}**：{record.reason}")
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
    typed_outcomes = cast(list[_HourResult], outcomes_obj)
    typed_records = cast(list[EvidenceRecord], records_obj)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False, "buckets": 24},
        records=tuple(typed_records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_breakout_time.json", evidence)

    arms_json: list[dict[str, object]] = []
    for item, record in zip(typed_outcomes, typed_records, strict=True):
        arms_json.append(
            {
                "hour_utc": item.hour,
                "spec_hash": item.spec_hash,
                "tier": record.tier.value,
                "n": item.n,
                "mean_net": item.mean_net,
                "median_net": item.median_net,
                "win_rate": item.win_rate,
                "ci": [item.ci_low, item.ci_high],
                "p_value": item.p_value,
                "p_adjusted": record.p_adjusted,
                "train_mean": item.train_mean,
                "holdout_mean": item.holdout_mean,
                "positive_symbols": item.positive_symbols,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "data_start": _DATA_START,
        "data_end": _DATA_END,
        "m": m,
        "buckets": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_BREAKOUT_TIME.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_BREAKOUT_TIME.md").write_text(
        "\n".join(_render_markdown(typed_outcomes, typed_records, m, generated_at)) + "\n",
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
                params={"cost_round_trip": COST, "horizon_bars": 12.0, "min_samples": 30.0},
                note="notes breakout-time preregistered; R-NOTES-BREAKOUT-TIME-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C42 突破时间胜率验证")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    result = build_result(args.data_dir)
    evidence = _write(result, output_dir=args.output_dir, evidence_dir=args.evidence_dir)
    written = 0 if args.no_ledger else _append_trials(evidence)
    tiers: dict[str, int] = {}
    for record in evidence.records:
        tiers[record.tier.value] = tiers.get(record.tier.value, 0) + 1
    best = max(evidence.records, key=lambda record: record.mean)
    print(
        f"notes_breakout_time: {len(evidence.records)} buckets, tiers={tiers}, "
        f"best=hour {best.extras.get('hour_utc')} mean={_pct(best.mean)} "
        f"tier={best.tier.value}, trials +{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
