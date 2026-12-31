"""Case study fixture：ETH 2026-10-27 的 H1 交易意图。

这里只放**案例参数**，不参与 P2 统计；它用于 P3 paper 卡与 P4 monitor 的可复现 demo。
"""

from __future__ import annotations

from datetime import UTC, datetime

from .hypotheses import HypothesisId
from .trade_card import TradeCard, TradeIntent, TradeMode, build_trade_card

ETH_CASE_ENTRY_TIME = int(datetime(2026, 10, 27, 3, 0, tzinfo=UTC).timestamp())
ETH_CASE_EXPIRES_AT = int(datetime(2026, 12, 31, 0, 0, tzinfo=UTC).timestamp())

ETH_CASE_INTENT = TradeIntent(
    hypothesis_id=HypothesisId.H1_MTF_REVERSAL,
    symbol="ETHUSDT",
    interval="15m",
    direction=1,
    entry_time=ETH_CASE_ENTRY_TIME,
    entry_price=2310.0,
    stop_price=2278.0,
    target_price=2775.0,
    invalidation_price=2282.46,
    expires_at=ETH_CASE_EXPIRES_AT,
    snapshot_hash=None,
)


def eth_case_card(
    *,
    evidence_tier: str = "INSUFFICIENT",
    created_at: str = "2026-10-27T03:00:00+00:00",
) -> TradeCard:
    """生成 ETH 案例的 paper 卡；live 会被 evidence_tier 拦住。"""
    return build_trade_card(
        ETH_CASE_INTENT,
        evidence_tier=evidence_tier,
        mode=TradeMode.PAPER,
        created_at=created_at,
    )
