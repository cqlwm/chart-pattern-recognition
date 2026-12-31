"""收敛突破后未来走势指标：单样本计算与边界测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.evaluation.convergence_breakout import (
    EVENT_HORIZON,
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    analyze_frame,
    baseline_summary,
    classify_group,
)
from chart_pattern_recognition.evaluation.convergence_replay import (
    BreakoutEvent,
    ReplayEpisode,
    StageEvent,
)

_START = 1_700_000_000
_STEP = 3_600


def _structure(level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT) -> ConvergenceStructure:
    return ConvergenceStructure(
        level=level,
        anchors=(
            ConvergenceAnchor(time=_START, price=110.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=_START + _STEP, price=90.0, kind=PivotKind.LOW),
            ConvergenceAnchor(time=_START + 2 * _STEP, price=105.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=_START + 3 * _STEP, price=95.0, kind=PivotKind.LOW),
        ),
        upper_slope=-0.001,
        lower_slope=0.001,
        apex_time=_START + 100 * _STEP,
        width_start=20.0,
        width_end=10.0,
        score=0.6,
        bars_to_apex=10,
        known_at=_START,
    )


def _episode(
    *,
    breakout: BreakoutEvent | None,
    level_initial: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    state: ConvergenceState | None = None,
    terminal_bar: int | None = None,
    upgraded_bar: int | None = None,
    stage_events: tuple[StageEvent, ...] = (),
    created_bar: int = 5,
) -> ReplayEpisode:
    resolved_state = state
    if resolved_state is None:
        resolved_state = (
            ConvergenceState.BROKEN_OUT
            if breakout is not None
            else ConvergenceState.EXPIRED
        )
    return ReplayEpisode(
        symbol="TESTUSDT",
        interval="1h",
        known_at=_START,
        created_bar=created_bar,
        created_time=_START + created_bar * _STEP + _STEP,
        structure=_structure(level),
        level_initial=level_initial,
        level=level,
        upgraded_bar=upgraded_bar,
        upgraded_time=None if upgraded_bar is None else _START + upgraded_bar * _STEP,
        state=resolved_state,
        breakout=breakout,
        stage=max((event.stage for event in stage_events), default=0),
        stage_events=stage_events,
        terminal_bar=terminal_bar,
        terminal_time=None if terminal_bar is None else _START + terminal_bar * _STEP,
        last_bar=terminal_bar if terminal_bar is not None else 35,
    )


def _breakout(
    *,
    bar: int,
    direction: ConvergenceDirection,
    close: float,
    upper: float,
    lower: float,
    level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    source: str = "boundary",
) -> BreakoutEvent:
    return BreakoutEvent(
        bar=bar,
        time=_START + bar * _STEP,
        direction=direction,
        close=close,
        upper=upper,
        lower=lower,
        level=level,
        source=source,
    )


def _frame_from_closes(closes: list[float], atr_value: float = 2.5) -> tuple[pd.DataFrame, np.ndarray]:
    close = np.asarray(closes, dtype=np.float64)
    n = close.shape[0]
    times = np.asarray([_START + i * _STEP for i in range(n)], dtype=np.int64)
    frame = pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.ones(n),
        }
    )
    # analyze_frame 内部重算 ATR；为了让事件指标直接用期望的 ATR，测试里
    # 通过 high/low 构造近似 ATR 不现实，所以样本级测试直接调用模块内部函数。
    return frame, np.full(n, atr_value)


# ------------------------------------------------------------------ classify_group


def test_classify_group_4pt_stays_4pt_at_breakout() -> None:
    episode = _episode(
        breakout=_breakout(
            bar=10, direction=ConvergenceDirection.UP, close=120.0, upper=118.0, lower=100.0
        ),
        level_initial=ConvergenceLevel.WARNING_4PT,
        level=ConvergenceLevel.CONFIRMED_6PT,
        upgraded_bar=20,
        state=ConvergenceState.BROKEN_OUT,
    )
    assert classify_group(episode) == GROUP_4PT


def test_classify_group_6pt_when_first_seen_as_6pt() -> None:
    episode = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.DOWN,
            close=90.0,
            upper=118.0,
            lower=95.0,
            level=ConvergenceLevel.CONFIRMED_6PT,
        ),
        level_initial=ConvergenceLevel.CONFIRMED_6PT,
        level=ConvergenceLevel.CONFIRMED_6PT,
        state=ConvergenceState.BROKEN_OUT,
    )
    assert classify_group(episode) == GROUP_6PT


def test_classify_group_4to6_when_upgraded_before_breakout() -> None:
    episode = _episode(
        breakout=_breakout(
            bar=15,
            direction=ConvergenceDirection.UP,
            close=120.0,
            upper=118.0,
            lower=100.0,
            level=ConvergenceLevel.CONFIRMED_6PT,
        ),
        level_initial=ConvergenceLevel.WARNING_4PT,
        level=ConvergenceLevel.CONFIRMED_6PT,
        upgraded_bar=12,
        state=ConvergenceState.BROKEN_OUT,
    )
    assert classify_group(episode) == GROUP_4TO6


def test_classify_group_none_without_boundary_breakout() -> None:
    no_breakout = _episode(breakout=None, terminal_bar=20)
    assert classify_group(no_breakout) is None
    fallback = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.UP,
            close=120.0,
            upper=118.0,
            lower=100.0,
            source="anchor_fallback",
        )
    )
    assert classify_group(fallback) is None


# ------------------------------------------------------------------ 突破样本


def _up_episode() -> ReplayEpisode:
    events = (
        StageEvent(
            stage=1,
            direction=ConvergenceDirection.UP,
            bar=12,
            time=_START + 12 * _STEP,
            price=108.0,
            level_price=107.0,
        ),
        StageEvent(
            stage=2,
            direction=ConvergenceDirection.UP,
            bar=20,
            time=_START + 20 * _STEP,
            price=121.0,
            level_price=110.0,
        ),
    )
    return _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.UP,
            close=110.0,
            upper=105.0,
            lower=95.0,
        ),
        state=ConvergenceState.BROKEN_OUT,
        stage_events=events,
    )


def _up_closes() -> list[float]:
    closes = [110.0] * 40
    future = [
        112.0, 111.0, 114.0, 116.0, 115.0, 113.0, 118.0, 121.0, 100.0, 94.0,
    ] + [120.0] * 10
    for offset, value in enumerate(future, start=1):
        closes[10 + offset] = value
    return closes


def test_breakout_sample_up_computes_window_returns_and_width_multiples() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    _, atr = _frame_from_closes(_up_closes())
    sample = breakout_sample(
        _up_episode(),
        group=GROUP_4PT,
        close=np.asarray(_up_closes(), dtype=np.float64),
        atr=atr,
        windows=(1, 3, 5, 10, 20),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    by_bars = {window.bars: window for window in sample.windows}
    assert set(by_bars) == {1, 3, 5, 10, 20}

    w1 = by_bars[1]
    assert np.isclose(w1.ret_pct, 2.0 / 110.0 * 100.0)
    assert np.isclose(w1.signed_ret_pct, w1.ret_pct)
    assert np.isclose(w1.unit_multiple, 2.0 / 10.0)
    assert w1.hit is True

    w10 = by_bars[10]
    assert np.isclose(w10.ret_pct, -16.0 / 110.0 * 100.0)
    assert np.isclose(w10.unit_multiple, -16.0 / 10.0)
    assert w10.hit is False

    w20 = by_bars[20]
    assert np.isclose(w20.ret_pct, 10.0 / 110.0 * 100.0)
    assert np.isclose(w20.unit_multiple, 10.0 / 10.0)
    assert w20.hit is True
    assert np.isclose(sample.width, 10.0)
    assert np.isclose(sample.width_atr, 4.0)


def test_breakout_sample_up_computes_event_metrics() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    _, atr = _frame_from_closes(_up_closes())
    sample = breakout_sample(
        _up_episode(),
        group=GROUP_4PT,
        close=np.asarray(_up_closes(), dtype=np.float64),
        atr=atr,
        windows=(1, 3, 5, 10, 20),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    assert np.isclose(sample.mfe_pct or 0.0, 11.0 / 110.0 * 100.0)
    assert np.isclose(sample.mae_pct or 0.0, 16.0 / 110.0 * 100.0)
    assert np.isclose(sample.mfe_width or 0.0, 1.1)
    assert np.isclose(sample.mae_width or 0.0, 1.6)
    assert sample.reach_1x is True
    assert sample.bars_to_1x == 8
    assert sample.false_breakout is True
    assert sample.bars_to_false == 9
    assert sample.reverse_break is True
    assert sample.stage_at_breakout == 0
    assert sample.stage_at_horizon == 2
    assert sample.stage_gain_at_horizon == 2
    assert sample.upgraded_later is False


def test_breakout_sample_down_is_symmetric_by_sign() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    closes = [90.0] * 40
    closes[10] = 90.0
    future = [88.0, 87.0, 86.0, 85.0, 86.0, 84.0, 80.0, 79.0, 95.0, 100.0] + [70.0] * 10
    for offset, value in enumerate(future, start=1):
        closes[10 + offset] = value
    episode = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.DOWN,
            close=90.0,
            upper=100.0,
            lower=92.0,
        ),
        state=ConvergenceState.BROKEN_OUT,
    )
    sample = breakout_sample(
        episode,
        group=GROUP_4PT,
        close=np.asarray(closes, dtype=np.float64),
        atr=np.full(40, 2.0),
        windows=(1, 5, 20),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    by_bars = {window.bars: window for window in sample.windows}
    assert np.isclose(by_bars[1].ret_pct, -2.0 / 90.0 * 100.0)
    assert np.isclose(by_bars[1].signed_ret_pct, 2.0 / 90.0 * 100.0)
    assert by_bars[1].hit is True
    # 宽度 8；向下一倍目标 = 82，第 7 根收盘 80 首次达标
    assert sample.reach_1x is True
    assert sample.bars_to_1x == 7
    # 假突破：收盘回到下边界 92 上方（第 9 根 95）
    assert sample.false_breakout is True
    assert sample.bars_to_false == 9
    # 反向突破对侧边界 100 需要收盘 > 100，第 10 根恰为 100 不算
    assert sample.reverse_break is False
    assert np.isclose(sample.mfe_pct or 0.0, 20.0 / 90.0 * 100.0)


def test_breakout_sample_truncates_windows_and_skips_events_near_data_end() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    closes = [100.0] * 32
    closes[30] = 110.0
    closes[31] = 112.0
    episode = _episode(
        breakout=_breakout(
            bar=30,
            direction=ConvergenceDirection.UP,
            close=110.0,
            upper=105.0,
            lower=95.0,
        ),
        state=ConvergenceState.BROKEN_OUT,
    )
    sample = breakout_sample(
        episode,
        group=GROUP_4PT,
        close=np.asarray(closes, dtype=np.float64),
        atr=np.full(32, 2.0),
        windows=(1, 3, 5),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    assert [window.bars for window in sample.windows] == [1]
    assert sample.mfe_pct is None
    assert sample.reach_1x is None
    assert sample.false_breakout is None
    assert sample.stage_at_horizon is None
    assert sample.stage_gain_at_horizon is None


def test_breakout_sample_rejects_degenerate_width_or_entry() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    flat = np.full(40, 100.0)
    zero_width = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.UP,
            close=100.0,
            upper=100.0,
            lower=100.0,
        ),
        state=ConvergenceState.BROKEN_OUT,
    )
    assert (
        breakout_sample(
            zero_width,
            group=GROUP_4PT,
            close=flat,
            atr=np.ones(40),
            windows=(1,),
            horizon=20,
        )
        is None
    )
    zero_entry = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.UP,
            close=0.0,
            upper=1.0,
            lower=0.5,
        ),
        state=ConvergenceState.BROKEN_OUT,
    )
    assert (
        breakout_sample(
            zero_entry,
            group=GROUP_4PT,
            close=flat,
            atr=np.ones(40),
            windows=(1,),
            horizon=20,
        )
        is None
    )


def test_breakout_sample_ignores_stage_events_after_horizon() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import (
        breakout_sample,
    )

    events = (
        StageEvent(
            stage=1,
            direction=ConvergenceDirection.UP,
            bar=12,
            time=_START + 12 * _STEP,
            price=108.0,
            level_price=107.0,
        ),
        StageEvent(
            stage=2,
            direction=ConvergenceDirection.UP,
            bar=35,
            time=_START + 35 * _STEP,
            price=125.0,
            level_price=120.0,
        ),
    )
    episode = _episode(
        breakout=_breakout(
            bar=10,
            direction=ConvergenceDirection.UP,
            close=110.0,
            upper=105.0,
            lower=95.0,
        ),
        state=ConvergenceState.BROKEN_OUT,
        stage_events=events,
    )
    sample = breakout_sample(
        episode,
        group=GROUP_4PT,
        close=np.asarray(_up_closes(), dtype=np.float64),
        atr=np.full(40, 2.5),
        windows=(20,),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    assert sample.stage_at_breakout == 0
    # 视界终点 bar=30，stage=2 的 bar=35 不计入
    assert sample.stage_at_horizon == 1
    assert sample.stage_gain_at_horizon == 1


# ------------------------------------------------------------------ 对照样本


def test_control_sample_measures_unsigned_forward_path_in_atr_units() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import control_sample

    closes = [100.0] * 45
    closes[20] = 100.0
    future = [101.0, 104.0, 97.0, 103.0, 98.0] + [100.0] * 15
    for offset, value in enumerate(future, start=1):
        closes[20 + offset] = value
    episode = _episode(breakout=None, state=ConvergenceState.INVALIDATED, terminal_bar=20)
    sample = control_sample(
        episode,
        close=np.asarray(closes, dtype=np.float64),
        atr=np.full(45, 2.0),
        windows=(1, 3, 5, 20),
        horizon=EVENT_HORIZON,
    )
    assert sample is not None
    assert sample.terminal_state is ConvergenceState.INVALIDATED
    assert np.isclose(sample.entry, 100.0)
    by_bars = {window.bars: window for window in sample.windows}
    assert np.isclose(by_bars[1].ret_pct, 1.0)
    assert np.isclose(by_bars[1].unit_multiple, 0.5)
    assert by_bars[1].hit is True
    assert by_bars[1].signed_ret_pct == by_bars[1].ret_pct
    # 3 根后收盘 97（-3%，-1.5 ATR）；5 根后收盘 98（-2%，-1.0 ATR）
    assert np.isclose(by_bars[3].ret_pct, -3.0)
    assert np.isclose(by_bars[3].unit_multiple, -1.5)
    assert by_bars[3].hit is False
    assert np.isclose(by_bars[5].ret_pct, -2.0)
    assert np.isclose(by_bars[5].unit_multiple, -1.0)
    assert by_bars[5].hit is False
    assert np.isclose(sample.mfe_up_pct or 0.0, 4.0)
    assert np.isclose(sample.mfe_down_pct or 0.0, 3.0)
    assert sample.reach_up_1atr is True
    assert sample.reach_down_1atr is True


def test_control_sample_returns_none_without_terminal_bar_or_atr() -> None:
    from chart_pattern_recognition.evaluation.convergence_breakout import control_sample

    episode = _episode(breakout=None, state=ConvergenceState.EXPIRED, terminal_bar=None)
    assert (
        control_sample(
            episode,
            close=np.full(40, 100.0),
            atr=np.ones(40),
            windows=(1,),
            horizon=20,
        )
        is None
    )
    expired = _episode(breakout=None, state=ConvergenceState.EXPIRED, terminal_bar=20)
    nan_atr = np.full(40, np.nan)
    assert (
        control_sample(
            expired,
            close=np.full(40, 100.0),
            atr=nan_atr,
            windows=(1,),
            horizon=20,
        )
        is None
    )


# ------------------------------------------------------------------ 基准


def test_baseline_summary_matches_direct_numpy_calculation() -> None:
    closes = np.asarray([100.0 + i for i in range(50)], dtype=np.float64)
    summary = baseline_summary(closes, windows=(1, 5), horizon=10)
    n1, mean1, up1 = summary.windows[1]
    assert n1 == 49
    assert up1 == 1.0
    expected_mean1 = float(
        ((closes[1:] / closes[:-1] - 1.0) * 100.0).mean()
    )
    assert np.isclose(mean1, expected_mean1)
    n5, mean5, up5 = summary.windows[5]
    assert n5 == 45
    assert up5 == 1.0
    assert mean5 > mean1
    assert summary.mfe_up_pct is not None and summary.mfe_up_pct > 0.0
    assert summary.mfe_down_pct == 0.0


def test_baseline_summary_edge_cases() -> None:
    empty = baseline_summary(np.asarray([], dtype=np.float64), windows=(1,), horizon=20)
    assert empty.windows == {}
    assert empty.mfe_up_pct is None
    short = baseline_summary(np.full(5, 100.0), windows=(1, 10), horizon=20)
    assert list(short.windows) == [1]
    assert short.windows[1][1] == 0.0
    assert short.windows[1][2] == 0.0
    assert short.mfe_up_pct is None and short.mfe_down_pct is None


# ------------------------------------------------------------------ analyze_frame 集成


def test_analyze_frame_on_replayed_wave_links_samples_to_episodes() -> None:
    from tests.test_convergence_replay import wave_frame

    frame = wave_frame(
        [10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130]
    )
    analysis = analyze_frame("TESTUSDT", "1h", frame)
    assert analysis.symbol == "TESTUSDT"
    assert analysis.interval == "1h"
    assert analysis.bars == len(frame)
    assert analysis.first_time == int(frame["time"].iloc[0])
    assert analysis.last_time == int(frame["time"].iloc[-1])
    assert analysis.episodes > 0
    assert analysis.breakouts, "应收敛波应至少有边界突破样本"
    assert analysis.baseline.windows, "基准应包含至少一个窗口"
    total = analyze_frame("TESTUSDT", "1h", frame, episodes=[]).episodes
    assert total == 0