"""交易心得 C70 / C92 日线波动率定日内边界验证报告。

只读 `.data/klines/usdm/{symbol}_{1d,5m}.parquet`，写：

- `.data/trade-review/NOTES_VOL_RANGE.md/.json`
- `evidence/notes_vol_range.json`
- 追加 `evidence/trials.jsonl`（3 行）

口径见 `.memory/70-preregistration-notes-vol-range.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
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
from ..notes_bracket import COST, SYMBOLS, Trade, analyze_trades, exit_reason_counts
from ..notes_claims import tier_for
from ..notes_vol_range import (
    ATR_PERIOD,
    FALLBACK_TP_PCT,
    VOL_RANGE_ARMS,
    c70_rate,
    daily_ratio_features,
    simulate_dynamic_bracket,
    vol_range_spec,
    vol_range_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-vol-range"
_VERSION = "notes-vol-range-v1"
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
    rate_summary: dict[str, object]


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


def _load_daily(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_1d.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    times = np.asarray(frame["time"], dtype=np.int64)
    range_pct, atr_pct = daily_ratio_features(
        np.asarray(frame["high"], dtype=np.float64),
        np.asarray(frame["low"], dtype=np.float64),
        np.asarray(frame["close"], dtype=np.float64),
        period=ATR_PERIOD,
    )
    out = pd.DataFrame(
        {"time": times, "range_pct": range_pct, "atr_pct": atr_pct}
    )
    return out


def _build_rates(
    daily: pd.DataFrame, symbol: str, arm: str
) -> dict[int, tuple[float, float]]:
    times = np.asarray(daily["time"], dtype=np.int64)
    range_pct = np.asarray(daily["range_pct"], dtype=np.float64)
    atr_pct = np.asarray(daily["atr_pct"], dtype=np.float64)
    rates: dict[int, tuple[float, float]] = {}
    for idx in range(int(times.size)):
        ts = int(times[idx])
        if ts < _WINDOW_START or ts >= _WINDOW_END:
            continue
        if arm == "fixed_3_3":
            rates[ts] = (FALLBACK_TP_PCT, FALLBACK_TP_PCT)
        elif arm == "vol_rule_c70":
            if idx < 2:
                continue
            prev = float(range_pct[idx - 1])
            prev2 = float(range_pct[idx - 2])
            if not (np.isfinite(prev) and np.isfinite(prev2) and prev > 0 and prev2 > 0):
                continue
            rates[ts] = (c70_rate(prev, prev2), c70_rate(prev, prev2))
        elif arm == "atr_rule_c92":
            if idx < 1:
                continue
            prev_atr = float(atr_pct[idx - 1])
            if not (np.isfinite(prev_atr) and prev_atr > 0):
                continue
            rates[ts] = (prev_atr, prev_atr)
        else:
            raise ValueError(f"未知臂: {arm}")
    return rates


def _rate_summary(rates: Mapping[int, tuple[float, float]]) -> dict[str, object]:
    values = np.asarray([pair[0] for pair in rates.values()], dtype=np.float64)
    if values.size == 0:
        return {"n_days": 0}
    return {
        "n_days": int(values.size),
        "median": float(np.median(values)),
        "q25": float(np.percentile(values, 25)),
        "q75": float(np.percentile(values, 75)),
        "min": float(np.min(values)),
        "max": float(np.max(values)),
    }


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


def _atr_ratio_summary(
    data_dir: Path,
) -> dict[str, object]:
    per_symbol: dict[str, object] = {}
    pooled: list[float] = []
    for symbol in SYMBOLS:
        path = data_dir / "klines" / "usdm" / f"{symbol}_1d.parquet"
        frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
        times = np.asarray(frame["time"], dtype=np.int64)
        highs = np.asarray(frame["high"], dtype=np.float64)
        lows = np.asarray(frame["low"], dtype=np.float64)
        closes = np.asarray(frame["close"], dtype=np.float64)
        _, atr_pct = daily_ratio_features(highs, lows, closes, period=ATR_PERIOD)
        atr = atr_pct * closes
        ratios: list[float] = []
        for idx in range(1, int(times.size)):
            ts = int(times[idx])
            if ts < _WINDOW_START or ts >= _WINDOW_END:
                continue
            prev_atr = float(atr[idx - 1])
            if not (np.isfinite(prev_atr) and prev_atr > 0):
                continue
            ratios.append(float((highs[idx] - lows[idx]) / prev_atr))
        pooled.extend(ratios)
        if ratios:
            arr = np.asarray(ratios, dtype=np.float64)
            per_symbol[symbol] = {
                "n": int(arr.size),
                "median": float(np.median(arr)),
                "q25": float(np.percentile(arr, 25)),
                "q75": float(np.percentile(arr, 75)),
                "share_in_0_5_1_5": float(np.mean((arr >= 0.5) & (arr <= 1.5))),
            }
        else:
            per_symbol[symbol] = {"n": 0}
    result: dict[str, object] = {"by_symbol": per_symbol}
    if pooled:
        arr = np.asarray(pooled, dtype=np.float64)
        result.update(
            {
                "n": int(arr.size),
                "median": float(np.median(arr)),
                "q25": float(np.percentile(arr, 25)),
                "q75": float(np.percentile(arr, 75)),
                "share_in_0_5_1_5": float(np.mean((arr >= 0.5) & (arr <= 1.5))),
            }
        )
    return result


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    five_min = {symbol: _load_5m(data_dir, symbol) for symbol in SYMBOLS}
    daily = {symbol: _load_daily(data_dir, symbol) for symbol in SYMBOLS}
    outcomes: list[_ArmOutcome] = []
    for arm in VOL_RANGE_ARMS:
        all_trades: list[Trade] = []
        unresolved = 0
        by_symbol: dict[str, dict[str, object]] = {}
        pooled_rates: dict[int, tuple[float, float]] = {}
        for symbol in SYMBOLS:
            rates = _build_rates(daily[symbol], symbol, arm)
            pooled_rates.update(rates)
            frame = five_min[symbol]
            trades, skipped = simulate_dynamic_bracket(
                np.asarray(frame["high"], dtype=np.float64),
                np.asarray(frame["low"], dtype=np.float64),
                np.asarray(frame["close"], dtype=np.float64),
                np.asarray(frame["time"], dtype=np.int64),
                np.asarray(frame["is_breakout"], dtype=bool),
                np.asarray(frame["trend"], dtype=np.int64),
                rates,
                symbol=symbol,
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
        outcomes.append(
            _ArmOutcome(
                arm=arm,
                spec_hash=vol_range_spec_hash(arm),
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
                rate_summary=_rate_summary(pooled_rates),
            )
        )

    atr_ratio = _atr_ratio_summary(data_dir)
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
            "rate_summary": item.rate_summary,
            "cost_round_trip": COST,
            "spec": vol_range_spec(item.arm),
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-VOL-RANGE-001:{item.arm}",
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
                f"pos={item.positive_symbols}/{len(SYMBOLS)}; exits={item.exit_counts}"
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
            extras=extras,
        )
        records.append(record)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "outcomes": outcomes,
        "records": records,
        "atr_ratio": atr_ratio,
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4%}"


def _render_markdown(
    outcomes: Sequence[_ArmOutcome],
    records: Sequence[EvidenceRecord],
    m: int,
    atr_ratio: Mapping[str, object],
    generated_at: str,
) -> list[str]:
    lines: list[str] = [
        "# 交易心得验证：C70 / C92 日线波动率定日内边界",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 5m AlphaTrend `is_breakout` 单仓；对称括号 TP=SL=rate；24h 时间屏障；14bp",
        f"- 多重检验 M：{m}",
        "",
        "| 臂 | n | 未平仓 | 净均值 | 中位 | 胜率 | 95% CI | p_adj | train / holdout | 正品种 | Tier | rate 中位 (IQR) | 出场分布 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | --- | --- |",
    ]
    for item, record in zip(outcomes, records, strict=True):
        rate = item.rate_summary
        rate_txt = (
            f"{float(cast(float, rate.get('median'))):.2%} "
            f"({float(cast(float, rate.get('q25'))):.2%}–"
            f"{float(cast(float, rate.get('q75'))):.2%})"
            if "median" in rate
            else "—"
        )
        exit_txt = " / ".join(
            f"{key}:{value / max(1, sum(item.exit_counts.values())):.1%}"
            for key, value in sorted(item.exit_counts.items())
        )
        lines.append(
            f"| {item.arm} | {item.n} | {item.unresolved} | {_pct(item.mean_net)} | "
            f"{_pct(item.median_net)} | {item.win_rate:.1%} | "
            f"[{_pct(item.ci_low)}, {_pct(item.ci_high)}] | "
            f"{record.p_adjusted if record.p_adjusted is not None else float('nan'):.4f} | "
            f"{_pct(item.train_mean)} / {_pct(item.holdout_mean)} | "
            f"{item.positive_symbols}/{len(SYMBOLS)} | {record.tier.value} | "
            f"{rate_txt} | {exit_txt} |"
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
                " / ".join(f"{k}:{v}" for k, v in sorted(cast(dict[str, int], reasons).items()))
                if isinstance(reasons, dict) and reasons
                else "—"
            )
            lines.append(
                f"| {symbol} | {stats.get('n')} | {mean_txt} | "
                f"{win_txt} | {reason_text} |"
            )
        lines.append("")
    lines.extend(
        [
            "## 描述性 H3：今日振幅 / 昨日 ATR14（C92 的“大致范围”）",
            "",
            (
                f"- 池化 n={atr_ratio.get('n')}；中位数 {atr_ratio.get('median')}；"
                f"IQR [{atr_ratio.get('q25')}, {atr_ratio.get('q75')}]；"
                f"落在 [0.5, 1.5] 的占比 {atr_ratio.get('share_in_0_5_1_5')}"
            ),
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
    outcomes_obj = result["outcomes"]
    records_obj = result["records"]
    assert isinstance(outcomes_obj, list) and isinstance(records_obj, list)
    outcomes = cast(list[_ArmOutcome], outcomes_obj)
    records = cast(list[EvidenceRecord], records_obj)
    atr_obj = result["atr_ratio"]
    assert isinstance(atr_obj, dict)
    atr_ratio = cast(dict[str, object], atr_obj)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False, "atr_ratio": atr_ratio},
        records=tuple(records),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_vol_range.json", evidence)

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
                "rate_summary": item.rate_summary,
                "by_symbol": item.by_symbol,
            }
        )
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "arms": arms_json,
        "atr_ratio": atr_ratio,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_VOL_RANGE.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "NOTES_VOL_RANGE.md").write_text(
        "\n".join(_render_markdown(outcomes, records, m, atr_ratio, generated_at)) + "\n",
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
                    "atr_period": 14.0,
                    "time_stop_bars": 288.0,
                },
                note="notes vol-range preregistered; R-NOTES-VOL-RANGE-001",
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C70/C92 波动率范围验证")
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
    print(f"notes_vol_range: written, trials +{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
