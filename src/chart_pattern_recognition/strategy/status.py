"""L4.7 策略状态：从证据行与台账推导研究台标签。

只读已有数据，不重算统计；口径见 `.memory/04-evaluation.md` 第二十八节。

状态优先级（先命中者胜）：

1. `retired`：策略代码里声明了 `Lifecycle.RETIRED`；
2. `failed`：最新 holdout trial 均值为负，或最新证据结论是 `REJECTED`；
3. `passed`：最新 holdout trial 样本 ≥30、均值 >0、CI 下界 >0（研究台晋级，不等同 Tier A/B）；
4. `draft`：该假设既没有证据也没有 trial；
5. `pending`：其余（含 C / INSUFFICIENT / 证据过期）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from ..core.evidence_tier import EvidenceTier
from ..research.evidence import EvidenceRecord
from ..research.ledger import TrialRecord
from .contracts import Lifecycle, Strategy

_MIN_SAMPLES = 30


class DeskStatus(StrEnum):
    """研究台上的策略标签。"""

    DRAFT = "draft"
    PENDING = "pending"
    FAILED = "failed"
    PASSED = "passed"
    RETIRED = "retired"


@dataclass(frozen=True, slots=True)
class StrategyStatus:
    """一个策略的当前状态与依据。"""

    status: DeskStatus
    reason: str
    evidence: EvidenceRecord | None
    holdout: TrialRecord | None
    attempts: int
    last_trial_at: str | None


def derive_status(
    strategy: Strategy,
    *,
    records: Sequence[EvidenceRecord],
    trials: Sequence[TrialRecord],
) -> StrategyStatus:
    """按假设 ID 关联证据与台账，返回研究台状态。"""
    mine_records = [r for r in records if _matches(r.hypothesis_id, strategy.hypothesis_id)]
    mine_trials = [t for t in trials if _belongs(t, strategy)]
    evidence = _latest_record(mine_records)
    holdout = _latest_trial([t for t in mine_trials if _is_holdout(t)])
    attempts = len({t.spec_hash for t in mine_trials})
    last_trial_at = max((t.recorded_at for t in mine_trials), default=None)

    if strategy.lifecycle is Lifecycle.RETIRED:
        return StrategyStatus(
            DeskStatus.RETIRED, "已归档，不参与研究台排序", evidence, holdout, attempts, last_trial_at
        )

    if holdout is not None and holdout.mean <= 0.0:
        return StrategyStatus(
            DeskStatus.FAILED,
            f"holdout 均值 {holdout.mean:+.3f} ≤ 0（n={holdout.n}）",
            evidence,
            holdout,
            attempts,
            last_trial_at,
        )

    if evidence is not None and evidence.tier is EvidenceTier.REJECTED:
        return StrategyStatus(
            DeskStatus.FAILED,
            evidence.reason or "证据结论为 REJECTED",
            evidence,
            holdout,
            attempts,
            last_trial_at,
        )

    if evidence is not None and evidence.tier in (EvidenceTier.A, EvidenceTier.B):
        return StrategyStatus(
            DeskStatus.PASSED,
            f"证据 Tier {evidence.tier.value}：{evidence.reason}",
            evidence,
            holdout,
            attempts,
            last_trial_at,
        )

    if holdout is not None and holdout.n >= _MIN_SAMPLES and holdout.mean > 0.0 and holdout.ci_low > 0.0:
        return StrategyStatus(
            DeskStatus.PASSED,
            f"holdout 均值 {holdout.mean:+.3f}R，CI 下界 {holdout.ci_low:+.3f}（n={holdout.n}）",
            evidence,
            holdout,
            attempts,
            last_trial_at,
        )

    if evidence is None and not mine_trials:
        return StrategyStatus(
            DeskStatus.DRAFT, "尚未运行，没有证据或试验记录", None, None, 0, None
        )

    if evidence is None:
        return StrategyStatus(
            DeskStatus.PENDING,
            "有试验记录但还没有证据行，需要跑一次汇总",
            None,
            holdout,
            attempts,
            last_trial_at,
        )

    return StrategyStatus(
        DeskStatus.PENDING,
        f"证据 Tier {evidence.tier.value}：{evidence.reason}",
        evidence,
        holdout,
        attempts,
        last_trial_at,
    )


def _belongs(trial: TrialRecord, strategy: Strategy) -> bool:
    return _matches(trial.hypothesis_id, strategy.hypothesis_id) or trial.family == strategy.family


def _matches(hypothesis_id: str, strategy_hypothesis: str) -> bool:
    """SMC 的证据按目标规则拆成 `SMC1_..._POOL` / `_2R`，按前缀归到同一策略。"""
    return hypothesis_id == strategy_hypothesis or hypothesis_id.startswith(f"{strategy_hypothesis}_")


def _is_holdout(trial: TrialRecord) -> bool:
    return trial.note is not None and trial.note.startswith("holdout")


def _latest_record(records: Sequence[EvidenceRecord]) -> EvidenceRecord | None:
    return max(records, key=lambda r: r.data_end, default=None)


def _latest_trial(trials: Sequence[TrialRecord]) -> TrialRecord | None:
    return max(trials, key=lambda t: t.recorded_at, default=None)
