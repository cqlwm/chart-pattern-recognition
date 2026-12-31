"""L4.5e 决策日志：记录 no-trade / watch / trade 与快照身份。

P0 不产生交易建议，但日志字段按最终形态定义：``action``、``reason``、
``snapshot_hash`` 与 ``evidence_refs``。日志是 append-only JSONL；同一决策重复写入
是允许的，``decision_id`` 稳定但不做去重。

口径见 `.memory/02-domain-model.md`。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from .snapshot import MarketSnapshot, snapshot_hash


class DecisionAction(StrEnum):
    """决策动作。"""

    NO_TRADE = "no_trade"
    WATCH = "watch"
    TRADE = "trade"


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """一次决策的完整记录。"""

    decision_id: str
    symbol: str
    interval: str
    as_of_index: int
    as_of_time: int | None
    action: DecisionAction
    reason: str
    snapshot_version: str
    snapshot_hash: str
    evidence_refs: tuple[str, ...]
    created_at: str


def build_decision_record(
    snapshot: MarketSnapshot,
    action: DecisionAction,
    reason: str,
    *,
    evidence_refs: tuple[str, ...] = (),
    created_at: str | None = None,
) -> DecisionRecord:
    """由快照与动作生成一条决策记录。

    ``created_at`` 可注入，便于测试；缺省使用当前 UTC 时间。
    """
    digest = snapshot_hash(snapshot)
    payload = (
        f"{snapshot.symbol}:{snapshot.interval}:{snapshot.as_of_index}:"
        f"{action.value}:{digest}"
    )
    decision_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return DecisionRecord(
        decision_id=decision_id,
        symbol=snapshot.symbol,
        interval=snapshot.interval,
        as_of_index=snapshot.as_of_index,
        as_of_time=snapshot.as_of_time,
        action=action,
        reason=reason,
        snapshot_version=snapshot.version,
        snapshot_hash=digest,
        evidence_refs=evidence_refs,
        created_at=(
            datetime.now(UTC).isoformat() if created_at is None else created_at
        ),
    )


def record_to_dict(record: DecisionRecord) -> dict[str, object]:
    """把记录转成 JSON 可写的普通字典。"""
    return {
        "decision_id": record.decision_id,
        "symbol": record.symbol,
        "interval": record.interval,
        "as_of_index": record.as_of_index,
        "as_of_time": record.as_of_time,
        "action": record.action.value,
        "reason": record.reason,
        "snapshot_version": record.snapshot_version,
        "snapshot_hash": record.snapshot_hash,
        "evidence_refs": list(record.evidence_refs),
        "created_at": record.created_at,
    }


class JsonlDecisionLog:
    """append-only JSONL 决策日志。"""

    def __init__(self, path: Path) -> None:
        self._path = path

    def append(self, record: DecisionRecord) -> None:
        """追加一行；目录不存在时自动创建。"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            record_to_dict(record),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(payload + "\n")

    def read_all(self) -> list[DecisionRecord]:
        """读取全部记录；空行跳过，坏行报 ``ValueError``。"""
        if not self._path.exists():
            return []
        records: list[DecisionRecord] = []
        with self._path.open("r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    payload = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"invalid decision log line {lineno}: {exc}"
                    ) from exc
                records.append(_record_from_dict(payload, lineno))
        return records


def _record_from_dict(payload: object, lineno: int) -> DecisionRecord:
    if not isinstance(payload, dict):
        raise TypeError(f"invalid decision log line {lineno}: 顶层不是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    try:
        action = DecisionAction(_required_str(mapping, "action"))
        refs_value = mapping.get("evidence_refs", [])
        if not isinstance(refs_value, list):
            raise TypeError("evidence_refs 必须是字符串数组")
        refs: list[str] = []
        for item in cast(list[object], refs_value):
            if not isinstance(item, str):
                raise TypeError("evidence_refs 必须是字符串数组")
            refs.append(item)
        return DecisionRecord(
            decision_id=_required_str(mapping, "decision_id"),
            symbol=_required_str(mapping, "symbol"),
            interval=_required_str(mapping, "interval"),
            as_of_index=_required_int(mapping, "as_of_index"),
            as_of_time=_optional_int(mapping, "as_of_time"),
            action=action,
            reason=_required_str(mapping, "reason"),
            snapshot_version=_required_str(mapping, "snapshot_version"),
            snapshot_hash=_required_str(mapping, "snapshot_hash"),
            evidence_refs=tuple(refs),
            created_at=_required_str(mapping, "created_at"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid decision log line {lineno}: {exc}") from exc


def _required_str(mapping: dict[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _required_int(mapping: dict[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _optional_int(mapping: dict[str, object], key: str) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数或 null")
    return value
