"""收敛区间突破内部首个顶点后，三笔 Zigzag 结构是否顺势：单样本测试。

口径（用户确认 2026-12-27）：

- 触发 = 回放 episode 的第一条折点突破事件（`stage == 1`，收盘价首次越过最近的内部顶点）；
- 取「突破内部极点的那一笔」（包含触发根的 Zigzag 线段）作第 1 笔，加上之后两笔，共三笔
  （4 个折点，高低交替）；
- 用 ``structure_stats.classify_window`` 分类：后高更高 + 后低更高 = 上升；后高更低 +
  后低更低 = 下降；其余为收敛 / 扩散 / 持平（无结构）；
- 向上突破后三笔为「上升」→ 成功；向下突破后为「下降」→ 成功；其余全部算失败；
- 第 3 笔终点折点未确认（数据末不足三笔）→ 删失，不计入成功率分母。
"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.analysis.structure_stats import WindowShape
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.convergence_follow_structure import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    FollowOutcome,
    measure_sample,
    samples_from_episodes,
)
from chart_pattern_recognition.evaluation.convergence_replay import (
    ReplayEpisode,
    StageEvent,
)

_START = 1_700_000_000
_STEP = 3_600


def _structure(
    level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
) -> ConvergenceStructure:
    return ConvergenceStructure(
        level=level,
        anchors=(
            ConvergenceAnchor(time=_START, price=110.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=_START + _STEP, price=90.0, kind=PivotKind.LOW),
            ConvergenceAnchor(
                time=_START + 2 * _STEP, price=105.0, kind=PivotKind.HIGH
            ),
            ConvergenceAnchor(
                time=_START + 3 * _STEP, price=95.0, kind=PivotKind.LOW
            ),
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
    direction: ConvergenceDirection = ConvergenceDirection.UP,
    trigger_bar: int = 10,
    trigger_level: float = 105.0,
    trigger_price: float = 106.0,
    level_initial: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    level: ConvergenceLevel = ConvergenceLevel.WARNING_4PT,
    extra_events: tuple[StageEvent, ...] = (),
) -> ReplayEpisode:
    events: tuple[StageEvent, ...] = (
        StageEvent(
            stage=1,
            direction=direction,
            bar=trigger_bar,
            time=_START + trigger_bar * _STEP,
            price=trigger_price,
            level_price=trigger_level,
        ),
        *extra_events,
    )
    return ReplayEpisode(
        symbol="TESTUSDT",
        interval="1h",
        known_at=_START,
        created_bar=5,
        created_time=_START + 5 * _STEP,
        structure=_structure(level),
        level_initial=level_initial,
        level=level,
        upgraded_bar=None,
        upgraded_time=None,
        state=ConvergenceState.BROKEN_OUT,
        breakout=None,
        stage=max(event.stage for event in events),
        stage_events=events,
        terminal_bar=None,
        terminal_time=None,
        last_bar=60,
    )


def _pivot(
    index: int,
    kind: PivotKind,
    confirm_index: int | None,
    price: float,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm_index is not None,
        confirm_index=confirm_index,
    )


def _flat_close(n: int = 80, value: float = 100.0) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


def _up_rising_pivots() -> list[ZigzagPivot]:
    """突破腿 [6,19]，之后两笔 [20,27]、[28,39]：低点 90→95、高点 110→120 → 上升。"""
    return [
        _pivot(3, PivotKind.LOW, 6, 90.0),
        _pivot(14, PivotKind.HIGH, 20, 110.0),
        _pivot(24, PivotKind.LOW, 28, 95.0),
        _pivot(34, PivotKind.HIGH, 40, 120.0),
        _pivot(44, PivotKind.LOW, 48, 100.0),
        _pivot(52, PivotKind.HIGH, None, 130.0),
    ]


def _down_falling_pivots() -> list[ZigzagPivot]:
    """向下突破的镜像：高点 110→105、低点 90→80 → 下降。"""
    return [
        _pivot(3, PivotKind.HIGH, 6, 110.0),
        _pivot(14, PivotKind.LOW, 20, 90.0),
        _pivot(24, PivotKind.HIGH, 28, 105.0),
        _pivot(34, PivotKind.LOW, 40, 80.0),
        _pivot(44, PivotKind.HIGH, 48, 100.0),
        _pivot(52, PivotKind.LOW, None, 70.0),
    ]


def _up_with_first_window(high_second: float, low_second: float) -> list[ZigzagPivot]:
    """向上触发用：固定前两个折点（低 90、高 110），只改窗口后两个折点的价格。"""
    return [
        _pivot(3, PivotKind.LOW, 6, 90.0),
        _pivot(14, PivotKind.HIGH, 20, 110.0),
        _pivot(24, PivotKind.LOW, 28, low_second),
        _pivot(34, PivotKind.HIGH, 40, high_second),
        _pivot(44, PivotKind.LOW, 48, 100.0),
        _pivot(52, PivotKind.HIGH, None, 130.0),
    ]


# ------------------------------------------------------------------ 顺势 / 失败


def test_up_trigger_rising_window_is_success() -> None:
    close = _flat_close()
    close[10] = 106.0
    sample = measure_sample(_episode(), pivots=_up_rising_pivots(), close=close)
    assert sample is not None, "stage 1 事件应产出样本"
    assert sample.direction is ConvergenceDirection.UP
    assert sample.trigger_bar == 10
    assert sample.trigger_close == pytest.approx(106.0)
    assert sample.trigger_level == pytest.approx(105.0)
    assert sample.outcome is FollowOutcome.SUCCESS
    assert sample.shape is WindowShape.RISING
    assert sample.breakout_leg_start_bar == 6, "突破腿 = 包含触发根的那一笔"
    assert sample.window_end_bar == 39, "三笔窗口结束 = 第 3 笔终点"
    assert sample.confirm_bar == 40, "三笔窗口可知根 = 第 3 笔终点折点的 confirm_index"
    assert sample.bars_to_confirm == 30


def test_down_trigger_falling_window_is_success() -> None:
    episode = _episode(
        direction=ConvergenceDirection.DOWN,
        trigger_level=95.0,
        trigger_price=94.0,
    )
    sample = measure_sample(
        episode, pivots=_down_falling_pivots(), close=_flat_close()
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.SUCCESS
    assert sample.shape is WindowShape.FALLING
    assert sample.breakout_leg_start_bar == 6
    assert sample.window_end_bar == 39
    assert sample.confirm_bar == 40


def test_up_trigger_falling_window_is_failure() -> None:
    sample = measure_sample(
        _episode(), pivots=_down_falling_pivots(), close=_flat_close()
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.FAILED
    assert sample.shape is WindowShape.FALLING
    assert sample.window_end_bar == 39


def test_down_trigger_rising_window_is_failure() -> None:
    episode = _episode(
        direction=ConvergenceDirection.DOWN,
        trigger_level=95.0,
        trigger_price=94.0,
    )
    sample = measure_sample(
        episode, pivots=_up_rising_pivots(), close=_flat_close()
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.FAILED
    assert sample.shape is WindowShape.RISING


def test_up_trigger_converging_window_is_failure() -> None:
    sample = measure_sample(
        _episode(),
        pivots=_up_with_first_window(high_second=105.0, low_second=95.0),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.FAILED
    assert sample.shape is WindowShape.CONVERGING


def test_up_trigger_expanding_window_is_failure() -> None:
    sample = measure_sample(
        _episode(),
        pivots=_up_with_first_window(high_second=120.0, low_second=85.0),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.FAILED
    assert sample.shape is WindowShape.EXPANDING


def test_flat_window_has_no_shape_and_fails() -> None:
    sample = measure_sample(
        _episode(),
        pivots=_up_with_first_window(high_second=110.0, low_second=95.0),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.FAILED
    assert sample.shape is None


# ------------------------------------------------------------------ 突破腿定位与边界


def test_breakout_leg_boundaries_follow_trigger_bar() -> None:
    pivots = _up_rising_pivots()
    window_key = (6, 39, 40)

    for bar in (6, 19):
        inside = measure_sample(
            _episode(trigger_bar=bar), pivots=pivots, close=_flat_close()
        )
        assert inside is not None
        assert (
            inside.breakout_leg_start_bar,
            inside.window_end_bar,
            inside.confirm_bar,
        ) == window_key, f"触发根 {bar} 落在突破腿 [6,19] 内"

    next_leg = measure_sample(
        _episode(trigger_bar=20), pivots=pivots, close=_flat_close()
    )
    assert next_leg is not None
    assert next_leg.breakout_leg_start_bar == 20, "触发根 20 起算第 2 笔为突破腿"
    assert next_leg.window_end_bar == 47
    assert next_leg.confirm_bar == 48
    assert next_leg.shape is WindowShape.RISING, "p1..p4：110→120、95→100 仍为上升"
    assert next_leg.outcome is FollowOutcome.SUCCESS


# ------------------------------------------------------------------ 删失与触发


def test_trigger_before_first_pivot_confirm_is_censored() -> None:
    sample = measure_sample(
        _episode(trigger_bar=2),
        pivots=_up_rising_pivots(),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.CENSORED
    assert sample.shape is None
    assert sample.breakout_leg_start_bar is None
    assert sample.window_end_bar is None
    assert sample.confirm_bar is None
    assert sample.bars_to_confirm is None


def test_censored_when_third_leg_end_pivot_unconfirmed() -> None:
    pivots = _up_rising_pivots()
    pivots[3] = _pivot(34, PivotKind.HIGH, None, 120.0)
    pivots = pivots[:4]
    sample = measure_sample(_episode(), pivots=pivots, close=_flat_close())
    assert sample is not None
    assert sample.outcome is FollowOutcome.CENSORED
    assert sample.shape is None
    assert sample.breakout_leg_start_bar == 6
    assert sample.window_end_bar is None
    assert sample.confirm_bar is None


def test_censored_when_trigger_in_unconfirmed_last_leg() -> None:
    sample = measure_sample(
        _episode(trigger_bar=50),
        pivots=_up_rising_pivots(),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.outcome is FollowOutcome.CENSORED
    assert sample.shape is None
    assert sample.breakout_leg_start_bar == 48
    assert sample.window_end_bar is None


def test_episode_without_stage_event_returns_none() -> None:
    episode = ReplayEpisode(
        symbol="TESTUSDT",
        interval="1h",
        known_at=_START,
        created_bar=5,
        created_time=_START + 5 * _STEP,
        structure=_structure(),
        level_initial=ConvergenceLevel.WARNING_4PT,
        level=ConvergenceLevel.WARNING_4PT,
        upgraded_bar=None,
        upgraded_time=None,
        state=ConvergenceState.FORMING,
        breakout=None,
        stage=0,
        stage_events=(),
        terminal_bar=None,
        terminal_time=None,
        last_bar=60,
    )
    assert (
        measure_sample(episode, pivots=_up_rising_pivots(), close=_flat_close())
        is None
    )


def test_trigger_uses_first_stage_event() -> None:
    later = StageEvent(
        stage=2,
        direction=ConvergenceDirection.UP,
        bar=20,
        time=_START + 20 * _STEP,
        price=112.0,
        level_price=110.0,
    )
    sample = measure_sample(
        _episode(extra_events=(later,)),
        pivots=_up_rising_pivots(),
        close=_flat_close(),
    )
    assert sample is not None
    assert sample.trigger_bar == 10, "触发取第一条 stage 1 事件，不是后续升级事件"
    assert sample.trigger_level == pytest.approx(105.0)


def test_group_classification_follows_structure_level() -> None:
    four = measure_sample(
        _episode(), pivots=_up_rising_pivots(), close=_flat_close()
    )
    assert four is not None and four.group == GROUP_4PT
    six = measure_sample(
        _episode(
            level_initial=ConvergenceLevel.CONFIRMED_6PT,
            level=ConvergenceLevel.CONFIRMED_6PT,
        ),
        pivots=_up_rising_pivots(),
        close=_flat_close(),
    )
    assert six is not None and six.group == GROUP_6PT
    upgraded = measure_sample(
        _episode(
            level_initial=ConvergenceLevel.WARNING_4PT,
            level=ConvergenceLevel.CONFIRMED_6PT,
        ),
        pivots=_up_rising_pivots(),
        close=_flat_close(),
    )
    assert upgraded is not None and upgraded.group == GROUP_4TO6


# ------------------------------------------------------------------ 重复去重


def test_samples_from_episodes_drops_duplicate_same_vertex_in_window() -> None:
    pivots = _up_rising_pivots()
    close = _flat_close()
    episodes = [
        _episode(trigger_bar=10),
        _episode(trigger_bar=12),  # 同方向同顶点（105）且在观察窗 [6, 39] 内 → 重复
        _episode(trigger_bar=42),  # 观察窗结束后 → 保留
    ]
    samples, skipped = samples_from_episodes(
        episodes, pivots=pivots, close=close
    )
    assert [sample.trigger_bar for sample in samples] == [10, 42]
    assert skipped == 1


def test_samples_from_episodes_keeps_distinct_vertex_or_direction_inside_window() -> None:
    pivots = _up_rising_pivots()
    close = _flat_close()
    other_vertex = _episode(trigger_bar=12, trigger_level=110.0)
    other_direction = _episode(
        direction=ConvergenceDirection.DOWN,
        trigger_bar=12,
        trigger_level=95.0,
        trigger_price=94.0,
    )
    samples, skipped = samples_from_episodes(
        [_episode(trigger_bar=10), other_vertex, other_direction],
        pivots=pivots,
        close=close,
    )
    assert [sample.trigger_bar for sample in samples] == [10, 12, 12]
    assert [sample.direction for sample in samples] == [
        ConvergenceDirection.UP,
        ConvergenceDirection.UP,
        ConvergenceDirection.DOWN,
    ]
    assert skipped == 0


def test_samples_from_episodes_empty_input_is_empty_result() -> None:
    samples, skipped = samples_from_episodes(
        [], pivots=_up_rising_pivots(), close=_flat_close()
    )
    assert samples == ()
    assert skipped == 0


def test_samples_from_episodes_is_idempotent() -> None:
    pivots = _up_rising_pivots()
    close = _flat_close()
    episodes = [_episode(trigger_bar=10), _episode(trigger_bar=42)]
    first = samples_from_episodes(episodes, pivots=pivots, close=close)
    second = samples_from_episodes(episodes, pivots=pivots, close=close)
    assert first == second