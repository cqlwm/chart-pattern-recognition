"""FVG 触及概率：缺口识别、触及、对称竞速、缺口守住与对照聚合。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from chart_pattern_recognition.evaluation.fvg_hold import (
    DEFAULT_HOLD_SPEC,
    HoldSpec,
    Outcome,
    RateCell,
    ZoneEvent,
    ZoneResult,
    build_study,
    find_touch,
    find_zones,
    race,
    summarize,
    zone_outcome,
)


def _bars(count: int = 40) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    close = np.full(count, 100.0)
    return close + 1.0, close - 1.0, close, np.full(count, 2.0)


def test_find_zones_returns_trend_side_gap() -> None:
    high, low, _, _ = _bars()
    trend = np.ones(len(high), dtype=np.int8)
    low[10] = 103.0
    high[8] = 100.0

    zones = find_zones(high, low, trend)

    assert zones == [(1, 10, 100.0, 103.0)]


def test_find_zones_ignores_counter_trend_gap() -> None:
    high, low, _, _ = _bars()
    trend = np.ones(len(high), dtype=np.int8)
    low[10] = 103.0
    high[8] = 100.0
    trend[10] = -1

    assert find_zones(high, low, trend) == []


def test_find_zones_returns_bearish_gap() -> None:
    high, low, _, _ = _bars()
    trend = np.full(len(high), -1, dtype=np.int8)
    low[8] = 100.0
    high[10] = 97.0

    zones = find_zones(high, low, trend)

    assert zones == [(-1, 10, 97.0, 100.0)]


def test_find_touch_returns_first_entry() -> None:
    high, low, _, _ = _bars()
    trend = np.ones(len(high), dtype=np.int8)
    low[11:20] = 104.0
    low[14] = 102.5

    touch = find_touch(high, low, trend, 1, 10, 100.0, 103.0)

    assert touch == 14


def test_find_touch_stops_when_trend_flips() -> None:
    high, low, _, _ = _bars()
    trend = np.ones(len(high), dtype=np.int8)
    trend[12] = -1
    low[11:20] = 104.0
    low[14] = 102.5

    assert find_touch(high, low, trend, 1, 10, 100.0, 103.0) is None


def test_race_resumes_when_target_hit_first() -> None:
    high, low, close, atr = _bars()
    high[8] = 103.0

    outcome, bars = race(high, low, close, atr, 5, 1)

    assert outcome is Outcome.RESUME
    assert bars == 3


def test_race_fails_when_stop_hit_first() -> None:
    high, low, close, atr = _bars()
    low[7] = 97.0

    outcome, _ = race(high, low, close, atr, 5, 1)

    assert outcome is Outcome.FAIL


def test_race_counts_fail_when_both_hit_same_bar() -> None:
    high, low, close, atr = _bars()
    high[8] = 104.0
    low[8] = 96.0

    outcome, _ = race(high, low, close, atr, 5, 1)

    assert outcome is Outcome.FAIL


def test_race_short_direction_is_mirrored() -> None:
    high, low, close, atr = _bars()
    low[8] = 97.0

    outcome, _ = race(high, low, close, atr, 5, -1)

    assert outcome is Outcome.RESUME


def test_zone_outcome_holds_when_close_recovers() -> None:
    _, _, close, _ = _bars()
    close[6] = 104.0

    result, bars = zone_outcome(close, 5, 1, 100.0, 103.0)

    assert result is ZoneResult.HOLD
    assert bars == 1


def test_zone_outcome_fills_below_far_edge() -> None:
    _, _, close, _ = _bars()
    close[7] = 99.0

    result, _ = zone_outcome(close, 5, 1, 100.0, 103.0)

    assert result is ZoneResult.FILL


def _event(is_fvg: bool, outcome: Outcome, zone: ZoneResult) -> ZoneEvent:
    return ZoneEvent(
        symbol="BTCUSDT",
        direction=1,
        formed_index=0,
        touch_index=1,
        gap_atr=0.6,
        dip_atr=1.2,
        outcome=outcome,
        zone_result=zone,
        bars=3,
        year=2024,
        is_fvg=is_fvg,
    )


def test_summarize_reports_lift_against_control() -> None:
    events = (
        _event(True, Outcome.RESUME, ZoneResult.HOLD),
        _event(True, Outcome.RESUME, ZoneResult.HOLD),
        _event(False, Outcome.FAIL, ZoneResult.TIMEOUT),
        _event(False, Outcome.FAIL, ZoneResult.TIMEOUT),
    )

    cells = summarize(events)
    overall = cells[0]

    assert isinstance(overall, RateCell)
    assert overall.fvg_n == 2
    assert overall.fvg_rate == 1.0
    assert overall.fvg_zone_hold == 1.0
    assert overall.control_n == 2
    assert overall.control_rate == 0.0
    assert overall.lift == 1.0


def test_summarize_excludes_timeout_from_rate() -> None:
    events = (
        _event(True, Outcome.RESUME, ZoneResult.HOLD),
        _event(True, Outcome.TIMEOUT, ZoneResult.TIMEOUT),
    )

    overall = summarize(events)[0]

    assert overall.fvg_n == 2
    assert overall.fvg_rate == 1.0
    assert overall.fvg_zone_hold == 1.0


def test_summarize_has_no_rate_without_decided_samples() -> None:
    events = (_event(True, Outcome.TIMEOUT, ZoneResult.TIMEOUT),)

    overall = summarize(events)[0]

    assert overall.fvg_rate is None
    assert overall.fvg_zone_hold is None
    assert overall.lift is None


def _trend_frames(count: int = 3200) -> pd.DataFrame:
    interval = 14400
    index = np.arange(count, dtype=np.int64)
    phase = index % 40
    delta = np.where(phase < 4, 6.0, -0.35)
    close = 100.0 + np.cumsum(delta)
    return pd.DataFrame(
        {
            "time": index * interval,
            "open": close - 0.25,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(count, 10.0),
        }
    )


def test_build_study_finds_touches_and_controls(tmp_path: Path) -> None:
    spot_dir = tmp_path / "klines" / "spot"
    spot_dir.mkdir(parents=True)
    _trend_frames().to_parquet(spot_dir / "BTCUSDT_4h.parquet", index=False)

    study = build_study(tmp_path)

    assert study.zones > 0
    assert study.touched > 0
    assert study.fvg
    assert study.control
    assert DEFAULT_HOLD_SPEC.horizon == 30


def test_hold_spec_rejects_bad_values() -> None:
    import pytest

    with pytest.raises(ValueError, match="race_atr"):
        HoldSpec(race_atr=0.0)
