"""交易心得 C63 频繁交易与手续费验证报告。

只读 `.data/klines/usdm/{symbol}_5m.parquet`，写：

- `.data/trade-review/NOTES_TRADE_FREQUENCY.md/.json`
- `evidence/notes_trade_frequency.json`
- 追加 `evidence/trials.jsonl`（1 行）

口径见 `.memory/72-preregistration-notes-trade-frequency.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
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
from ..notes_bracket import COST, SYMBOLS, Trade
from ..notes_claims import tier_for
from ..notes_trade_frequency import (
    FREQUENT_HORIZON_BARS,
    SPARSE_HORIZON_BARS,
    FrequencySummary,
    HorizonSummary,
    analyze_frequency,
    daily_pnl,
    simulate_fixed_horizon,
    summarize_horizon,
    trade_frequency_spec,
    trade_frequency_spec_hash,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY = "notes-trade-frequency"
_VERSION = "notes-trade-frequency-v1"
_FAMILY_BUDGET = 10

_DATA_START = "2025-02-01T00:00:00+00:00"
_DATA_END = "2026-12-19T00:00:00+00:00"
_WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
_WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
_SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())
_DAY_STARTS = tuple(range(_WINDOW_START, _WINDOW_END, 86_400))


@dataclass(frozen=True, slots=True)
class _HorizonResult:
    label: str
    horizon_bars: int
    summary: HorizonSummary
    unresolved: int
    trades: tuple[Trade, ...]


@dataclass(frozen=True, slots=True)
class _SymbolDiff:
    symbol: str
    n_days: int
    mean_frequent: float
    mean_sparse: float
    mean_diff: float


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


def build_result(data_dir: Path = _DATA_DIR) -> dict[str, object]:
    day_map = {symbol: list(_DAY_STARTS) for symbol in SYMBOLS}
    trades_by_horizon: dict[int, list[Trade]] = {
        FREQUENT_HORIZON_BARS: [],
        SPARSE_HORIZON_BARS: [],
    }
    unresolved_by_horizon: dict[int, int] = {
        FREQUENT_HORIZON_BARS: 0,
        SPARSE_HORIZON_BARS: 0,
    }
    for symbol in SYMBOLS:
        frame = _load_5m(data_dir, symbol)
        times = np.asarray(frame["time"], dtype=np.int64)
        closes = np.asarray(frame["close"], dtype=np.float64)
        flags = np.asarray(frame["is_breakout"], dtype=bool)
        trend = np.asarray(frame["trend"], dtype=np.int64)
        for horizon in (FREQUENT_HORIZON_BARS, SPARSE_HORIZON_BARS):
            trades, skipped = simulate_fixed_horizon(
                times,
                closes,
                flags,
                trend,
                symbol=symbol,
                horizon=horizon,
            )
            trades_by_horizon[horizon].extend(trades)
            unresolved_by_horizon[horizon] += skipped

    frequent = trades_by_horizon[FREQUENT_HORIZON_BARS]
    sparse = trades_by_horizon[SPARSE_HORIZON_BARS]
    freq_summary = summarize_horizon(
        frequent, day_map, split_ts=_SPLIT_TS, block_seconds=30 * 86_400, n_boot=2000, seed=0
    )
    sparse_summary = summarize_horizon(
        sparse, day_map, split_ts=_SPLIT_TS, block_seconds=30 * 86_400, n_boot=2000, seed=0
    )
    freq_result = _HorizonResult(
        label="frequent_30m",
        horizon_bars=FREQUENT_HORIZON_BARS,
        summary=freq_summary,
        unresolved=unresolved_by_horizon[FREQUENT_HORIZON_BARS],
        trades=tuple(frequent),
    )
    sparse_result = _HorizonResult(
        label="sparse_24h",
        horizon_bars=SPARSE_HORIZON_BARS,
        summary=sparse_summary,
        unresolved=unresolved_by_horizon[SPARSE_HORIZON_BARS],
        trades=tuple(sparse),
    )

    summary = analyze_frequency(
        frequent,
        sparse,
        day_map,
        split_ts=_SPLIT_TS,
        block_seconds=30 * 86_400,
        n_boot=2000,
        seed=0,
    )

    by_symbol: list[_SymbolDiff] = []
    positive = 0
    for symbol in SYMBOLS:
        days = day_map[symbol]
        freq_pnl = np.asarray(daily_pnl(frequent, days, symbol), dtype=np.float64)
        sparse_pnl = np.asarray(daily_pnl(sparse, days, symbol), dtype=np.float64)
        mean_diff = float(np.mean(sparse_pnl - freq_pnl))
        by_symbol.append(
            _SymbolDiff(
                symbol=symbol,
                n_days=len(days),
                mean_frequent=float(np.mean(freq_pnl)),
                mean_sparse=float(np.mean(sparse_pnl)),
                mean_diff=mean_diff,
            )
        )
        if mean_diff > 0.0:
            positive += 1

    ledger = TrialLedger(_TRIALS_PATH)
    spec_hash = trade_frequency_spec_hash()
    fresh = not ledger.has_spec(spec_hash)
    total_m = max(1, ledger.attempts(_FAMILY) + (1 if fresh else 0))
    p_adj = float(
        bh_adjust({"freq": summary.p_value}, m=total_m)["freq"]
    )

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
    # day-level diff win rate
    rows_diffs: list[float] = []
    for symbol in SYMBOLS:
        days = day_map[symbol]
        freq_pnl = daily_pnl(frequent, days, symbol)
        sparse_pnl = daily_pnl(sparse, days, symbol)
        rows_diffs.extend(float(s - f) for s, f in zip(sparse_pnl, freq_pnl, strict=True))
    win_rate = float(np.mean(np.asarray(rows_diffs) > 0.0))

    record = EvidenceRecord(
        hypothesis_id=(
            "R-NOTES-TRADE-FREQUENCY-001:sparse_24h_minus_frequent_30m_daily_pnl"
        ),
        version=_VERSION,
        family=_FAMILY,
        market=Market.USDM,
        tier=tier,
        reason=(
            f"n_symbol_days={summary.n}; mean_diff={summary.mean_diff:+.4%}/day; "
            f"CI=[{summary.ci_low:+.4%},{summary.ci_high:+.4%}]; p_adj={p_adj:.4f}; "
            f"train={summary.train_mean:+.4%}; holdout={summary.holdout_mean:+.4%}; "
            f"pos={positive}/{len(SYMBOLS)}; "
            f"frequent_net={freq_summary.daily_net_mean:+.4%}/day; "
            f"sparse_net={sparse_summary.daily_net_mean:+.4%}/day"
        ),
        spec_hash=spec_hash,
        data_start=_DATA_START,
        data_end=_DATA_END,
        n=summary.n,
        mean=summary.mean_diff,
        median=summary.median_diff,
        win_rate=win_rate,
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
            "frequent": {
                "label": freq_result.label,
                "horizon_bars": freq_result.horizon_bars,
                "unresolved": freq_result.unresolved,
                "summary": asdict(freq_summary),
            },
            "sparse": {
                "label": sparse_result.label,
                "horizon_bars": sparse_result.horizon_bars,
                "unresolved": sparse_result.unresolved,
                "summary": asdict(sparse_summary),
            },
            "by_symbol": [asdict(item) for item in by_symbol],
            "cost_round_trip": COST,
            "spec": trade_frequency_spec(),
        },
    )

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "m": total_m,
        "summary": summary,
        "frequent": freq_result,
        "sparse": sparse_result,
        "by_symbol": by_symbol,
        "record": record,
        "win_rate": win_rate,
        "tier": tier.value,
        "p_adjusted": p_adj,
    }


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _horizon_row(result: _HorizonResult) -> str:
    s = result.summary
    return (
        f"| {result.label} | {result.horizon_bars} | {s.n_trades} | "
        f"{s.trades_per_symbol_day:.2f} | {_pct(s.daily_gross_mean)} | "
        f"{_pct(s.per_trade_gross_mean)} "
        f"[{_pct(s.gross_ci_low)}, {_pct(s.gross_ci_high)}] | "
        f"{_pct(s.per_trade_net_mean)} "
        f"[{_pct(s.net_ci_low)}, {_pct(s.net_ci_high)}] | "
        f"{_pct(s.daily_net_mean)} | {s.active_day_share:.1%} | "
        f"{result.unresolved} |"
    )


def _write(
    result: dict[str, object],
    *,
    output_dir: Path,
    evidence_dir: Path,
) -> EvidenceFile:
    record = result["record"]
    assert isinstance(record, EvidenceRecord)
    summary = result["summary"]
    assert isinstance(summary, FrequencySummary)
    freq = result["frequent"]
    sparse = result["sparse"]
    assert isinstance(freq, _HorizonResult) and isinstance(sparse, _HorizonResult)
    by_symbol = cast(list[_SymbolDiff], result["by_symbol"])
    generated_at = str(result["generated_at"])
    m = int(str(result["m"]))

    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=_DATA_START,
        data_end=_DATA_END,
        config={"m": m, "exploratory": False, "spec": trade_frequency_spec()},
        records=(record,),
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / "notes_trade_frequency.json", evidence)

    payload: dict[str, object] = {
        "generated_at": generated_at,
        "m": m,
        "tier": result["tier"],
        "n_symbol_days": summary.n,
        "mean_diff": summary.mean_diff,
        "median_diff": summary.median_diff,
        "ci_diff": [summary.ci_low, summary.ci_high],
        "p_value": summary.p_value,
        "p_adjusted": result["p_adjusted"],
        "train_mean": summary.train_mean,
        "holdout_mean": summary.holdout_mean,
        "share_days_sparse_better": result["win_rate"],
        "frequent": {
            "horizon_bars": freq.horizon_bars,
            "summary": asdict(freq.summary),
            "unresolved": freq.unresolved,
        },
        "sparse": {
            "horizon_bars": sparse.horizon_bars,
            "summary": asdict(sparse.summary),
            "unresolved": sparse.unresolved,
        },
        "by_symbol": [asdict(item) for item in by_symbol],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "NOTES_TRADE_FREQUENCY.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 交易心得验证：C63 频繁交易、手续费与净收益",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{_DATA_START} → {_DATA_END}",
        "- 同一入场：5m AlphaTrend `is_breakout`、信号根收盘；单仓；每笔 1 单位名义；14bp",
        "- 对比：`frequent_30m`（持有 6 根）vs `sparse_24h`（持有 288 根）",
        f"- 多重检验 M：{m}",
        "",
        "## 两个持有期的结构指标",
        "",
        "| 组 | 持有根数 | 交易数 | 笔/品种日 | 日均毛收益 | 每笔毛均值 [95% CI] | 每笔净均值 [95% CI] | 日均净收益 | 活跃日占比 | 未平仓 |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: |",
        _horizon_row(freq),
        _horizon_row(sparse),
        "",
        "## 主检验：每品种-日净盈亏差（sparse − frequent）",
        "",
        f"- n（symbol-day）：{summary.n}",
        (
            f"- mean(diff) = **{_pct(summary.mean_diff)}/日**，"
            f"95% CI [{_pct(summary.ci_low)}, {_pct(summary.ci_high)}]，"
            f"p={summary.p_value:.4f}，p_adj={result['p_adjusted']}"
        ),
        (
            f"- train / holdout：{_pct(summary.train_mean)} / "
            f"{_pct(summary.holdout_mean)}；"
            f"日级别 sparse 更优占比：{float(cast(float, result['win_rate'])):.1%}"
        ),
        f"- **Tier：{result['tier']}**",
        "",
        "## 分品种（日均净盈亏）",
        "",
        "| 品种 | 日数 | frequent 日均 | sparse 日均 | diff 日均 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for item in by_symbol:
        lines.append(
            f"| {item.symbol} | {item.n_days} | {_pct(item.mean_frequent)} | "
            f"{_pct(item.mean_sparse)} | {_pct(item.mean_diff)} |"
        )
    lines.extend(
        [
            "",
            "## 判读要点",
            "",
            "- 两组**每笔毛均值**（未扣 14bp）若接近 0，说明“价格接近随机、没有可积累的方向信息”；",
            "  亏损主要来自每笔 14bp × 交易笔数。",
            "- 必须同时看两组**绝对日均净收益**：diff > 0 只表示“高频组更亏”，",
            "  不等于稀疏组自身盈利。",
            "",
            "## 结论",
            "",
            f"- `{record.hypothesis_id}` → **{record.tier.value}**：{record.reason}",
        ]
    )
    (output_dir / "NOTES_TRADE_FREQUENCY.md").write_text(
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
                    "frequent_horizon_bars": 6.0,
                    "sparse_horizon_bars": 288.0,
                },
                note="notes trade-frequency preregistered; R-NOTES-TRADE-FREQUENCY-001",
            )
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得 C63 交易频率验证")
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
        f"[{record.hypothesis_id}] n={record.n} mean_diff={record.mean:+.4%} "
        f"tier={record.tier.value} trials+{written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
