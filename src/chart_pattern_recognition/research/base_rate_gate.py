"""基率池唯一出口（gate）：候选 → 冻结预注册 → registry / 台账守卫。

池格与候选都不可直接交易。一个 `BaseRateCell` 只有同时满足下面条件才能被冻结成预注册：

- 在当前池里是 `rank_candidates` 的候选；
- 候选的 `unchecked` 为空（广度或稀疏格留一品种 lift、分段都已核验）；
- 该 definition（`cell_id`）当前没有有效预注册（作废记录保留历史，不阻止换新 ID 重开）；
- `hypothesis_id` 从未使用过（作废记录也不得复用）；
- `spec_hash` 未出现在 `evidence/trials.jsonl`；
- 所属 family 的尝试预算未用尽（`TrialLedger.guard_new_attempt`）。

预注册只冻结**描述性定义 + 前向验证判据**（冻结日、最小前向样本、最小广度、lift 下限），
不含止损 / 目标 / 成本 / 仓位：池只回答"这个情况后续结果的频率是多少"，
策略层参数永远不进池，也不进预注册。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

from .base_rates import (
    DEFAULT_MIN_BREADTH,
    BaseRateCell,
    BaseRatePool,
    BaseRateStatus,
    cell_from_dict,
    cell_to_dict,
    rank_candidates,
)
from .evidence import spec_hash_of
from .ledger import DEFAULT_FAMILY_BUDGET, TrialLedger

__all__ = [
    "BASE_RATE_PREREG_VERSION",
    "DEFAULT_LEDGER_PATH",
    "DEFAULT_MIN_FORWARD_N",
    "DEFAULT_MIN_LIFT_CI_LOW",
    "DEFAULT_REGISTRY_NAME",
    "CandidateRequiredError",
    "DuplicatePreregistrationError",
    "GateError",
    "Preregistration",
    "UncheckedCandidateError",
    "build_preregistration",
    "declare_preregistration",
    "invalidate_preregistration",
    "load_registry",
    "registry_payload",
]

BASE_RATE_PREREG_VERSION = "base-rate-prereg-v1"
DEFAULT_MIN_FORWARD_N = 100
DEFAULT_MIN_LIFT_CI_LOW = 0.0
DEFAULT_REGISTRY_NAME = "BASE_RATES_PREREGS.json"
DEFAULT_LEDGER_PATH = Path("evidence/trials.jsonl")

_UNCHECKED_LABELS: dict[str, str] = {"breadth": "广度", "split": "分段"}
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GateError(ValueError):
    """预注册出口的校验错误基类。"""


class CandidateRequiredError(GateError):
    """格不是当前候选（样本不足 / 缺基线 / lift 下限 <= 0 / 广度或分段未过）。"""


class UncheckedCandidateError(GateError):
    """候选仍带未核验项（品种广度、时间分段）。"""


class DuplicatePreregistrationError(GateError):
    """该 definition 或 spec 指纹已经预注册 / 已入台账。"""


@dataclass(frozen=True, slots=True)
class Preregistration:
    """冻结的基率预注册：描述性定义 + 前向验证判据。

    `cell` 是冻结时的池格快照（含发现样本计数与诊断值）；发现样本只用于发现，
    验证只允许用 `frozen_at` 之后新产生的同条件事件。
    """

    hypothesis_id: str
    cell: BaseRateCell
    frozen_at: str
    min_forward_n: int = DEFAULT_MIN_FORWARD_N
    min_breadth: float = DEFAULT_MIN_BREADTH
    min_lift_ci_low: float = DEFAULT_MIN_LIFT_CI_LOW
    invalidated_at: str | None = None
    invalidation_reason: str | None = None
    superseded_by: str | None = None

    def __post_init__(self) -> None:
        _validate_protocol(
            hypothesis_id=self.hypothesis_id,
            frozen_at=self.frozen_at,
            min_forward_n=self.min_forward_n,
            min_breadth=self.min_breadth,
            min_lift_ci_low=self.min_lift_ci_low,
        )
        _validate_invalidation(
            invalidated_at=self.invalidated_at,
            invalidation_reason=self.invalidation_reason,
            superseded_by=self.superseded_by,
        )

    @property
    def cell_id(self) -> str:
        return self.cell.cell_id

    @property
    def is_active(self) -> bool:
        """未作废的预注册才可用于前向采样与判据。"""
        return self.invalidated_at is None

    @property
    def spec(self) -> dict[str, object]:
        """冻结的 spec：定义六元组 + 前向判据；任何改动都是新指纹。"""
        cell = self.cell
        return {
            "protocol": BASE_RATE_PREREG_VERSION,
            "hypothesis_id": self.hypothesis_id,
            "family": cell.family.value,
            "market": cell.market,
            "interval": cell.interval,
            "condition": cell.condition,
            "outcome": cell.outcome,
            "window": cell.window,
            "frozen_at": self.frozen_at,
            "min_forward_n": self.min_forward_n,
            "min_breadth": self.min_breadth,
            "min_lift_ci_low": self.min_lift_ci_low,
        }

    @property
    def spec_hash(self) -> str:
        return spec_hash_of(self.spec)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "hypothesis_id": self.hypothesis_id,
            "cell_id": self.cell.cell_id,
            "frozen_at": self.frozen_at,
            "min_forward_n": self.min_forward_n,
            "min_breadth": self.min_breadth,
            "min_lift_ci_low": self.min_lift_ci_low,
            "spec": self.spec,
            "spec_hash": self.spec_hash,
            "cell": cell_to_dict(self.cell),
        }
        if self.invalidated_at is not None:
            data["invalidated_at"] = self.invalidated_at
            data["invalidation_reason"] = self.invalidation_reason
            if self.superseded_by is not None:
                data["superseded_by"] = self.superseded_by
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Preregistration:
        raw_cell = data.get("cell")
        if not isinstance(raw_cell, Mapping):
            raise GateError("预注册记录缺少 cell 对象")
        prereg = cls(
            hypothesis_id=_mapping_str(data, "hypothesis_id"),
            cell=cell_from_dict(cast(Mapping[str, object], raw_cell)),
            frozen_at=_mapping_str(data, "frozen_at"),
            min_forward_n=_mapping_int(data, "min_forward_n"),
            min_breadth=_mapping_float(data, "min_breadth"),
            min_lift_ci_low=_mapping_float(data, "min_lift_ci_low"),
            invalidated_at=_optional_mapping_str(data, "invalidated_at"),
            invalidation_reason=_optional_mapping_str(data, "invalidation_reason"),
            superseded_by=_optional_mapping_str(data, "superseded_by"),
        )
        recorded = data.get("spec_hash")
        if recorded is not None and recorded != prereg.spec_hash:
            raise GateError(
                f"预注册指纹不一致：记录 {recorded!r} != 重算 {prereg.spec_hash}"
            )
        return prereg


def build_preregistration(
    pool: BaseRatePool,
    cell_id: str,
    *,
    hypothesis_id: str,
    frozen_at: str,
    min_forward_n: int = DEFAULT_MIN_FORWARD_N,
    min_breadth: float = DEFAULT_MIN_BREADTH,
    min_lift_ci_low: float = DEFAULT_MIN_LIFT_CI_LOW,
) -> Preregistration:
    """校验候选资格并构造预注册对象（不写文件）。"""
    _validate_protocol(
        hypothesis_id=hypothesis_id,
        frozen_at=frozen_at,
        min_forward_n=min_forward_n,
        min_breadth=min_breadth,
        min_lift_ci_low=min_lift_ci_low,
    )
    cell = pool.cell(cell_id)
    if cell is None:
        raise GateError(f"池中没有该格：{cell_id}")

    candidate = next(
        (
            item
            for item in rank_candidates(pool, min_breadth=min_breadth)
            if item.cell.cell_id == cell_id
        ),
        None,
    )
    if candidate is None:
        raise CandidateRequiredError(
            _rejection_reason(cell, pool=pool, min_breadth=min_breadth)
        )
    if candidate.unchecked:
        labels = "、".join(
            _UNCHECKED_LABELS.get(name, name) for name in candidate.unchecked
        )
        raise UncheckedCandidateError(
            f"候选仍有未核验项：{labels}；先用 evaluation.base_rate_checks 补齐核验"
        )
    return Preregistration(
        hypothesis_id=hypothesis_id,
        cell=cell,
        frozen_at=frozen_at,
        min_forward_n=min_forward_n,
        min_breadth=min_breadth,
        min_lift_ci_low=min_lift_ci_low,
    )


def registry_payload(
    preregistrations: Sequence[Preregistration], *, generated_at: str
) -> dict[str, object]:
    """registry JSON：冻结记录列表；作废只附加生命周期字段，不改冻结定义。"""
    return {
        "version": BASE_RATE_PREREG_VERSION,
        "generated_at": generated_at,
        "preregistrations": [item.to_dict() for item in preregistrations],
    }


def load_registry(path: Path) -> tuple[Preregistration, ...]:
    """读 registry；文件不存在视为空，版本不符或记录损坏直接报错。"""
    if not path.exists():
        return ()
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise GateError("预注册 registry 顶层必须是对象")
    data = cast(Mapping[str, object], raw)
    version = data.get("version")
    if version != BASE_RATE_PREREG_VERSION:
        raise GateError(f"预注册 registry 版本不支持：{version!r}")
    items = data.get("preregistrations")
    if not isinstance(items, list):
        raise GateError("预注册 registry 缺少 preregistrations 列表")
    records: list[Preregistration] = []
    for item in cast(list[object], items):
        if not isinstance(item, Mapping):
            raise GateError("预注册记录必须是对象")
        records.append(Preregistration.from_dict(cast(Mapping[str, object], item)))
    return tuple(records)


def invalidate_preregistration(
    registry_path: Path,
    hypothesis_id: str,
    *,
    reason: str,
    superseded_by: str | None = None,
    now: datetime | None = None,
) -> Preregistration:
    """把已有预注册标记为作废，保留原定义、冻结指纹与历史记录。

    作废后的记录不再被前向入口接受；同一 definition 可用新 `hypothesis_id`
    重新预注册（旧 `hypothesis_id` 永久退休）。
    """
    records = load_registry(registry_path)
    index = next(
        (
            position
            for position, item in enumerate(records)
            if item.hypothesis_id == hypothesis_id
        ),
        None,
    )
    if index is None:
        raise GateError(f"registry 中没有预注册：{hypothesis_id}")
    target = records[index]
    if not target.is_active:
        raise GateError(f"预注册已作废：{hypothesis_id}")

    timestamp = (now or datetime.now(tz=UTC)).isoformat()
    voided = replace(
        target,
        invalidated_at=timestamp,
        invalidation_reason=reason,
        superseded_by=superseded_by,
    )
    updated = (*records[:index], voided, *records[index + 1 :])
    _write_registry(registry_path, updated, generated_at=timestamp)
    return voided


def declare_preregistration(
    pool: BaseRatePool,
    cell_id: str,
    *,
    hypothesis_id: str,
    frozen_at: str,
    registry_path: Path,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    min_forward_n: int = DEFAULT_MIN_FORWARD_N,
    min_breadth: float = DEFAULT_MIN_BREADTH,
    min_lift_ci_low: float = DEFAULT_MIN_LIFT_CI_LOW,
    budget: int = DEFAULT_FAMILY_BUDGET,
    now: datetime | None = None,
) -> Preregistration:
    """唯一出口：校验候选 → 查重（registry + 台账）→ 预算 → 追加 registry。"""
    prereg = build_preregistration(
        pool,
        cell_id,
        hypothesis_id=hypothesis_id,
        frozen_at=frozen_at,
        min_forward_n=min_forward_n,
        min_breadth=min_breadth,
        min_lift_ci_low=min_lift_ci_low,
    )
    existing = load_registry(registry_path)
    for item in existing:
        if item.hypothesis_id == prereg.hypothesis_id:
            raise DuplicatePreregistrationError(
                f"hypothesis_id 已使用：{item.hypothesis_id}；作废记录也不得复用"
            )
        if item.is_active and item.cell_id == prereg.cell_id:
            raise DuplicatePreregistrationError(
                f"该 definition 已预注册：{item.hypothesis_id}（{item.cell_id}）；"
                "REJECTED 不换皮重测"
            )
    ledger = TrialLedger(ledger_path)
    if ledger.has_spec(prereg.spec_hash):
        raise DuplicatePreregistrationError(
            "该 spec 指纹已出现在 trials 台账中，不得二次预注册"
        )
    ledger.guard_new_attempt(
        prereg.spec_hash, prereg.cell.family.value, budget=budget
    )

    timestamp = (now or datetime.now(tz=UTC)).isoformat()
    _write_registry(
        registry_path, (*existing, prereg), generated_at=timestamp
    )
    return prereg


def _write_registry(
    registry_path: Path,
    preregistrations: Sequence[Preregistration],
    *,
    generated_at: str,
) -> None:
    payload = registry_payload(preregistrations, generated_at=generated_at)
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    temp = registry_path.with_suffix(registry_path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(registry_path)


# ---------------------------------------------------------------- 校验


def _validate_protocol(
    *,
    hypothesis_id: str,
    frozen_at: str,
    min_forward_n: int,
    min_breadth: float,
    min_lift_ci_low: float,
) -> None:
    if not hypothesis_id.strip():
        raise GateError("hypothesis_id 不能为空")
    if not _DATE_PATTERN.match(frozen_at):
        raise GateError(f"frozen_at 必须是 YYYY-MM-DD：{frozen_at!r}")
    try:
        date.fromisoformat(frozen_at)
    except ValueError as exc:
        raise GateError(f"frozen_at 不是合法日期：{frozen_at!r}") from exc
    if min_forward_n < 1:
        raise GateError("min_forward_n 必须 >= 1")
    if not (math.isfinite(min_breadth) and 0.0 <= min_breadth <= 1.0):
        raise GateError("min_breadth 必须在 [0, 1] 内")
    if not math.isfinite(min_lift_ci_low):
        raise GateError("min_lift_ci_low 必须是有限数")


def _validate_invalidation(
    *,
    invalidated_at: str | None,
    invalidation_reason: str | None,
    superseded_by: str | None,
) -> None:
    if invalidated_at is None:
        if invalidation_reason is not None or superseded_by is not None:
            raise GateError("作废信息必须同时包含 invalidated_at 与 invalidation_reason")
        return
    if not invalidated_at.strip():
        raise GateError("作废 invalidated_at 不能为空")
    try:
        moment = datetime.fromisoformat(invalidated_at)
    except ValueError as exc:
        raise GateError(
            f"作废 invalidated_at 不是合法 ISO 时间：{invalidated_at!r}"
        ) from exc
    if moment.tzinfo is None:
        raise GateError("作废 invalidated_at 必须带时区")
    if invalidation_reason is None or not invalidation_reason.strip():
        raise GateError("作废必须填写 invalidation_reason")
    if superseded_by is not None and not superseded_by.strip():
        raise GateError("superseded_by 不能为空字符串（无替代时留空）")


def _rejection_reason(
    cell: BaseRateCell, *, pool: BaseRatePool, min_breadth: float
) -> str:
    threshold = pool.spec.min_samples
    if cell.status(threshold) is not BaseRateStatus.OK:
        return f"n={cell.n} < 门槛 {threshold}：样本不足，不是候选"
    interval = cell.lift_ci()
    if interval is None:
        return "缺同口径基线，不是候选"
    if interval[0] <= 0.0:
        return f"lift 的 95% 下限 {interval[0]:+.4f} <= 0，不是候选"
    if cell.breadth is not None and cell.breadth < min_breadth:
        return f"品种广度 {cell.breadth:.2f} < {min_breadth:.2f}，不是候选"
    if (
        cell.breadth is None
        and cell.leave_one_out_lift is not None
        and cell.leave_one_out_lift <= 0.0
    ):
        return (
            f"留一品种 lift {cell.leave_one_out_lift:+.4f} <= 0："
            "稀疏格稳健性未过，不是候选"
        )
    return "分段 lift 不全为正（或缺失），不是候选"


def _mapping_str(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise GateError(f"预注册记录缺少字符串字段 {key}")
    return value


def _optional_mapping_str(
    data: Mapping[str, object], key: str
) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise GateError(f"预注册记录字段 {key} 必须是字符串")
    return value


def _mapping_int(data: Mapping[str, object], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise GateError(f"预注册记录缺少数值字段 {key}")
    return value


def _mapping_float(data: Mapping[str, object], key: str) -> float:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GateError(f"预注册记录缺少数值字段 {key}")
    return float(value)