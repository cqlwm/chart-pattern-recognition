"""背离证据报告：闸一（方向命中率）→ 屏障模拟 → 统一统计 → Tier 与台账。

读 8 品种现货 1h 缓存，按 `divergence-v1` 触发，隐藏 / 常规两个 spec 各跑一遍，
用同几何对照组做基线，写 `evidence/divergence.json` 与逐笔样本。

口径见 `.memory/30-preregistration-divergence.md`。状态由文件决定，不允许人工填。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.divergence import (
    DEFAULT_DIVERGENCE_SPEC,
    DivergenceEvent,
    DivergenceExclusions,
    DivergenceKind,
    DivergenceRole,
    DivergenceSpec,
    detect_divergences,
    spec_hash,
)
from ..analysis.event import EventRole
from ..analysis.price_zigzag import detect_price_zigzag
from ..core.atr import atr_series
from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Market
from ..core.oscillators import mfi_series
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
)
from ..research.ledger import TrialLedger, TrialRecord
from ..research.stats import DEFAULT_STATS_CONFIG, StatsConfig
from .corpus import market_path
from .rule_stats import RuleStats, classify_rule, summarize_rule
from .setup_registry import bh_adjust

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_EVIDENCE_PATH = Path("evidence/divergence.json")
_LEDGER_PATH = Path("evidence/trials.jsonl")

_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_INTERVAL = "1h"
_MARKET = Market.SPOT
_FAMILY = "divergence"
_HYPOTHESIS_IDS: dict[DivergenceKind, str] = {
    DivergenceKind.HIDDEN: "H-DIVERGENCE-001",
    DivergenceKind.REGULAR: "H-DIVERGENCE-002",
}
_MIN_SAMPLES = 100
_TRAIN_SHARE = 0.7
_MIN_RISK_ATR = 0.5
_REQUIRED_COLUMNS = ("high", "low", "close", "volume")

__all__ = [
    "DivergenceRecord",
    "GateOneResult",
    "LagSummary",
    "evaluate_frame",
    "gate_one",
    "lag_summary",
    "main",
    "record_trials",
    "summarize_kind",
]


@dataclass(frozen=True, slots=True)
class DivergenceRecord:
    """一笔已判定交易；既用于统计，也用于导出逐笔样本。"""

    symbol: str
    interval: str
    role: EventRole
    kind: DivergenceKind
    direction: int
    trigger_index: int
    trigger_time: int
    exit_index: int
    entry: float
    stop: float
    target: float
    risk_atr: float
    cost_r: float
    outcome: BarrierKind
    r_gross: float | None
    r_net: float | None
    bars_held: int
    lag_atr: float
    first_index: int
    second_index: int
    second_price: float


@dataclass(frozen=True, slots=True)
class GateOneResult:
    """闸一：本体与对照的方向命中率对比（不计成本）。"""

    primary_n: int
    control_n: int
    primary_hit: float | None
    control_hit: float | None
    passed: bool


@dataclass(frozen=True, slots=True)
class LagSummary:
    """入场滞后分布（ATR 归一化）。"""

    n: int
    median: float | None
    p5: float | None
    p95: float | None


def evaluate_frame(
    frame: pd.DataFrame,
    *,
    symbol: str,
    interval: str,
    spec: DivergenceSpec = DEFAULT_DIVERGENCE_SPEC,
    kinds: Sequence[DivergenceKind] = (
        DivergenceKind.HIDDEN,
        DivergenceKind.REGULAR,
    ),
) -> tuple[list[DivergenceRecord], DivergenceExclusions]:
    """跑一个数据集：折点 → 振荡器 → 背离事件 → 屏障 → 逐笔记录（含对照）。

    Raises
    ------
    ValueError
        行情缺少必需字段。
    """
    missing = [name for name in _REQUIRED_COLUMNS if name not in frame.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")

    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)
    times = (
        frame["time"].to_numpy(dtype=np.int64)
        if "time" in frame.columns
        else np.arange(len(close), dtype=np.int64)
    )

    atr = atr_series(high, low, close, period=8)
    osc = mfi_series(high, low, close, volume, period=spec.mfi_period)
    swings = detect_price_zigzag(high, low, close, atr)
    scan = detect_divergences(swings, osc, atr, kinds=kinds, spec=spec)

    records: list[DivergenceRecord] = []
    for event in scan.events:
        record = _to_record(
            event,
            symbol=symbol,
            interval=interval,
            times=times,
            close=close,
            high=high,
            low=low,
            spec=spec,
        )
        if record is not None:
            records.append(record)
    return records, scan.exclusions


def _to_record(
    event: DivergenceEvent,
    *,
    symbol: str,
    interval: str,
    times: np.ndarray,
    close: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    spec: DivergenceSpec,
) -> DivergenceRecord | None:
    """把一个背离事件转成逐笔记录；触发根越界时丢弃。"""
    trigger = event.confirm_index
    if trigger < 0 or trigger >= len(close):
        return None

    entry = float(close[trigger])
    atr_value = event.atr
    stop = entry - event.direction * spec.stop_atr * atr_value
    target = entry + event.direction * spec.target_atr * atr_value
    risk = spec.stop_atr * atr_value

    outcome = simulate_barrier_arrays(
        high,
        low,
        close,
        trigger_index=trigger,
        direction=event.direction,
        entry=entry,
        stop=stop,
        target=target,
        spec=_barrier_spec(spec),
    )
    lag_atr = event.direction * (entry - event.second_price) / atr_value
    return DivergenceRecord(
        symbol=symbol,
        interval=interval,
        role=(
            EventRole.PRIMARY
            if event.role is DivergenceRole.PRIMARY
            else EventRole.CONTROL
        ),
        kind=event.kind,
        direction=event.direction,
        trigger_index=trigger,
        trigger_time=int(times[trigger]),
        exit_index=outcome.exit_index,
        entry=entry,
        stop=stop,
        target=target,
        risk_atr=risk / atr_value,
        cost_r=outcome.cost_r,
        outcome=outcome.kind,
        r_gross=outcome.r_gross,
        r_net=outcome.r_net,
        bars_held=outcome.bars_held,
        lag_atr=lag_atr,
        first_index=event.first_index,
        second_index=event.second_index,
        second_price=event.second_price,
    )


def _barrier_spec(spec: DivergenceSpec) -> BarrierSpec:
    return BarrierSpec(
        max_hold_bars=spec.max_hold_bars,
        fee=spec.fee,
        slippage=spec.slippage,
    )


def gate_one(records: Sequence[DivergenceRecord]) -> GateOneResult:
    """闸一：本体方向命中率必须**严格高于**对照，否则否决。

    只看 `r_net` 的符号，不计成本量级；这是最便宜的否证。
    """
    primary = [item.r_net for item in records if item.role is EventRole.PRIMARY]
    control = [item.r_net for item in records if item.role is EventRole.CONTROL]
    primary_resolved = [value for value in primary if value is not None]
    control_resolved = [value for value in control if value is not None]

    primary_hit = (
        float(np.mean([value > 0.0 for value in primary_resolved]))
        if primary_resolved
        else None
    )
    control_hit = (
        float(np.mean([value > 0.0 for value in control_resolved]))
        if control_resolved
        else None
    )
    passed = (
        primary_hit is not None
        and control_hit is not None
        and primary_hit > control_hit
    )
    return GateOneResult(
        primary_n=len(primary_resolved),
        control_n=len(control_resolved),
        primary_hit=primary_hit,
        control_hit=control_hit,
        passed=passed,
    )


def lag_summary(records: Sequence[DivergenceRecord]) -> LagSummary:
    """入场滞后分布；空输入返回全 None。"""
    values = np.asarray(
        [item.lag_atr for item in records if np.isfinite(item.lag_atr)],
        dtype=np.float64,
    )
    if values.size == 0:
        return LagSummary(n=0, median=None, p5=None, p95=None)
    return LagSummary(
        n=int(values.size),
        median=float(np.median(values)),
        p5=float(np.percentile(values, 5)),
        p95=float(np.percentile(values, 95)),
    )


def summarize_kind(
    records: Sequence[DivergenceRecord],
    *,
    intervals: Sequence[str],
    train_share: float,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> RuleStats:
    """按统一口径聚合一个 spec 的本体与对照。"""
    return summarize_rule(
        records,
        intervals=intervals,
        train_share=train_share,
        stats_config=stats_config,
    )


def build_evidence(
    records: dict[DivergenceKind, list[DivergenceRecord]],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    spec: DivergenceSpec = DEFAULT_DIVERGENCE_SPEC,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
    m: int | None = None,
) -> EvidenceFile:
    """把两个 spec 的逐笔记录聚合成统一证据文件。"""
    stats: dict[DivergenceKind, RuleStats] = {}
    gates: dict[DivergenceKind, GateOneResult] = {}
    lags: dict[DivergenceKind, LagSummary] = {}
    pvalues: dict[DivergenceKind, float] = {}

    for kind in DivergenceKind:
        batch = records.get(kind, [])
        kind_stats = summarize_kind(
            batch, intervals=(_INTERVAL,), train_share=_TRAIN_SHARE
        )
        stats[kind] = kind_stats
        gates[kind] = gate_one(batch)
        lags[kind] = lag_summary(
            [item for item in batch if item.role is EventRole.PRIMARY]
        )
        if kind_stats.p_value is not None:
            pvalues[kind] = kind_stats.p_value

    total_m = max(len(DivergenceKind), m if m is not None else len(DivergenceKind))
    adjusted = bh_adjust(pvalues, m=total_m) if pvalues else {}

    rows: list[EvidenceRecord] = []
    for kind in DivergenceKind:
        kind_stats = stats[kind]
        gate = gates[kind]
        tier, reason = classify_rule(
            kind_stats,
            adjusted.get(kind),
            min_samples=_MIN_SAMPLES,
            min_risk_atr=_MIN_RISK_ATR,
        )
        if not gate.passed:
            tier = _downgrade(tier)
            reason = f"闸一未过（本体 {gate.primary_hit} vs 对照 {gate.control_hit}）；{reason}"
        rows.append(
            EvidenceRecord(
                hypothesis_id=_HYPOTHESIS_IDS[kind],
                version=spec.version,
                family=_FAMILY,
                market=_MARKET,
                tier=tier,
                reason=reason,
                spec_hash=spec_hash(spec),
                data_start=data_start,
                data_end=data_end,
                n=kind_stats.distribution.n,
                mean=kind_stats.distribution.mean,
                median=kind_stats.distribution.median,
                win_rate=kind_stats.distribution.win_rate,
                ci_low=kind_stats.distribution.ci_low,
                ci_high=kind_stats.distribution.ci_high,
                baseline_n=(
                    None if kind_stats.baseline is None else kind_stats.baseline.n
                ),
                baseline_mean=(
                    None if kind_stats.baseline is None else kind_stats.baseline.mean
                ),
                lift=kind_stats.lift,
                p_value=kind_stats.p_value,
                p_adjusted=adjusted.get(kind),
                train_mean=kind_stats.train_mean,
                holdout_mean=kind_stats.holdout_mean,
                positive_symbols=kind_stats.positive_symbols,
                total_symbols=kind_stats.total_symbols,
                timeframe_consistent=kind_stats.timeframe_consistent,
                extras={
                    "kind": kind.value,
                    "gate_one_passed": gate.passed,
                    "gate_one_primary_hit": gate.primary_hit,
                    "gate_one_control_hit": gate.control_hit,
                    "gate_one_primary_n": gate.primary_n,
                    "gate_one_control_n": gate.control_n,
                    "lag_median_atr": lags[kind].median,
                    "lag_p5_atr": lags[kind].p5,
                    "lag_p95_atr": lags[kind].p95,
                    "median_risk_atr": kind_stats.median_risk_atr,
                    "mean_cost_r": kind_stats.mean_cost_r,
                    "overlap_share": kind_stats.overlap_share,
                    "by_symbol": list(kind_stats.by_symbol),
                    "paper_only": True,
                },
            )
        )

    return EvidenceFile(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        config={
            "spec": _spec_dict(spec),
            "stats": _stats_dict(stats_config),
            "m": total_m,
            "exploratory": False,
        },
        records=tuple(rows),
    )


def _downgrade(tier: EvidenceTier) -> EvidenceTier:
    """闸一未过时，A/B 直接降为 REJECTED；其余档位保持原判。"""
    if tier in (EvidenceTier.A, EvidenceTier.B):
        return EvidenceTier.REJECTED
    return tier


def record_trials(evidence: EvidenceFile, ledger_path: Path = _LEDGER_PATH) -> int:
    """把本批证据写入台账；同一 spec 重跑不追加。"""
    ledger = TrialLedger(ledger_path)
    fresh = [item for item in evidence.records if not ledger.has_spec(item.spec_hash)]
    if not fresh:
        return 0
    for record in fresh:
        ledger.guard_new_attempt(record.spec_hash, record.family)
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=_params(DEFAULT_DIVERGENCE_SPEC),
                note=record.hypothesis_id,
            )
            for record in fresh
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    """读缓存行情，生成 `evidence/divergence.json` 并写入台账。"""
    parser = argparse.ArgumentParser(description="背离证据报告")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--symbols", default=",".join(_SYMBOLS))
    parser.add_argument("--no-ledger", action="store_true", help="只诊断，不写台账")
    args = parser.parse_args(argv)

    symbols = [
        item.strip() for item in str(args.symbols).split(",") if item.strip()
    ]
    records: dict[DivergenceKind, list[DivergenceRecord]] = {
        kind: [] for kind in DivergenceKind
    }
    starts: list[int] = []
    ends: list[int] = []

    for symbol in symbols:
        frame = _load_frame(args.data_dir, symbol)
        if frame is None:
            print(f"跳过 {symbol} {_INTERVAL}：缺少缓存")
            continue
        batch, _ = evaluate_frame(frame, symbol=symbol, interval=_INTERVAL)
        for item in batch:
            records[item.kind].append(item)
        starts.append(int(frame["time"].min()))
        ends.append(int(frame["time"].max()))

    if not any(records.values()):
        print("没有背离事件，未写入证据")
        return 0

    _print_gates(records)

    ledger = TrialLedger(_LEDGER_PATH)
    new_attempts = (
        0
        if args.no_ledger
        else len(
            {
                spec_hash(DEFAULT_DIVERGENCE_SPEC)
                for _ in DivergenceKind
                if not ledger.has_spec(spec_hash(DEFAULT_DIVERGENCE_SPEC))
            }
        )
    )
    total_m = max(len(DivergenceKind), ledger.attempts(_FAMILY) + new_attempts)

    evidence = build_evidence(
        records,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(min(starts)),
        data_end=_iso(max(ends)),
        m=total_m,
    )
    save_evidence(_EVIDENCE_PATH, evidence)
    if not args.no_ledger:
        written = record_trials(evidence, _LEDGER_PATH)
        print(f"台账新增 {written} 行")
    _print_evidence(evidence)
    return 0


def _print_gates(records: dict[DivergenceKind, list[DivergenceRecord]]) -> None:
    """先打印闸一与滞后分布——最便宜的否证量。"""
    for kind in DivergenceKind:
        batch = records[kind]
        gate = gate_one(batch)
        lag = lag_summary(
            [item for item in batch if item.role is EventRole.PRIMARY]
        )
        print(
            f"[{kind.value}] 闸一：本体 {gate.primary_n} 笔命中 "
            f"{_pct(gate.primary_hit)} vs 对照 {gate.control_n} 笔命中 "
            f"{_pct(gate.control_hit)} → {'通过' if gate.passed else '否决'}"
        )
        print(
            f"[{kind.value}] 入场滞后：n={lag.n} 中位 "
            f"{_num(lag.median)} ATR（p5 {_num(lag.p5)} / p95 {_num(lag.p95)}）"
        )


def _print_evidence(evidence: EvidenceFile) -> None:
    print(f"m={evidence.config['m']}")
    for record in evidence.records:
        print(
            f"{record.hypothesis_id} · n={record.n} base={record.baseline_n} "
            f"lift={_num(record.lift)} mean={record.mean:+.3f}R "
            f"CI [{record.ci_low:+.3f}, {record.ci_high:+.3f}]"
        )
        print(f"  tier={record.tier.value} · {record.reason}")
    print(f"written: {_EVIDENCE_PATH}")


def _load_frame(data_dir: Path, symbol: str) -> pd.DataFrame | None:
    path = market_path(symbol, _INTERVAL, _MARKET, data_dir=data_dir)
    if not path.exists():
        return None
    return pd.read_parquet(path).reset_index(drop=True)


def _spec_dict(spec: DivergenceSpec) -> dict[str, object]:
    return {
        "version": spec.version,
        "pivot_source": "price_zigzag",
        "zigzag_k": spec.zigzag_k,
        "oscillator": "ta.MFI",
        "mfi_period": spec.mfi_period,
        "epsilon_atr": spec.epsilon_atr,
        "stop_atr": spec.stop_atr,
        "target_atr": spec.target_atr,
        "max_hold_bars": spec.max_hold_bars,
        "fee": spec.fee,
        "slippage": spec.slippage,
    }


def _params(spec: DivergenceSpec) -> dict[str, float]:
    return {
        "zigzag_k": spec.zigzag_k,
        "mfi_period": float(spec.mfi_period),
        "epsilon_atr": spec.epsilon_atr,
        "stop_atr": spec.stop_atr,
        "target_atr": spec.target_atr,
        "max_hold_bars": float(spec.max_hold_bars),
        "fee": spec.fee,
        "slippage": spec.slippage,
    }


def _stats_dict(config: StatsConfig) -> dict[str, object]:
    return {
        "block_size": config.block_size,
        "n_boot": config.n_boot,
        "n_perm": config.n_perm,
        "seed": config.seed,
        "min_samples": config.min_samples,
    }


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


def _num(value: float | None) -> str:
    return "null" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "null" if value is None else f"{value:.1%}"


if __name__ == "__main__":
    raise SystemExit(main())
