"""P3-paper 交易卡测试：paper/live 门禁、卡身份与 JSONL。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from chart_pattern_recognition.analysis.cases import (
    ETH_CASE_INTENT,
    eth_case_card,
)
from chart_pattern_recognition.analysis.trade_card import (
    PaperTradeLog,
    TradeMode,
    build_trade_card,
    card_to_dict,
)


def test_eth_case_is_a_paper_card() -> None:
    card = eth_case_card()

    assert card.mode is TradeMode.PAPER
    assert card.evidence_tier == "INSUFFICIENT"
    assert card.direction == 1
    assert card.risk == pytest.approx(32.0)
    assert card.reward == pytest.approx(465.0)
    assert card.r_multiple == pytest.approx(465.0 / 32.0)
    assert card.warning == "paper only / unvalidated"
    assert len(card.card_id) == 16


def test_live_requires_tier_a_or_b() -> None:
    with pytest.raises(ValueError, match="evidence_tier"):
        build_trade_card(
            ETH_CASE_INTENT,
            evidence_tier="C",
            mode=TradeMode.LIVE,
        )
    with pytest.raises(ValueError, match="evidence_tier"):
        build_trade_card(
            ETH_CASE_INTENT,
            evidence_tier="INSUFFICIENT",
            mode=TradeMode.LIVE,
        )

    live = build_trade_card(
        ETH_CASE_INTENT,
        evidence_tier="A",
        mode=TradeMode.LIVE,
    )

    assert live.mode is TradeMode.LIVE
    assert live.warning is None


def test_card_id_is_stable_and_mode_sensitive() -> None:
    first = eth_case_card()
    second = eth_case_card()
    live = build_trade_card(
        ETH_CASE_INTENT,
        evidence_tier="INSUFFICIENT",
        mode=TradeMode.PAPER,
    )

    assert first.card_id == second.card_id == live.card_id
    assert first.card_id != build_trade_card(
        ETH_CASE_INTENT,
        evidence_tier="A",
        mode=TradeMode.LIVE,
    ).card_id


def test_invalid_direction_or_prices_raise() -> None:
    with pytest.raises(ValueError, match="做多"):
        build_trade_card(
            replace(ETH_CASE_INTENT, stop_price=2311.0),
            evidence_tier="INSUFFICIENT",
            mode=TradeMode.PAPER,
        )
    with pytest.raises(ValueError, match="direction"):
        build_trade_card(
            replace(ETH_CASE_INTENT, direction=0),
            evidence_tier="INSUFFICIENT",
            mode=TradeMode.PAPER,
        )


def test_short_mirror_is_valid() -> None:
    short = replace(
        ETH_CASE_INTENT,
        direction=-1,
        entry_price=2310.0,
        stop_price=2342.0,
        target_price=1845.0,
    )
    card = build_trade_card(
        short,
        evidence_tier="INSUFFICIENT",
        mode=TradeMode.PAPER,
    )

    assert card.direction == -1
    assert card.risk == pytest.approx(32.0)
    assert card.reward == pytest.approx(465.0)


def test_paper_log_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "paper.jsonl"
    log = PaperTradeLog(path)
    card = eth_case_card()

    log.append(card)

    assert log.read_all() == [card]
    assert card_to_dict(card)["mode"] == "paper"


def test_paper_log_rejects_live_and_bad_line(tmp_path: Path) -> None:
    log = PaperTradeLog(tmp_path / "paper.jsonl")
    live = build_trade_card(
        ETH_CASE_INTENT,
        evidence_tier="A",
        mode=TradeMode.LIVE,
    )
    with pytest.raises(ValueError, match="paper"):
        log.append(live)

    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        PaperTradeLog(bad).read_all()
