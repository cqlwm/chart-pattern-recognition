"""L4.5d 最小指导层测试：P1 恒 NO_TRADE，理由与情景可解释。"""

from __future__ import annotations

from dataclasses import fields

import numpy as np
import pandas as pd

from chart_pattern_recognition.analysis.guidance import (
    Guidance,
    GuidanceAction,
    GuidanceReasonCode,
    ScenarioDirection,
    build_guidance,
)
from chart_pattern_recognition.analysis.snapshot import (
    MarketSnapshot,
    SnapshotInputs,
    SnapshotSpec,
    build_snapshot,
)
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot


def _spec() -> SnapshotSpec:
    return SnapshotSpec(
        version="guidance-test",
        pivot_lookback=6,
        level_lookback=4,
        pattern_lookback=4,
        epsilon_atr=0.1,
        min_history_bars=5,
        vol_window=8,
        pattern_max_age_bars=3,
    )


def _bars(close: list[float] | None = None) -> pd.DataFrame:
    values = np.array(
        close
        if close is not None
        else [100.0, 90.0, 100.0, 110.0, 100.0, 95.0, 100.0, 115.0, 105.0],
        dtype=np.float64,
    )
    return pd.DataFrame(
        {
            "time": np.arange(values.size, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(values.size, 10.0),
        }
    )


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 115.0, PivotKind.HIGH, True, 8),
    )


def _snapshot(
    *,
    bars: pd.DataFrame | None = None,
    pivots: tuple[ZigzagPivot, ...] | None = None,
    atr: np.ndarray | None = None,
    ema: np.ndarray | None = None,
    alpha: np.ndarray | None = None,
    as_of_index: int = 8,
) -> MarketSnapshot:
    frame = _bars() if bars is None else bars
    n = len(frame)
    inputs = SnapshotInputs(
        bars=frame,
        pivots=_pivots() if pivots is None else pivots,
        atr=np.full(n, 2.0, dtype=np.float64) if atr is None else atr,
        ema=np.full(n, 100.0, dtype=np.float64) if ema is None else ema,
        alpha_value=np.full(n, np.nan, dtype=np.float64) if alpha is None else alpha,
        patterns=(),
    )
    return build_snapshot(
        inputs,
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=as_of_index,
        spec=_spec(),
    )


def test_guidance_is_no_trade_with_reasons_and_scenarios() -> None:
    alpha = np.full(9, 100.0, dtype=np.float64)
    guidance = build_guidance(_snapshot(alpha=alpha))

    assert guidance.action is GuidanceAction.NO_TRADE
    assert [reason.code for reason in guidance.reasons] == [
        GuidanceReasonCode.NO_VALIDATED_SETUP
    ]
    assert guidance.reasons[0].message
    assert guidance.watch_levels == (110.0, 100.0, 95.0)
    assert [scenario.direction for scenario in guidance.scenarios] == [
        ScenarioDirection.UP,
        ScenarioDirection.DOWN,
    ]
    up, down = guidance.scenarios
    assert up.trigger_price == 110.0
    assert up.invalidation_price == 100.0
    assert down.trigger_price == 100.0
    assert down.invalidation_price == 110.0


def test_warmup_guidance_reports_every_missing_input() -> None:
    bars = _bars().iloc[:3].copy()
    n = len(bars)
    snapshot = _snapshot(
        bars=bars,
        pivots=(),
        atr=np.full(n, np.nan, dtype=np.float64),
        ema=np.full(n, np.nan, dtype=np.float64),
        alpha=np.full(n, np.nan, dtype=np.float64),
        as_of_index=1,
    )
    guidance = build_guidance(snapshot)

    assert [reason.code for reason in guidance.reasons] == [
        GuidanceReasonCode.NO_VALIDATED_SETUP,
        GuidanceReasonCode.WARMUP_INCOMPLETE,
        GuidanceReasonCode.ATR_NOT_READY,
        GuidanceReasonCode.EMA_NOT_READY,
        GuidanceReasonCode.STRUCTURE_UNKNOWN,
        GuidanceReasonCode.NO_KEY_LEVELS,
    ]
    assert guidance.scenarios == ()
    assert guidance.watch_levels == ()


def test_unknown_structure_is_reported_but_levels_can_remain() -> None:
    guidance = build_guidance(_snapshot(as_of_index=7))

    assert GuidanceReasonCode.STRUCTURE_UNKNOWN in {
        reason.code for reason in guidance.reasons
    }
    assert GuidanceReasonCode.NO_KEY_LEVELS not in {
        reason.code for reason in guidance.reasons
    }
    assert guidance.scenarios


def test_only_resistance_yields_up_scenario_without_invalidation() -> None:
    pivots = (
        ZigzagPivot(7, None, 110.0, PivotKind.HIGH, True, 8),
    )
    guidance = build_guidance(_snapshot(pivots=pivots))

    assert [scenario.direction for scenario in guidance.scenarios] == [
        ScenarioDirection.UP
    ]
    assert guidance.scenarios[0].trigger_price == 110.0
    assert guidance.scenarios[0].invalidation_price is None


def test_only_support_yields_down_scenario_without_invalidation() -> None:
    pivots = (
        ZigzagPivot(7, None, 90.0, PivotKind.LOW, True, 8),
    )
    guidance = build_guidance(_snapshot(pivots=pivots))

    assert [scenario.direction for scenario in guidance.scenarios] == [
        ScenarioDirection.DOWN
    ]
    assert guidance.scenarios[0].trigger_price == 90.0
    assert guidance.scenarios[0].invalidation_price is None


def test_guidance_is_deterministic_and_has_no_trade_card_fields() -> None:
    snapshot = _snapshot(alpha=np.full(9, 100.0, dtype=np.float64))

    first = build_guidance(snapshot)
    second = build_guidance(snapshot)

    assert first == second
    names = {field.name for field in fields(Guidance)}
    assert names == {
        "action",
        "reasons",
        "scenarios",
        "watch_levels",
        "snapshot_hash",
        "snapshot_version",
        "disclaimer",
    }
