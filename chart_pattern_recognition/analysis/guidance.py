"""L4.5d 最小指导层：P1 只输出 NO_TRADE、理由与情景。

P1 没有通过证据闸门的 setup，因此任何交易动作都是叙事。本模块只做三件事：

1. 固定 ``action = no_trade``；
2. 把数据质量、结构可判性与关键位可得性翻译成可展示的理由；
3. 用最近支撑/阻力生成“站上/跌破后结构如何变化”的描述性情景。

不输出 entry / stop / target / size，不读取证据库。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .snapshot import (
    KeyLevel,
    LevelKind,
    MarketSnapshot,
    StructureState,
    snapshot_hash,
)

DISCLAIMER = "P1 只提供事实与观察位，不构成交易建议。"


class GuidanceAction(StrEnum):
    """指导动作；P1 只使用 NO_TRADE。"""

    NO_TRADE = "no_trade"
    WATCH = "watch"
    TRADE = "trade"


class GuidanceReasonCode(StrEnum):
    """不交易的理由。"""

    NO_VALIDATED_SETUP = "no_validated_setup"
    WARMUP_INCOMPLETE = "warmup_incomplete"
    ATR_NOT_READY = "atr_not_ready"
    EMA_NOT_READY = "ema_not_ready"
    STRUCTURE_UNKNOWN = "structure_unknown"
    NO_KEY_LEVELS = "no_key_levels"


class ScenarioDirection(StrEnum):
    """情景方向。"""

    UP = "up"
    DOWN = "down"


@dataclass(frozen=True, slots=True)
class GuidanceReason:
    """一条可展示的否决理由。"""

    code: GuidanceReasonCode
    message: str


@dataclass(frozen=True, slots=True)
class Scenario:
    """描述性情景：价格触及 trigger 后结构如何变化。"""

    direction: ScenarioDirection
    trigger_price: float
    invalidation_price: float | None
    label: str


@dataclass(frozen=True, slots=True)
class Guidance:
    """P1 的一次指导输出。"""

    action: GuidanceAction
    reasons: tuple[GuidanceReason, ...]
    scenarios: tuple[Scenario, ...]
    watch_levels: tuple[float, ...]
    snapshot_hash: str
    snapshot_version: str
    disclaimer: str


def build_guidance(snapshot: MarketSnapshot) -> Guidance:
    """由快照生成 P1 指导；结果永远是 ``no_trade``。"""
    reasons: list[GuidanceReason] = [
        GuidanceReason(
            code=GuidanceReasonCode.NO_VALIDATED_SETUP,
            message="P1 尚未注册通过证据闸门的 setup；默认不交易。",
        )
    ]

    if not snapshot.quality.warmup_ok:
        reasons.append(
            GuidanceReason(
                code=GuidanceReasonCode.WARMUP_INCOMPLETE,
                message=f"历史仅 {snapshot.quality.bars} 根，指标仍在 warmup。",
            )
        )
    if not snapshot.quality.atr_ready:
        reasons.append(
            GuidanceReason(
                code=GuidanceReasonCode.ATR_NOT_READY,
                message="ATR 尚未就绪，无法归一化风险与关键位距离。",
            )
        )
    if not snapshot.quality.ema_ready:
        reasons.append(
            GuidanceReason(
                code=GuidanceReasonCode.EMA_NOT_READY,
                message="EMA200 尚未就绪，趋势位置不可判。",
            )
        )
    if snapshot.structure.state is StructureState.UNKNOWN:
        reasons.append(
            GuidanceReason(
                code=GuidanceReasonCode.STRUCTURE_UNKNOWN,
                message="已确认折点不足，结构状态不可判。",
            )
        )
    if not snapshot.levels:
        reasons.append(
            GuidanceReason(
                code=GuidanceReasonCode.NO_KEY_LEVELS,
                message="当前没有可用的 confirmed 支撑/阻力位。",
            )
        )

    support = _nearest(snapshot.levels, LevelKind.SUPPORT)
    resistance = _nearest(snapshot.levels, LevelKind.RESISTANCE)
    scenarios: list[Scenario] = []
    if resistance is not None:
        scenarios.append(
            Scenario(
                direction=ScenarioDirection.UP,
                trigger_price=resistance.price,
                invalidation_price=None if support is None else support.price,
                label=f"收盘站上 {resistance.price:.2f} 后结构转强",
            )
        )
    if support is not None:
        scenarios.append(
            Scenario(
                direction=ScenarioDirection.DOWN,
                trigger_price=support.price,
                invalidation_price=None if resistance is None else resistance.price,
                label=f"收盘跌破 {support.price:.2f} 后结构转弱",
            )
        )

    digest = snapshot_hash(snapshot)
    return Guidance(
        action=GuidanceAction.NO_TRADE,
        reasons=tuple(reasons),
        scenarios=tuple(scenarios),
        watch_levels=tuple(level.price for level in snapshot.levels),
        snapshot_hash=digest,
        snapshot_version=snapshot.version,
        disclaimer=DISCLAIMER,
    )


def _nearest(levels: tuple[KeyLevel, ...], kind: LevelKind) -> KeyLevel | None:
    candidates = [level for level in levels if level.kind is kind]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda level: (
            abs(level.distance_atr)
            if level.distance_atr is not None
            else float("inf")
        ),
    )
