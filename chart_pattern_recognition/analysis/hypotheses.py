"""L4.5b 假设注册表：与 setup 规则分开的、可证伪的多周期假设。

H1_MTF_REVERSAL 来自 ETH 2026-10-27 的 case study；案例本身不是 P2 统计样本，
因此状态为 INSUFFICIENT，`paper_only=True`。假设注册不等于证据通过。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class HypothesisId(StrEnum):
    """已注册假设。"""

    H1_MTF_REVERSAL = "H1_MTF_REVERSAL"


class HypothesisStatus(StrEnum):
    """假设生命周期。"""

    REGISTERED = "REGISTERED"
    INSUFFICIENT = "INSUFFICIENT"
    REJECTED = "REJECTED"
    VALIDATED = "VALIDATED"


@dataclass(frozen=True, slots=True)
class Hypothesis:
    """一个可证伪的多周期假设。"""

    id: HypothesisId
    version: str
    name: str
    status: HypothesisStatus
    precondition: str
    trigger: str
    invalidation: str
    target: str
    evidence_ref: str
    paper_only: bool


H1_MTF_REVERSAL = Hypothesis(
    id=HypothesisId.H1_MTF_REVERSAL,
    version="mtf-reversal-v1",
    name="多周期反转：1d 潜在 HL + 4h 看涨反转形态 + 1h 低点抬高",
    status=HypothesisStatus.INSUFFICIENT,
    precondition=(
        "1d 最近确认高点 HH、最近确认低点 LL（range）；价格在 1d EMA200 上方；"
        "4h 出现 forming/confirmed 看涨反转形态；1h 最近两个低点抬高。"
    ),
    trigger=(
        "1h 收盘站上最近确认高点；或 4h 收盘站上楔形上轨；"
        "或 15m 双底颈线回抽不破并收盘转强。"
    ),
    invalidation="1d 收盘跌破最近摆动低点；或 4h 收盘跌破形态下轨。",
    target="最近 1d 前高；或 3R，先到者为准。",
    evidence_ref="case:eth-2026-10-27",
    paper_only=True,
)

HYPOTHESES: dict[HypothesisId, Hypothesis] = {
    H1_MTF_REVERSAL.id: H1_MTF_REVERSAL,
}


def get_hypothesis(hypothesis_id: HypothesisId) -> Hypothesis:
    """按 ID 取假设；未注册时抛 ``KeyError``。"""
    return HYPOTHESES[hypothesis_id]
