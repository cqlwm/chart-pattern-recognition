"""假设说明书：入场/出场/失效文本与参数来源。"""

from __future__ import annotations

from chart_pattern_recognition.analysis.setups import SetupId
from chart_pattern_recognition.evaluation.playbook import HypothesisDoc, describe


def _text(doc: HypothesisDoc) -> str:
    return " ".join([doc.summary, *doc.entry, *doc.exit, *doc.invalidation])


def test_setup_docs_cover_entry_and_exit() -> None:
    for setup_id in SetupId:
        doc = describe(setup_id.value, "setup-v1")
        assert doc.entry and doc.entry != ("—",), setup_id
        assert doc.exit and doc.exit != ("—",), setup_id
        assert "止损" in _text(doc)
        assert "目标" in _text(doc)


def test_s1_mentions_ema_and_close_entry() -> None:
    doc = describe(SetupId.TREND_PULLBACK.value, "setup-v1")

    assert "EMA200" in _text(doc)
    assert "收盘" in _text(doc)
    assert doc.params["tp_atr"] == 2.0
    assert doc.params["sl_atr"] == 1.0


def test_s2_and_s3_are_opposite_reads_of_range() -> None:
    s2 = describe(SetupId.RANGE_REVERSAL.value, "setup-v1")
    s3 = describe(SetupId.RANGE_BREAKOUT.value, "setup-v1")

    assert "向区间内" in s2.title or "区间内" in _text(s2)
    assert "突破" in s3.title
    assert "0.5 ATR" in _text(s2)
    assert "0.25 ATR" in _text(s3)


def test_h3_uses_registered_params() -> None:
    doc = describe("H3_ZONE_ENTRY", "zone-entry-v1")

    assert "38.2%–61.8%" in _text(doc)
    assert "1.5 ATR" in _text(doc)
    assert doc.params["stop_atr"] == 1.5


def test_generated_doc_uses_evidence_params() -> None:
    doc = describe(
        "generated-zone-v1:zone_entry:abcdef12",
        "generated-zone-v1",
        {"params": {"depth_min": 0.5, "depth_max": 0.618, "stop_atr": 1.0,
                    "leg_min_atr": 2.0, "leg_max_atr": 12.0,
                    "swing_min_atr": 1.0, "target_leg_mult": 2.0}},
    )

    assert "50.0%–61.8%" in _text(doc)
    assert "1 ATR" in _text(doc)
    assert "2 × 腿长" in _text(doc)
    assert "discovery" in _text(doc)
    assert "未进入 holdout" in _text(doc)


def test_h1_uses_registered_case_text() -> None:
    doc = describe("H1_MTF_REVERSAL", "mtf-reversal-v1")

    assert "case_study" in doc.source
    assert doc.exit
    assert doc.invalidation


def test_unknown_hypothesis_has_explicit_fallback() -> None:
    doc = describe("MADE_UP", "unknown-family")

    assert doc.title == "MADE_UP"
    assert doc.source == "未注册"
    assert "没有注册说明书" in doc.summary
