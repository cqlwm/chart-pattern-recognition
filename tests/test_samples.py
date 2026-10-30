"""逐笔样本：落盘往返、稳定主键与诊断视图口径。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from chart_pattern_recognition.analysis.range import (
    RangeContext,
    RangeLocation,
    RangeShape,
)
from chart_pattern_recognition.analysis.setups import SetupId
from chart_pattern_recognition.analysis.snapshot import StructureState, TrendSide
from chart_pattern_recognition.evaluation.episodes import Episode, Outcome
from chart_pattern_recognition.evaluation.samples import (
    SampleOutcome,
    SampleRecord,
    count_adjacent,
    load_samples,
    sample_from_setup,
    sample_id_for,
    sample_path,
    view_counts,
    write_samples,
)
from chart_pattern_recognition.evaluation.setup_samples import SetupSample
from chart_pattern_recognition.zigzag import PivotKind


def _episode(**overrides: object) -> Episode:
    base: dict[str, object] = {
        "symbol": "BTCUSDT",
        "interval": "1h",
        "episode_id": "BTCUSDT:1h:10",
        "pivot_index": 10,
        "pivot_kind": PivotKind.LOW,
        "confirm_index": 10,
        "direction": 1,
        "entry_price": 100.0,
        "atr_at_entry": 2.0,
        "segment_bars": 6,
        "tp_price": 104.0,
        "sl_price": 98.0,
        "outcome": Outcome.STOP,
        "exit_index": 14,
        "exit_price": 98.0,
        "r_gross": -1.0,
        "r_net": -1.2,
        "mfe_atr": 1.9,
        "mae_atr": 1.0,
        "label_atr": 0.8,
        "label_sign": 1,
        "regime": "vol_low/above",
    }
    base.update(overrides)
    return Episode(**base)  # type: ignore[arg-type]


def _setup_sample(**overrides: object) -> SetupSample:
    context = RangeContext(
        shape=RangeShape.BOX,
        location=RangeLocation.LOWER_EDGE,
        high=110.0,
        low=100.0,
        width_atr=5.0,
        upper_touches=2,
        lower_touches=2,
        label_sequence=(),
    )
    base: dict[str, object] = {
        "setup_id": SetupId.TREND_PULLBACK,
        "setup_version": "setup-v1",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "pivot_kind": PivotKind.LOW,
        "direction": 1,
        "trigger_index": 10,
        "trigger_time": 1_000_000,
        "trigger_price": 100.0,
        "state": StructureState.UPTREND,
        "ema_side": TrendSide.ABOVE,
        "range": context,
        "regime": "vol_low/above",
        "episode": _episode(),
    }
    base.update(overrides)
    return SetupSample(**base)  # type: ignore[arg-type]


def test_sample_from_setup_carries_structure_and_exit() -> None:
    times = np.arange(0, 40, dtype=np.int64) * 3600
    record = sample_from_setup(_setup_sample(), times)

    assert record.sample_id == "S1_TREND_PULLBACK:BTCUSDT:1h:1000000"
    assert record.outcome is SampleOutcome.STOP
    assert record.exit_time == 14 * 3600
    assert record.bars_held == 4
    assert record.entry == 100.0
    assert record.stop == 98.0
    assert record.target == 104.0
    assert record.state == "uptrend"
    assert record.range_shape == "box"
    assert record.range_location == "lower_edge"
    assert record.distance_to_boundary_atr == pytest.approx(0.0)
    assert record.extras["range_high"] == 110.0


def test_sample_id_is_stable_and_includes_trigger_time() -> None:
    first = sample_id_for("H3", "BTCUSDT", "1h", 100)
    second = sample_id_for("H3", "BTCUSDT", "1h", 100)
    other = sample_id_for("H3", "BTCUSDT", "1h", 200)

    assert first == second
    assert first != other


def test_write_and_load_roundtrip(tmp_path: Path) -> None:
    times = np.arange(0, 40, dtype=np.int64) * 3600
    record = sample_from_setup(_setup_sample(), times)

    path = write_samples(tmp_path, record.hypothesis_id, [record])
    loaded = load_samples(path)

    assert loaded == (record,)


def test_generated_hypothesis_id_is_filesystem_safe(tmp_path: Path) -> None:
    path = sample_path(tmp_path, "generated-zone-v1:zone_entry:abcdef12")

    assert ":" not in path.name
    assert path.name == "generated-zone-v1_zone_entry_abcdef12.jsonl"


def test_bad_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "samples.jsonl"
    path.write_text('{"sample_id": "x"}\n', encoding="utf-8")

    with pytest.raises(KeyError):
        load_samples(path)


def _record(index: int, **overrides: object) -> SampleRecord:
    times = np.arange(0, 40, dtype=np.int64) * 3600
    base = sample_from_setup(
        _setup_sample(trigger_index=index, trigger_time=index * 3600), times
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_view_counts_separate_direction_from_pnl() -> None:
    records = [
        _record(1, r_net=-1.0, label_sign=1, outcome=SampleOutcome.STOP),
        _record(2, r_net=+2.0, label_sign=1, outcome=SampleOutcome.TARGET),
        _record(3, r_net=+0.5, label_sign=-1, outcome=SampleOutcome.TARGET),
        _record(
            4,
            r_net=-1.0,
            label_sign=-1,
            outcome=SampleOutcome.TIMEOUT,
            mfe_atr=1.9,
        ),
    ]

    counts = view_counts(records)

    assert counts["all"] == 4
    assert counts["winners"] == 2
    assert counts["losers"] == 2
    assert counts["direction_right_loss"] == 1
    assert counts["lucky"] == 1
    assert counts["near_target"] == 1


def test_adjacent_counts_close_triggers_per_symbol() -> None:
    records = [
        _record(10),
        _record(40),
        _record(60, symbol="ETHUSDT"),
        _record(70, symbol="ETHUSDT"),
    ]

    assert count_adjacent(records, gap_bars=20) == 1


def test_empty_samples_have_zero_views() -> None:
    counts = view_counts([])

    assert counts["all"] == 0
    assert counts["adjacent"] == 0
