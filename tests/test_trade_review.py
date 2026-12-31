"""逐笔复盘：结构重算、规则核对、原因归类与稳定输出。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.snapshot import StructureState
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.trade_review import (
    DEFAULT_REVIEW_SPEC,
    ReasonKind,
    ReviewFrame,
    follow_through,
    index_at_time,
    payload_to_dict,
    prepare_frame,
    render_markdown,
    review_sample,
    review_to_dict,
    summarize,
    write_reports,
)
from chart_pattern_recognition.research.samples import (
    SampleOutcome,
    SampleRecord,
)

_ENTRY_TIME = 50 * 3600
_LOWER_STEP = 900
_HIGHER_STEP = 14_400


def _bars(count: int, *, step: int = 3600, close: float = 100.0) -> pd.DataFrame:
    times = np.arange(count, dtype=np.int64) * step
    values = np.full(count, close, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": times,
            "open": values,
            "high": values + 0.5,
            "low": values - 0.5,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(5, None, 110.0, PivotKind.HIGH, True, 10),
        ZigzagPivot(15, None, 100.0, PivotKind.LOW, True, 20),
        ZigzagPivot(25, None, 109.0, PivotKind.HIGH, True, 30),
        ZigzagPivot(35, None, 101.0, PivotKind.LOW, True, 40),
        ZigzagPivot(45, None, 102.0, PivotKind.LOW, True, 50),
    )


def _frame(
    bars: pd.DataFrame,
    pivots: tuple[ZigzagPivot, ...],
    *,
    interval: str = "1h",
    atr: float = 2.0,
    ema: float = 100.0,
) -> ReviewFrame:
    count = len(bars)
    return ReviewFrame(
        interval=interval,
        bars=bars,
        pivots=pivots,
        atr=np.full(count, atr, dtype=np.float64),
        ema=np.full(count, ema, dtype=np.float64),
    )


def _lower_frame() -> ReviewFrame:
    bars = _bars(300, step=_LOWER_STEP, close=115.0)
    pivots = (
        ZigzagPivot(10, None, 90.0, PivotKind.LOW, True, 15),
        ZigzagPivot(20, None, 100.0, PivotKind.HIGH, True, 25),
        ZigzagPivot(30, None, 95.0, PivotKind.LOW, True, 35),
        ZigzagPivot(40, None, 110.0, PivotKind.HIGH, True, 45),
    )
    return _frame(bars, pivots, interval="15m", atr=1.0, ema=100.0)


def _higher_frame() -> ReviewFrame:
    bars = _bars(20, step=_HIGHER_STEP, close=90.0)
    pivots = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 2),
        ZigzagPivot(2, None, 100.0, PivotKind.HIGH, True, 3),
        ZigzagPivot(3, None, 85.0, PivotKind.LOW, True, 4),
        ZigzagPivot(4, None, 95.0, PivotKind.HIGH, True, 5),
    )
    return _frame(bars, pivots, interval="4h", atr=2.0, ema=100.0)


def _record(**overrides: object) -> SampleRecord:
    base: dict[str, object] = {
        "sample_id": "S3_RANGE_BREAKOUT:BTCUSDT:1h:180000",
        "hypothesis_id": "S3_RANGE_BREAKOUT",
        "version": "setup-v1",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "direction": 1,
        "trigger_index": 50,
        "trigger_time": _ENTRY_TIME,
        "entry": 115.0,
        "stop": 113.0,
        "target": 119.0,
        "outcome": SampleOutcome.TARGET,
        "exit_index": 53,
        "exit_time": 53 * 3600,
        "exit_price": 119.0,
        "r_net": 1.85,
        "r_gross": 2.0,
        "mfe_atr": 2.25,
        "mae_atr": 0.05,
        "label_atr": 2.0,
        "label_sign": 1,
        "bars_held": 3,
        "regime": "vol_mid/above",
        "state": "range",
        "range_shape": "mixed",
        "range_location": "breakout_up",
        "width_atr": 5.0,
        "distance_to_boundary_atr": 5.0,
        "pivot_kind": "low",
        "extras": {
            "range_high": 110.0,
            "range_low": 100.0,
            "atr_at_entry": 2.0,
            "ema_side": "above",
        },
    }
    base.update(overrides)
    return SampleRecord(**base)  # type: ignore[arg-type]


def _profit_entry() -> ReviewFrame:
    bars = _bars(80, close=100.0)
    bars.loc[50, ["open", "high", "low", "close"]] = [114.0, 115.2, 113.8, 115.0]
    bars.loc[51, ["open", "high", "low", "close"]] = [115.0, 116.0, 114.0, 115.5]
    bars.loc[52, ["open", "high", "low", "close"]] = [115.5, 117.0, 115.0, 116.0]
    bars.loc[53, ["open", "high", "low", "close"]] = [116.0, 119.5, 115.8, 118.5]
    return _frame(bars, _pivots())


def _loss_entry() -> ReviewFrame:
    bars = _bars(80, close=100.0)
    bars.loc[50, ["open", "high", "low", "close"]] = [110.5, 111.9, 110.4, 111.4]
    bars.loc[51, ["open", "high", "low", "close"]] = [111.4, 111.9, 109.5, 109.8]
    bars.loc[52, ["open", "high", "low", "close"]] = [109.8, 110.2, 109.3, 109.9]
    bars.loc[53, ["open", "high", "low", "close"]] = [109.9, 110.1, 109.7, 110.0]
    return _frame(bars, _pivots())


def test_prepare_frame_computes_aligned_series_without_mutating_input() -> None:
    bars = _bars(320, close=100.0)
    original = bars.copy(deep=True)
    frame = prepare_frame(bars, "1h")

    assert len(frame.bars) == 320
    assert frame.atr.shape == (320,)
    assert frame.ema.shape == (320,)
    assert isinstance(frame.pivots, tuple)
    pd.testing.assert_frame_equal(bars, original)


def test_prepare_frame_rejects_missing_time_column() -> None:
    bars = _bars(50).drop(columns=["time"])
    with pytest.raises(ValueError, match="time"):
        prepare_frame(bars, "1h")


def test_index_at_time_exact_and_missing() -> None:
    frame = _profit_entry()
    assert index_at_time(frame, _ENTRY_TIME) == 50
    with pytest.raises(LookupError, match="找不到时间"):
        index_at_time(frame, _ENTRY_TIME + 1)


def test_follow_through_prefers_stop_when_bar_hits_both() -> None:
    bars = _bars(4, close=100.0)
    bars.loc[1, ["open", "high", "low", "close"]] = [100.0, 106.0, 98.0, 99.0]
    frame = _frame(bars, ())
    follow = follow_through(
        frame,
        start_index=0,
        end_index=2,
        direction=1,
        stop=98.5,
        target=104.0,
        range_high=100.0,
        range_low=90.0,
    )
    assert follow.bars_to_stop_wick == 1
    assert follow.bars_to_target_wick == 1
    assert follow.bars_to_reentry == 1
    assert follow.bars_to_stop_close is None
    assert follow.mfe_atr is not None and follow.mfe_atr > 2.0


def test_review_profit_passes_rules_and_reports_causes() -> None:
    review = review_sample(
        _record(),
        _profit_entry(),
        lower=_lower_frame(),
        higher=_higher_frame(),
    )

    assert review.entry_index == 50
    assert all(check.passed for check in review.checks), [
        (check.name, check.detail) for check in review.checks if not check.passed
    ]
    assert review.breakout.extension_atr == pytest.approx(2.5)
    codes = {reason.code for reason in review.reasons}
    assert {"fast_target", "clean_breakout", "lower_tf_aligned"} <= codes
    assert {"late_entry", "htf_counter"} <= codes
    assert review.entry.follow is not None
    assert review.entry.follow.bars_to_target_wick == 3
    assert review.lower is not None
    assert review.lower.state is StructureState.UPTREND
    assert review.higher is not None
    assert review.higher.state is StructureState.DOWNTREND


def test_review_loss_finds_reentry_wick_and_no_follow_through() -> None:
    record = _record(
        entry=111.4,
        stop=109.4,
        target=115.4,
        outcome=SampleOutcome.STOP,
        exit_index=52,
        exit_time=52 * 3600,
        exit_price=109.4,
        r_net=-1.1,
        r_gross=-1.0,
        mfe_atr=0.25,
        mae_atr=1.05,
        label_atr=0.4,
        label_sign=1,
        bars_held=2,
    )
    lower_bars = _bars(300, step=_LOWER_STEP, close=110.0)
    lower_bars.loc[207, ["open", "high", "low", "close"]] = [
        110.0,
        110.1,
        109.3,
        109.8,
    ]
    lower = _frame(
        lower_bars,
        (
            ZigzagPivot(10, None, 90.0, PivotKind.LOW, True, 15),
            ZigzagPivot(20, None, 100.0, PivotKind.HIGH, True, 25),
            ZigzagPivot(30, None, 95.0, PivotKind.LOW, True, 35),
            ZigzagPivot(40, None, 110.0, PivotKind.HIGH, True, 45),
        ),
        interval="15m",
        atr=1.0,
        ema=100.0,
    )
    review = review_sample(record, _loss_entry(), lower=lower)

    assert all(check.passed for check in review.checks), [
        (check.name, check.detail) for check in review.checks if not check.passed
    ]
    codes = {reason.code for reason in review.reasons}
    assert {
        "wick_stop",
        "reentry_invalidation",
        "no_follow_through",
        "segment_favorable_but_stopped",
        "lower_tf_wick_stop",
        "stop_inside_range",
    } <= codes
    assert review.breakout.stop_vs_boundary_atr == pytest.approx(-0.3)
    assert review.entry.follow is not None
    assert review.entry.follow.bars_to_reentry == 1
    assert review.entry.follow.bars_to_stop_wick == 2
    assert review.entry.follow.bars_to_stop_close is None


def test_review_detects_entry_price_drift() -> None:
    record = _record(entry=114.0, stop=112.0, target=118.0)
    review = review_sample(record, _profit_entry())
    failed = {check.name for check in review.checks if not check.passed}
    assert failed == {"entry_is_close"}


def test_summarize_counts_loss_patterns() -> None:
    profit = review_sample(_record(), _profit_entry(), lower=_lower_frame())
    loss_record = _record(
        entry=111.4,
        stop=109.4,
        target=115.4,
        outcome=SampleOutcome.STOP,
        exit_index=52,
        exit_time=52 * 3600,
        exit_price=109.4,
        r_net=-1.1,
        r_gross=-1.0,
        mfe_atr=0.25,
        mae_atr=1.05,
        label_atr=-0.4,
        label_sign=-1,
        bars_held=2,
    )
    loss = review_sample(loss_record, _loss_entry())
    summary = summarize((profit, loss))

    assert summary.count == 2
    assert summary.wins == 1
    assert summary.losses == 1
    assert summary.mean_r == pytest.approx((1.85 - 1.1) / 2)
    assert summary.wick_stops == 1
    assert summary.reentry_losses == 1
    assert summary.segment_adverse_losses == 1
    assert summary.reproduced == 2
    assert summary.failed_checks == 0


def test_render_markdown_is_stable_and_contains_core_sections() -> None:
    review = review_sample(
        _record(),
        _profit_entry(),
        lower=_lower_frame(),
        higher=_higher_frame(),
    )
    first = render_markdown(
        [review],
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="evidence/samples/S3_RANGE_BREAKOUT.jsonl",
    )
    second = render_markdown(
        [review],
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="evidence/samples/S3_RANGE_BREAKOUT.jsonl",
    )

    assert first == second
    for text in ("## 汇总", "### 规则核对", "### 低周期（15m）", "`fast_target`"):
        assert text in first
    assert "失败" not in first.split("### 规则核对")[1].split("### 前后 K 线")[0]


def test_payload_and_writer_round_trip(tmp_path: Path) -> None:
    review = review_sample(_record(), _profit_entry())
    payload = payload_to_dict(
        [review],
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="evidence/samples/S3_RANGE_BREAKOUT.jsonl",
        spec=DEFAULT_REVIEW_SPEC,
    )
    markdown = render_markdown(
        [review],
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="evidence/samples/S3_RANGE_BREAKOUT.jsonl",
    )
    markdown_path, json_path = write_reports(
        tmp_path, "S3_RANGE_BREAKOUT", markdown, payload
    )

    assert markdown_path.read_text(encoding="utf-8") == markdown
    decoded = json.loads(json_path.read_text(encoding="utf-8"))
    assert decoded["hypothesis_id"] == "S3_RANGE_BREAKOUT"
    assert decoded["samples"][0]["sample_id"] == review.record.sample_id
    assert decoded["samples"][0]["checks"]
    assert decoded["samples"][0]["reasons"]

    write_reports(tmp_path, "S3_RANGE_BREAKOUT", markdown, payload)
    assert json.loads(json_path.read_text(encoding="utf-8")) == decoded


def test_follow_through_rejects_bad_start() -> None:
    frame = _profit_entry()
    with pytest.raises(ValueError, match="start_index"):
        follow_through(
            frame,
            start_index=999,
            end_index=999,
            direction=1,
            stop=1.0,
            target=2.0,
            range_high=1.0,
            range_low=0.0,
        )


def test_review_timeout_loss_without_barrier_gets_fallback_reason() -> None:
    record = _record(
        outcome=SampleOutcome.TIMEOUT,
        exit_index=55,
        exit_time=55 * 3600,
        exit_price=115.0,
        r_net=-0.2,
        r_gross=-0.1,
        mfe_atr=0.2,
        mae_atr=0.3,
        label_atr=0.3,
        label_sign=1,
        bars_held=5,
    )
    frame = _profit_entry()
    frame.bars.loc[54:60, ["open", "high", "low", "close"]] = [
        115.0,
        115.5,
        114.5,
        115.0,
    ]
    review = review_sample(record, frame)
    codes = {reason.code for reason in review.reasons}
    assert "unclassified_loss" in codes


def test_review_to_dict_serializes_enums() -> None:
    review = review_sample(_record(), _profit_entry())
    data = review_to_dict(review)
    assert data["outcome"] == "target"
    structure = data["structure"]
    assert isinstance(structure, dict)
    assert cast(dict[str, object], structure)["state"] == "range"
    reasons = data["reasons"]
    assert isinstance(reasons, list)
    kinds = {
        cast(dict[str, object], item)["kind"]
        for item in cast(list[object], reasons)
        if isinstance(item, dict)
    }
    assert ReasonKind.PROFIT.value in kinds
