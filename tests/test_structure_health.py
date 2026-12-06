"""SHI v1：状态机分档、比例边界、小笔过滤与输入校验。"""

from __future__ import annotations

import math

import pytest

from chart_pattern_recognition.analysis.structure_health import (
    Grade,
    StructureSpec,
    StructureState,
    structure_state,
)


def _down(
    live_extreme: float,
    *,
    atr: float = 1.0,
    base_start: float = 110.0,
    base_end: float = 100.0,
    retrace_active: bool = True,
) -> StructureState:
    """下降笔 H=110 / L=100；反弹从 L 向上。"""
    return structure_state(
        base_start=base_start,
        base_end=base_end,
        live_extreme=live_extreme,
        atr=atr,
        side=-1,
        retrace_active=retrace_active,
    )


def test_healthy_below_watch_ratio() -> None:
    state = _down(103.0)
    assert state.ratio_live == pytest.approx(0.3)
    assert state.grade is Grade.HEALTHY


def test_watch_ratio_is_left_closed_at_half() -> None:
    assert _down(105.0).grade is Grade.WATCH, "0.5 应进入 watch"
    assert _down(104.9).grade is Grade.HEALTHY, "0.49 应仍是 healthy"


def test_alert_between_alert_and_full() -> None:
    assert _down(108.0).grade is Grade.ALERT, "0.8 应进入 alert"
    assert _down(107.8).grade is Grade.WATCH, "0.78 应仍是 watch"


def test_full_retrace_and_beyond_is_failed() -> None:
    assert _down(110.0).grade is Grade.FAILED, "1.0 应判失效"
    assert _down(111.0).grade is Grade.FAILED, "超过 1.0 仍是失效"


def test_negative_ratio_means_base_stroke_extends() -> None:
    state = _down(99.0)
    assert state.ratio_live == pytest.approx(-0.1)
    assert state.grade is Grade.HEALTHY, "原笔继续延伸应视为最健康"


def test_stroke_below_min_amplitude_is_invalid() -> None:
    state = _down(101.0, base_start=103.0)
    assert state.amplitude_atr == pytest.approx(3.0)
    assert state.grade is Grade.INVALID, "3 ATR 的小笔不参与结构判断"


def test_exactly_min_amplitude_is_still_valid() -> None:
    state = _down(101.0, base_start=104.0)
    assert state.amplitude_atr == pytest.approx(4.0)
    assert state.grade is Grade.HEALTHY, "正好 4 ATR 不应被判无效"


def test_pending_takes_priority_over_invalid() -> None:
    state = _down(101.0, base_start=103.0, retrace_active=False)
    assert state.grade is Grade.PENDING


def test_upper_direction_mirrors_lower() -> None:
    healthy = structure_state(
        base_start=100.0,
        base_end=110.0,
        live_extreme=107.0,
        atr=1.0,
        side=1,
    )
    assert healthy.ratio_live == pytest.approx(0.3)
    assert healthy.grade is Grade.HEALTHY
    failed = structure_state(
        base_start=100.0,
        base_end=110.0,
        live_extreme=99.0,
        atr=1.0,
        side=1,
    )
    assert failed.ratio_live == pytest.approx(1.1)
    assert failed.grade is Grade.FAILED


def test_rejects_unknown_direction() -> None:
    with pytest.raises(ValueError, match="side"):
        structure_state(
            base_start=110.0,
            base_end=100.0,
            live_extreme=103.0,
            atr=1.0,
            side=0,
        )


def test_rejects_non_positive_or_non_finite_atr() -> None:
    with pytest.raises(ValueError, match="atr"):
        _down(103.0, atr=0.0)
    with pytest.raises(ValueError, match="atr"):
        _down(103.0, atr=math.nan)


def test_rejects_flat_or_inverted_stroke() -> None:
    with pytest.raises(ValueError, match="base_start"):
        _down(103.0, base_start=100.0, base_end=100.0)
    with pytest.raises(ValueError, match="base_start"):
        _down(103.0, base_start=99.0, base_end=100.0)


def test_rejects_non_finite_price() -> None:
    with pytest.raises(ValueError, match="有限"):
        _down(math.inf)


def test_spec_requires_ordered_levels() -> None:
    with pytest.raises(ValueError, match="watch_ratio"):
        StructureSpec(watch_ratio=0.8, alert_ratio=0.5)


def test_survival_is_unset_in_v1() -> None:
    assert _down(103.0).survival is None
