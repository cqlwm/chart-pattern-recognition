"""研究面只读 API：证据看板、试验台账与预算。

只读 `evidence/*.json` 与 `evidence/trials.jsonl`，不做统计、不写文件。
计算与判定全部在 `evaluation/`，本模块只负责把落盘事实整理成前端可消费的形状。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from ..evaluation.evidence import EvidenceRecord, load_evidence
from ..evaluation.ledger import (
    DEFAULT_FAMILY_BUDGET,
    TrialLedger,
    TrialRecord,
)
from ..evaluation.playbook import describe, doc_to_dict
from ..evaluation.samples import SampleRecord, load_samples, sample_path
from ..strategy.contracts import Strategy
from ..strategy.status import derive_status
from ..zigzag import ZigzagPivot, zigzag_indicator

if TYPE_CHECKING:
    from pandas import DataFrame

_EVIDENCE_DIR = Path("evidence")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_NON_EVIDENCE_FILES = frozenset({"range_ablation.json"})


@dataclass(frozen=True, slots=True)
class ResearchSnapshot:
    """一次读取得到的全部研究事实。"""

    records: tuple[EvidenceRecord, ...]
    trials: tuple[TrialRecord, ...]

    @property
    def as_of(self) -> str:
        """最新一次评估的生成时间；没有台账时退回数据窗口右端。"""
        return max(
            (trial.recorded_at for trial in self.trials),
            default=self.data_end,
        )

    @property
    def data_end(self) -> str:
        """数据窗口右端；没有证据时为空串。"""
        return max((record.data_end for record in self.records), default="")

    @property
    def attempts(self) -> int:
        """全局 M：distinct spec_hash。"""
        return len({trial.spec_hash for trial in self.trials})

    def attempts_for(self, family: str) -> int:
        return len(
            {trial.spec_hash for trial in self.trials if trial.family == family}
        )

    def families(self) -> tuple[str, ...]:
        return tuple(sorted({record.family for record in self.records} | {
            trial.family for trial in self.trials
        }))


def strategy_desk(
    snapshot: ResearchSnapshot,
    strategies: Sequence[Strategy],
) -> list[dict[str, object]]:
    """每个策略一行的研究台数据；状态由证据与台账推导。"""
    rows: list[dict[str, object]] = []
    for strategy in strategies:
        status = derive_status(strategy, records=snapshot.records, trials=snapshot.trials)
        evidence = status.evidence
        rows.append(
            {
                "id": strategy.id,
                "hypothesis_id": strategy.hypothesis_id,
                "name": strategy.name,
                "description": strategy.description,
                "version": strategy.version,
                "family": strategy.family,
                "lifecycle": strategy.lifecycle.value,
                "intervals": list(strategy.intervals),
                "requires_htf": strategy.requires_htf,
                "params": [
                    {
                        "name": spec.name,
                        "label": spec.label,
                        "kind": spec.kind,
                        "default": spec.default,
                        "min": spec.min,
                        "max": spec.max,
                        "step": spec.step,
                    }
                    for spec in strategy.params
                ],
                "status": status.status.value,
                "status_reason": status.reason,
                "tier": evidence.tier.value if evidence is not None else None,
                "tier_reason": evidence.reason if evidence is not None else None,
                "n": evidence.n if evidence is not None else (status.holdout.n if status.holdout else None),
                "mean": (
                    evidence.mean
                    if evidence is not None
                    else (status.holdout.mean if status.holdout else None)
                ),
                "win_rate": evidence.win_rate if evidence is not None else None,
                "ci_low": evidence.ci_low if evidence is not None else None,
                "ci_high": evidence.ci_high if evidence is not None else None,
                "spec_hash": evidence.spec_hash if evidence is not None else None,
                "data_start": evidence.data_start if evidence is not None else None,
                "data_end": evidence.data_end if evidence is not None else None,
                "attempts": status.attempts,
                "last_trial_at": status.last_trial_at,
            }
        )
    return rows


def load_snapshot(
    evidence_dir: Path | None = None,
    ledger_path: Path | None = None,
) -> ResearchSnapshot:
    """读取证据与台账；缺文件时返回空快照，坏文件直接报错。"""
    records = load_records(evidence_dir if evidence_dir is not None else _EVIDENCE_DIR)
    ledger = TrialLedger(ledger_path if ledger_path is not None else _LEDGER_PATH)
    return ResearchSnapshot(records=records, trials=ledger.records)


def load_records(evidence_dir: Path) -> tuple[EvidenceRecord, ...]:
    """读取目录下所有证据文件，按 `(hypothesis_id, version)` 保留最新一条。"""
    if not evidence_dir.exists():
        return ()
    latest: dict[tuple[str, str], EvidenceRecord] = {}
    for path in sorted(evidence_dir.glob("*.json")):
        if path.name in _NON_EVIDENCE_FILES:
            continue
        payload: object = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or "schema_version" not in payload:
            raise ValueError(f"{path} 不是统一证据文件；请重新生成")
        for record in load_evidence(path).records:
            key = (record.hypothesis_id, record.version)
            current = latest.get(key)
            if current is None or record.data_end >= current.data_end:
                latest[key] = record
    return tuple(
        sorted(
            latest.values(),
            key=lambda item: (item.family, item.hypothesis_id),
        )
    )


def snapshot_to_dict(snapshot: ResearchSnapshot) -> dict[str, object]:
    """概览：Tier 计数、M 与各 family 预算。"""
    counts = {"A": 0, "B": 0, "C": 0, "REJECTED": 0, "INSUFFICIENT": 0}
    for record in snapshot.records:
        counts[record.tier.value] = counts.get(record.tier.value, 0) + 1
    families = [
        {
            "family": family,
            "attempts": snapshot.attempts_for(family),
            "budget": DEFAULT_FAMILY_BUDGET,
        }
        for family in snapshot.families()
    ]
    return {
        "as_of": snapshot.as_of,
        "data_end": snapshot.data_end,
        "counts": counts,
        "attempts": snapshot.attempts,
        "budget": DEFAULT_FAMILY_BUDGET,
        "families": families,
        "live_eligible": sum(
            1 for record in snapshot.records if record.tier.live_eligible
        ),
    }


def records_to_dict(snapshot: ResearchSnapshot) -> list[dict[str, object]]:
    """假设看板：每行证据 + 该 family 的尝试次数。"""
    return [
        {
            "hypothesis_id": record.hypothesis_id,
            "version": record.version,
            "family": record.family,
            "tier": record.tier.value,
            "reason": record.reason,
            "spec_hash": record.spec_hash,
            "data_start": record.data_start,
            "data_end": record.data_end,
            "n": record.n,
            "mean": record.mean,
            "median": record.median,
            "win_rate": record.win_rate,
            "ci_low": record.ci_low,
            "ci_high": record.ci_high,
            "baseline_n": record.baseline_n,
            "baseline_mean": record.baseline_mean,
            "lift": record.lift,
            "p_value": record.p_value,
            "p_adjusted": record.p_adjusted,
            "direction_hit": record.direction_hit,
            "train_mean": record.train_mean,
            "holdout_mean": record.holdout_mean,
            "positive_symbols": record.positive_symbols,
            "total_symbols": record.total_symbols,
            "timeframe_consistent": record.timeframe_consistent,
            "extras": dict(record.extras),
            "doc": doc_to_dict(
                describe(record.hypothesis_id, record.family, record.extras)
            ),
            "family_attempts": snapshot.attempts_for(record.family),
            "holdout_consumed": any(
                trial.spec_hash == record.spec_hash for trial in snapshot.trials
            ),
            "live_eligible": record.tier.live_eligible,
        }
        for record in snapshot.records
    ]


def trials_to_dict(snapshot: ResearchSnapshot) -> list[dict[str, object]]:
    """台账流：按时间倒序。"""
    return [
        {
            "trial_id": trial.trial_id,
            "spec_hash": trial.spec_hash,
            "hypothesis_id": trial.hypothesis_id,
            "family": trial.family,
            "version": trial.version,
            "tier": trial.tier.value,
            "n": trial.n,
            "mean": trial.mean,
            "ci_low": trial.ci_low,
            "ci_high": trial.ci_high,
            "p_adjusted": trial.p_adjusted,
            "data_start": trial.data_start,
            "data_end": trial.data_end,
            "recorded_at": trial.recorded_at,
            "note": trial.note,
        }
        for trial in sorted(
            snapshot.trials,
            key=lambda item: item.recorded_at,
            reverse=True,
        )
    ]


# --- 逐笔样本 -------------------------------------------------------------

_DATA_DIR = Path(".data")
_SAMPLES_DIR = Path("evidence/samples")


@dataclass(frozen=True, slots=True)
class PreparedFrame:
    """一份已算好指标的行情；按 (symbol, interval, mtime) 缓存。"""

    frame: DataFrame
    pivots: tuple[ZigzagPivot, ...]


_FRAME_CACHE: dict[tuple[str, str, float], PreparedFrame] = {}


def load_hypothesis_samples(
    hypothesis_id: str,
) -> tuple[SampleRecord, ...]:
    """读取某假设的逐笔样本；文件不存在时返回空。"""
    path = sample_path(_SAMPLES_DIR, hypothesis_id)
    if not path.exists():
        return ()
    return load_samples(path)


def find_sample(sample_id: str) -> SampleRecord | None:
    """按主键查找样本；样本总量只有几千行，直接线性扫描。"""
    if not _SAMPLES_DIR.exists():
        return None
    for path in sorted(_SAMPLES_DIR.glob("*.jsonl")):
        for record in load_samples(path):
            if record.sample_id == sample_id:
                return record
    return None


def sample_to_dict(record: SampleRecord) -> dict[str, object]:
    """样本行转 API 字典；数值原样保留，不做四舍五入。"""
    return {
        "sample_id": record.sample_id,
        "hypothesis_id": record.hypothesis_id,
        "version": record.version,
        "symbol": record.symbol,
        "interval": record.interval,
        "direction": record.direction,
        "trigger_time": record.trigger_time,
        "entry": record.entry,
        "stop": record.stop,
        "target": record.target,
        "outcome": record.outcome.value,
        "exit_time": record.exit_time,
        "exit_price": record.exit_price,
        "r_net": record.r_net,
        "r_gross": record.r_gross,
        "mfe_atr": record.mfe_atr,
        "mae_atr": record.mae_atr,
        "label_sign": record.label_sign,
        "label_atr": record.label_atr,
        "bars_held": record.bars_held,
        "regime": record.regime,
        "state": record.state,
        "range_shape": record.range_shape,
        "range_location": record.range_location,
        "distance_to_boundary_atr": record.distance_to_boundary_atr,
        "pivot_kind": record.pivot_kind,
        "extras": dict(record.extras),
    }


def _prepared(symbol: str, interval: str) -> PreparedFrame:
    path = _DATA_DIR / f"{symbol}_{interval}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存：{path}")
    key = (symbol, interval, path.stat().st_mtime)
    cached = _FRAME_CACHE.get(key)
    if cached is not None:
        return cached
    raw = pd.read_parquet(path).reset_index(drop=True)
    result = zigzag_indicator(raw)
    prepared = PreparedFrame(frame=result.df, pivots=tuple(result.pivots))
    if len(_FRAME_CACHE) > 8:
        _FRAME_CACHE.clear()
    _FRAME_CACHE[key] = prepared
    return prepared


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def sample_chart_payload(
    record: SampleRecord,
    *,
    before: int = 150,
    after: int = 60,
) -> dict[str, object]:
    """按样本切一段行情；指标在全历史上算好再截窗，窗口边缘不变形。"""
    prepared = _prepared(record.symbol, record.interval)
    frame = prepared.frame
    times = frame["time"].to_numpy(dtype=np.int64)
    index = int(np.searchsorted(times, record.trigger_time))
    if index >= times.size or int(times[index]) != record.trigger_time:
        raise LookupError(
            f"样本时间 {record.trigger_time} 不在 {record.symbol} {record.interval} 缓存中"
        )
    start = max(0, index - before)
    end = min(times.size, index + after + 1)
    window = frame.iloc[start:end]
    window_times = times[start:end]

    opens = window["open"].to_numpy(dtype=np.float64)
    highs = window["high"].to_numpy(dtype=np.float64)
    lows = window["low"].to_numpy(dtype=np.float64)
    closes = window["close"].to_numpy(dtype=np.float64)
    volumes = window["volume"].to_numpy(dtype=np.float64)
    alphas = window["alpha_value"].to_numpy(dtype=np.float64)

    bars = [
        {
            "time": int(window_times[offset]),
            "open": float(opens[offset]),
            "high": float(highs[offset]),
            "low": float(lows[offset]),
            "close": float(closes[offset]),
            "volume": float(volumes[offset]),
        }
        for offset in range(window_times.size)
    ]
    alpha = [
        {"time": int(window_times[offset]), "value": float(alphas[offset])}
        for offset in range(window_times.size)
        if np.isfinite(alphas[offset])
    ]
    pivots = [
        {
            "time": int(times[pivot.index]),
            "value": float(pivot.price),
            "kind": pivot.kind.name.lower(),
            "confirmed": bool(pivot.confirmed),
        }
        for pivot in prepared.pivots
        if start <= pivot.index < end
    ]
    range_high = _as_float(record.extras.get("range_high"))
    range_low = _as_float(record.extras.get("range_low"))
    if range_high is None:
        range_high = _as_float(record.extras.get("leg_high"))
    if range_low is None:
        range_low = _as_float(record.extras.get("leg_low"))
    return {
        "sample": sample_to_dict(record),
        "chart": {
            "bars": bars,
            "alpha": alpha,
            "pivots": pivots,
            "start_time": int(window_times[0]),
            "end_time": int(window_times[-1]),
            "range_high": range_high,
            "range_low": range_low,
        },
    }
