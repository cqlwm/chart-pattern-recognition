"""短时段规律：北京时间桶、5 日同向候选、年龄与成本结算。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from chart_pattern_recognition.analysis.time_patterns import (
    DEFAULT_TIME_PATTERN_SPEC,
    SettlementStatus,
    TimeBucket,
    TimePatternSpec,
    build_buckets,
    generate_candidates,
    settle_candidate,
    settle_candidates,
)


def _utc_ts(year: int, month: int, day: int, hour: int) -> int:
    return int(datetime(year, month, day, hour, tzinfo=UTC).timestamp())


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


def _daily_buckets(
    start: date,
    returns: Sequence[float],
    *,
    symbol: str = "BTCUSDT",
    hour: int = 9,
) -> list[TimeBucket]:
    return [
        _bucket(symbol, start + timedelta(days=index), hour, value)
        for index, value in enumerate(returns)
    ]


def test_build_buckets_maps_utc_to_beijing_date_and_hour() -> None:
    times = np.array(
        [
            _utc_ts(2025, 1, 1, 0),
            _utc_ts(2025, 1, 1, 16),
            _utc_ts(2025, 1, 2, 0),
        ],
        dtype=np.int64,
    )
    opens = np.array([100.0, 200.0, 300.0])
    closes = np.array([101.0, 198.0, 303.0])

    buckets = build_buckets("BTCUSDT", times, opens, closes)

    assert len(buckets) == 3
    assert buckets[0].bucket_date == date(2025, 1, 1)
    assert buckets[0].beijing_hour == 8
    assert buckets[0].entry_time == times[0]
    assert buckets[0].exit_time == times[0] + 3_600
    assert buckets[0].bucket_return == pytest.approx(0.01)
    assert buckets[1].bucket_date == date(2025, 1, 2), "UTC 16:00 = 北京次日 00:00"
    assert buckets[1].beijing_hour == 0
    assert buckets[1].bucket_return == pytest.approx(-0.01)
    assert buckets[2].bucket_date == date(2025, 1, 2)
    assert buckets[2].beijing_hour == 8
    assert buckets[2].bucket_return == pytest.approx(0.01)


def test_build_buckets_keeps_last_duplicate_and_skips_invalid_prices() -> None:
    times = np.array(
        [
            _utc_ts(2025, 1, 1, 0),
            _utc_ts(2025, 1, 1, 0),
            _utc_ts(2025, 1, 1, 1),
        ],
        dtype=np.int64,
    )
    opens = np.array([100.0, 100.0, 0.0])
    closes = np.array([101.0, 102.0, 103.0])

    buckets = build_buckets("BTCUSDT", times, opens, closes)

    assert len(buckets) == 1, "同一桶只保留最后一根，非法价格跳过"
    assert buckets[0].bucket_return == pytest.approx(0.02)


def test_generate_candidates_long_when_four_of_five_up() -> None:
    start = date(2025, 1, 1)
    lookback = [0.010, 0.012, 0.008, 0.011, -0.002]
    buckets = _daily_buckets(start, [*lookback, 0.003])

    candidates = generate_candidates(buckets)

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.symbol == "BTCUSDT"
    assert candidate.bucket_date == date(2025, 1, 6)
    assert candidate.beijing_hour == 9
    assert candidate.direction == 1
    assert candidate.up_days == 4
    assert candidate.down_days == 1
    assert candidate.mean_return == pytest.approx(sum(lookback) / 5)
    assert candidate.directional_mean == pytest.approx(sum(lookback) / 5)
    assert candidate.age_days == 1
    assert candidate.cost == pytest.approx(0.0014)
    assert candidate.key == "BTCUSDT:2025-01-06:09"


def test_generate_candidates_short_when_four_of_five_down() -> None:
    start = date(2025, 1, 1)
    lookback = [-0.010, -0.012, -0.008, -0.011, 0.002]
    buckets = _daily_buckets(start, [*lookback, -0.003])

    candidates = generate_candidates(buckets)

    assert len(candidates) == 1
    assert candidates[0].direction == -1
    assert candidates[0].up_days == 1
    assert candidates[0].down_days == 4
    assert candidates[0].directional_mean == pytest.approx(
        -sum(lookback) / 5
    )


def test_generate_candidates_rejects_three_of_five() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(
        start,
        [0.010, 0.010, 0.010, -0.005, -0.005, 0.010],
    )

    assert generate_candidates(buckets) == []


def test_generate_candidates_rejects_low_edge() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(
        start,
        [0.001, 0.001, 0.001, 0.001, -0.0005, 0.001],
    )

    assert generate_candidates(buckets) == [], "方向均值低于 2 倍成本"


def test_generate_candidates_requires_complete_lookback_and_current() -> None:
    start = date(2025, 1, 1)
    full = _daily_buckets(
        start,
        [0.010, 0.010, 0.010, 0.010, 0.010, 0.010],
    )
    missing_lookback = [full[0], *full[2:]]
    missing_current = full[:-1]

    assert generate_candidates(missing_lookback) == []
    assert generate_candidates(missing_current) == []


def test_age_increments_for_consecutive_same_direction() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(start, [0.010] * 8)

    candidates = generate_candidates(buckets)

    assert [item.age_days for item in candidates] == [1, 2, 3]
    assert [item.bucket_date for item in candidates] == [
        date(2025, 1, 6),
        date(2025, 1, 7),
        date(2025, 1, 8),
    ]


def test_age_resets_when_direction_flips() -> None:
    spec = TimePatternSpec(
        lookback_days=2,
        min_same_days=2,
        min_edge_multiple=1.0,
    )
    start = date(2025, 1, 1)
    buckets = _daily_buckets(
        start,
        [0.010, 0.010, 0.010, -0.010, -0.010, -0.010],
    )

    candidates = generate_candidates(buckets, spec)

    assert [
        (item.bucket_date, item.direction, item.age_days)
        for item in candidates
    ] == [
        (date(2025, 1, 3), 1, 1),
        (date(2025, 1, 4), 1, 2),
        (date(2025, 1, 6), -1, 1),
    ]


def test_settle_candidate_applies_cost_and_hit() -> None:
    start = date(2025, 1, 1)
    lookback = [0.010, 0.012, 0.008, 0.011, -0.002]
    buckets = _daily_buckets(start, [*lookback, 0.010])
    candidate = generate_candidates(buckets)[0]

    settled = settle_candidate(candidate, buckets[-1])

    assert settled.status is SettlementStatus.SETTLED
    assert settled.gross_return == pytest.approx(0.01)
    assert settled.net_return == pytest.approx(0.0086)
    assert settled.hit is True

    losing = settle_candidate(
        candidate,
        _bucket("BTCUSDT", candidate.bucket_date, 9, -0.010),
    )
    assert losing.net_return == pytest.approx(-0.0114)
    assert losing.hit is False


def test_settle_candidate_missing_bucket() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(
        start,
        [0.010, 0.010, 0.010, 0.010, 0.010, 0.010],
    )
    candidate = generate_candidates(buckets)[0]

    settled = settle_candidate(candidate, None)

    assert settled.status is SettlementStatus.MISSING
    assert settled.gross_return is None
    assert settled.net_return is None
    assert settled.hit is None


def test_settle_candidates_pairs_by_bucket() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(
        start,
        [0.010, 0.010, 0.010, 0.010, 0.010, 0.010],
    )
    candidates = generate_candidates(buckets)

    settled = settle_candidates(candidates, buckets)

    assert len(settled) == 1
    assert settled[0].settlement.status is SettlementStatus.SETTLED
    assert settled[0].settlement.net_return is not None


def test_spec_validation_and_cost_helpers() -> None:
    spec = DEFAULT_TIME_PATTERN_SPEC
    assert spec.round_trip_cost == pytest.approx(0.0014)
    assert spec.min_directional_mean == pytest.approx(0.0028)

    with pytest.raises(ValueError):
        TimePatternSpec(lookback_days=1)
    with pytest.raises(ValueError):
        TimePatternSpec(min_same_days=6)
    with pytest.raises(ValueError):
        TimePatternSpec(min_edge_multiple=0.0)
    with pytest.raises(ValueError):
        TimePatternSpec(fee=-0.1)
    with pytest.raises(ValueError):
        TimePatternSpec(timezone_offset_hours=15)
    with pytest.raises(ValueError):
        TimePatternSpec(buckets_per_day=12)


def test_start_and_end_date_filter_keeps_age_context() -> None:
    start = date(2025, 1, 1)
    buckets = _daily_buckets(start, [0.010] * 8)

    candidates = generate_candidates(
        buckets,
        start_date=date(2025, 1, 8),
        end_date=date(2025, 1, 8),
    )

    assert len(candidates) == 1
    assert candidates[0].bucket_date == date(2025, 1, 8)
    assert candidates[0].age_days == 3, "过滤只裁输出，不破坏年龄上下文"
