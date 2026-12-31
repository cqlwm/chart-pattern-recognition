"""交易心得 C76 8 点入场逻辑验证报告。

只读 `.data/klines/usdm/{symbol}_{1h,4h,5m}.parquet`，写：

- `.data/trade-review/NOTES_OPEN8.md/.json`
- `evidence/notes_open8.json`
- 追加 `evidence/trials.jsonl`（2 行）

口径见 `.memory/80-preregistration-notes-open8-entry.md`。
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
from ..notes_alpha_shared import (
    COST,
    DATA_END,
    DATA_START,
    SPLIT_TS,
    SYMBOLS,
    WINDOW_END,
    WINDOW_START,
)
from ..notes_bracket import Trade, analyze_trades, exit_reason_counts
from ..notes_claims import tier_for
from ..notes_open8 import (
    build_open8_trades,
    day_entry_times,
    open8_spec,
    open8_spec_hash,
    open8_v2_spec,
    open8_v2_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-open8-entry"
_VERSION = "notes-open8-v1"
_FAMILY_BUDGET = 10
_HOLD_BARS = 288

_DAY_STARTS = tuple(range(WINDOW_START, WINDOW_END, 86_400))

_ARMS: tuple[tuple[str, Callable[[str], dict[str, object]], Callable[[str], str], int], ...] = (
    ("open8_shanghai", open8_spec, open8_spec_hash, 1),
    ("open8_utc", open8_spec, open8_spec_hash, 1),
    ("open8_shanghai_v2", open8_v2_spec, open8_v2_spec_hash, 12),
    ("open8_utc_v2", open8_v2_spec, open8_v2_spec_hash, 12),
)


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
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
    exit_counts: dict[str, int]
    positive_symbols: int
    spec: dict[str, object]


def _read(data_dir: Path, symbol: str, interval: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    return alpha_trend_indicator(frame, atr_multiple=1.0, period=8)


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


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    frames5: dict[str, pd.DataFrame] = {}
    frames1: dict[str, pd.DataFrame] = {}
    frames4: dict[str, pd.DataFrame] = {}
    base_sum = 0.0
    base_n = 0
    for symbol in SYMBOLS:
        f5 = pd.read_parquet(
            data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
        ).sort_values("time").reset_index(drop=True)
        f5 = f5[(f5["time"] >= WINDOW_START) & (f5["time"] < WINDOW_END)].reset_index(drop=True)
        frames5[symbol] = f5
        frames1[symbol] = _read(data_dir, symbol, "1h")
        frames4[symbol] = _read(data_dir, symbol, "4h")
        closes = np.asarray(f5["close"], dtype=np.float64)
        if closes.size > _HOLD_BARS:
            nets = closes[_HOLD_BARS:] / closes[: -_HOLD_BARS] - 1.0 - COST
            base_sum += float(np.sum(nets))
            base_n += int(nets.size)
    baseline_mean = base_sum / base_n if base_n else float("nan")

    outcomes: list[_ArmOutcome] = []
    for arm, spec_fn, hash_fn, lookback in _ARMS:
        entry_times = day_entry_times(_DAY_STARTS, arm)
        all_trades: list[Trade] = []
        by_symbol: dict[str, dict[str, object]] = {}
        for symbol in SYMBOLS:
            f5 = frames5[symbol]
            f1 = frames1[symbol]
            f4 = frames4[symbol]
            trades = build_open8_trades(
                np.asarray(f5["time"], dtype=np.int64),
                np.asarray(f5["open"], dtype=np.float64),
                np.asarray(f5["close"], dtype=np.float64),
                np.asarray(f4["time"], dtype=np.int64),
                np.asarray(f4["trend"], dtype=np.int64),
                np.asarray(f1["time"], dtype=np.int64),
                np.asarray(f1["is_breakout"], dtype=bool),
                np.asarray(f1["trend"], dtype=np.int64),
                entry_times,
                symbol=symbol,
                lookback_1h_bars=lookback,
            )
            all_trades.extend(trades)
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
        outcomes.append(
            _ArmOutcome(
                arm=arm,
                spec_hash=hash_fn(arm),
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
                exit_counts=exit_reason_counts(all_trades),
                positive_symbols=positive,
                spec=spec_fn(arm),
            )
        )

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
            hypothesis_id=f"R-NOTES-OPEN8-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason=(
                f"n={item.n}; net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"p_adj={p_adj:.4f}; train={item.train_mean:+.4%}; "
                f"holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}; "
                f"baseline_288bar={baseline_mean:+.4%}"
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
            baseline_n=base_n,
            baseline_mean=baseline_mean,
            lift=item.mean_net - baseline_mean,
            p_value=item.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras={
                "by_symbol": item.by_symbol,
                "exit_counts": item.exit_counts,
                "baseline_n": base_n,
                "cost_round_trip": COST,
                "spec": item.spec,
            },
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "baseline_mean": baseline_mean,
        "baseline_n": base_n,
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
        "# 交易心得验证：C76 8 点入场逻辑（TEST）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 条件：最近已收盘 4h AlphaTrend trend>0 且 最近已收盘 1h 为看多突破根；做多；入场=8 点那根 5m 开盘；持有 288 根（24h）收盘出场；14bp",
        f"- 无条件参照（全根做多 288 根同成本）：mean {_pct(baseline_mean)}，n={baseline_n}",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | 时区 | n | 净均值 | 中位 | 胜率 | 95% CI | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        is_sh = "shanghai" in item.arm
        is_v2 = item.arm.endswith("_v2")
        tz = "Asia/Shanghai (00:00 UTC)" if is_sh else "UTC (08:00 UTC)"
        if is_v2:
            tz += " · v2(12h)"
        lines.append(
            f"| {item.arm} | {tz} | {item.n} | {_pct(item.mean_net)} | "
            f"{_pct(item.median_net)} | {item.win_rate:.1%} | "
            f"[{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    lines.extend(["", "## 分品种", ""])
    for item, record in zip(outcomes, records, strict=True):
        lines.extend(
            [
                f"### {item.arm} → {record.tier.value}",
                "",
                "| 品种 | n | 净均值 | 胜率 |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for symbol in SYMBOLS:
            stats = item.by_symbol[symbol]
            mean_net = stats.get("mean_net")
            win_rate = stats.get("win_rate")
            lines.append(
                f"| {symbol} | {stats.get('n')} | "
                f"{_pct(float(mean_net)) if isinstance(mean_net, (int, float)) else '—'} | "
                f"{f'{float(win_rate):.1%}' if isinstance(win_rate, (int, float)) else '—'} |"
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
    baseline_mean = float(cast(float, result["baseline_mean"]))
    baseline_n = int(cast(int, result["baseline_n"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={
            "m": m,
            "exploratory": False,
            "baseline_mean": baseline_mean,
            "baseline_n": baseline_n,
        },
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_open8.json", evidence)
    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        arms_json.append(
            {
                "arm": item.arm,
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
        "m": m,
        "baseline_mean": baseline_mean,
        "baseline_n": baseline_n,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_OPEN8.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_OPEN8.md").write_text(
        "\n".join(_render_markdown(outcomes, records, m, baseline_mean, baseline_n, generated_at))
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
                    "hold_bars": 288.0,
                    "alpha_period": 8.0,
                },
                note="notes open8 preregistered; R-NOTES-OPEN8-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C76 8 点入场逻辑验证")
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
    print(f"notes_open8: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
