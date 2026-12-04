"""短时段规律报告：基线、汇总、淘汰状态、台账投影与渲染。"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from chart_pattern_recognition.analysis.time_patterns import (
    DEFAULT_TIME_PATTERN_SPEC,
    TimeBucket,
    TimePatternCandidate,
)
from chart_pattern_recognition.evaluation.time_pattern_report import (
    Baseline,
    PatternLifecycle,
    PatternSample,
    SampleStatus,
    aggregate_samples,
    append_events,
    build_baselines,
    candidate_event,
    candidate_status,
    ledger_path,
    load_samples,
    next_beijing_date,
    render_board,
    render_markdown,
    settled_event,
    spec_hash,
)


def _bucket(
    symbol: str,
    day: date,
    hour: int,
    bucket_return: float,
) -> TimeBucket:
    entry = int(
        (
            datetime(day.year, day.month, day.day, tzinfo=UTC)
            + timedelta(hours=hour - 8)
        ).timestamp()
    )
    return TimeBucket(
        symbol=symbol,
        bucket_date=day,
        beijing_hour=hour,
        entry_time=entry,
        exit_time=entry + 3_600,
        open=100.0,
        close=100.0 * (1.0 + bucket_return),
        bucket_return=bucket_return,
    )


def _candidate(
    *,
    symbol: str = "BTCUSDT",
    day: date = date(2025, 1, 10),
    hour: int = 9,
    direction: int = 1,
    age_days: int = 1,
) -> TimePatternCandidate:
    entry = int(
        (
            datetime(day.year, day.month, day.day, tzinfo=UTC)
            + timedelta(hours=hour - 8)
        ).timestamp()
    )
    return TimePatternCandidate(
        symbol=symbol,
        bucket_date=day,
        beijing_hour=hour,
        entry_time=entry,
        exit_time=entry + 3_600,
        direction=direction,
        up_days=4 if direction == 1 else 1,
        down_days=1 if direction == 1 else 4,
        mean_return=0.008 * direction,
        directional_mean=0.008,
        age_days=age_days,
        cost=DEFAULT_TIME_PATTERN_SPEC.round_trip_cost,
    )


def _sample(
    net: float | None,
    *,
    day: date = date(2025, 1, 10),
    hour: int = 9,
    direction: int = 1,
    status: SampleStatus = SampleStatus.SETTLED,
    symbol: str = "BTCUSDT",
) -> PatternSample:
    candidate = _candidate(
        symbol=symbol,
        day=day,
        hour=hour,
        direction=direction,
    )
    return PatternSample(
        candidate_id=f"usdm:{candidate.key}",
        candidate=candidate,
        status=status,
        gross_return=None if net is None else net + candidate.cost,
        net_return=net,
        hit=None if net is None else net > 0.0,
    )


def test_spec_hash_matches_preregistration() -> None:
    fingerprint = spec_hash(DEFAULT_TIME_PATTERN_SPEC)

    assert fingerprint == "04dc52c0721dbf37"
    assert spec_hash(DEFAULT_TIME_PATTERN_SPEC, "spot") != fingerprint


def test_build_baselines_uses_same_symbol_hour() -> None:
    day = date(2025, 1, 1)
    buckets = [
        _bucket("BTCUSDT", day, 9, 0.010),
        _bucket("BTCUSDT", day + timedelta(days=1), 9, -0.005),
        _bucket("BTCUSDT", day + timedelta(days=2), 9, 0.020),
    ]

    baselines = build_baselines(buckets, DEFAULT_TIME_PATTERN_SPEC)

    baseline = baselines[("BTCUSDT", 9)]
    assert baseline.n == 3
    assert baseline.mean_return == pytest.approx(0.008333, abs=1e-6)
    assert baseline.long_hit == pytest.approx(2 / 3)
    assert baseline.short_hit == pytest.approx(1 / 3)
    assert baseline.long_net_hit == pytest.approx(2 / 3)
    assert baseline.short_net_hit == pytest.approx(1 / 3)


def test_aggregate_overall_hour_symbol_direction_age() -> None:
    samples = [
        _sample(0.010, day=date(2025, 1, 10)),
        _sample(-0.005, day=date(2025, 1, 11)),
        _sample(0.002, day=date(2025, 1, 12)),
        _sample(None, status=SampleStatus.MISSING),
        _sample(None, status=SampleStatus.PENDING),
    ]
    baselines = {
        ("BTCUSDT", 9): Baseline(
            symbol="BTCUSDT",
            beijing_hour=9,
            n=10,
            mean_return=0.0,
            long_hit=0.5,
            short_hit=0.5,
            long_net_hit=0.5,
            short_net_hit=0.5,
        )
    }

    report = aggregate_samples(
        samples,
        baselines,
        DEFAULT_TIME_PATTERN_SPEC,
        expected_symbols=1,
    )

    overall = report.overall
    assert overall.n == 3
    assert overall.missing == 1
    assert overall.pending == 1
    assert overall.days == 3
    assert overall.direction_hit == pytest.approx(2 / 3)
    assert overall.net_hit == pytest.approx(2 / 3)
    assert overall.mean_net == pytest.approx(0.002333, abs=1e-6)
    assert overall.baseline_net == pytest.approx(-0.0014)
    assert overall.lift == pytest.approx(0.003733, abs=1e-6)
    assert overall.eligible_symbols == 0, "n<30 不进入广度"
    assert overall.verdict == "NO_EDGE"

    assert len(report.by_hour) == 24
    assert report.by_hour[9].n == 3
    assert report.by_hour[9].mean_net == pytest.approx(0.002333, abs=1e-6)
    assert len(report.by_symbol) == 1
    assert report.by_symbol[0].symbol == "BTCUSDT"
    assert len(report.by_direction) == 1
    assert report.by_direction[0].direction == 1
    age_one = next(item for item in report.by_age if item.label == "1")
    assert age_one.n == 3


def test_candidate_status_rules() -> None:
    ten_losses = [
        _sample(-0.010, day=date(2025, 1, 1) + timedelta(days=index))
        for index in range(10)
    ]
    three_losses = [
        _sample(-0.010, day=date(2025, 1, 1) + timedelta(days=index))
        for index in range(5)
        if index >= 2
    ]
    mixed = [
        _sample(0.010, day=date(2025, 1, 1)),
        _sample(-0.010, day=date(2025, 1, 2)),
        _sample(0.005, day=date(2025, 1, 3)),
        _sample(-0.005, day=date(2025, 1, 4)),
        _sample(0.002, day=date(2025, 1, 5)),
    ]
    active = [
        _sample(0.010 if index % 2 == 0 else -0.002, day=date(2025, 1, 1) + timedelta(days=index))
        for index in range(10)
    ]
    low_hit = [
        _sample(0.010 if index < 8 else -0.020, day=date(2025, 1, 1) + timedelta(days=index))
        for index in range(20)
    ]

    assert candidate_status([]) is PatternLifecycle.NEW
    assert candidate_status(ten_losses) is PatternLifecycle.KILLED
    assert candidate_status(three_losses) is PatternLifecycle.KILLED
    assert candidate_status(mixed) is PatternLifecycle.WATCH
    assert candidate_status(active) is PatternLifecycle.ACTIVE
    assert candidate_status(low_hit) is PatternLifecycle.KILLED


def test_ledger_roundtrip_projection(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, "usdm", "1h")
    candidate = _candidate()
    pending = PatternSample(
        candidate_id=f"usdm:{candidate.key}",
        candidate=candidate,
        status=SampleStatus.PENDING,
        gross_return=None,
        net_return=None,
        hit=None,
    )
    settled = _sample(0.006)

    assert path == tmp_path / "transient-patterns" / "usdm_1h_ledger.jsonl"
    append_events(
        path,
        [
            candidate_event(
                "usdm",
                "1h",
                candidate,
                DEFAULT_TIME_PATTERN_SPEC,
                spec_hash(DEFAULT_TIME_PATTERN_SPEC),
            )
        ],
    )
    loaded_pending = load_samples(path)
    assert len(loaded_pending) == 1
    assert loaded_pending[0].status is SampleStatus.PENDING
    assert loaded_pending[0].candidate_id == pending.candidate_id

    append_events(
        path,
        [
            settled_event(
                "usdm",
                "1h",
                settled,
                DEFAULT_TIME_PATTERN_SPEC,
                spec_hash(DEFAULT_TIME_PATTERN_SPEC),
            ),
            settled_event(
                "usdm",
                "1h",
                settled,
                DEFAULT_TIME_PATTERN_SPEC,
                spec_hash(DEFAULT_TIME_PATTERN_SPEC),
            ),
        ],
    )
    loaded = load_samples(path)
    assert len(loaded) == 1, "同一 candidate_id 只投影最后一条"
    assert loaded[0].status is SampleStatus.SETTLED
    assert loaded[0].net_return == pytest.approx(0.006)


def test_next_beijing_date_rolls_at_midnight() -> None:
    assert next_beijing_date(
        datetime(2026, 12, 4, 3, 53, tzinfo=UTC)
    ) == date(2026, 12, 5)
    assert next_beijing_date(
        datetime(2026, 12, 4, 17, 0, tzinfo=UTC)
    ) == date(2026, 12, 6)


def test_render_markdown_contains_core_sections() -> None:
    samples = [
        _sample(0.010, day=date(2025, 1, 10)),
        _sample(-0.005, day=date(2025, 1, 11)),
    ]
    baselines = {
        ("BTCUSDT", 9): Baseline(
            symbol="BTCUSDT",
            beijing_hour=9,
            n=10,
            mean_return=0.0,
            long_hit=0.5,
            short_hit=0.5,
            long_net_hit=0.5,
            short_net_hit=0.5,
        )
    }
    report = aggregate_samples(
        samples,
        baselines,
        DEFAULT_TIME_PATTERN_SPEC,
        expected_symbols=1,
    )

    text = render_markdown(
        report,
        market="usdm",
        interval="1h",
        generated_at="2026-12-04 04:00 UTC",
        spec=DEFAULT_TIME_PATTERN_SPEC,
        fingerprint="04dc52c0721dbf37",
        data_start=date(2025, 1, 1),
        data_end=date(2026, 12, 1),
    )

    assert "短时段规律" in text
    assert "总体" in text
    assert "判定门槛" in text
    assert "按小时" in text
    assert "按品种" in text
    assert "年龄" in text
    assert "回填" in text
    assert "NO_EDGE" in text


def test_render_board_contains_candidates_and_status() -> None:
    candidate = _candidate()
    samples = [
        _sample(0.010, day=date(2025, 1, 1) + timedelta(days=index))
        for index in range(10)
    ]
    report = aggregate_samples(
        samples,
        {
            ("BTCUSDT", 9): Baseline(
                symbol="BTCUSDT",
                beijing_hour=9,
                n=10,
                mean_return=0.0,
                long_hit=0.5,
                short_hit=0.5,
                long_net_hit=0.5,
                short_net_hit=0.5,
            )
        },
        DEFAULT_TIME_PATTERN_SPEC,
        expected_symbols=1,
    )

    text = render_board(
        [candidate],
        samples,
        report,
        board_date=date(2026, 12, 5),
        market="usdm",
        interval="1h",
        spec=DEFAULT_TIME_PATTERN_SPEC,
        fingerprint="04dc52c0721dbf37",
    )

    assert "每日候选板" in text
    assert "北京小时" in text
    assert "BTCUSDT" in text
    assert "状态" in text
