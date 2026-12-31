"""交易心得 C80 资金管理规则验证报告。

只读 `.data/klines/usdm/{symbol}_1d.parquet`，写：

- `.data/trade-review/NOTES_SIZING.md/.json`
- `evidence/notes_sizing.json`
- 追加 `evidence/trials.jsonl`

口径见 `.memory/64-preregistration-notes-sizing.md`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ...core.instruments import Market
from ...research.evidence import (
    SCHEMA_VERSION,
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ...research.ledger import TrialLedger, TrialRecord
from ..notes_claims import tier_for
from ..notes_sizing import (
    SizingObs,
    analyze_sizing,
    build_sizing_series,
    policy_metrics,
    sizing_spec,
    sizing_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-sizing"
_VERSION = "notes-sizing-v1"
_ARM = "adaptive_vs_matched_constant"
_FAMILY_BUDGET = 10
_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
_DATA_START = "2024-01-01T00:00:00+00:00"
_DATA_END = "2026-12-18T00:00:00+00:00"
_TRADE_START = int(datetime(2024, 1, 2, 0, 0, tzinfo=UTC).timestamp())
_TRADE_END = int(datetime(2026, 12, 18, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 1, 1, 0, 0, tzinfo=UTC).timestamp())


def _load_klines(data_dir: Path, symbol: str) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_1d.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path)
    frame = frame.sort_values("time").reset_index(drop=True)
    frame = frame[(frame["time"] >= _TRADE_START) & (frame["time"] < _TRADE_END)]
    return frame.reset_index(drop=True)


def _policy_table(obs: Sequence[SizingObs], symbol: str) -> dict[str, object]:
    returns = [item.ret for item in obs]
    adaptive = [item.multiplier for item in obs]
    mbar = float(np.mean(adaptive))
    policies = {
        "adaptive": adaptive,
        "matched_constant": [mbar] * len(obs),
        "fixed_1_0": [1.0] * len(obs),
        "fixed_0_5": [0.5] * len(obs),
    }
    table: dict[str, object] = {"symbol": symbol, "n": len(obs), "mean_multiplier": mbar}
    for name, mults in policies.items():
        metrics = policy_metrics(returns, mults)
        table[name] = asdict(metrics)
    return table


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    series: dict[str, list[SizingObs]] = {}
    by_symbol: list[dict[str, object]] = []
    for symbol in _SYMBOLS:
        frame = _load_klines(data_dir, symbol)
        obs = build_sizing_series(frame, symbol)
        series[symbol] = obs
        table = _policy_table(obs, symbol)
        diffs = np.asarray([item.diff for item in obs], dtype=np.float64)
        table["mean_diff"] = float(np.mean(diffs))
        table["win_rate_underlying"] = float(
            np.mean([item.ret > 0.0 for item in obs])
        )
        by_symbol.append(table)

    summary = analyze_sizing(series, split_ts=_SPLIT_TS)
    positive = sum(
        1 for row in by_symbol if float(cast(float, row["mean_diff"])) > 0.0
    )

    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = sizing_spec_hash(_ARM)
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    adjusted = bh_adjust({_ARM: summary.p_value}, m=total_m)
    p_adj = float(adjusted[_ARM])

    tier = tier_for(
        n=summary.n,
        mean_net=summary.mean_diff,
        ci_low=summary.ci_low,
        lift=summary.mean_diff,
        p_adj=p_adj,
        train_mean=summary.train_mean,
        holdout_mean=summary.holdout_mean,
        positive_symbols=positive,
        total_symbols=len(_SYMBOLS),
    )
    diff_arr = np.asarray(
        [item.diff for items in series.values() for item in items], dtype=np.float64
    )
    record = EvidenceRecord(
        hypothesis_id=f"R-NOTES-SIZING-001:{_ARM}",
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason="",
        spec_hash=spec_hash,
        data_start=_DATA_START,
        data_end=_DATA_END,
        n=summary.n,
        mean=summary.mean_diff,
        median=summary.median_diff,
        win_rate=float(np.mean(diff_arr > 0.0)),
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
        total_symbols=len(_SYMBOLS),
        timeframe_consistent=None,
        extras={
            "by_symbol": by_symbol,
            "win_rate_decay_threshold": math.log(2.0) / math.log(3.0),
            "spec": sizing_spec(_ARM),
        },
    )
    record = replace(
        record,
        reason=(
            f"n={summary.n}; mean_log_diff={summary.mean_diff:+.6%}; "
            f"CI=[{summary.ci_low:+.6%},{summary.ci_high:+.6%}]; "
            f"p_adj={p_adj:.4f}; train={summary.train_mean:+.6%}; "
            f"holdout={summary.holdout_mean:+.6%}; pos={positive}/{len(_SYMBOLS)}"
        ),
    )

    evidence = EvidenceFile(
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={
            "m": total_m,
            "exploratory": False,
            "spec": sizing_spec(_ARM),
        },
        records=(record,),
        schema_version=SCHEMA_VERSION,
    )
    return {
        "evidence": evidence,
        "by_symbol": by_symbol,
        "p_adjusted": p_adj,
        "m": total_m,
        "record": record,
    }


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> None:
    evidence = result["evidence"]
    assert isinstance(evidence, EvidenceFile)
    save_evidence(evidence_dir / "notes_sizing.json", evidence)
    record = result["record"]
    assert isinstance(record, EvidenceRecord)
    by_symbol_obj = result["by_symbol"]
    assert isinstance(by_symbol_obj, list)
    by_symbol = cast(list[dict[str, object]], by_symbol_obj)

    payload: dict[str, object] = {
        "generated_at": evidence.generated_at,
        "data_start": _DATA_START,
        "data_end": _DATA_END,
        "m": result["m"],
        "record": {
            "hypothesis_id": record.hypothesis_id,
            "spec_hash": record.spec_hash,
            "tier": record.tier.value,
            "n": record.n,
            "mean_diff": record.mean,
            "ci": [record.ci_low, record.ci_high],
            "p_value": record.p_value,
            "p_adjusted": record.p_adjusted,
            "train_mean": record.train_mean,
            "holdout_mean": record.holdout_mean,
            "positive_symbols": record.positive_symbols,
            "reason": record.reason,
        },
        "by_symbol": by_symbol,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_SIZING.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 交易心得验证：C80 亏损减半 / 盈利加仓",
        "",
        f"- 生成时间：{evidence.generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 主检验：adaptive 相对同平均敞口恒定杠杆的日对数增长差 `d_t`",
        f"- 多重检验 M：{result['m']}",
        "",
        (
            f"- n={record.n}，mean(d)={record.mean:+.6%}，"
            f"95% CI [{record.ci_low:+.6%}, {record.ci_high:+.6%}]，"
            f"p={record.p_value:.4f}，p_adj={record.p_adjusted:.4f}"
        ),
        (
            f"- train={record.train_mean:+.6%} / holdout={record.holdout_mean:+.6%}；"
            f"正品种 {record.positive_symbols}/{record.total_symbols}"
        ),
        f"- **Tier：{record.tier.value}**",
        "",
        "## 分品种政策对比（最终倍数 / 最大回撤 / 平均敞口 / 敞口<0.25 占比）",
        "",
        "| 品种 | 规则 | 最终倍数 | 最大回撤 | 均敞口 | 低敞口占比 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in by_symbol:
        symbol = str(row["symbol"])
        for name in ("adaptive", "matched_constant", "fixed_1_0", "fixed_0_5"):
            metrics = cast(dict[str, object], row[name])
            lines.append(
                f"| {symbol} | {name} | "
                f"{float(cast(float, metrics['final_multiple'])):.4f} | "
                f"{float(cast(float, metrics['max_drawdown'])):.2%} | "
                f"{float(cast(float, metrics['mean_multiplier'])):.4f} | "
                f"{float(cast(float, metrics['share_below_quarter'])):.1%} |"
            )
    lines.extend(
        [
            "",
            "## 分品种主统计量",
            "",
            "| 品种 | n | 标的日胜率 | mean(d_t) | 规则均敞口 | 规则最终倍数 | 固定1x最终倍数 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in by_symbol:
        adaptive = cast(dict[str, object], row["adaptive"])
        fixed = cast(dict[str, object], row["fixed_1_0"])
        lines.append(
            f"| {row['symbol']} | {row['n']} | "
            f"{float(cast(float, row['win_rate_underlying'])):.1%} | "
            f"{float(cast(float, row['mean_diff'])):+.6%} | "
            f"{float(cast(float, row['mean_multiplier'])):.4f} | "
            f"{float(cast(float, adaptive['final_multiple'])):.4f} | "
            f"{float(cast(float, fixed['final_multiple'])):.4f} |"
        )
    lines.extend(
        [
            "",
            "## 结论",
            "",
            f"- `{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}",
        ]
    )
    (output_dir / "NOTES_SIZING.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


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
                params={"n_boot": 2000.0, "block_days": 30.0, "min_samples": 30.0},
                note="notes sizing preregistered; R-NOTES-SIZING-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C80 资金管理验证")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    result = build_result(args.data_dir)
    _write(result, output_dir=args.output_dir, evidence_dir=args.evidence_dir)
    evidence = result["evidence"]
    assert isinstance(evidence, EvidenceFile)
    written = 0 if args.no_ledger else _append_trials(evidence)
    record = evidence.records[0]
    print(
        f"[{record.hypothesis_id}] n={record.n} mean(d)={record.mean:+.6%} "
        f"tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
