"""交易心得 C99 / C56 EMA200 规则验证报告。

只读 `.data/klines/usdm/{symbol}_{1d,4h,5m}.parquet`，写：

- `.data/trade-review/NOTES_EMA200.md/.json`
- `evidence/notes_ema200.json`
- 追加 `evidence/trials.jsonl`

口径见 `.memory/65-preregistration-notes-ema200.md`。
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

from ...core.atr import ema_series
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_claims import (
    COST,
    SYMBOLS,
    DailyObs,
    DailySummary,
    PriceBar,
    analyze_daily,
    price_map,
    tier_for,
)
from ..notes_ema import (
    BreakObs,
    analyze_breaks,
    break_basket,
    break_series,
    daily_ema_series,
    ema_spec,
    ema_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-ema200"
_VERSION = "notes-ema200-v1"
_FAMILY_BUDGET = 20

_DAILY_DATA_START = "2024-01-01T00:00:00+00:00"
_DAILY_DATA_END = "2026-12-18T00:00:00+00:00"
_BREAK_DATA_START = "2025-01-23T00:00:00+00:00"
_BREAK_DATA_END = "2026-12-19T00:00:00+00:00"

_DAILY_WINDOW_START = int(datetime(2024, 1, 2, 0, 0, tzinfo=UTC).timestamp())
_DAILY_WINDOW_END = int(datetime(2026, 12, 18, 0, 0, tzinfo=UTC).timestamp())
_DAILY_SPLIT_TS = int(datetime(2026, 1, 1, 0, 0, tzinfo=UTC).timestamp())
_BREAK_DAY_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_BREAK_DAY_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_BREAK_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())
_BREAK_DAYS: tuple[int, ...] = tuple(
    range(_BREAK_DAY_START, _BREAK_DAY_END, 86_400)
)


@dataclass(frozen=True, slots=True)
class _ArmOutcome:
    arm: str
    kind: str  # "daily" | "break"
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    baseline_mean: float
    lift: float
    ci_low_diff: float | None
    p_value: float
    train_mean: float
    holdout_mean: float
    positive_symbols: int
    direction_hit: float | None
    extras: dict[str, object]


def _load_frame(data_dir: Path, symbol: str, interval: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    return pd.read_parquet(path).sort_values("time").reset_index(drop=True)


def _with_ema(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    closes = np.asarray(frame["close"], dtype=np.float64)
    out["ema"] = ema_series(closes, 200)
    return out


def _daily_leg_stats(obs: Sequence[DailyObs]) -> dict[str, object]:
    if not obs:
        return {"n": 0, "mean_net": None, "win_rate": None, "lift": None}
    nets = np.asarray([item.net for item in obs], dtype=np.float64)
    gross = np.asarray([item.gross for item in obs], dtype=np.float64)
    directions = np.asarray([item.direction for item in obs], dtype=np.float64)
    raw = gross * directions  # gross = s*r → 还原 r
    lift = float(np.mean(gross) - np.mean(directions) * np.mean(raw))
    return {
        "n": len(obs),
        "mean_net": float(np.mean(nets)),
        "win_rate": float(np.mean(nets > 0.0)),
        "lift": lift,
    }


def _break_leg_stats(obs: Sequence[BreakObs]) -> dict[str, object]:
    if not obs:
        return {"n": 0, "mean_net": None, "win_rate": None, "lift": None}
    treats = np.asarray([item.treat_net for item in obs], dtype=np.float64)
    diffs = np.asarray([item.diff for item in obs], dtype=np.float64)
    triggered = sum(1 for item in obs if item.triggered)
    return {
        "n": len(obs),
        "mean_net": float(np.mean(treats)),
        "win_rate": float(np.mean(treats > 0.0)),
        "lift": float(np.mean(diffs)),
        "trigger_share": float(triggered / len(obs)),
    }


def _positive(legs: Mapping[str, dict[str, object]]) -> int:
    count = 0
    for stats in legs.values():
        value = stats.get("mean_net")
        if isinstance(value, (int, float)) and float(value) > 0.0:
            count += 1
    return count


def _daily_arm(data_dir: Path) -> _ArmOutcome:
    frames_1d: dict[str, pd.DataFrame] = {}
    frames_4h: dict[str, pd.DataFrame] = {}
    for symbol in SYMBOLS:
        frames_1d[symbol] = _with_ema(_load_frame(data_dir, symbol, "1d"))
        frames_4h[symbol] = _with_ema(_load_frame(data_dir, symbol, "4h"))
    series = daily_ema_series(
        frames_1d,
        frames_4h,
        window_start=_DAILY_WINDOW_START,
        window_end=_DAILY_WINDOW_END,
    )
    summary: DailySummary = analyze_daily(
        series,
        split_ts=_DAILY_SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        n_perm=2000,
        seed=0,
    )
    legs: dict[str, dict[str, object]] = {
        symbol: _daily_leg_stats(series[symbol]) for symbol in SYMBOLS
    }
    return _ArmOutcome(
        arm="daily_ema200_dual",
        kind="daily",
        n=summary.n,
        mean_net=summary.mean_net,
        median_net=summary.median_net,
        win_rate=summary.win_rate,
        ci_low=summary.ci_low,
        ci_high=summary.ci_high,
        baseline_mean=summary.baseline_gross - COST,
        lift=summary.lift,
        ci_low_diff=None,
        p_value=summary.p_value,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        positive_symbols=_positive(legs),
        direction_hit=summary.direction_hit,
        extras={
            "gross_mean": summary.gross_mean,
            "baseline_gross": summary.baseline_gross,
            "by_symbol": legs,
            "spec": ema_spec("daily_ema200_dual"),
        },
    )


def _break_arm(
    bars_by_symbol: Mapping[str, Mapping[int, PriceBar]],
    emas_by_symbol: Mapping[str, Mapping[int, float]],
    arm: str,
    direction: int,
) -> _ArmOutcome:
    legs: dict[str, list[BreakObs]] = {
        symbol: break_series(
            bars_by_symbol[symbol],
            emas_by_symbol[symbol],
            _BREAK_DAYS,
            direction,
            symbol=symbol,
        )
        for symbol in SYMBOLS
    }
    basket = break_basket(legs)
    summary = analyze_breaks(
        basket,
        split_ts=_BREAK_SPLIT_TS,
        block_seconds=7 * 86_400,
        n_boot=2000,
        seed=0,
    )
    leg_stats: dict[str, dict[str, object]] = {
        symbol: _break_leg_stats(legs[symbol]) for symbol in SYMBOLS
    }
    return _ArmOutcome(
        arm=arm,
        kind="break",
        n=summary.n,
        mean_net=summary.mean_net,
        median_net=summary.median_net,
        win_rate=summary.win_rate,
        ci_low=summary.ci_low,
        ci_high=summary.ci_high,
        baseline_mean=summary.mean_base,
        lift=summary.mean_diff,
        ci_low_diff=summary.ci_low_diff,
        p_value=summary.p_value,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        positive_symbols=_positive(leg_stats),
        direction_hit=None,
        extras={
            "ci_low_diff": summary.ci_low_diff,
            "ci_high_diff": summary.ci_high_diff,
            "triggered_n": summary.triggered_n,
            "trigger_share": summary.trigger_share,
            "by_symbol": leg_stats,
            "spec": ema_spec(arm),
        },
    )


def _break_inputs(
    data_dir: Path,
) -> tuple[dict[str, dict[int, PriceBar]], dict[str, dict[int, float]]]:
    bars_out: dict[str, dict[int, PriceBar]] = {}
    emas_out: dict[str, dict[int, float]] = {}
    for symbol in SYMBOLS:
        frame = _with_ema(_load_frame(data_dir, symbol, "5m"))
        bars_out[symbol] = price_map(frame)
        times = np.asarray(frame["time"], dtype=np.int64)
        emas_arr = np.asarray(frame["ema"], dtype=np.float64)
        emas_out[symbol] = {
            int(times[idx]): float(emas_arr[idx]) for idx in range(int(times.size))
        }
    return bars_out, emas_out


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    bars, emas = _break_inputs(data_dir)
    outcomes: list[_ArmOutcome] = [
        _daily_arm(data_dir),
        _break_arm(bars, emas, "ema200_break_long", 1),
        _break_arm(bars, emas, "ema200_break_short", -1),
    ]
    pvalues = {item.arm: item.p_value for item in outcomes}
    ledger = TrialLedger(_TRIALS_PATH)
    hashes = [ema_spec_hash(item.arm) for item in outcomes]
    fresh = [h for h in hashes if not ledger.has_spec(h)]
    total_m = max(len(hashes), ledger.attempts(_FAMILY) + len(fresh))
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    for item, spec_hash in zip(outcomes, hashes, strict=True):
        p_adj = float(adjusted[item.arm])
        tier = tier_for(
            n=item.n,
            mean_net=item.mean_net,
            ci_low=item.ci_low,
            lift=item.lift,
            p_adj=p_adj,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            diff_ci_low=item.ci_low_diff,
        )
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-EMA200-001:{item.arm}",
            version=_VERSION,
            family=_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason="",
            spec_hash=spec_hash,
            data_start=(
                _DAILY_DATA_START if item.kind == "daily" else _BREAK_DATA_START
            ),
            data_end=_DAILY_DATA_END if item.kind == "daily" else _BREAK_DATA_END,
            n=item.n,
            mean=item.mean_net,
            median=item.median_net,
            win_rate=item.win_rate,
            ci_low=item.ci_low,
            ci_high=item.ci_high,
            baseline_n=item.n,
            baseline_mean=item.baseline_mean,
            lift=item.lift,
            p_value=item.p_value,
            p_adjusted=p_adj,
            direction_hit=item.direction_hit,
            train_mean=item.train_mean,
            holdout_mean=item.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras=item.extras,
        )
        record = replace(
            record,
            reason=(
                f"n={item.n}; net={item.mean_net:+.4%}; "
                f"CI=[{item.ci_low:+.4%},{item.ci_high:+.4%}]; "
                f"lift={item.lift:+.4%}; p_adj={p_adj:.4f}; "
                f"train={item.train_mean:+.4%}; holdout={item.holdout_mean:+.4%}; "
                f"pos={item.positive_symbols}/{len(SYMBOLS)}"
            ),
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "p_adjusted": adjusted,
    }


def _study_window(kind: str) -> tuple[str, str]:
    if kind == "daily":
        return _DAILY_DATA_START, _DAILY_DATA_END
    return _BREAK_DATA_START, _BREAK_DATA_END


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
    config: dict[str, object] = {"m": m, "exploratory": False}
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DAILY_DATA_START,
        data_end=_DAILY_DATA_END,
        config=config,
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_ema200.json", evidence)

    arms_json: list[dict[str, object]] = []
    for item, record in zip(outcomes, records, strict=True):
        data_start, data_end = _study_window(item.kind)
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": record.spec_hash,
                "tier": record.tier.value,
                "data_start": data_start,
                "data_end": data_end,
                "summary": {
                    "n": item.n,
                    "mean_net": item.mean_net,
                    "median_net": item.median_net,
                    "win_rate": item.win_rate,
                    "ci_low": item.ci_low,
                    "ci_high": item.ci_high,
                    "baseline_mean": item.baseline_mean,
                    "lift": item.lift,
                    "ci_low_diff": item.ci_low_diff,
                    "p_value": item.p_value,
                    "p_adjusted": record.p_adjusted,
                    "train_mean": item.train_mean,
                    "holdout_mean": item.holdout_mean,
                    "positive_symbols": item.positive_symbols,
                },
                "extras": item.extras,
            }
        )

    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms_json,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_EMA200.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_EMA200.md").write_text(
        "\n".join(_render_markdown(outcomes, records, m, generated_at)) + "\n",
        encoding="utf-8",
    )
    return evidence


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：EMA200 定方向与 5m 跌破离场",
        "",
        f"- 生成时间：{generated_at}",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | 窗口 | n | 净均值 | 胜率 | 95% CI | 基线 | lift | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        window = "1d 2024-01→2026-12" if item.kind == "daily" else "5m 2025-02→2026-12"
        p_adj = record.p_adjusted if record.p_adjusted is not None else float("nan")
        lines.append(
            f"| {item.arm} | {window} | {item.n} | {_pct(item.mean_net)} | "
            f"{item.win_rate:.1%} | [{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{_pct(item.baseline_mean)} | {_pct(item.lift)} | {p_adj:.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} |"
        )
    lines.extend(["", "## 分品种", ""])
    for item in outcomes:
        lines.extend(
            [
                f"### {item.arm}",
                "",
                "| 品种 | n | 净均值 | 胜率 | lift | 触发占比 |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        by_symbol = item.extras.get("by_symbol")
        if isinstance(by_symbol, dict):
            legs = cast(dict[str, object], by_symbol)
            for symbol in SYMBOLS:
                leg_obj = legs.get(symbol)
                if not isinstance(leg_obj, dict):
                    continue
                leg = cast(dict[str, object], leg_obj)
                mean_net = leg.get("mean_net")
                win_rate = leg.get("win_rate")
                lift = leg.get("lift")
                trigger = leg.get("trigger_share")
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
                lift_txt = (
                    _pct(float(lift))
                    if isinstance(lift, (int, float))
                    else "—"
                )
                trigger_txt = (
                    f"{float(trigger):.1%}"
                    if isinstance(trigger, (int, float))
                    else "—"
                )
                lines.append(
                    f"| {symbol} | {leg.get('n')} | {mean_txt} | "
                    f"{win_txt} | {lift_txt} | {trigger_txt} |"
                )
        lines.append("")
    lines.extend(["## 结论", ""])
    for record in records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{arm}` → **{record.tier.value}**：{record.reason}")
    return lines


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
                    "ema_period": 200.0,
                    "min_samples": 30.0,
                },
                note="notes ema200 preregistered; R-NOTES-EMA200-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 EMA200 规则验证")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    result = build_result(args.data_dir)
    evidence = _write(
        result, output_dir=args.output_dir, evidence_dir=args.evidence_dir
    )
    written = 0 if args.no_ledger else _append_trials(evidence)
    for record in evidence.records:
        print(
            f"[{record.hypothesis_id}] n={record.n} "
            f"mean={_pct(record.mean)} tier={record.tier.value}"
        )
    print(f"notes_ema200: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
