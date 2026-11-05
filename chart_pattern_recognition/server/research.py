"""研究面只读 API：证据看板、试验台账与预算。

只读 `evidence/*.json` 与 `evidence/trials.jsonl`，不做统计、不写文件。
计算与判定全部在 `evaluation/`，本模块只负责把落盘事实整理成前端可消费的形状。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..evaluation.evidence import EvidenceRecord, load_evidence
from ..evaluation.ledger import (
    DEFAULT_FAMILY_BUDGET,
    TrialLedger,
    TrialRecord,
)
from ..strategy.contracts import Strategy
from ..strategy.status import derive_status

_EVIDENCE_DIR = Path("evidence")
_LEDGER_PATH = Path("evidence/trials.jsonl")
_NON_EVIDENCE_FILES = frozenset({"range_ablation.json", "cases.json"})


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
