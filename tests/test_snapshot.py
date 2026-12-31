"""L4.5a 快照测试：结构、regime、关键位与 as-of 过滤。

口径见 `.memory/02-domain-model.md` 与 `.memory/03-coding-design.md`：
- 快照只描述 as_of_index（最后一根已收盘 K 线）及之前的事实
- confirmed 折点必须 confirm_index <= as_of_index
- 未来 K 线污染不得改变快照
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.snapshot import (
    DEFAULT_SNAPSHOT_SPEC,
    LevelKind,
    LevelSource,
    MarketSnapshot,
    PivotLabel,
    SnapshotInputs,
    SnapshotSpec,
    StructureState,
    TrendSide,
    VolBand,
    build_snapshot,
    prepare_inputs,
    snapshot_from_frame,
    snapshot_hash,
    snapshot_to_dict,
)
from chart_pattern_recognition.core.patterns import (
    FormingReason,
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _spec() -> SnapshotSpec:
    return SnapshotSpec(
        version="snapshot-test",
        pivot_lookback=6,
        level_lookback=4,
        pattern_lookback=4,
        epsilon_atr=0.1,
        min_history_bars=5,
        vol_window=8,
        pattern_max_age_bars=3,
    )


def _bars() -> pd.DataFrame:
    close = np.array(
        [100.0, 90.0, 100.0, 110.0, 100.0, 95.0, 100.0, 115.0, 105.0, 100.0, 100.0, 100.0],
        dtype=np.float64,
    )
    return pd.DataFrame(
        {
            "time": np.arange(close.size, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(close.size, 10.0),
        }
    )


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 115.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(9, None, 100.0, PivotKind.LOW, False, None),
    )


def _inputs(
    *,
    bars: pd.DataFrame | None = None,
    pivots: tuple[ZigzagPivot, ...] | None = None,
    atr: np.ndarray | None = None,
    ema: np.ndarray | None = None,
    alpha: np.ndarray | None = None,
    patterns: tuple[PatternMatch, ...] = (),
) -> SnapshotInputs:
    frame = _bars() if bars is None else bars
    n = len(frame)
    atr_values = np.full(n, 2.0, dtype=np.float64) if atr is None else atr
    ema_values = np.full(n, 100.0, dtype=np.float64) if ema is None else ema
    alpha_values = np.full(n, 100.0, dtype=np.float64) if alpha is None else alpha
    return SnapshotInputs(
        bars=frame,
        pivots=_pivots() if pivots is None else pivots,
        atr=atr_values,
        ema=ema_values,
        alpha_value=alpha_values,
        patterns=patterns,
    )


def _snapshot(
    inputs: SnapshotInputs | None = None, *, as_of_index: int = 8
) -> MarketSnapshot:
    return build_snapshot(
        _inputs() if inputs is None else inputs,
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=as_of_index,
        spec=_spec(),
    )


def _pattern(
    *,
    pattern_id: str,
    status: PatternStatus,
    start_index: int,
    end_index: int,
    confirmed_at_index: int | None,
) -> PatternMatch:
    return PatternMatch(
        id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
        status=status,
        forming_reason=(
            None
            if status is PatternStatus.CONFIRMED
            else FormingReason.NO_BREAKOUT
        ),
        score=0.8,
        start_index=start_index,
        end_index=end_index,
        confirmed_at_index=confirmed_at_index,
        points=(),
        guides=(),
    )


def test_snapshot_reports_facts_at_as_of() -> None:
    snapshot = _snapshot()

    assert snapshot.last_price == 105.0
    assert snapshot.as_of_index == 8
    assert snapshot.as_of_time == 8 * 3600
    assert snapshot.alpha_value == 100.0
    assert snapshot.quality.bars == 9
    assert snapshot.quality.warmup_ok is True
    assert snapshot.quality.atr_ready is True
    assert snapshot.quality.ema_ready is True


def test_regime_uses_atr_close_and_ema_distance() -> None:
    regime = _snapshot().regime

    assert regime.vol is VolBand.LOW
    assert regime.trend is TrendSide.ABOVE
    assert regime.atr_pct == pytest.approx(2.0 / 105.0)
    assert regime.ema_distance_atr == pytest.approx(2.5)


def test_structure_labels_and_state() -> None:
    structure = _snapshot().structure

    assert structure.state is StructureState.UPTREND
    assert structure.last_high_label is PivotLabel.HH
    assert structure.last_low_label is PivotLabel.HL
    assert [fact.label for fact in structure.pivots] == [
        PivotLabel.NA,
        PivotLabel.NA,
        PivotLabel.HL,
        PivotLabel.HH,
    ]
    assert [fact.amplitude_atr for fact in structure.pivots] == [
        None,
        10.0,
        7.5,
        10.0,
    ]
    assert structure.last_confirmed is not None
    assert structure.last_confirmed.index == 7
    assert structure.forming is None


def test_structure_downtrend_and_range() -> None:
    down = (
        ZigzagPivot(1, None, 110.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 90.0, PivotKind.HIGH, True, 8),
    )
    down_structure = _snapshot(_inputs(pivots=down)).structure
    assert down_structure.last_high_label is PivotLabel.LH
    assert down_structure.last_low_label is PivotLabel.LL
    assert down_structure.state is StructureState.DOWNTREND

    mixed = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 85.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 120.0, PivotKind.HIGH, True, 8),
    )
    mixed_structure = _snapshot(_inputs(pivots=mixed)).structure
    assert mixed_structure.state is StructureState.RANGE


def test_structure_equal_high_is_eqh() -> None:
    pivots = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 110.1, PivotKind.HIGH, True, 8),
    )
    structure = _snapshot(_inputs(pivots=pivots)).structure

    assert structure.last_high_label is PivotLabel.EQH


def test_as_of_filters_unconfirmed_and_future_pivots() -> None:
    structure = _snapshot(as_of_index=7).structure

    assert [fact.index for fact in structure.pivots] == [1, 3, 5]
    assert structure.pivots[-1].confirmed is True
    assert structure.forming is None
    assert structure.last_confirmed is not None
    assert structure.last_confirmed.index == 5
    assert structure.last_high_label is PivotLabel.NA
    assert structure.last_low_label is PivotLabel.HL
    assert structure.state is StructureState.UNKNOWN


def test_levels_pick_nearest_support_resistance_and_alpha() -> None:
    levels = _snapshot().levels

    assert [(level.price, level.kind, level.source) for level in levels] == [
        (110.0, LevelKind.RESISTANCE, LevelSource.PIVOT),
        (100.0, LevelKind.SUPPORT, LevelSource.ALPHA),
        (95.0, LevelKind.SUPPORT, LevelSource.PIVOT),
    ]
    assert levels[0].distance_atr == pytest.approx(2.5)
    assert levels[1].distance_atr == pytest.approx(-2.5)
    assert levels[2].distance_atr == pytest.approx(-5.0)


def test_patterns_are_filtered_by_confirmation_time() -> None:
    patterns = (
        _pattern(
            pattern_id="confirmed-visible",
            status=PatternStatus.CONFIRMED,
            start_index=1,
            end_index=7,
            confirmed_at_index=8,
        ),
        _pattern(
            pattern_id="confirmed-future",
            status=PatternStatus.CONFIRMED,
            start_index=1,
            end_index=7,
            confirmed_at_index=9,
        ),
        _pattern(
            pattern_id="forming-visible",
            status=PatternStatus.FORMING,
            start_index=3,
            end_index=8,
            confirmed_at_index=None,
        ),
        _pattern(
            pattern_id="forming-future",
            status=PatternStatus.FORMING,
            start_index=3,
            end_index=9,
            confirmed_at_index=None,
        ),
    )

    snapshot = _snapshot(_inputs(patterns=patterns))

    assert [fact.id for fact in snapshot.patterns] == ["confirmed-visible"]
    assert all(
        fact.status is PatternStatus.CONFIRMED for fact in snapshot.patterns
    )


def test_patterns_older_than_max_age_are_excluded() -> None:
    patterns = (
        _pattern(
            pattern_id="old",
            status=PatternStatus.CONFIRMED,
            start_index=1,
            end_index=4,
            confirmed_at_index=5,
        ),
        _pattern(
            pattern_id="fresh",
            status=PatternStatus.CONFIRMED,
            start_index=6,
            end_index=8,
            confirmed_at_index=8,
        ),
    )

    snapshot = _snapshot(_inputs(patterns=patterns))

    assert [fact.id for fact in snapshot.patterns] == ["fresh"]


def test_future_rows_do_not_change_snapshot() -> None:
    inputs = _inputs()
    base = _snapshot(inputs)

    bars = inputs.bars.copy()
    bars.loc[9:, "high"] = 1e9
    bars.loc[9:, "low"] = 1e-9
    bars.loc[9:, "close"] = 1e8
    atr = inputs.atr.copy()
    atr[9:] = 1e9
    ema = inputs.ema.copy()
    ema[9:] = 1e9
    alpha = inputs.alpha_value.copy()
    alpha[9:] = 1e9
    poisoned_pivots = inputs.pivots + (
        ZigzagPivot(10, None, 1e9, PivotKind.HIGH, True, 11),
    )
    poisoned_patterns = inputs.patterns + (
        _pattern(
            pattern_id="future",
            status=PatternStatus.FORMING,
            start_index=9,
            end_index=10,
            confirmed_at_index=None,
        ),
    )
    poisoned = SnapshotInputs(
        bars=bars,
        pivots=poisoned_pivots,
        atr=atr,
        ema=ema,
        alpha_value=alpha,
        patterns=poisoned_patterns,
    )

    assert snapshot_to_dict(base) == snapshot_to_dict(_snapshot(poisoned))


def test_warmup_is_explicit_not_faked() -> None:
    bars = _bars().iloc[:3].copy()
    n = len(bars)
    inputs = SnapshotInputs(
        bars=bars,
        pivots=(),
        atr=np.full(n, np.nan, dtype=np.float64),
        ema=np.full(n, np.nan, dtype=np.float64),
        alpha_value=np.full(n, np.nan, dtype=np.float64),
        patterns=(),
    )

    snapshot = build_snapshot(
        inputs,
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=1,
        spec=_spec(),
    )

    assert snapshot.quality.warmup_ok is False
    assert snapshot.quality.atr_ready is False
    assert snapshot.quality.ema_ready is False
    assert snapshot.regime.vol is VolBand.NA
    assert snapshot.regime.trend is TrendSide.NA
    assert snapshot.regime.atr_pct is None
    assert snapshot.regime.ema_distance_atr is None
    assert snapshot.alpha_value is None
    assert snapshot.structure.state is StructureState.UNKNOWN
    assert snapshot.structure.pivots == ()
    assert snapshot.levels == ()
    json.dumps(snapshot_to_dict(snapshot), allow_nan=False)


def test_snapshot_is_idempotent_and_hash_is_stable() -> None:
    first = _snapshot()
    second = _snapshot()

    assert snapshot_to_dict(first) == snapshot_to_dict(second)
    assert snapshot_hash(first) == snapshot_hash(second)
    assert len(snapshot_hash(first)) == 64


def test_snapshot_from_frame_uses_as_of_boundary() -> None:
    frame = _bars()
    snapshot = snapshot_from_frame(
        frame,
        "BTCUSDT",
        "1h",
        as_of_index=8,
        spec=_spec(),
    )

    assert snapshot.as_of_index == 8
    assert snapshot.quality.bars == 9
    assert snapshot.as_of_time == 8 * 3600


def test_snapshot_from_frame_defaults_to_last_closed_bar() -> None:
    snapshot = snapshot_from_frame(_bars(), "BTCUSDT", "1h", spec=_spec())

    assert snapshot.as_of_index == len(_bars()) - 2


def test_invalid_as_of_raises() -> None:
    with pytest.raises(ValueError, match="as_of_index"):
        _snapshot(as_of_index=-1)
    with pytest.raises(ValueError, match="as_of_index"):
        _snapshot(as_of_index=len(_bars()))


def test_length_mismatch_raises() -> None:
    inputs = _inputs(atr=np.full(len(_bars()) - 1, 2.0, dtype=np.float64))
    with pytest.raises(ValueError, match="atr"):
        _snapshot(inputs)


def test_non_finite_last_price_raises() -> None:
    inputs = _inputs()
    bars = inputs.bars.copy()
    bars.loc[8, "close"] = np.nan
    with pytest.raises(ValueError, match="last_price"):
        _snapshot(replace(inputs, bars=bars))


def test_prepare_inputs_rejects_negative_settled_index() -> None:
    with pytest.raises(ValueError, match="settled_index"):
        prepare_inputs(_bars(), settled_index=-1)


def test_pivot_index_out_of_range_raises() -> None:
    inputs = _inputs(
        pivots=(ZigzagPivot(-1, None, 90.0, PivotKind.LOW, True, 3),)
    )
    with pytest.raises(ValueError, match="pivot.index"):
        _snapshot(inputs)


def test_range_context_only_exists_for_range_state() -> None:
    expanding = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 2),
        ZigzagPivot(3, None, 100.0, PivotKind.HIGH, True, 4),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 6),
        ZigzagPivot(7, None, 110.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(8, None, 85.0, PivotKind.LOW, True, 9),
        ZigzagPivot(9, None, 115.0, PivotKind.HIGH, True, 10),
        ZigzagPivot(10, None, 80.0, PivotKind.LOW, True, 11),
    )
    snapshot = _snapshot(_inputs(pivots=expanding), as_of_index=11)

    assert snapshot.structure.state is StructureState.RANGE
    assert snapshot.structure.range is not None
    assert snapshot.structure.range.shape.value == "expanding"
    assert snapshot.structure.range.high == 115.0
    assert snapshot.structure.range.low == 80.0
    assert snapshot.structure.range.width_atr == pytest.approx(17.5)
    assert snapshot.structure.range.location.value == "inside"

    trend = _snapshot()
    assert trend.structure.state is StructureState.UPTREND
    assert trend.structure.range is None


def test_range_context_is_serialized() -> None:
    pivots = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 2),
        ZigzagPivot(3, None, 100.0, PivotKind.HIGH, True, 4),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 6),
        ZigzagPivot(7, None, 110.0, PivotKind.HIGH, True, 8),
        ZigzagPivot(8, None, 85.0, PivotKind.LOW, True, 9),
        ZigzagPivot(9, None, 115.0, PivotKind.HIGH, True, 10),
        ZigzagPivot(10, None, 80.0, PivotKind.LOW, True, 11),
    )
    payload = snapshot_to_dict(_snapshot(_inputs(pivots=pivots), as_of_index=11))

    structure_raw = payload["structure"]
    assert isinstance(structure_raw, dict)
    structure = cast(dict[str, object], structure_raw)
    range_raw = structure["range"]
    assert isinstance(range_raw, dict)
    range_payload = cast(dict[str, object], range_raw)
    assert range_payload["shape"] == "expanding"


def test_default_snapshot_version_is_v2() -> None:
    assert DEFAULT_SNAPSHOT_SPEC.version == "snapshot-v2"


def test_default_spec_is_usable() -> None:
    snapshot = build_snapshot(
        _inputs(),
        symbol="BTCUSDT",
        interval="1h",
        as_of_index=8,
        spec=DEFAULT_SNAPSHOT_SPEC,
    )

    assert snapshot.version == DEFAULT_SNAPSHOT_SPEC.version
