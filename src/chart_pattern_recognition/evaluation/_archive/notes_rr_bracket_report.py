"""交易心得 C90 盈亏比 5:1 + 单笔 1% 风险验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_RR_BRACKET.md/.json`
- `evidence/notes_rr_bracket.json`
- 追加 `evidence/trials.jsonl`（1 行）

口径见 `.memory/74-preregistration-notes-rr-bracket.md`。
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
from ...core.atr import atr_series
from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_claims import tier_for
from ..notes_rr_bracket import (
    COST,
    RISK_PER_TRADE,
    SYMBOLS,
    RRSummary,
    RRTrade,
    analyze_rr,
    equity_stats,
    exit_reason_counts,
    rr_bracket_spec,
    rr_bracket_spec_hash,
    simulate_rr_bracket,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-rr-bracket"
_VERSION = "notes-rr-bracket-v1"
_FAMILY_BUDGET = 10

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())


@dataclass(frozen=True, slots=True)
class _SymbolStats:
    symbol: str
    n: int
    mean_r: float | None
    win_rate: float | None
    exits: dict[str, int]
    final_multiple: float
    max_drawdown: float


def _load_5m(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    frame = alpha_trend_indicator(frame, atr_multiple=1.0, period=8)
    frame["atr14"] = atr_series(
        np.asarray(frame["high"], dtype=np.float64),
        np.asarray(frame["low"], dtype=np.float64),
        np.asarray(frame["close"], dtype=np.float64),
        14,
    )
    frame = frame[
        (frame["time"] >= _WINDOW_START) & (frame["time"] < _WINDOW_END)
    ]
    return frame.reset_index(drop=True)


def _symbol_stats(symbol: str, trades: Sequence[RRTrade]) -> _SymbolStats:
    ordered = sorted(trades, key=lambda item: item.entry_time)
    final, mdd = equity_stats(ordered)
    if not trades:
        return _SymbolStats(symbol, 0, None, None, {}, final, mdd)
    net_r = np.asarray([item.r_net for item in trades], dtype=np.float64)
    return _SymbolStats(
        symbol=symbol,
        n=len(trades),
        mean_r=float(np.mean(net_r)),
        win_rate=float(np.mean(net_r > 0.0)),
        exits=exit_reason_counts(trades),
        final_multiple=final,
        max_drawdown=mdd,
    )


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    all_trades: list[RRTrade] = []
    unresolved = 0
    symbol_stats: list[_SymbolStats] = []
    per_symbol_trades: dict[str, list[RRTrade]] = {}
    for symbol in SYMBOLS:
        frame = _load_5m(data_dir, symbol)
        trades, skipped = simulate_rr_bracket(
            np.asarray(frame["high"], dtype=np.float64),
            np.asarray(frame["low"], dtype=np.float64),
            np.asarray(frame["close"], dtype=np.float64),
            np.asarray(frame["time"], dtype=np.int64),
            np.asarray(frame["is_breakout"], dtype=bool),
            np.asarray(frame["trend"], dtype=np.int64),
            np.asarray(frame["atr14"], dtype=np.float64),
            symbol=symbol,
        )
        all_trades.extend(trades)
        unresolved += skipped
        per_symbol_trades[symbol] = trades
        symbol_stats.append(_symbol_stats(symbol, trades))

    summary = analyze_rr(
        all_trades,
        split_ts=_SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )
    positive = sum(
        1 for item in symbol_stats if item.mean_r is not None and item.mean_r > 0.0
    )

    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = rr_bracket_spec_hash()
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    p_adj = float(bh_adjust({"rr5": summary.p_value}, m=total_m)["rr5"])

    tier = tier_for(
        n=summary.n,
        mean_net=summary.mean_r,
        ci_low=summary.ci_low,
        lift=summary.mean_r,
        p_adj=p_adj,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        positive_symbols=positive,
        total_symbols=len(SYMBOLS),
    )
    exits = exit_reason_counts(all_trades)
    cost_r_median = float(np.median([item.cost_r for item in all_trades]))
    risk_pct_median = float(np.median([item.risk_pct for item in all_trades]))
    bars_mean = float(np.mean([item.bars_held for item in all_trades]))
    by_symbol_json: list[dict[str, object]] = [
        {
            "symbol": item.symbol,
            "n": item.n,
            "mean_r": item.mean_r,
            "win_rate": item.win_rate,
            "exits": item.exits,
            "final_multiple_1pct": item.final_multiple,
            "max_drawdown_1pct": item.max_drawdown,
        }
        for item in symbol_stats
    ]
    record = EvidenceRecord(
        hypothesis_id="R-NOTES-RR-BRACKET-001:rr5_atr_bracket_1pct_risk",
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=(
            f"n={summary.n}; unresolved={unresolved}; mean_r={summary.mean_r:+.4f}R; "
            f"median_r={summary.median_r:+.4f}R; "
            f"CI=[{summary.ci_low:+.4f}R,{summary.ci_high:+.4f}R]; "
            f"p_adj={p_adj:.4f}; train={summary.train_mean:+.4f}R; "
            f"holdout={summary.holdout_mean:+.4f}R; "
            f"pos={positive}/{len(SYMBOLS)}; exits={exits}"
        ),
        spec_hash=spec_hash,
        data_start=_DATA_START,
        data_end=_DATA_END,
        n=summary.n,
        mean=summary.mean_r,
        median=summary.median_r,
        win_rate=summary.win_rate,
        ci_low=summary.ci_low,
        ci_high=summary.ci_high,
        baseline_n=summary.n,
        baseline_mean=0.0,
        lift=summary.mean_r,
        p_value=summary.p_value,
        p_adjusted=p_adj,
        direction_hit=None,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        positive_symbols=positive,
        total_symbols=len(SYMBOLS),
        timeframe_consistent=None,
        extras={
            "exit_counts": exits,
            "median_cost_r": cost_r_median,
            "median_risk_pct": risk_pct_median,
            "mean_bars_held": bars_mean,
            "unresolved": unresolved,
            "risk_per_trade": RISK_PER_TRADE,
            "by_symbol": by_symbol_json,
            "cost_round_trip": COST,
            "spec": rr_bracket_spec(),
        },
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summary": summary,
        "symbol_stats": symbol_stats,
        "record": record,
        "exits": exits,
        "unresolved": unresolved,
        "cost_r_median": cost_r_median,
        "risk_pct_median": risk_pct_median,
        "bars_mean": bars_mean,
        "tier": tier.value,
        "p_adjusted": p_adj,
        "by_symbol": by_symbol_json,
    }


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    record = result["record"]
    assert isinstance(record, EvidenceRecord)
    summary = result["summary"]
    assert isinstance(summary, RRSummary)
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False, "spec": rr_bracket_spec()},
        records=(record,),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_rr_bracket.json", evidence)

    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "tier": result["tier"],
        "n": summary.n,
        "unresolved": result["unresolved"],
        "mean_r": summary.mean_r,
        "median_r": summary.median_r,
        "win_rate": summary.win_rate,
        "ci_r": [summary.ci_low, summary.ci_high],
        "p_value": summary.p_value,
        "p_adjusted": result["p_adjusted"],
        "train_mean_r": summary.train_mean,
        "holdout_mean_r": summary.holdout_mean,
        "median_cost_r": result["cost_r_median"],
        "median_risk_pct": result["risk_pct_median"],
        "mean_bars_held": result["bars_mean"],
        "exit_counts": result["exits"],
        "by_symbol": result["by_symbol"],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_RR_BRACKET.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 交易心得验证：C90 极值盈亏比 5:1 + 单笔风险 1%",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 5m AlphaTrend `is_breakout` 入场，单仓；止损 1×ATR14、目标 5×ATR14、24h 时间屏障；同根止损优先；14bp 成本按 R 扣减",
        f"- 多重检验 M：{m}",
        "",
        (
            f"- n={summary.n}（未平仓 {result['unresolved']}）；"
            f"mean r_net = **{summary.mean_r:+.4f}R**，中位 {summary.median_r:+.4f}R，"
            f"胜率 {summary.win_rate:.1%}"
        ),
        (
            f"- 95% CI [{summary.ci_low:+.4f}R, {summary.ci_high:+.4f}R]，"
            f"p={summary.p_value:.4f}，p_adj={result['p_adjusted']}"
        ),
        f"- train / holdout：{summary.train_mean:+.4f}R / {summary.holdout_mean:+.4f}R",
        (
            f"- 出场分布：{result['exits']}；每笔成本中位 "
            f"{float(cast(float, result['cost_r_median'])):.4f}R；"
            f"止损距离中位 {float(cast(float, result['risk_pct_median'])):.2%}；"
            f"平均持有 {float(cast(float, result['bars_mean'])):.1f} 根"
        ),
        f"- **Tier：{result['tier']}**",
        "",
        "## 分品种",
        "",
        "| 品种 | n | mean(r_net) | 胜率 | 出场分布 | 1% 风险最终倍数 | 最大回撤 |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    by_symbol_raw = result["by_symbol"]
    assert isinstance(by_symbol_raw, list)
    for row in cast(list[dict[str, object]], by_symbol_raw):
        mean_r = row.get("mean_r")
        win_rate = row.get("win_rate")
        lines.append(
            f"| {row['symbol']} | {row['n']} | "
            f"{f'{float(mean_r):+.4f}R' if isinstance(mean_r, (int, float)) else '—'} | "
            f"{f'{float(win_rate):.1%}' if isinstance(win_rate, (int, float)) else '—'} | "
            f"{row['exits']} | {float(cast(float, row['final_multiple_1pct'])):.4f} | "
            f"{float(cast(float, row['max_drawdown_1pct'])):.2%} |"
        )
    lines.extend(
        [
            "",
            "## 1% 风险资金曲线说明",
            "",
            "- 每品种按时间顺序串行交易，风险 1% 本金/笔：`equity *= (1 + 0.01 * r_net)`；",
            "- 该曲线只是把 R 期望按 1% 缩放，**不改变 R 期望方向**；若 mean(r_net) ≤ 0，1% 规则只会让亏损变慢。",
            "",
            "## 结论",
            "",
            f"- `{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}",
        ]
    )
    (output_dir / "NOTES_RR_BRACKET.md").write_text(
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
                    "risk_atr": 1.0,
                    "target_r": 5.0,
                    "risk_per_trade": 0.01,
                },
                note="notes rr-bracket preregistered; R-NOTES-RR-BRACKET-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C90 盈亏比 5:1 验证")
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
        f"[{record.hypothesis_id}] n={record.n} mean={record.mean:+.4f}R "
        f"tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
