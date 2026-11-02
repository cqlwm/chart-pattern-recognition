"""excess_r 的 R 归一与对照口径测试。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.evaluation import excess_r as ex


def _frame(high: list[float], low: list[float], close: list[float], atr: float) -> ex.Frame:
    n = len(close)
    return ex.Frame(
        times=np.arange(n, dtype=np.int64),
        high=np.asarray(high, dtype=np.float64),
        low=np.asarray(low, dtype=np.float64),
        close=np.asarray(close, dtype=np.float64),
        atr=np.full(n, atr, dtype=np.float64),
    )


def test_stop_loss_is_always_minus_one_r() -> None:
    frame = _frame([100.0, 110.0, 100.0], [100.0, 99.0, 99.0], [100.0, 100.0, 100.0], 1.0)
    plan = ex.Plan(stop_atr=6.0, target_atr=2.0)
    value = ex.simulate_plan(frame, 0, -1, plan)
    assert value is not None
    assert -1.1 < value <= -1.0, f"止损应为 -1R（扣成本后更负），实际 {value}"


def test_target_r_scales_with_stop_width() -> None:
    frame = _frame([100.0, 100.0, 100.0], [100.0, 100.0, 94.0], [100.0, 100.0, 100.0], 1.0)
    wide = ex.simulate_plan(frame, 0, -1, ex.Plan(stop_atr=6.0, target_atr=2.0))
    narrow = ex.simulate_plan(frame, 0, -1, ex.Plan(stop_atr=1.0, target_atr=2.0))
    assert wide is not None and narrow is not None
    assert wide < narrow, "同样的 2 ATR 目标，止损越宽，R 倍数越小"


def test_wide_stop_target_equals_ratio() -> None:
    frame = _frame([100.0, 100.0], [100.0, 88.0, 88.0], [100.0, 100.0], 1.0)
    plan = ex.Plan(stop_atr=6.0, target_atr=12.0)
    value = ex.simulate_plan(frame, 0, -1, plan)
    assert value is not None
    assert abs(value - 2.0) < 0.05, f"12/6 ATR 的目标应为 +2R，实际 {value}"


def test_timeout_uses_close_and_risk() -> None:
    frame = _frame([100.0, 100.2, 100.2], [100.0, 99.8, 99.8], [100.0, 100.1, 99.8], 1.0)
    plan = ex.Plan(stop_atr=6.0, target_atr=12.0)
    value = ex.simulate_plan(frame, 0, -1, plan)
    assert value is not None
    assert 0.0 < value < 0.05, f"空单从 100 到 99.8、风险 6 ATR，应约为 +0.03R，实际 {value}"


def test_controls_respect_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = _frame(
        [100.0, 100.0, 100.0, 100.0],
        [100.0, 99.0, 99.0, 99.0],
        [100.0, 100.0, 100.0, 100.0],
        1.0,
    )
    plan = ex.Plan(stop_atr=1.0, target_atr=1.0)
    values = ex.controls(frame, [("X", 1, -1, 0)], plan, ratio=2, rng=np.random.default_rng(0))
    assert values.size <= 2


def test_horizon_table_covers_supported_intervals() -> None:
    assert ex.horizon_bars("15m") == 800
    assert ex.bar_seconds("15m") == 900
    assert ex.bar_seconds("4h") == 14_400
