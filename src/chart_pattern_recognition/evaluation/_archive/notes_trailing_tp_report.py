"""交易心得 C23 多头趋势下跟踪止盈 vs 固定止盈验证报告。

只读 `.data/klines/usdm/{symbol}_{4h,5m}.parquet`，写：

- `.data/trade-review/NOTES_TRAILING_TP.md/.json`
- `evidence/notes_trailing_tp.json`
- 追加 `evidence/trials.jsonl`（1 行）

口径见 `.memory/79-preregistration-notes-trailing-tp.md`。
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
from ...core.atr import atr_series, ema_series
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
from ..notes_trailing_tp import (
    ATR_PERIOD,
    MAX_HOLD_BARS,
    DayObs,
    EventPair,
    TrailingSummary,
    aggregate_days,
    analyze_trailing,
    simulate_pair,
    trailing_tp_spec,
    trailing_tp_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-trailing-tp"
_VERSION = "notes-trailing-tp-v1"
_FAMILY_BUDGET = 10
_BAR_4H = 14_400


@dataclass(frozen=True, slots=True)
class _SymbolRow:
    symbol: str
    n_days: int
    n_events: int
    fixed_mean: float
    trail_mean: float
    diff_mean: float


def _load_frames(data_dir: Path, symbol: str) -> tuple[pd.DataFrame, np.ndarray]:
    path5 = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    path4 = data_dir / "klines" / "usdm" / f"{symbol}_4h.parquet"
    if not path5.exists() or not path4.exists():
        raise FileNotFoundError(f"缺少行情缓存: {symbol} 4h/5m")
    frame5 = pd.read_parquet(path5).sort_values("time").reset_index(drop=True)
    frame5 = alpha_trend_indicator(frame5, atr_multiple=1.0, period=8)
    frame5["atr14"] = atr_series(
        np.asarray(frame5["high"], dtype=np.float64),
        np.asarray(frame5["low"], dtype=np.float64),
        np.asarray(frame5["close"], dtype=np.float64),
        ATR_PERIOD,
    )
    frame5 = frame5[
        (frame5["time"] >= WINDOW_START) & (frame5["time"] < WINDOW_END)
    ].reset_index(drop=True)
    frame4 = pd.read_parquet(path4).sort_values("time").reset_index(drop=True)
    close4 = np.asarray(frame4["close"], dtype=np.float64)
    ema4 = ema_series(close4, 200)
    t4 = np.asarray(frame4["time"], dtype=np.int64)
    times5 = np.asarray(frame5["time"], dtype=np.int64)
    pos = np.searchsorted(t4, times5 - _BAR_4H, side="right") - 1
    bull = np.zeros(times5.size, dtype=bool)
    for idx in range(times5.size):
        p = int(pos[idx])
        if p >= 0 and np.isfinite(ema4[p]) and close4[p] > ema4[p]:
            bull[idx] = True
    return frame5, bull


def _reason_counts(pairs: Sequence[EventPair], attr: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in pairs:
        reason = item.fixed_reason if attr == "fixed" else item.trail_reason
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_pairs: list[EventPair] = []
    all_days: list[DayObs] = []
    rows: list[_SymbolRow] = []
    positive = 0
    for symbol in SYMBOLS:
        frame, bull = _load_frames(data_dir, symbol)
        times = np.asarray(frame["time"], dtype=np.int64)
        highs = np.asarray(frame["high"], dtype=np.float64)
        lows = np.asarray(frame["low"], dtype=np.float64)
        closes = np.asarray(frame["close"], dtype=np.float64)
        flags = np.asarray(frame["is_breakout"], dtype=bool)
        trends = np.asarray(frame["trend"], dtype=np.int64)
        atrs = np.asarray(frame["atr14"], dtype=np.float64)
        pairs: list[EventPair] = []
        n = int(closes.size)
        for idx in range(n):
            if not (bool(flags[idx]) and int(trends[idx]) > 0 and bool(bull[idx])):
                continue
            if idx + MAX_HOLD_BARS >= n:
                continue
            atr_now = float(atrs[idx])
            if not (np.isfinite(atr_now) and atr_now > 0.0):
                continue
            out = simulate_pair(highs, lows, closes, idx, atr_now)
            pairs.append(
                EventPair(
                    timestamp=int(times[idx]),
                    symbol=symbol,
                    fixed_net=out.fixed_net,
                    trail_net=out.trail_net,
                    diff=out.diff,
                    fixed_reason=out.fixed_reason,
                    trail_reason=out.trail_reason,
                )
            )
        days = aggregate_days(pairs)
        all_pairs.extend(pairs)
        all_days.extend(days)
        sym = analyze_trailing(days, split_ts=SPLIT_TS, n_boot=500, seed=0)
        if sym.mean_diff > 0.0:
            positive += 1
        rows.append(
            _SymbolRow(
                symbol=symbol,
                n_days=sym.n,
                n_events=len(pairs),
                fixed_mean=sym.mean_fixed,
                trail_mean=sym.mean_trail,
                diff_mean=sym.mean_diff,
            )
        )

    summary = analyze_trailing(
        all_days,
        split_ts=SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )
    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = trailing_tp_spec_hash()
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    p_adj = float(bh_adjust({"trail": summary.p_value}, m=total_m)["trail"])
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
    fixed_reasons = _reason_counts(all_pairs, "fixed")
    trail_reasons = _reason_counts(all_pairs, "trail")
    win_rate_days = float(np.mean([item.diff_mean > 0.0 for item in all_days]))
    by_symbol_json: list[dict[str, object]] = [
        {
            "symbol": row.symbol,
            "n_days": row.n_days,
            "n_events": row.n_events,
            "fixed_mean": row.fixed_mean,
            "trail_mean": row.trail_mean,
            "diff_mean": row.diff_mean,
        }
        for row in rows
    ]
    record = EvidenceRecord(
        hypothesis_id="R-NOTES-TRAILING-TP-001:trailing_vs_fixed_2r_bull_regime",
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=(
            f"n_days={summary.n}; events={len(all_pairs)}; "
            f"fixed={summary.mean_fixed:+.4%}; trail={summary.mean_trail:+.4%}; "
            f"diff={summary.mean_diff:+.4%}; "
            f"CI_diff=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; "
            f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4%}; "
            f"holdout={summary.holdout_mean:+.4%}; pos={positive}/{len(SYMBOLS)}; "
            f"fixed_exits={fixed_reasons}; trail_exits={trail_reasons}"
        ),
        spec_hash=spec_hash,
        data_start=DATA_START,
        data_end=DATA_END,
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
            "n_events": len(all_pairs),
            "mean_fixed": summary.mean_fixed,
            "mean_trail": summary.mean_trail,
            "share_days_trail_better": win_rate_days,
            "fixed_exits": fixed_reasons,
            "trail_exits": trail_reasons,
            "by_symbol": by_symbol_json,
            "cost_round_trip": COST,
            "spec": trailing_tp_spec(),
        },
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summary": summary,
        "rows": rows,
        "record": record,
        "tier": tier.value,
        "p_adjusted": p_adj,
        "fixed_reasons": fixed_reasons,
        "trail_reasons": trail_reasons,
        "by_symbol": by_symbol_json,
        "win_rate_days": win_rate_days,
        "n_events": len(all_pairs),
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    record = result["record"]
    assert isinstance(record, EvidenceRecord)
    summary_obj = result["summary"]
    assert isinstance(summary_obj, TrailingSummary)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=DATA_START,
        data_end=DATA_END,
        config={"m": m, "exploratory": False, "spec": trailing_tp_spec()},
        records=(record,),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_trailing_tp.json", evidence)
    s = summary_obj
    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "tier": result["tier"],
        "n_days": s.n,
        "n_events": result["n_events"],
        "mean_fixed": s.mean_fixed,
        "mean_trail": s.mean_trail,
        "mean_diff": s.mean_diff,
        "median_diff": s.median_diff,
        "ci_diff": [s.ci_low, s.ci_high],
        "p_value": s.p_value,
        "p_adjusted": result["p_adjusted"],
        "train_mean": s.train_mean,
        "holdout_mean": s.holdout_mean,
        "share_days_trail_better": result["win_rate_days"],
        "fixed_exits": result["fixed_reasons"],
        "trail_exits": result["trail_reasons"],
        "by_symbol": result["by_symbol"],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_TRAILING_TP.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# 交易心得验证：C23 多头趋势下跟踪止盈 vs 固定止盈",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{DATA_START} → {DATA_END}",
        "- 4h 多头状态（4h close > EMA200）；5m AlphaTrend 做多突破；初始止损 1×ATR14；固定 2R 止盈 vs 1×ATR 跟踪；24h 上限；14bp",
        f"- 多重检验 M：{m}",
        "",
        f"- n_days={s.n}（symbol-day），事件数 {result['n_events']}",
        f"- fixed 均值：{_pct(s.mean_fixed)} / 笔；trail 均值：{_pct(s.mean_trail)} / 笔",
        (
            f"- 配对差 mean(trail − fixed) = **{_pct(s.mean_diff)}**，"
            f"95% CI [{_pct(s.ci_low)}, {_pct(s.ci_high)}]，"
            f"p={s.p_value:.4f}，p_adj={result['p_adjusted']}"
        ),
        (
            f"- train / holdout（diff）：{_pct(s.train_mean)} / {_pct(s.holdout_mean)}；"
            f"日级别 trail 更优占比：{float(cast(float, result['win_rate_days'])):.1%}"
        ),
        f"- 出场分布：fixed {result['fixed_reasons']}；trail {result['trail_reasons']}",
        f"- **Tier：{result['tier']}**",
        "",
        "## 分品种",
        "",
        "| 品种 | 日数 | 事件数 | fixed 均值 | trail 均值 | diff 均值 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row_obj in cast(list[dict[str, object]], result["by_symbol"]):
        lines.append(
            f"| {row_obj['symbol']} | {row_obj['n_days']} | {row_obj['n_events']} | "
            f"{_pct(float(cast(float, row_obj['fixed_mean'])))} | "
            f"{_pct(float(cast(float, row_obj['trail_mean'])))} | "
            f"{_pct(float(cast(float, row_obj['diff_mean'])))} |"
        )
    lines.extend(
        [
            "",
            "## 结论",
            "",
            f"- `{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}",
            "",
            "> 两臂绝对均值都为负时，`diff > 0` 只代表“跟踪比固定少亏”，不是可交易优势。",
        ]
    )
    (output_dir / "NOTES_TRAILING_TP.md").write_text(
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
                    "stop_atr": 1.0,
                    "fixed_tp_r": 2.0,
                    "trail_atr": 1.0,
                },
                note="notes trailing-tp preregistered; R-NOTES-TRAILING-TP-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C23 跟踪止盈 vs 固定止盈验证")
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
        f"[{record.hypothesis_id}] n_days={record.n} diff={record.mean:+.4%} "
        f"tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
