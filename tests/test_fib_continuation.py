"""`fib-continuation-v1` 的规则层测试。

口径见 `.memory/48-preregistration-fib-continuation.md`。这些测试只验证
"计划怎么算""屏障怎么判""对照怎么配"，不验证行情结论。
"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.fib_retrace_stats import FibRetraceEvent
from chart_pattern_recognition.evaluation.fib_continuation import (
    ContinuationSpec,
    StrategyFrame,
    block_bootstrap_mean,
    contrast_events,
    control_mean,
    evaluate_rows,
    fingerprint,
    plan_for_event,
    summarize,
    treatment_events,
    verdict,
)

_SPEC = ContinuationSpec()


def _event(
    *,
    direction: int,
    base_end: float,
    retrace_end: float,
    ratio: float,
    confirm: int = 5,
) -> FibRetraceEvent:
    return FibRetraceEvent(
        direction=direction,
        base_start_price=base_end - direction * 10.0,
        base_end_price=base_end,
        retrace_end_price=retrace_end,
        ratio=ratio,
        bucket="0~0.5",
        confirm_index=confirm,
        strokes=(),
    )


def _frame(n: int = 200) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    close = np.full(n, 100.0)
    atr = np.full(n, 2.0)
    return high, low, close, atr


# --- 指纹 ---------------------------------------------------------------


def test_fingerprint_is_stable_and_changes_with_structural_params() -> None:
    same = ContinuationSpec()
    assert fingerprint(same) == fingerprint(_SPEC)
    changed = ContinuationSpec(target_r=3.0)
    assert fingerprint(changed) != fingerprint(_SPEC)


# --- 计划几何 -----------------------------------------------------------


def test_short_plan_uses_retrace_high_plus_buffer() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3)
    _high, _low, close, atr = _frame()
    close = close.copy()
    close[5] = 100.0
    plan = plan_for_event(event, close, atr, _SPEC)
    assert plan is not None
    assert plan.direction == -1
    assert plan.entry == pytest.approx(100.0)
    assert plan.stop == pytest.approx(104.5), "结构止损必须是反弹高点 + 0.25 ATR"
    assert plan.risk == pytest.approx(4.5)
    assert plan.target == pytest.approx(91.0), "2R 目标 = 入场 − 2 × 风险"
    assert plan.cost_r == pytest.approx(100.0 * 0.0014 / 4.5)


def test_long_plan_mirrors_short_geometry() -> None:
    event = _event(direction=1, base_end=110.0, retrace_end=96.0, ratio=0.3)
    _high, _low, close, atr = _frame()
    close = close.copy()
    close[5] = 100.0
    plan = plan_for_event(event, close, atr, _SPEC)
    assert plan is not None
    assert plan.stop == pytest.approx(95.5)
    assert plan.risk == pytest.approx(4.5)
    assert plan.target == pytest.approx(109.0)


def test_stop_is_widened_to_one_atr_when_structure_is_too_tight() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=100.5, ratio=0.1)
    _high, _low, close, atr = _frame()
    close = close.copy()
    close[5] = 100.0
    plan = plan_for_event(event, close, atr, _SPEC)
    assert plan is not None, "结构距离 0.5 ATR 太窄，应加宽而不是跳过"
    assert plan.stop == pytest.approx(102.0)
    assert plan.risk == pytest.approx(2.0), "加宽后风险正好 1 ATR"


def test_plan_returns_none_when_atr_or_index_is_invalid() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3)
    _high, _low, close, atr = _frame()
    close = close.copy()
    close[5] = 100.0
    atr = atr.copy()
    atr[5] = 0.0
    assert plan_for_event(event, close, atr, _SPEC) is None


# --- 分桶与对照 ---------------------------------------------------------


def test_treatment_and_contrast_are_disjoint_and_ordered() -> None:
    events = (
        _event(direction=-1, base_end=90.0, retrace_end=94.0, ratio=0.3),
        _event(direction=-1, base_end=90.0, retrace_end=100.0, ratio=0.7),
        _event(direction=-1, base_end=90.0, retrace_end=112.0, ratio=1.2),
    )
    treatment = treatment_events(events, _SPEC)
    contrast = contrast_events(events, _SPEC)
    assert [event.ratio for event in treatment] == [0.3]
    assert [event.ratio for event in contrast] == [1.2]


def test_controls_keep_absolute_risk_and_are_reproducible() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3)
    high, low, close, atr = _frame()
    close = close.copy()
    close[5] = 100.0
    plan = plan_for_event(event, close, atr, _SPEC)
    assert plan is not None
    first = control_mean(
        high,
        low,
        close,
        trigger_index=5,
        plan=plan,
        spec=_SPEC,
        rng=np.random.default_rng(7),
    )
    second = control_mean(
        high,
        low,
        close,
        trigger_index=5,
        plan=plan,
        spec=_SPEC,
        rng=np.random.default_rng(7),
    )
    assert first is not None
    assert first == pytest.approx(second)


def test_control_mean_is_none_when_no_valid_bar_exists() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3)
    high = np.full(62, 101.0)
    low = np.full(62, 99.0)
    close = np.full(62, 100.0)
    atr = np.full(62, 2.0)
    plan = plan_for_event(event, close, atr, _SPEC)
    assert plan is not None
    assert (
        control_mean(
            high,
            low,
            close,
            trigger_index=5,
            plan=plan,
            spec=_SPEC,
            rng=np.random.default_rng(7),
        )
        is None
    )


# --- 统计 ---------------------------------------------------------------


def test_block_bootstrap_is_reproducible_and_brackets_mean() -> None:
    values = np.array([0.5, -0.4, 0.3, 0.1, -0.2, 0.8])
    times = np.array([0, 3600, 7200, 10800, 14400, 18000])
    first = block_bootstrap_mean(values, times, 3600, 500, 11)
    second = block_bootstrap_mean(values, times, 3600, 500, 11)
    assert first == second
    mean, low, high = first
    assert mean == pytest.approx(float(values.mean()))
    assert low <= mean <= high


def test_verdict_kills_when_excess_interval_touches_zero() -> None:
    assert (
        verdict(
            n=200, symbols=8, positive_symbols=7, excess=0.08, low=-0.01, high=0.17
        )
        == "KILLED"
    )
    assert (
        verdict(
            n=200, symbols=8, positive_symbols=7, excess=0.18, low=0.05, high=0.31
        )
        == "SURVIVES"
    )
    assert (
        verdict(
            n=40, symbols=8, positive_symbols=7, excess=0.4, low=0.1, high=0.7
        )
        == "INSUFFICIENT"
    )


# --- 行构造 -------------------------------------------------------------


def test_evaluate_rows_skips_events_without_enough_forward_bars() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3, confirm=195)
    frame = StrategyFrame(
        high=np.full(200, 101.0),
        low=np.full(200, 99.0),
        close=np.full(200, 100.0),
        atr=np.full(200, 2.0),
        times=np.full(200, 1_700_000_000, dtype=np.int64),
    )
    rows = evaluate_rows(
        {"BTC": frame},
        {"BTC": (event,)},
        _SPEC,
        holdout_start=0,
    )
    assert rows == (), "距数据末尾不足 61 根的事件必须整笔丢弃"


def test_evaluate_rows_records_exit_kind() -> None:
    event = _event(direction=-1, base_end=90.0, retrace_end=104.0, ratio=0.3, confirm=5)
    high = np.full(200, 101.0)
    low = np.full(200, 99.0)
    low[6] = 90.0
    close = np.full(200, 100.0)
    atr = np.full(200, 2.0)
    frame = StrategyFrame(
        high=high,
        low=low,
        close=close,
        atr=atr,
        times=np.arange(200, dtype=np.int64) * 3600,
    )
    rows = evaluate_rows({"BTC": frame}, {"BTC": (event,)}, _SPEC, holdout_start=0)
    assert len(rows) == 1
    assert rows[0].kind == "target"


def test_summarize_reports_excess_and_counts() -> None:
    summary = summarize(
        symbol="BTC",
        segment="holdout",
        arm="treatment",
        net=np.array([0.5, 0.2, -0.4, 0.1]),
        control=np.array([0.0, 0.0, 0.0, 0.0]),
        times=np.array([0, 3600, 7200, 10800], dtype=np.int64),
        spec=ContinuationSpec(bootstrap_reps=200),
    )
    assert summary.n == 4
    assert summary.mean == pytest.approx(0.1)
    assert summary.control_mean == pytest.approx(0.0)
    assert summary.excess == pytest.approx(0.1)
