"""S3 + 形态共振：方向/年龄/分数过滤、汇总与稳定输出。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from chart_pattern_recognition.core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.evaluation.pattern_confluence import (
    ConfluenceSample,
    ConfluenceSpec,
    ConfluenceStatus,
    find_confluence,
    render_markdown,
    summarize,
    write_report,
)
from chart_pattern_recognition.research.samples import (
    SampleOutcome,
    SampleRecord,
)


def _record(**overrides: object) -> SampleRecord:
    base: dict[str, object] = {
        "sample_id": "S3_RANGE_BREAKOUT:BTCUSDT:1h:180000",
        "hypothesis_id": "S3_RANGE_BREAKOUT",
        "version": "setup-v1",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "direction": 1,
        "trigger_index": 50,
        "trigger_time": 180_000,
        "entry": 100.0,
        "stop": 98.0,
        "target": 104.0,
        "outcome": SampleOutcome.STOP,
        "exit_index": 60,
        "exit_time": 216_000,
        "exit_price": 98.0,
        "r_net": -1.0,
        "r_gross": -1.0,
        "mfe_atr": 0.5,
        "mae_atr": 1.0,
        "label_atr": -1.0,
        "label_sign": -1,
        "bars_held": 10,
        "regime": "vol_mid/above",
        "extras": {},
    }
    base.update(overrides)
    return SampleRecord(**base)  # type: ignore[arg-type]


def _pattern(
    *,
    identifier: str = "double_bottom-1-2",
    kind: PatternKind = PatternKind.DOUBLE_BOTTOM,
    direction: PatternDirection = PatternDirection.BULLISH,
    confirmed_at: int = 50,
    end_index: int = 45,
    score: float = 0.9,
    status: PatternStatus = PatternStatus.CONFIRMED,
) -> PatternMatch:
    return PatternMatch(
        id=identifier,
        kind=kind,
        direction=direction,
        status=status,
        forming_reason=None,
        score=score,
        start_index=10,
        end_index=end_index,
        confirmed_at_index=confirmed_at,
        points=(),
        guides=(),
    )


def test_find_confluence_requires_same_direction_and_recent_confirmation() -> None:
    record = _record(direction=1)
    good = _pattern()
    opposite = _pattern(
        identifier="top",
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
    )
    future = _pattern(identifier="future", confirmed_at=51)
    old = _pattern(identifier="old", confirmed_at=49)

    exact = find_confluence(
        record, [good, opposite, future], trigger_index=50
    )
    aged = find_confluence(
        record,
        [old],
        trigger_index=50,
        spec=ConfluenceSpec(max_age_bars=1),
    )

    assert [pattern.id for pattern in exact] == ["double_bottom-1-2"]
    assert [pattern.id for pattern in aged] == ["old"]


def test_find_confluence_filters_score_and_kind() -> None:
    record = _record(direction=-1)
    low = _pattern(
        direction=PatternDirection.BEARISH,
        kind=PatternKind.DOUBLE_TOP,
        score=0.4,
    )
    high = _pattern(
        identifier="high",
        direction=PatternDirection.BEARISH,
        kind=PatternKind.DOUBLE_TOP,
        score=0.8,
    )

    assert find_confluence(record, [low, high], trigger_index=50) == (high,)
    limited = find_confluence(
        record,
        [high],
        trigger_index=50,
        spec=ConfluenceSpec(kinds=frozenset({PatternKind.DOUBLE_BOTTOM})),
    )
    assert limited == ()


def test_find_confluence_rejects_unconfirmed_and_future_end() -> None:
    record = _record()
    forming = _pattern(status=PatternStatus.FORMING)
    future_end = _pattern(identifier="later", end_index=51)

    assert find_confluence(record, [forming, future_end], trigger_index=50) == ()


def test_summarize_marks_small_sample_insufficient() -> None:
    matched = [
        ConfluenceSample(_record(r_net=+2.0, trigger_time=1), 50, (_pattern(),)),
        ConfluenceSample(
            _record(r_net=-1.0, trigger_time=2, sample_id="b"),
            50,
            (_pattern(identifier="b"),),
        ),
        ConfluenceSample(_record(r_net=+1.0, trigger_time=3, sample_id="c"), 50, ()),
    ]

    summary = summarize(matched)

    assert summary.opportunities == 3
    assert summary.matched == 2
    assert summary.mean_r == pytest.approx(0.5)
    assert summary.baseline_mean == pytest.approx(2.0 / 3.0)
    assert summary.lift == pytest.approx(0.5 - 2.0 / 3.0)
    assert summary.status is ConfluenceStatus.INSUFFICIENT
    assert summary.kind_counts == {"double_bottom": 2}


def test_summarize_enough_samples_is_descriptive() -> None:
    samples = [
        ConfluenceSample(
            _record(r_net=1.0, trigger_time=index, sample_id=str(index)),
            50,
            (_pattern(identifier=str(index)),),
        )
        for index in range(30)
    ]

    summary = summarize(samples)

    assert summary.matched == 30
    assert summary.status is ConfluenceStatus.DESCRIPTIVE
    assert summary.status_reason.startswith("n=30")


def test_render_and_write_are_stable(tmp_path: Path) -> None:
    samples = [
        ConfluenceSample(_record(r_net=+2.0, trigger_time=1), 50, (_pattern(),)),
        ConfluenceSample(_record(r_net=-1.0, trigger_time=2, sample_id="b"), 50, ()),
    ]
    summary = summarize(samples)
    first = render_markdown(
        samples,
        summary,
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="synthetic",
    )
    second = render_markdown(
        samples,
        summary,
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="synthetic",
    )

    assert first == second
    assert "INSUFFICIENT" in first
    assert "`S3_RANGE_BREAKOUT:BTCUSDT:1h:180000`" in first

    from chart_pattern_recognition.evaluation.pattern_confluence import (
        payload_to_dict,
    )

    payload = payload_to_dict(
        samples,
        summary,
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="synthetic",
    )
    markdown_path, json_path = write_report(
        tmp_path, "S3_RANGE_BREAKOUT", first, payload
    )
    decoded = json.loads(json_path.read_text(encoding="utf-8"))
    assert decoded["summary"]["matched"] == 1
    rows = decoded["samples"]
    assert isinstance(rows, list)
    first_row = cast(dict[str, object], rows[0])
    assert first_row["sample_id"] == samples[0].record.sample_id
    assert markdown_path.read_text(encoding="utf-8") == first
