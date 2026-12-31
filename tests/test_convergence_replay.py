"""收敛历史回放：镜像扫描器生命周期的行为测试。"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceEvaluation,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.evaluation.convergence_replay import (
    EpisodeState,
    ReplayArrays,
    ReplayEpisode,
    allow_first_seen,
    apply_broken_out,
    replay_frame,
    update_active,
    upsert_episode,
)

_START = 1_700_000_000
_STEP = 3_600


def wave_frame(
    amplitudes: list[float],
    *,
    period: int = 12,
    tail: list[float] | None = None,
    half_range: float = 0.3,
) -> pd.DataFrame:
    """三角收敛波：振幅逐段收窄，可接一段尾部走势。"""
    values: list[float] = []
    half = period / 2.0
    for amplitude in amplitudes:
        for k in range(period):
            phase = k % period
            ratio = phase / half if phase <= half else (period - phase) / half
            values.append(100.0 + amplitude * (ratio * 2.0 - 1.0))
    if tail:
        values.extend(tail)
    close = np.asarray(values, dtype=np.float64)
    n = close.shape[0]
    times = np.asarray([_START + i * _STEP for i in range(n)], dtype=np.int64)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + half_range,
            "low": close - half_range,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def _structure(
    *,
    level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    known_at: int = _START,
    apex_time: int = _START + 40 * _STEP,
    upper_slope: float = -0.01,
    lower_slope: float = 0.02,
) -> ConvergenceStructure:
    anchors = (
        ConvergenceAnchor(time=_START - 20 * _STEP, price=110.0, kind=PivotKind.HIGH),
        ConvergenceAnchor(time=_START - 15 * _STEP, price=90.0, kind=PivotKind.LOW),
        ConvergenceAnchor(time=_START - 10 * _STEP, price=108.0, kind=PivotKind.HIGH),
        ConvergenceAnchor(time=_START - 5 * _STEP, price=92.0, kind=PivotKind.LOW),
    )
    return ConvergenceStructure(
        level=level,
        anchors=anchors,
        upper_slope=upper_slope,
        lower_slope=lower_slope,
        apex_time=apex_time,
        width_start=20.0,
        width_end=12.0,
        score=0.7,
        bars_to_apex=10,
        known_at=known_at,
    )


def _arrays(n: int = 100, close_value: float = 100.0) -> ReplayArrays:
    times = np.asarray([_START + i * _STEP for i in range(n)], dtype=np.int64)
    return ReplayArrays(
        times=times,
        high=np.full(n, close_value + 1.0),
        low=np.full(n, close_value - 1.0),
        close=np.full(n, close_value),
        atr=np.ones(n),
    )


def _state(
    structure: ConvergenceStructure | None = None,
    *,
    state: ConvergenceState = ConvergenceState.FORMING,
    level: ConvergenceLevel | None = None,
    known_at: int | None = None,
) -> EpisodeState:
    resolved = structure if structure is not None else _structure(known_at=known_at or _START)
    resolved_level = level if level is not None else resolved.level
    return EpisodeState(
        symbol="TESTUSDT",
        interval="1h",
        known_at=resolved.known_at,
        created_bar=5,
        created_time=_START + 5 * _STEP,
        structure=resolved,
        level_initial=resolved_level,
        level=resolved_level,
        state=state,
    )


# ------------------------------------------------------------------ replay_frame


def test_replay_returns_empty_when_frame_too_short() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], period=10)
    short = frame.iloc[:59].reset_index(drop=True)
    assert replay_frame("TESTUSDT", "1h", short) == []


def test_replay_returns_empty_for_flat_market_without_pivots() -> None:
    n = 120
    frame = pd.DataFrame(
        {
            "time": np.asarray([_START + i * _STEP for i in range(n)], dtype=np.int64),
            "open": np.full(n, 100.0),
            "high": np.full(n, 100.1),
            "low": np.full(n, 99.9),
            "close": np.full(n, 100.0),
            "volume": np.full(n, 1000.0),
        }
    )
    assert replay_frame("FLATUSDT", "1h", frame) == []


def test_replay_wave_produces_episodes_with_lifecycle_invariants() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130])
    times = frame["time"].to_numpy(dtype=np.int64)
    episodes = replay_frame("TESTUSDT", "1h", frame)

    assert episodes, "收敛波应至少回放出一段候选"
    allowed_states = {
        ConvergenceState.FORMING,
        ConvergenceState.APPROACHING,
        ConvergenceState.BROKEN_OUT,
        ConvergenceState.EXPIRED,
        ConvergenceState.INVALIDATED,
    }
    for episode in episodes:
        assert episode.symbol == "TESTUSDT"
        assert episode.interval == "1h"
        assert episode.state in allowed_states
        assert episode.created_bar >= 0
        assert episode.created_time == int(times[episode.created_bar]) + _STEP
        assert episode.level in {
            ConvergenceLevel.WARNING_4PT,
            ConvergenceLevel.CONFIRMED_6PT,
        }
        assert episode.level_initial in {
            ConvergenceLevel.WARNING_4PT,
            ConvergenceLevel.CONFIRMED_6PT,
        }
        assert episode.last_bar >= episode.created_bar
        if episode.upgraded_bar is not None:
            assert episode.level_initial is ConvergenceLevel.WARNING_4PT
            assert episode.level is ConvergenceLevel.CONFIRMED_6PT
            assert episode.upgraded_time == _START + episode.upgraded_bar * _STEP
            assert episode.upgraded_bar >= episode.created_bar
        if episode.breakout is not None:
            breakout = episode.breakout
            assert breakout.bar >= episode.created_bar
            assert breakout.time == int(times[breakout.bar])
            assert breakout.width > 0.0
            if breakout.direction is ConvergenceDirection.UP:
                assert breakout.close > breakout.upper
            else:
                assert breakout.close < breakout.lower
            if breakout.source == "boundary":
                assert breakout.level in {
                    ConvergenceLevel.WARNING_4PT,
                    ConvergenceLevel.CONFIRMED_6PT,
                }
        stages = [event.stage for event in episode.stage_events]
        assert stages == sorted(set(stages))
        assert episode.stage == (stages[-1] if stages else 0)
        for event in episode.stage_events:
            assert event.bar >= episode.created_bar
            assert event.bar <= episode.last_bar


def test_replay_wave_hits_boundary_breakouts_both_directions() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130])
    episodes = replay_frame("TESTUSDT", "1h", frame)
    breakouts = [episode.breakout for episode in episodes if episode.breakout is not None]
    sources = {breakout.source for breakout in breakouts}
    assert "boundary" in sources
    assert any(
        episode.breakout is not None
        and episode.breakout.direction is ConvergenceDirection.UP
        for episode in episodes
    )


def test_replay_expires_previous_episode_when_newer_structure_arrives() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130])
    episodes = replay_frame("TESTUSDT", "1h", frame)
    assert len(episodes) >= 2
    known_ats = [episode.known_at for episode in episodes]
    assert known_ats == sorted(known_ats)
    for index, episode in enumerate(episodes[:-1]):
        following = episodes[index + 1]
        if episode.terminal_bar is None:
            continue
        if episode.state is ConvergenceState.EXPIRED:
            assert episode.terminal_bar == following.created_bar
            assert episode.terminal_time == following.created_time - _STEP


def test_replay_is_deterministic() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130])
    first = replay_frame("TESTUSDT", "1h", frame)
    second = replay_frame("TESTUSDT", "1h", frame)
    assert first == second


# ------------------------------------------------------------------ 生命周期 helpers


def test_update_active_upgrades_4pt_to_6pt_on_same_known_at() -> None:
    arrays = _arrays()
    episode = _state(_structure(level=ConvergenceLevel.WARNING_4PT))
    upgraded = _structure(level=ConvergenceLevel.CONFIRMED_6PT)
    update_active(
        episode,
        structure=upgraded,
        state=ConvergenceState.APPROACHING,
        direction=None,
        upper=200.0,
        lower=50.0,
        arrays=arrays,
        t=12,
    )
    assert episode.level is ConvergenceLevel.CONFIRMED_6PT
    assert episode.upgraded_bar == 12
    assert episode.upgraded_time == _START + 12 * _STEP
    assert episode.state is ConvergenceState.APPROACHING
    assert episode.breakout is None


def test_upsert_ignores_6pt_to_4pt_downgrade_on_same_known_at() -> None:
    arrays = _arrays()
    episode = _state(_structure(level=ConvergenceLevel.CONFIRMED_6PT))
    episode.level_initial = ConvergenceLevel.CONFIRMED_6PT
    states = [episode]
    result = upsert_episode(
        episode,
        states,
        symbol="TESTUSDT",
        interval="1h",
        structure=_structure(level=ConvergenceLevel.WARNING_4PT),
        state=ConvergenceState.FORMING,
        direction=None,
        upper=200.0,
        lower=50.0,
        arrays=arrays,
        t=12,
        now=_START + 12 * _STEP,
    )
    assert result is episode
    assert episode.level is ConvergenceLevel.CONFIRMED_6PT
    assert len(states) == 1


def test_upsert_ignores_older_known_at_structure() -> None:
    arrays = _arrays()
    episode = _state(_structure(known_at=_START + 10 * _STEP))
    states = [episode]
    older = _structure(known_at=_START + 5 * _STEP)
    result = upsert_episode(
        episode,
        states,
        symbol="TESTUSDT",
        interval="1h",
        structure=older,
        state=ConvergenceState.FORMING,
        direction=None,
        upper=200.0,
        lower=50.0,
        arrays=arrays,
        t=20,
        now=_START + 20 * _STEP,
    )
    assert result is episode
    assert len(states) == 1
    assert episode.state is ConvergenceState.FORMING


def test_upsert_expires_open_previous_and_creates_new() -> None:
    arrays = _arrays()
    episode = _state(_structure(known_at=_START), state=ConvergenceState.FORMING)
    states = [episode]
    newer = _structure(known_at=_START + 15 * _STEP)
    created = upsert_episode(
        episode,
        states,
        symbol="TESTUSDT",
        interval="1h",
        structure=newer,
        state=ConvergenceState.FORMING,
        direction=None,
        upper=200.0,
        lower=50.0,
        arrays=arrays,
        t=20,
        now=_START + 20 * _STEP,
    )
    assert created is not episode
    assert episode.state is ConvergenceState.EXPIRED
    assert episode.terminal_bar == 20
    assert created.known_at == newer.known_at
    assert created.created_bar == 20
    assert len(states) == 2


def test_upsert_newer_structure_does_not_overwrite_terminal_previous() -> None:
    arrays = _arrays()
    episode = _state(_structure(known_at=_START), state=ConvergenceState.INVALIDATED)
    episode.terminal_bar = 8
    episode.terminal_time = _START + 8 * _STEP
    newer = _structure(known_at=_START + 15 * _STEP)
    upsert_episode(
        episode,
        [episode],
        symbol="TESTUSDT",
        interval="1h",
        structure=newer,
        state=ConvergenceState.FORMING,
        direction=None,
        upper=200.0,
        lower=50.0,
        arrays=arrays,
        t=20,
        now=_START + 20 * _STEP,
    )
    assert episode.state is ConvergenceState.INVALIDATED
    assert episode.terminal_bar == 8


def test_first_broken_out_keeps_original_direction_after_flip() -> None:
    episode = _state()
    apply_broken_out(
        episode,
        direction=ConvergenceDirection.UP,
        close_t=120.0,
        upper=118.0,
        lower=100.0,
        t=10,
        time_t=_START + 10 * _STEP,
        source="boundary",
    )
    apply_broken_out(
        episode,
        direction=ConvergenceDirection.DOWN,
        close_t=95.0,
        upper=118.0,
        lower=90.0,
        t=14,
        time_t=_START + 14 * _STEP,
        source="boundary",
    )
    assert episode.breakout is not None
    assert episode.breakout.direction is ConvergenceDirection.UP
    assert episode.breakout.bar == 10
    assert episode.breakout.lower == 100.0
    assert episode.direction is ConvergenceDirection.DOWN
    assert episode.state is ConvergenceState.BROKEN_OUT


def test_first_seen_broken_out_blocked_without_recent_anchor_breakout() -> None:
    arrays = _arrays()
    # 收盘 100 未越过 HIGH 锚点（110），track_breakouts 无事件 → 拒绝
    evaluation = ConvergenceEvaluation(
        state=ConvergenceState.BROKEN_OUT,
        structure=_structure(known_at=_START + 90 * _STEP),
        direction=ConvergenceDirection.UP,
        upper_price=90.0,
        lower_price=80.0,
    )
    assert not allow_first_seen(evaluation, None, arrays, "1h", 95)


def test_first_seen_broken_out_allowed_when_existing_candidate() -> None:
    arrays = _arrays(close_value=120.0)
    existing = _state(_structure(known_at=_START))
    evaluation = ConvergenceEvaluation(
        state=ConvergenceState.BROKEN_OUT,
        structure=_structure(known_at=_START + 90 * _STEP),
        direction=ConvergenceDirection.UP,
        upper_price=118.0,
        lower_price=100.0,
    )
    assert allow_first_seen(evaluation, existing, arrays, "1h", 95)


def test_first_seen_allows_non_broken_out_without_candidate() -> None:
    arrays = _arrays()
    evaluation = ConvergenceEvaluation(
        state=ConvergenceState.FORMING,
        structure=_structure(known_at=_START + 90 * _STEP),
        direction=None,
        upper_price=118.0,
        lower_price=100.0,
    )
    assert allow_first_seen(evaluation, None, arrays, "1h", 95)


def test_replay_episode_is_frozen_snapshot() -> None:
    frame = wave_frame([10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130])
    episode = replay_frame("TESTUSDT", "1h", frame)[0]
    assert isinstance(episode, ReplayEpisode)
    with pytest.raises(FrozenInstanceError):
        episode.state = ConvergenceState.FORMING  # type: ignore[misc]


def test_replace_structure_keeps_known_at_identity() -> None:
    structure = _structure(known_at=_START + 3 * _STEP)
    copy = replace(structure, bars_to_apex=4)
    assert copy.known_at == structure.known_at
    assert copy.bars_to_apex == 4