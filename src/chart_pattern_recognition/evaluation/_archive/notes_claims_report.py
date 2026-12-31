"""交易心得主张验证报告：日线偏向与伦敦-纽约交集时段。

只读 `.data/klines/usdm/*.parquet`，写：

- `.data/trade-review/NOTES_DAILY_BIAS.md/.json`
- `.data/trade-review/NOTES_SESSION.md/.json`
- `evidence/notes_daily_bias.json`、`evidence/notes_session.json`
- 追加 `evidence/trials.jsonl`

口径见 `.memory/62-preregistration-notes-daily-bias.md` 与
`.memory/63-preregistration-notes-session-overlap.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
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
from ..notes_claims import (
    COST,
    DAILY_ARMS,
    SESSION_ARMS,
    SYMBOLS,
    DailyObs,
    DailySummary,
    PriceBar,
    SessionObs,
    SessionSummary,
    SessionWindow,
    analyze_daily,
    analyze_session,
    basket_series,
    daily_bodies,
    daily_series,
    daily_spec,
    daily_spec_hash,
    price_map,
    session_series,
    session_spec,
    session_spec_hash,
    session_windows,
    tier_for,
    volatility_ratios,
)
from ..setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_DIR = Path("evidence")
_TRIALS_PATH = _EVIDENCE_DIR / "trials.jsonl"
_FAMILY_BUDGET = 20

_DAILY_FAMILY = "notes-daily-bias"
_SESSION_FAMILY = "notes-session"
_DAILY_VERSION = "notes-daily-bias-v1"
_SESSION_VERSION = "notes-session-v1"

_DAILY_DATA_START = "2024-01-01T00:00:00+00:00"
_DAILY_DATA_END = "2026-12-18T00:00:00+00:00"
_SESSION_DATA_START = "2025-02-01T00:00:00+00:00"
_SESSION_DATA_END = "2026-12-19T00:00:00+00:00"

_DAILY_TRADE_START = int(datetime(2024, 1, 2, 0, 0, tzinfo=UTC).timestamp())
_DAILY_TRADE_END = int(datetime(2026, 12, 18, 0, 0, tzinfo=UTC).timestamp())
_SESSION_START = date(2025, 2, 1)
_SESSION_END = date(2026, 12, 18)


@dataclass(frozen=True, slots=True)
class StudyResult:
    study: str
    m: int
    arms: tuple[dict[str, object], ...]
    records: tuple[EvidenceRecord, ...]
    volatility_ratio: dict[str, object] | None = None


# ------------------------------------------------------------------ IO


def _load_klines(
    data_dir: Path,
    symbol: str,
    interval: str,
    start_ts: int | None = None,
    end_ts: int | None = None,
) -> pd.DataFrame:
    path = data_dir / "klines" / "usdm" / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path)
    frame = frame.sort_values("time").reset_index(drop=True)
    if start_ts is not None:
        frame = frame[frame["time"] >= start_ts]
    if end_ts is not None:
        frame = frame[frame["time"] < end_ts]
    return frame.reset_index(drop=True)


def _load_daily_frames(data_dir: Path) -> dict[str, pd.DataFrame]:
    return {
        symbol: _load_klines(
            data_dir,
            symbol,
            "1d",
            start_ts=_DAILY_TRADE_START - 86_400,
            end_ts=_DAILY_TRADE_END,
        )
        for symbol in SYMBOLS
    }


def _load_session_inputs(
    data_dir: Path,
) -> tuple[dict[str, dict[int, PriceBar]], dict[str, dict[int, int]]]:
    bars: dict[str, dict[int, PriceBar]] = {}
    bodies: dict[str, dict[int, int]] = {}
    start_ts = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
    end_ts = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
    for symbol in SYMBOLS:
        frame5 = _load_klines(data_dir, symbol, "5m", start_ts=start_ts, end_ts=end_ts)
        bars[symbol] = price_map(frame5)
        frame1d = _load_klines(
            data_dir,
            symbol,
            "1d",
            start_ts=start_ts - 2 * 86_400,
            end_ts=end_ts,
        )
        bodies[symbol] = daily_bodies(frame1d)
    return bars, bodies


# ------------------------------------------------------------------ 统计辅助


def _leg_stats(obs: Sequence[DailyObs]) -> dict[str, object]:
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


def _session_leg_stats(obs: Sequence[SessionObs]) -> dict[str, object]:
    if not obs:
        return {"n": 0, "mean_net": None, "win_rate": None, "lift": None}
    treats = np.asarray([item.treat_net for item in obs], dtype=np.float64)
    lifts = np.asarray([item.diff for item in obs], dtype=np.float64)
    return {
        "n": len(obs),
        "mean_net": float(np.mean(treats)),
        "win_rate": float(np.mean(treats > 0.0)),
        "lift": float(np.mean(lifts)),
    }


def _positive_legs(legs: Mapping[str, dict[str, object]]) -> int:
    count = 0
    for stats in legs.values():
        value = stats.get("mean_net")
        if isinstance(value, (int, float)) and float(value) > 0.0:
            count += 1
    return count


def _m_for_family(
    ledger: TrialLedger, family: str, spec_hashes: Sequence[str]
) -> tuple[int, list[str]]:
    fresh = [h for h in spec_hashes if not ledger.has_spec(h)]
    total = max(len(spec_hashes), ledger.attempts(family) + len(fresh))
    return total, fresh


def _append_trials(
    evidence: EvidenceFile,
    family: str,
    params: Mapping[str, float],
    note: str,
    trials_path: Path = _TRIALS_PATH,
) -> int:
    ledger = TrialLedger(trials_path)
    fresh: list[EvidenceRecord] = []
    for record in evidence.records:
        if ledger.has_spec(record.spec_hash):
            continue
        ledger.guard_new_attempt(record.spec_hash, family, budget=_FAMILY_BUDGET)
        fresh.append(record)
    if not fresh:
        return 0
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=params,
                note=note,
            )
            for record in fresh
        ]
    )


def _reason(record: EvidenceRecord) -> str:
    p_adj = record.p_adjusted if record.p_adjusted is not None else float("nan")
    lift = record.lift if record.lift is not None else float("nan")
    train = record.train_mean if record.train_mean is not None else float("nan")
    holdout = record.holdout_mean if record.holdout_mean is not None else float("nan")
    return (
        f"n={record.n}; net={record.mean:+.4%}; "
        f"CI=[{record.ci_low:+.4%},{record.ci_high:+.4%}]; "
        f"lift={lift:+.4%}; p_adj={p_adj:.4f}; "
        f"train={train:+.4%}; holdout={holdout:+.4%}; "
        f"pos={record.positive_symbols}/{record.total_symbols}"
    )


# ------------------------------------------------------------------ 日线研究报告


@dataclass(frozen=True, slots=True)
class _DailyArm:
    arm: str
    spec_hash: str
    summary: DailySummary
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int


def build_daily_report(data_dir: Path = _DATA_DIR) -> StudyResult:
    frames = _load_daily_frames(data_dir)
    preliminary: list[_DailyArm] = []
    pvalues: dict[str, float] = {}

    for arm in DAILY_ARMS:
        series = daily_series(frames, arm)
        if arm == "vote4_basket":
            primary: dict[str, list[DailyObs]] = {"BASKET": series["BASKET"]}
        else:
            primary = {symbol: series[symbol] for symbol in SYMBOLS}
        summary = analyze_daily(primary)
        legs: dict[str, dict[str, object]] = {
            symbol: _leg_stats(series[symbol]) for symbol in SYMBOLS
        }
        pvalues[arm] = summary.p_value
        preliminary.append(
            _DailyArm(
                arm=arm,
                spec_hash=daily_spec_hash(arm),
                summary=summary,
                by_symbol=legs,
                positive_symbols=_positive_legs(legs),
            )
        )

    ledger = TrialLedger(_TRIALS_PATH)
    total_m, _ = _m_for_family(
        ledger, _DAILY_FAMILY, [item.spec_hash for item in preliminary]
    )
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    arms_json: list[dict[str, object]] = []
    for item in preliminary:
        p_adj = float(adjusted[item.arm])
        summary_obj = item.summary
        tier = tier_for(
            n=summary_obj.n,
            mean_net=summary_obj.mean_net,
            ci_low=summary_obj.ci_low,
            lift=summary_obj.lift,
            p_adj=p_adj,
            train_mean=summary_obj.train_mean,
            holdout_mean=summary_obj.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
        )
        extras: dict[str, object] = {
            "gross_mean": summary_obj.gross_mean,
            "baseline_gross": summary_obj.baseline_gross,
            "by_symbol": item.by_symbol,
            "cost_round_trip": COST,
            "spec": daily_spec(item.arm),
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-DAILY-BIAS-001:{item.arm}",
            version=_DAILY_VERSION,
            family=_DAILY_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason="",
            spec_hash=item.spec_hash,
            data_start=_DAILY_DATA_START,
            data_end=_DAILY_DATA_END,
            n=summary_obj.n,
            mean=summary_obj.mean_net,
            median=summary_obj.median_net,
            win_rate=summary_obj.win_rate,
            ci_low=summary_obj.ci_low,
            ci_high=summary_obj.ci_high,
            baseline_n=summary_obj.n,
            baseline_mean=summary_obj.baseline_gross - COST,
            lift=summary_obj.lift,
            p_value=summary_obj.p_value,
            p_adjusted=p_adj,
            direction_hit=summary_obj.direction_hit,
            train_mean=summary_obj.train_mean,
            holdout_mean=summary_obj.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras=extras,
        )
        record = replace(record, reason=_reason(record))
        records.append(record)
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": record.spec_hash,
                "tier": tier.value,
                "summary": asdict(summary_obj),
                "by_symbol": item.by_symbol,
                "positive_symbols": item.positive_symbols,
                "p_adjusted": p_adj,
            }
        )

    return StudyResult(
        study="daily_bias",
        m=total_m,
        arms=tuple(arms_json),
        records=tuple(records),
    )


# ------------------------------------------------------------------ 时段研究报告


@dataclass(frozen=True, slots=True)
class _SessionArm:
    arm: str
    spec_hash: str
    summary: SessionSummary
    by_symbol: dict[str, dict[str, object]]
    positive_symbols: int


def _volatility_summary(
    bars: Mapping[str, Mapping[int, PriceBar]],
    windows: Sequence[SessionWindow],
) -> dict[str, object]:
    vol_all: list[tuple[float, float]] = []
    vol_by_symbol: dict[str, object] = {}
    for symbol in SYMBOLS:
        ratios = volatility_ratios(bars[symbol], windows)
        vol_all.extend(ratios)
        if ratios:
            arr = np.asarray(ratios, dtype=np.float64)
            vol_by_symbol[symbol] = {
                "n": len(ratios),
                "median_range_ratio": float(np.median(arr[:, 0])),
                "median_abs_ratio": float(np.median(arr[:, 1])),
                "share_gt_one": float(np.mean(arr[:, 0] > 1.0)),
            }
        else:
            vol_by_symbol[symbol] = {"n": 0}

    summary: dict[str, object] = {"by_symbol": vol_by_symbol}
    if vol_all:
        arr = np.asarray(vol_all, dtype=np.float64)
        summary.update(
            {
                "n": int(arr.shape[0]),
                "median_range_ratio": float(np.median(arr[:, 0])),
                "iqr_range_ratio": [
                    float(np.percentile(arr[:, 0], 25)),
                    float(np.percentile(arr[:, 0], 75)),
                ],
                "median_abs_ratio": float(np.median(arr[:, 1])),
                "share_gt_one": float(np.mean(arr[:, 0] > 1.0)),
            }
        )
    return summary


def build_session_report(data_dir: Path = _DATA_DIR) -> StudyResult:
    bars, bodies = _load_session_inputs(data_dir)
    windows = session_windows(_SESSION_START, _SESSION_END)
    vol_summary = _volatility_summary(bars, windows)
    preliminary: list[_SessionArm] = []
    pvalues: dict[str, float] = {}

    for arm in SESSION_ARMS:
        legs = session_series(bars, bodies, windows, arm)
        basket = basket_series(legs)
        summary = analyze_session(basket)
        leg_stats: dict[str, dict[str, object]] = {
            symbol: _session_leg_stats(legs[symbol]) for symbol in SYMBOLS
        }
        pvalues[arm] = summary.p_value
        preliminary.append(
            _SessionArm(
                arm=arm,
                spec_hash=session_spec_hash(arm),
                summary=summary,
                by_symbol=leg_stats,
                positive_symbols=_positive_legs(leg_stats),
            )
        )

    ledger = TrialLedger(_TRIALS_PATH)
    total_m, _ = _m_for_family(
        ledger, _SESSION_FAMILY, [item.spec_hash for item in preliminary]
    )
    adjusted = bh_adjust(pvalues, m=total_m)

    records: list[EvidenceRecord] = []
    arms_json: list[dict[str, object]] = []
    for item in preliminary:
        p_adj = float(adjusted[item.arm])
        summary_obj = item.summary
        tier = tier_for(
            n=summary_obj.n,
            mean_net=summary_obj.mean_net,
            ci_low=summary_obj.ci_low,
            lift=summary_obj.mean_diff,
            p_adj=p_adj,
            train_mean=summary_obj.train_mean,
            holdout_mean=summary_obj.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            diff_ci_low=summary_obj.ci_low_diff,
        )
        extras: dict[str, object] = {
            "ci_low_diff": summary_obj.ci_low_diff,
            "ci_high_diff": summary_obj.ci_high_diff,
            "mean_control": summary_obj.mean_control,
            "by_symbol": item.by_symbol,
            "cost_round_trip": COST,
            "spec": session_spec(item.arm),
        }
        record = EvidenceRecord(
            hypothesis_id=f"R-NOTES-SESSION-001:{item.arm}",
            version=_SESSION_VERSION,
            family=_SESSION_FAMILY,
            market=Market.USDM,
            tier=tier,
            reason="",
            spec_hash=item.spec_hash,
            data_start=_SESSION_DATA_START,
            data_end=_SESSION_DATA_END,
            n=summary_obj.n,
            mean=summary_obj.mean_net,
            median=summary_obj.median_net,
            win_rate=summary_obj.win_rate,
            ci_low=summary_obj.ci_low,
            ci_high=summary_obj.ci_high,
            baseline_n=summary_obj.n,
            baseline_mean=summary_obj.mean_control,
            lift=summary_obj.mean_diff,
            p_value=summary_obj.p_value,
            p_adjusted=p_adj,
            direction_hit=None,
            train_mean=summary_obj.train_mean,
            holdout_mean=summary_obj.holdout_mean,
            positive_symbols=item.positive_symbols,
            total_symbols=len(SYMBOLS),
            timeframe_consistent=None,
            extras=extras,
        )
        record = replace(record, reason=_reason(record))
        records.append(record)
        arms_json.append(
            {
                "arm": item.arm,
                "spec_hash": record.spec_hash,
                "tier": tier.value,
                "summary": asdict(summary_obj),
                "by_symbol": item.by_symbol,
                "positive_symbols": item.positive_symbols,
                "p_adjusted": p_adj,
            }
        )

    return StudyResult(
        study="session",
        m=total_m,
        arms=tuple(arms_json),
        records=tuple(records),
        volatility_ratio=vol_summary,
    )


# ------------------------------------------------------------------ 落盘


def _study_window(study: str) -> tuple[str, str]:
    if study == "daily_bias":
        return _DAILY_DATA_START, _DAILY_DATA_END
    return _SESSION_DATA_START, _SESSION_DATA_END


def _write_study(
    result: StudyResult,
    *,
    evidence_name: str,
    output_stem: str,
    output_dir: Path,
    evidence_dir: Path,
    generated_at: str,
) -> EvidenceFile:
    data_start, data_end = _study_window(result.study)
    config: dict[str, object] = {"m": result.m, "exploratory": False}
    if result.volatility_ratio is not None:
        config["volatility_ratio"] = result.volatility_ratio
    evidence = EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config=config,
        records=result.records,
        schema_version=SCHEMA_VERSION,
    )
    save_evidence(evidence_dir / evidence_name, evidence)

    payload: dict[str, object] = {
        "generated_at": generated_at,
        "data_start": data_start,
        "data_end": data_end,
        "m": result.m,
        "arms": list(result.arms),
    }
    if result.volatility_ratio is not None:
        payload["volatility_ratio"] = result.volatility_ratio
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{output_stem}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / f"{output_stem}.md").write_text(
        "\n".join(_render_markdown(result, generated_at)) + "\n",
        encoding="utf-8",
    )
    return evidence


def _pct(value: float) -> str:
    return f"{value:+.4%}"


def _pct_opt(value: float | None) -> str:
    return "—" if value is None else _pct(value)


def _render_markdown(result: StudyResult, generated_at: str) -> list[str]:
    title = "每日偏向延续" if result.study == "daily_bias" else "伦敦-纽约交集时段"
    data_start, data_end = _study_window(result.study)
    lines: list[str] = [
        f"# 交易心得验证：{title}",
        "",
        f"- 生成时间：{generated_at}",
        f"- 数据窗口：{data_start} → {data_end}",
        f"- 多重检验 M：{result.m}",
        "",
        "| 臂 | n | 净均值 | 胜率 | 95% CI | 基线均值 | lift | p | p_adj | train / holdout | 正品种 | Tier |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for record in result.records:
        arm = record.hypothesis_id.split(":")[-1]
        p_value = record.p_value if record.p_value is not None else float("nan")
        p_adj = record.p_adjusted if record.p_adjusted is not None else float("nan")
        lines.append(
            f"| {arm} | {record.n} | {_pct(record.mean)} | "
            f"{record.win_rate:.1%} | [{_pct(record.ci_low)}, {_pct(record.ci_high)}] | "
            f"{_pct_opt(record.baseline_mean)} | {_pct_opt(record.lift)} | "
            f"{p_value:.4f} | {p_adj:.4f} | "
            f"{_pct_opt(record.train_mean)} / {_pct_opt(record.holdout_mean)} | "
            f"{record.positive_symbols}/{record.total_symbols} | {record.tier.value} |"
        )
    lines.extend(["", "## 分品种", ""])
    for record in result.records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.extend(
            [
                f"### {arm}",
                "",
                "| 品种 | n | 净均值 | 胜率 | lift |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        by_symbol = record.extras.get("by_symbol")
        if isinstance(by_symbol, dict):
            legs = cast(dict[str, object], by_symbol)
            for symbol in SYMBOLS:
                leg = legs.get(symbol)
                if not isinstance(leg, dict):
                    continue
                leg_map = cast(dict[str, object], leg)
                leg_mean = leg_map.get("mean_net")
                leg_win = leg_map.get("win_rate")
                leg_lift = leg_map.get("lift")
                mean_txt = (
                    _pct(float(leg_mean))
                    if isinstance(leg_mean, (int, float))
                    else "—"
                )
                win_txt = (
                    f"{float(leg_win):.1%}"
                    if isinstance(leg_win, (int, float))
                    else "—"
                )
                lift_txt = (
                    _pct(float(leg_lift))
                    if isinstance(leg_lift, (int, float))
                    else "—"
                )
                lines.append(
                    f"| {symbol} | {leg_map.get('n')} | {mean_txt} | "
                    f"{win_txt} | {lift_txt} |"
                )
        lines.append("")
    if result.volatility_ratio is not None:
        vol = result.volatility_ratio
        lines.extend(
            [
                "## 波动率比（交集 / 同日非交集，描述性）",
                "",
                f"- 可用品种-日：{vol.get('n')}",
                f"- 振幅比中位数：{vol.get('median_range_ratio')}",
                f"- 振幅比 IQR：{vol.get('iqr_range_ratio')}",
                f"- 绝对收益比中位数：{vol.get('median_abs_ratio')}",
                f"- 振幅比 > 1 的占比：{vol.get('share_gt_one')}",
                "",
            ]
        )
    lines.extend(["## 结论", ""])
    for record in result.records:
        arm = record.hypothesis_id.split(":")[-1]
        lines.append(f"- `{arm}` → **{record.tier.value}**：{record.reason}")
    return lines


# ------------------------------------------------------------------ CLI


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交易心得主张验证报告")
    parser.add_argument(
        "--study",
        choices=("daily_bias", "session", "all"),
        default="all",
    )
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=_EVIDENCE_DIR)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    generated_at = datetime.now(UTC).isoformat()
    studies = ("daily_bias", "session") if args.study == "all" else (args.study,)
    for study in studies:
        if study == "daily_bias":
            result = build_daily_report(args.data_dir)
            name, stem = "notes_daily_bias.json", "NOTES_DAILY_BIAS"
            family = _DAILY_FAMILY
            params: dict[str, float] = {
                "cost_round_trip": COST,
                "block_days": 30.0,
                "n_boot": 2000.0,
                "n_perm": 2000.0,
                "min_samples": 30.0,
            }
        else:
            result = build_session_report(args.data_dir)
            name, stem = "notes_session.json", "NOTES_SESSION"
            family = _SESSION_FAMILY
            params = {
                "cost_round_trip": COST,
                "block_days": 7.0,
                "n_boot": 2000.0,
                "min_samples": 30.0,
            }
        evidence = _write_study(
            result,
            evidence_name=name,
            output_stem=stem,
            output_dir=args.output_dir,
            evidence_dir=args.evidence_dir,
            generated_at=generated_at,
        )
        written = 0
        if not args.no_ledger:
            written = _append_trials(
                evidence,
                family,
                params=params,
                note=f"{family} preregistered; R-NOTES-001",
            )
        for record in evidence.records:
            print(
                f"[{record.hypothesis_id}] n={record.n} "
                f"mean={_pct(record.mean)} tier={record.tier.value}"
            )
        print(f"{study}: written {name}, trials +{written}, output {stem}.md/.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
