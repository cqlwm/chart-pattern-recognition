"""H1 假设注册测试。"""

from __future__ import annotations

from chart_pattern_recognition.analysis.hypotheses import (
    H1_MTF_REVERSAL,
    HYPOTHESES,
    HypothesisId,
    HypothesisStatus,
    get_hypothesis,
)


def test_h1_is_registered_as_insufficient_case_study() -> None:
    hypothesis = H1_MTF_REVERSAL

    assert hypothesis.id is HypothesisId.H1_MTF_REVERSAL
    assert hypothesis.version == "mtf-reversal-v1"
    assert hypothesis.status is HypothesisStatus.INSUFFICIENT
    assert hypothesis.paper_only is True
    assert hypothesis.evidence_ref == "case:eth-2026-10-27"
    assert HYPOTHESES[HypothesisId.H1_MTF_REVERSAL] is hypothesis


def test_get_hypothesis() -> None:
    assert get_hypothesis(HypothesisId.H1_MTF_REVERSAL) is H1_MTF_REVERSAL
