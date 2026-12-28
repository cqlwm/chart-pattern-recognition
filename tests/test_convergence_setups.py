"""收敛区间候选交易模式（evaluation/convergence_setups.py）单元测试。

口径：

- 8 个候选臂 = 4 对同入场根反向对照：
  ``stage_break/stage_fade``（触发根收盘）、``follow_confirm/follow_fade``
  （顺势三笔确认根收盘）、``reverse_confirm/reverse_cont``（反向突破命中根收盘）、
  ``boundary_break/boundary_fade``（边界突破根收盘）；
- 统一交易模型：入场根收盘价，1×ATR(8) 止损，rr×ATR(8) 目标，72 根时间屏障，
  同根先止损（保守），往返 14bp 成本。
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceDirection,
    ConvergenceLevel,
)
from chart_pattern_recognition.evaluation.convergence_breakout import BreakoutSample
from chart_pattern_recognition.evaluation.convergence_follow_structure import (
    GROUP_4PT,
    FollowOutcome,
    FollowSample,
)
from chart_pattern_recognition.evaluation.convergence_reverse_break import (
    ReverseBreakSample,
    ReverseOutcome,
)
from chart_pattern_recognition.evaluation.convergence_setups import (
    SetupArm,
    SetupTrade,
    analyze_frame,
    build_trades,
    simulate_barrier,
)

_START = 1_700_000_000
_STEP = 14_400
_COST_R = 100.0 * 0.0014 / 10.0  # entry=100, atr=10 → 每笔往返成本（R）


# ------------------------------------------------------------------ simulate_barrier


def test_simulate_barrier_target_long() -> None:
    high = np.asarray([100.0, 121.0, 121.0], dtype=np.float64)
    low = np.asarray([100.0, 95.0, 95.0], dtype=np.float64)
    close = np.asarray([100.0, 119.0, 119.0], dtype=np.float64)
    result = simulate_barrier(
        high=high,
        low=low,
        close=close,
        entry_bar=0,
        direction=1,
        entry=100.0,
        atr=10.0,
        rr=2.0,
    )
    assert result is not None
    assert result.exit_reason == "target"
    assert result.bars_held == 1
    assert math.isclose(result.r_gross, 2.0)
    assert math.isclose(result.r_net, 2.0 - _COST_R)


def test_simulate_barrier_same_bar_stop_first() -> None:
    high = np.asarray([100.0, 125.0, 125.0], dtype=np.float64)
    low = np.asarray([100.0, 89.0, 89.0], dtype=np.float64)
    close = np.asarray([100.0, 100.0, 100.0], dtype=np.float64)
    result = simulate_barrier(
        high=high,
        low=low,
        close=close,
        entry_bar=0,
        direction=1,
        entry=100.0,
        atr=10.0,
        rr=2.0,
    )
    assert result is not None
    assert result.exit_reason == "stop"
    assert result.bars_held == 1
    assert math.isclose(result.r_gross, -1.0)
    assert math.isclose(result.r_net, -1.0 - _COST_R)


def test_simulate_barrier_short_target() -> None:
    high = np.asarray([100.0, 100.0, 100.0], dtype=np.float64)
    low = np.asarray([100.0, 79.0, 79.0], dtype=np.float64)
    close = np.asarray([100.0, 85.0, 85.0], dtype=np.float64)
    result = simulate_barrier(
        high=high,
        low=low,
        close=close,
        entry_bar=0,
        direction=-1,
        entry=100.0,
        atr=10.0,
        rr=2.0,
    )
    assert result is not None
    assert result.exit_reason == "target"
    assert math.isclose(result.r_gross, 2.0)


def test_simulate_barrier_timeout_at_close() -> None:
    n = 10
    close = np.full(n, 100.0)
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    result = simulate_barrier(
        high=high,
        low=low,
        close=close,
        entry_bar=0,
        direction=1,
        entry=100.0,
        atr=10.0,
        rr=2.0,
        max_hold_bars=5,
    )
    assert result is not None
    assert result.exit_reason == "timeout"
    assert result.bars_held == 5
    assert math.isclose(result.r_gross, 0.0)
    assert math.isclose(result.r_net, -_COST_R)


def test_simulate_barrier_truncates_at_data_end() -> None:
    n = 4
    close = np.full(n, 100.0)
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    result = simulate_barrier(
        high=high,
        low=low,
        close=close,
        entry_bar=0,
        direction=1,
        entry=100.0,
        atr=10.0,
        rr=2.0,
    )
    assert result is not None
    assert result.exit_reason == "timeout"
    assert result.bars_held == 3


def test_simulate_barrier_rejects_unusable_inputs() -> None:
    n = 5
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    close = np.full(n, 100.0)
    assert (
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=n - 1,
            direction=1, entry=100.0, atr=10.0, rr=2.0,
        )
        is None
    ), "入场根之后没有 K 线 → 不可交易"
    assert (
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=0,
            direction=1, entry=100.0, atr=math.nan, rr=2.0,
        )
        is None
    )
    assert (
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=0,
            direction=1, entry=100.0, atr=0.0, rr=2.0,
        )
        is None
    )
    assert (
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=0,
            direction=1, entry=100.0, atr=-1.0, rr=2.0,
        )
        is None
    )


def test_simulate_barrier_validates_direction_and_rr() -> None:
    n = 5
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    close = np.full(n, 100.0)
    with pytest.raises(ValueError):
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=0,
            direction=0, entry=100.0, atr=10.0, rr=2.0,
        )
    with pytest.raises(ValueError):
        simulate_barrier(
            high=high, low=low, close=close, entry_bar=0,
            direction=1, entry=100.0, atr=10.0, rr=0.0,
        )


# ------------------------------------------------------------------ build_trades


def _flat_arrays(
    n: int = 80,
) -> tuple[NDArray[np.int64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    times = np.arange(n, dtype=np.int64) * _STEP + _START
    close = np.full(n, 100.0)
    high = np.full(n, 100.0)
    low = np.full(n, 100.0)
    return times, high, low, close


def _follow(
    *,
    direction: ConvergenceDirection = ConvergenceDirection.UP,
    outcome: FollowOutcome = FollowOutcome.SUCCESS,
    trigger_bar: int = 5,
    confirm_bar: int | None = 40,
) -> FollowSample:
    return FollowSample(
        symbol="AAAUSDT",
        interval="4h",
        group=GROUP_4PT,
        direction=direction,
        trigger_bar=trigger_bar,
        trigger_time=_START + trigger_bar * _STEP,
        trigger_close=106.0,
        trigger_level=105.0,
        outcome=outcome,
        shape=None,
        breakout_leg_start_bar=2,
        window_end_bar=None if confirm_bar is None else confirm_bar - 1,
        confirm_bar=confirm_bar,
        bars_to_confirm=None if confirm_bar is None else confirm_bar - trigger_bar,
    )


def _reverse(
    *,
    direction: ConvergenceDirection = ConvergenceDirection.DOWN,
    outcome: ReverseOutcome = ReverseOutcome.SUCCESS,
    hit_bar: int | None = 30,
) -> ReverseBreakSample:
    return ReverseBreakSample(
        symbol="AAAUSDT",
        interval="4h",
        group=GROUP_4PT,
        direction=direction,
        trigger_bar=5,
        trigger_time=_START + 5 * _STEP,
        trigger_close=94.0,
        trigger_level=95.0,
        target_price=105.0,
        outcome=outcome,
        hit_leg=1 if hit_bar is not None else None,
        hit_bar=hit_bar,
        bars_to_hit=None if hit_bar is None else hit_bar - 5,
        first_leg_start_bar=6,
        window_end_bar=35,
    )


def _breakout(
    *,
    direction: ConvergenceDirection = ConvergenceDirection.UP,
    breakout_bar: int = 20,
) -> BreakoutSample:
    return BreakoutSample(
        symbol="AAAUSDT",
        interval="4h",
        group=GROUP_4PT,
        direction=direction,
        breakout_bar=breakout_bar,
        breakout_time=_START + breakout_bar * _STEP,
        entry=100.0,
        width=10.0,
        width_atr=1.0,
        level_at_breakout=ConvergenceLevel.WARNING_4PT,
        upgraded_later=False,
        stage_at_breakout=0,
        stage_at_horizon=1,
        stage_gain_at_horizon=1,
        windows=(),
        mfe_pct=2.0,
        mae_pct=1.0,
        mfe_width=0.2,
        mae_width=0.1,
        reach_1x=True,
        bars_to_1x=5,
        false_breakout=False,
        bars_to_false=None,
        reverse_break=False,
    )


def _build(
    *,
    follow: tuple[FollowSample, ...] = (),
    reverse: tuple[ReverseBreakSample, ...] = (),
    breakouts: tuple[BreakoutSample, ...] = (),
    rr_values: tuple[float, ...] = (2.0,),
    n: int = 80,
) -> tuple[list[SetupTrade], int]:
    times, high, low, close = _flat_arrays(n)
    atr = np.full(n, 10.0)
    trades, skipped = build_trades(
        symbol="AAAUSDT",
        interval="4h",
        follow_samples=follow,
        reverse_samples=reverse,
        breakouts=breakouts,
        times=times,
        high=high,
        low=low,
        close=close,
        atr=atr,
        rr_values=rr_values,
    )
    return list(trades), skipped


def _by_arm(trades: list[SetupTrade]) -> dict[str, list[SetupTrade]]:
    grouped: dict[str, list[SetupTrade]] = {}
    for trade in trades:
        grouped.setdefault(trade.arm, []).append(trade)
    return grouped


def test_build_trades_stage_and_follow_arms() -> None:
    trades, skipped = _build(
        follow=(_follow(direction=ConvergenceDirection.UP, confirm_bar=40),),
        rr_values=(2.0, 3.0),
    )
    assert skipped == 0
    grouped = _by_arm(trades)
    assert set(grouped) == {
        SetupArm.STAGE_BREAK.value,
        SetupArm.STAGE_FADE.value,
        SetupArm.FOLLOW_CONFIRM.value,
        SetupArm.FOLLOW_FADE.value,
    }
    for arm_trades in grouped.values():
        assert [t.rr for t in arm_trades] == [2.0, 3.0]
    assert grouped[SetupArm.STAGE_BREAK.value][0].entry_bar == 5
    assert grouped[SetupArm.STAGE_BREAK.value][0].direction == 1
    assert grouped[SetupArm.STAGE_FADE.value][0].direction == -1
    assert grouped[SetupArm.FOLLOW_CONFIRM.value][0].entry_bar == 40
    assert grouped[SetupArm.FOLLOW_CONFIRM.value][0].direction == 1
    assert grouped[SetupArm.FOLLOW_FADE.value][0].direction == -1
    assert grouped[SetupArm.STAGE_BREAK.value][0].breakout_direction == "up"


def test_build_trades_failed_follow_emits_only_stage_arms() -> None:
    trades, _ = _build(
        follow=(
            _follow(
                direction=ConvergenceDirection.DOWN,
                outcome=FollowOutcome.FAILED,
                confirm_bar=None,
            ),
        )
    )
    grouped = _by_arm(trades)
    assert set(grouped) == {SetupArm.STAGE_BREAK.value, SetupArm.STAGE_FADE.value}
    assert grouped[SetupArm.STAGE_BREAK.value][0].direction == -1
    assert grouped[SetupArm.STAGE_FADE.value][0].direction == 1


def test_build_trades_reverse_arms_flip_direction() -> None:
    trades, _ = _build(
        reverse=(
            _reverse(
                direction=ConvergenceDirection.DOWN,
                outcome=ReverseOutcome.SUCCESS,
                hit_bar=30,
            ),
        )
    )
    grouped = _by_arm(trades)
    assert set(grouped) == {
        SetupArm.REVERSE_CONFIRM.value,
        SetupArm.REVERSE_CONT.value,
    }
    assert grouped[SetupArm.REVERSE_CONFIRM.value][0].entry_bar == 30
    assert grouped[SetupArm.REVERSE_CONFIRM.value][0].direction == 1
    assert grouped[SetupArm.REVERSE_CONT.value][0].direction == -1


def test_build_trades_failed_reverse_emits_nothing() -> None:
    trades, _ = _build(
        reverse=(
            _reverse(outcome=ReverseOutcome.FAILED, hit_bar=None),
        )
    )
    assert trades == []


def test_build_trades_boundary_arms() -> None:
    trades, _ = _build(breakouts=(_breakout(direction=ConvergenceDirection.UP, breakout_bar=20),))
    grouped = _by_arm(trades)
    assert set(grouped) == {
        SetupArm.BOUNDARY_BREAK.value,
        SetupArm.BOUNDARY_FADE.value,
    }
    assert grouped[SetupArm.BOUNDARY_BREAK.value][0].entry_bar == 20
    assert grouped[SetupArm.BOUNDARY_BREAK.value][0].direction == 1
    assert grouped[SetupArm.BOUNDARY_FADE.value][0].direction == -1


def test_build_trades_skips_signals_at_last_bar() -> None:
    trades, skipped = _build(
        follow=(
            _follow(
                outcome=FollowOutcome.FAILED,
                confirm_bar=None,
                trigger_bar=79,
            ),
        ),
        n=80,
    )
    assert trades == []
    assert skipped == 2, "同一触发的两个臂都不可交易"


# ------------------------------------------------------------------ analyze_frame


def test_analyze_frame_smoke_short_frame() -> None:
    n = 10
    frame = pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * _STEP + _START,
            "open": np.full(n, 100.0),
            "high": np.full(n, 100.0),
            "low": np.full(n, 100.0),
            "close": np.full(n, 100.0),
            "volume": np.full(n, 1000.0),
        }
    )
    analysis = analyze_frame("AAAUSDT", "4h", frame)
    assert analysis.symbol == "AAAUSDT"
    assert analysis.interval == "4h"
    assert analysis.bars == n
    assert analysis.episodes == 0
    assert analysis.follow_triggers == 0
    assert analysis.trades == ()
    assert analysis.skipped == 0


def test_analyze_frame_runs_on_wave_frame() -> None:
    from tests.test_convergence_replay import wave_frame

    frame = wave_frame(
        [10.0, 8.0, 6.0, 4.0, 3.0],
        tail=[103, 106, 110, 115, 120, 125, 130],
    )
    analysis = analyze_frame("AAAUSDT", "1h", frame)
    assert analysis.bars == len(frame)
    assert analysis.follow_triggers >= 1
    assert len(analysis.trades) >= 2