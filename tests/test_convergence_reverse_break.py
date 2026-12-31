"""收敛区间突破内部首个顶点后，两根反向 Zigzag 线段反向突破对侧顶点：单样本测试。

口径（用户确认 2026-12-27）：

- 触发 = 回放 episode 的第一条折点突破事件（`stage == 1`）：收盘价首次越过最近的内部顶点；
- 反向目标 = 对侧最近的内部顶点（向上突破看内部低点，向下突破看内部高点）；
- 反向线段 = Zigzag 腿，自触发根起（腿首根 `>=` 触发根）的第一根、第二根与突破方向相反的腿；
- 达成 = 两根反向线段任一根内收盘价严格越过反向目标；
- 两根反向线段走完仍未越过 → 失败；数据结束前不足两根已确认的反向线段 → 删失。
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
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.convergence_replay import (
    ReplayEpisode,
    StageEvent,
)
from chart_pattern_recognition.evaluation.convergence_reverse_break import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    ReverseOutcome,
    measure_sample,
    samples_from_episodes,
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
    price: float = 100.0,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm_index is not None,
        confirm_index=confirm_index,
    )


def _up_pivots() -> list[ZigzagPivot]:
    """上升起步：下降腿 [12,19] 与 [28,39] 是触发后的两根反向线段。"""
    return [
        _pivot(2, PivotKind.LOW, 6),
        _pivot(8, PivotKind.HIGH, 12),
        _pivot(14, PivotKind.LOW, 20),
        _pivot(24, PivotKind.HIGH, 28),
        _pivot(33, PivotKind.LOW, 40),
        _pivot(45, PivotKind.HIGH, None),
    ]


def _down_pivots() -> list[ZigzagPivot]:
    """下降起步的镜像：上升腿 [12,19] 与 [28,39] 是触发后的两根反向线段。"""
    return [
        _pivot(2, PivotKind.HIGH, 6),
        _pivot(8, PivotKind.LOW, 12),
        _pivot(14, PivotKind.HIGH, 20),
        _pivot(24, PivotKind.LOW, 28),
        _pivot(33, PivotKind.HIGH, 40),
        _pivot(45, PivotKind.LOW, None),
    ]


def _flat_close(n: int = 60, value: float = 100.0) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


# ------------------------------------------------------------------ up / down 达成


def test_up_trigger_targets_nearest_internal_high_and_reverse_internal_low() -> None:
    close = _flat_close()
    close[10] = 106.0
    close[15] = 94.0
    sample = measure_sample(_episode(), pivots=_up_pivots(), close=close)
    assert sample is not None, "stage 1 事件应产出样本"
    assert sample.direction is ConvergenceDirection.UP
    assert sample.trigger_bar == 10
    assert sample.trigger_close == pytest.approx(106.0)
    assert sample.trigger_level == pytest.approx(105.0), "被突破的是最近的内部高点 105，不是 110"
    assert sample.target_price == pytest.approx(95.0), "反向目标是最近的内部低点 95，不是 90"
    assert sample.outcome is ReverseOutcome.SUCCESS
    assert sample.hit_leg == 1
    assert sample.hit_bar == 15
    assert sample.bars_to_hit == 5, "达成根数 = 达成根 − 触发根"
    assert sample.first_leg_start_bar == 12
    assert sample.window_end_bar == 39, "观察窗结束 = 第二根反向线段确认前一根"


def test_up_success_in_second_reverse_leg() -> None:
    close = _flat_close()
    close[30] = 94.0
    sample = measure_sample(_episode(), pivots=_up_pivots(), close=close)
    assert sample is not None
    assert sample.outcome is ReverseOutcome.SUCCESS
    assert sample.hit_leg == 2
    assert sample.hit_bar == 30
    assert sample.bars_to_hit == 20


def test_up_fails_when_neither_reverse_leg_closes_below_target() -> None:
    close = _flat_close()
    close[15] = 96.0
    close[30] = 95.0  # 等于目标不算突破（严格小于）
    sample = measure_sample(_episode(), pivots=_up_pivots(), close=close)
    assert sample is not None
    assert sample.outcome is ReverseOutcome.FAILED
    assert sample.hit_leg is None
    assert sample.hit_bar is None
    assert sample.bars_to_hit is None
    assert sample.window_end_bar == 39


def test_break_between_the_two_reverse_legs_does_not_count() -> None:
    close = _flat_close()
    close[22] = 10.0  # 落在两根下降线段之间的上升腿 [20,27]
    sample = measure_sample(_episode(), pivots=_up_pivots(), close=close)
    assert sample is not None
    assert sample.outcome is ReverseOutcome.FAILED


def test_break_outside_reverse_leg_window_does_not_count() -> None:
    close = _flat_close()
    close[8] = 10.0  # 触发根之前
    close[42] = 10.0  # 第二根反向线段走完之后
    sample = measure_sample(_episode(), pivots=_up_pivots(), close=close)
    assert sample is not None
    assert sample.outcome is ReverseOutcome.FAILED


def test_down_trigger_is_mirror_of_up() -> None:
    close = _flat_close()
    close[10] = 94.0
    close[15] = 106.0
    episode = _episode(
        direction=ConvergenceDirection.DOWN,
        trigger_level=95.0,
        trigger_price=94.0,
    )
    sample = measure_sample(episode, pivots=_down_pivots(), close=close)
    assert sample is not None
    assert sample.direction is ConvergenceDirection.DOWN
    assert sample.trigger_level == pytest.approx(95.0), "向下突破最近内部低点 95"
    assert sample.target_price == pytest.approx(105.0), "反向目标是最近的内部高点 105"
    assert sample.outcome is ReverseOutcome.SUCCESS
    assert sample.hit_leg == 1
    assert sample.hit_bar == 15
    assert sample.bars_to_hit == 5


# ------------------------------------------------------------------ 线段选择与删失


def test_reverse_leg_starting_before_trigger_is_skipped() -> None:
    pivots = [
        _pivot(2, PivotKind.LOW, 6),
        _pivot(8, PivotKind.HIGH, 12),
        _pivot(14, PivotKind.LOW, 20),  # 下降腿 [12,19]：起点早于触发根 15，跳过
        _pivot(24, PivotKind.HIGH, 28),
        _pivot(33, PivotKind.LOW, 40),  # 第一根反向腿 [28,39]
        _pivot(42, PivotKind.HIGH, 48),
        _pivot(52, PivotKind.LOW, 56),  # 第二根反向腿 [48,55]
        _pivot(58, PivotKind.HIGH, None),
    ]
    close = _flat_close(70)
    close[16] = 90.0  # 只落在被跳过的腿里
    sample = measure_sample(
        _episode(trigger_bar=15), pivots=pivots, close=close
    )
    assert sample is not None
    assert sample.first_leg_start_bar == 28
    assert sample.window_end_bar == 55
    assert sample.outcome is ReverseOutcome.FAILED, "起点早于触发根的腿不算反向线段"

    close_hit = _flat_close(70)
    close_hit[50] = 90.0
    hit = measure_sample(
        _episode(trigger_bar=15), pivots=pivots, close=close_hit
    )
    assert hit is not None
    assert hit.outcome is ReverseOutcome.SUCCESS
    assert hit.hit_leg == 2
    assert hit.hit_bar == 50


def test_reverse_leg_starting_on_trigger_bar_counts() -> None:
    close = _flat_close()
    close[15] = 94.0
    sample = measure_sample(
        _episode(trigger_bar=12), pivots=_up_pivots(), close=close
    )
    assert sample is not None
    assert sample.first_leg_start_bar == 12
    assert sample.outcome is ReverseOutcome.SUCCESS


def test_censored_when_second_reverse_leg_unconfirmed() -> None:
    pivots = _up_pivots()[:4] + [_pivot(33, PivotKind.LOW, None)]
    sample = measure_sample(_episode(), pivots=pivots, close=_flat_close())
    assert sample is not None
    assert sample.outcome is ReverseOutcome.CENSORED
    assert sample.hit_leg is None
    assert sample.hit_bar is None
    assert sample.window_end_bar is None
    assert sample.first_leg_start_bar == 12


def test_censored_when_no_reverse_leg_starts_after_trigger() -> None:
    sample = measure_sample(
        _episode(trigger_bar=50), pivots=_up_pivots(), close=_flat_close()
    )
    assert sample is not None
    assert sample.outcome is ReverseOutcome.CENSORED
    assert sample.first_leg_start_bar is None
    assert sample.window_end_bar is None


# ------------------------------------------------------------------ 触发与分组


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
    assert measure_sample(episode, pivots=_up_pivots(), close=_flat_close()) is None


def test_trigger_uses_first_stage_event() -> None:
    later = StageEvent(
        stage=2,
        direction=ConvergenceDirection.UP,
        bar=20,
        time=_START + 20 * _STEP,
        price=112.0,
        level_price=110.0,
    )
    close = _flat_close()
    close[15] = 94.0
    sample = measure_sample(
        _episode(extra_events=(later,)), pivots=_up_pivots(), close=close
    )
    assert sample is not None
    assert sample.trigger_bar == 10, "triggers 取第一条 stage 1 事件，不是后续升级事件"
    assert sample.trigger_level == pytest.approx(105.0)


def test_group_classification_follows_structure_level() -> None:
    four = measure_sample(_episode(), pivots=_up_pivots(), close=_flat_close())
    assert four is not None and four.group == GROUP_4PT
    six = measure_sample(
        _episode(level_initial=ConvergenceLevel.CONFIRMED_6PT, level=ConvergenceLevel.CONFIRMED_6PT),
        pivots=_up_pivots(),
        close=_flat_close(),
    )
    assert six is not None and six.group == GROUP_6PT
    upgraded = measure_sample(
        _episode(level_initial=ConvergenceLevel.WARNING_4PT, level=ConvergenceLevel.CONFIRMED_6PT),
        pivots=_up_pivots(),
        close=_flat_close(),
    )
    assert upgraded is not None and upgraded.group == GROUP_4TO6


# ------------------------------------------------------------------ 重复去重


def _long_up_pivots() -> list[ZigzagPivot]:
    return [
        _pivot(2, PivotKind.LOW, 6),
        _pivot(8, PivotKind.HIGH, 12),
        _pivot(14, PivotKind.LOW, 20),
        _pivot(24, PivotKind.HIGH, 28),
        _pivot(33, PivotKind.LOW, 40),
        _pivot(45, PivotKind.HIGH, 48),
        _pivot(52, PivotKind.LOW, 56),
        _pivot(60, PivotKind.HIGH, 64),
        _pivot(66, PivotKind.LOW, 70),
        _pivot(72, PivotKind.HIGH, None),
    ]


def test_samples_from_episodes_drops_trigger_inside_previous_window() -> None:
    pivots = _long_up_pivots()
    close = _flat_close(80)
    close[15] = 94.0
    episodes = [
        _episode(trigger_bar=10),
        _episode(trigger_bar=12),  # 与第一条同顶点（105）且落在观察窗 [12, 39] 内 → 重复丢弃
        _episode(trigger_bar=42),  # 窗口结束后 → 保留
    ]
    samples, skipped = samples_from_episodes(episodes, pivots=pivots, close=close)
    assert [sample.trigger_bar for sample in samples] == [10, 42]
    assert skipped == 1
    assert samples[1].first_leg_start_bar == 48
    assert samples[1].window_end_bar == 69


def test_samples_from_episodes_keeps_triggers_after_window_end() -> None:
    pivots = _long_up_pivots()
    close = _flat_close(80)
    episodes = [
        _episode(trigger_bar=10),
        _episode(trigger_bar=42),
    ]
    samples, skipped = samples_from_episodes(episodes, pivots=pivots, close=close)
    assert [sample.trigger_bar for sample in samples] == [10, 42]
    assert skipped == 0


def test_dedup_boundary_trigger_at_window_end_is_duplicate() -> None:
    pivots = _long_up_pivots()
    close = _flat_close(80)
    # 第一条样本（trigger 10, 顶点 105）观察窗 [12, 39]：同顶点的 39 仍算重复、40 不算
    dropped, skipped = samples_from_episodes(
        [_episode(trigger_bar=10), _episode(trigger_bar=39)],
        pivots=pivots,
        close=close,
    )
    assert [sample.trigger_bar for sample in dropped] == [10]
    assert skipped == 1

    kept, skipped_kept = samples_from_episodes(
        [_episode(trigger_bar=10), _episode(trigger_bar=40)],
        pivots=pivots,
        close=close,
    )
    assert [sample.trigger_bar for sample in kept] == [10, 40]
    assert skipped_kept == 0


def test_samples_from_episodes_keeps_distinct_vertex_or_direction_inside_window() -> None:
    pivots = _long_up_pivots()
    close = _flat_close(80)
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
    assert skipped == 0, "不同顶点、不同方向的触发即使落在观察窗内也各自独立"


def test_samples_from_episodes_empty_input_is_empty_result() -> None:
    samples, skipped = samples_from_episodes(
        [], pivots=_up_pivots(), close=_flat_close()
    )
    assert samples == ()
    assert skipped == 0


def test_samples_from_episodes_is_idempotent() -> None:
    pivots = _long_up_pivots()
    close = _flat_close(80)
    close[15] = 94.0
    episodes = [_episode(trigger_bar=10), _episode(trigger_bar=42)]
    first = samples_from_episodes(episodes, pivots=pivots, close=close)
    second = samples_from_episodes(episodes, pivots=pivots, close=close)
    assert first == second


def test_samples_from_episodes_ignores_episodes_without_trigger() -> None:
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
        state=ConvergenceState.EXPIRED,
        breakout=None,
        stage=0,
        stage_events=(),
        terminal_bar=30,
        terminal_time=_START + 30 * _STEP,
        last_bar=30,
    )
    samples, skipped = samples_from_episodes(
        [episode], pivots=_up_pivots(), close=_flat_close()
    )
    assert samples == ()
    assert skipped == 0