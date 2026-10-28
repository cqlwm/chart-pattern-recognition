"""L4.5d P3 交易卡：paper / live 两条路径。

P3 不是“看到形态就下单”。`build_trade_card` 只把已经定义好的 TradeIntent 翻译成
可执行卡；live 分支由 evidence tier 硬门禁，paper 分支始终允许但必须带 warning。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from .hypotheses import HypothesisId


class TradeMode(StrEnum):
    """交易卡模式。"""

    PAPER = "paper"
    LIVE = "live"


@dataclass(frozen=True, slots=True)
class TradeIntent:
    """一次交易意图；参数来自假设触发，不来自收益。"""

    hypothesis_id: HypothesisId
    symbol: str
    interval: str
    direction: int
    entry_time: int
    entry_price: float
    stop_price: float
    target_price: float
    invalidation_price: float | None = None
    expires_at: int | None = None
    snapshot_hash: str | None = None


@dataclass(frozen=True, slots=True)
class TradeCard:
    """P3/P4 使用的交易卡。"""

    card_id: str
    hypothesis_id: HypothesisId
    mode: TradeMode
    symbol: str
    interval: str
    direction: int
    entry_time: int
    entry_price: float
    stop_price: float
    target_price: float
    invalidation_price: float | None
    expires_at: int | None
    risk: float
    reward: float
    r_multiple: float
    evidence_tier: str
    warning: str | None
    snapshot_hash: str | None
    created_at: str


def build_trade_card(
    intent: TradeIntent,
    *,
    evidence_tier: str,
    mode: TradeMode,
    created_at: str | None = None,
) -> TradeCard:
    """把意图翻译成交易卡；live 只允许 Tier A/B。

    Raises
    ------
    ValueError
        方向非法、价格不在正确一侧、risk/reward 非正，或 live 未经 A/B 证据。
    """
    if intent.direction not in (-1, 1):
        raise ValueError(f"direction 必须是 +1 或 -1，实际 {intent.direction}")
    if intent.direction > 0:
        if not intent.stop_price < intent.entry_price < intent.target_price:
            raise ValueError("做多必须满足 stop < entry < target")
    else:
        if not intent.target_price < intent.entry_price < intent.stop_price:
            raise ValueError("做空必须满足 target < entry < stop")
    risk = abs(intent.entry_price - intent.stop_price)
    reward = abs(intent.target_price - intent.entry_price)
    if risk <= 0.0 or reward <= 0.0:
        raise ValueError("risk/reward 必须为正")
    if intent.expires_at is not None and intent.expires_at <= intent.entry_time:
        raise ValueError("expires_at 必须晚于 entry_time")
    if mode is TradeMode.LIVE and evidence_tier not in {"A", "B"}:
        raise ValueError(
            f"live 交易卡需要 evidence_tier A/B，实际 {evidence_tier}"
        )

    card_id = _card_id(intent, evidence_tier, mode)
    return TradeCard(
        card_id=card_id,
        hypothesis_id=intent.hypothesis_id,
        mode=mode,
        symbol=intent.symbol,
        interval=intent.interval,
        direction=intent.direction,
        entry_time=intent.entry_time,
        entry_price=intent.entry_price,
        stop_price=intent.stop_price,
        target_price=intent.target_price,
        invalidation_price=intent.invalidation_price,
        expires_at=intent.expires_at,
        risk=risk,
        reward=reward,
        r_multiple=reward / risk,
        evidence_tier=evidence_tier,
        warning=(
            "paper only / unvalidated" if mode is TradeMode.PAPER else None
        ),
        snapshot_hash=intent.snapshot_hash,
        created_at=(
            datetime.now(UTC).isoformat() if created_at is None else created_at
        ),
    )


def card_to_dict(card: TradeCard) -> dict[str, object]:
    """交易卡 JSON 序列化。"""
    return {
        "card_id": card.card_id,
        "hypothesis_id": card.hypothesis_id.value,
        "mode": card.mode.value,
        "symbol": card.symbol,
        "interval": card.interval,
        "direction": card.direction,
        "entry_time": card.entry_time,
        "entry_price": card.entry_price,
        "stop_price": card.stop_price,
        "target_price": card.target_price,
        "invalidation_price": card.invalidation_price,
        "expires_at": card.expires_at,
        "risk": card.risk,
        "reward": card.reward,
        "r_multiple": card.r_multiple,
        "evidence_tier": card.evidence_tier,
        "warning": card.warning,
        "snapshot_hash": card.snapshot_hash,
        "created_at": card.created_at,
    }


class PaperTradeLog:
    """append-only JSONL 纸面交易卡日志。"""

    def __init__(self, path: Path) -> None:
        self._path = path

    def append(self, card: TradeCard) -> None:
        if card.mode is not TradeMode.PAPER:
            raise ValueError("PaperTradeLog 只接受 paper 卡")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            card_to_dict(card),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(payload + "\n")

    def read_all(self) -> list[TradeCard]:
        if not self._path.exists():
            return []
        cards: list[TradeCard] = []
        with self._path.open("r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    payload = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"invalid paper card line {lineno}: {exc}"
                    ) from exc
                cards.append(_card_from_dict(payload, lineno))
        return cards


def _card_id(
    intent: TradeIntent,
    evidence_tier: str,
    mode: TradeMode,
) -> str:
    payload = {
        "hypothesis_id": intent.hypothesis_id.value,
        "symbol": intent.symbol,
        "interval": intent.interval,
        "direction": intent.direction,
        "entry_time": intent.entry_time,
        "entry_price": intent.entry_price,
        "stop_price": intent.stop_price,
        "target_price": intent.target_price,
        "invalidation_price": intent.invalidation_price,
        "expires_at": intent.expires_at,
        "mode": mode.value,
        "evidence_tier": evidence_tier,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _card_from_dict(payload: object, lineno: int) -> TradeCard:
    if not isinstance(payload, dict):
        raise TypeError(f"invalid paper card line {lineno}: 顶层不是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    try:
        return TradeCard(
            card_id=_required_str(mapping, "card_id"),
            hypothesis_id=HypothesisId(_required_str(mapping, "hypothesis_id")),
            mode=TradeMode(_required_str(mapping, "mode")),
            symbol=_required_str(mapping, "symbol"),
            interval=_required_str(mapping, "interval"),
            direction=_required_int(mapping, "direction"),
            entry_time=_required_int(mapping, "entry_time"),
            entry_price=_required_float(mapping, "entry_price"),
            stop_price=_required_float(mapping, "stop_price"),
            target_price=_required_float(mapping, "target_price"),
            invalidation_price=_optional_float(mapping, "invalidation_price"),
            expires_at=_optional_int(mapping, "expires_at"),
            risk=_required_float(mapping, "risk"),
            reward=_required_float(mapping, "reward"),
            r_multiple=_required_float(mapping, "r_multiple"),
            evidence_tier=_required_str(mapping, "evidence_tier"),
            warning=_optional_str(mapping, "warning"),
            snapshot_hash=_optional_str(mapping, "snapshot_hash"),
            created_at=_required_str(mapping, "created_at"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid paper card line {lineno}: {exc}") from exc


def _required_str(mapping: dict[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _optional_str(mapping: dict[str, object], key: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串或 null")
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


def _required_float(mapping: dict[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _optional_float(mapping: dict[str, object], key: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字或 null")
    return float(value)
