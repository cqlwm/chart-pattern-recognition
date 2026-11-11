"""屏障模拟测试：同根先止损、超时、未决、成本与参数校验。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import (
    DEFAULT_BARRIER_SPEC,
    BarrierKind,
    BarrierOutcome,
    BarrierSpec,
    simulate_barrier,
    simulate_barrier_arrays,
)


def _frame(highs: list[float], lows: list[float], closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": np.arange(len(highs), dtype=np.int64) * 3600,
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.ones(len(highs), dtype=np.float64),
        }
    )


def _long(
    frame: pd.DataFrame,
    *,
    spec: BarrierSpec = DEFAULT_BARRIER_SPEC,
) -> BarrierOutcome:
    return simulate_barrier(
        frame,
        trigger_index=1,
        direction=1,
        entry=100.0,
        stop=95.0,
        target=110.0,
        spec=spec,
    )


def test_target_is_hit_at_barrier_price() -> None:
    frame = _frame([100, 100, 111], [100, 100, 96], [100, 100, 108])

    outcome = _long(frame)

    assert outcome.kind is BarrierKind.TARGET
    assert (outcome.exit_index, outcome.exit_price) == (2, 110.0)
    assert outcome.bars_held == 1
    assert outcome.r_gross == pytest.approx(2.0)


def test_stop_is_hit_at_barrier_price() -> None:
    frame = _frame([100, 100, 99], [100, 100, 94], [100, 100, 95])

    outcome = _long(frame)

    assert outcome.kind is BarrierKind.STOP
    assert outcome.exit_price == pytest.approx(95.0)
    assert outcome.r_gross == pytest.approx(-1.0)


def test_same_bar_both_barriers_counts_as_stop() -> None:
    frame = _frame([100, 100, 111], [100, 100, 94], [100, 100, 100])

    outcome = _long(frame)

    assert outcome.kind is BarrierKind.STOP, "同根双触必须按止损成交"


def test_entry_bar_itself_is_never_judged() -> None:
    frame = _frame([100, 200, 100], [100, 0, 100], [100, 100, 100])

    outcome = _long(frame)

    assert outcome.kind is BarrierKind.OPEN, "触发根的影线不参与判定"


def test_timeout_exits_at_close() -> None:
    frame = _frame([100, 100, 100, 100], [100, 100, 100, 100], [100, 101, 102, 103])

    outcome = _long(frame, spec=BarrierSpec(max_hold_bars=2))

    assert outcome.kind is BarrierKind.TIMEOUT
    assert outcome.exit_index == 3
    assert outcome.exit_price == pytest.approx(103.0)
    assert outcome.r_net is not None


def test_open_when_data_ends_first() -> None:
    frame = _frame([100, 100, 100], [100, 100, 100], [100, 101, 102])

    outcome = _long(frame, spec=BarrierSpec(max_hold_bars=5))

    assert outcome.kind is BarrierKind.OPEN
    assert outcome.r_gross is None and outcome.r_net is None


def test_cost_is_charged_in_r() -> None:
    frame = _frame([100, 100, 111], [100, 100, 96], [100, 100, 108])

    outcome = _long(frame, spec=BarrierSpec(fee=0.001, slippage=0.0))

    assert outcome.cost_r == pytest.approx(100 * 0.002 / 5)
    assert outcome.r_net == pytest.approx(2.0 - 0.04)


def test_short_side_mirror() -> None:
    frame = _frame([100, 100, 101], [100, 100, 89], [100, 100, 91])

    outcome = simulate_barrier(
        frame,
        trigger_index=1,
        direction=-1,
        entry=100.0,
        stop=105.0,
        target=90.0,
    )

    assert outcome.kind is BarrierKind.TARGET
    assert outcome.r_gross == pytest.approx(2.0)


def test_invalid_inputs_raise() -> None:
    frame = _frame([100, 100, 100], [100, 100, 100], [100, 100, 100])

    with pytest.raises(ValueError, match="risk"):
        simulate_barrier(
            frame, trigger_index=1, direction=1, entry=100.0, stop=101.0, target=110.0
        )
    with pytest.raises(ValueError, match="direction"):
        simulate_barrier(
            frame, trigger_index=1, direction=0, entry=100.0, stop=95.0, target=110.0
        )
    with pytest.raises(ValueError, match="trigger_index"):
        simulate_barrier(
            frame, trigger_index=5, direction=1, entry=100.0, stop=95.0, target=110.0
        )
    with pytest.raises(ValueError, match="max_hold_bars"):
        BarrierSpec(max_hold_bars=0)
    with pytest.raises(ValueError, match="fee"):
        BarrierSpec(fee=-0.1)


def test_array_core_matches_dataframe_wrapper() -> None:
    frame = _frame([100, 100, 111], [100, 100, 96], [100, 100, 108])

    wrapper = _long(frame)
    arrays = simulate_barrier_arrays(
        frame["high"],
        frame["low"],
        frame["close"],
        trigger_index=1,
        direction=1,
        entry=100.0,
        stop=95.0,
        target=110.0,
    )

    assert arrays == wrapper


def test_array_core_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="长度"):
        simulate_barrier_arrays(
            [1.0, 2.0],
            [1.0],
            [1.0, 2.0],
            trigger_index=0,
            direction=1,
            entry=1.0,
            stop=0.5,
            target=2.0,
        )


def test_outcome_is_a_value_object() -> None:
    frame = _frame([100, 100, 111], [100, 100, 96], [100, 100, 108])
    outcome = _long(frame)

    assert outcome == _long(frame), "同一输入必须给出同一结果"
    with pytest.raises(AttributeError):
        outcome.kind = BarrierKind.STOP  # type: ignore[misc]
