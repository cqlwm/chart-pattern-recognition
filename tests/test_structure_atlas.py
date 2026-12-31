"""结构图谱：窗口编码、token 桶、锚点与未来 N 笔测量。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.structure_atlas import (
    AtlasSpec,
    amplitude_bucket,
    build_atlas_windows,
    measure_atlas_forward,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int | None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _scene() -> list[ZigzagPivot]:
    return [
        _pivot(0, 90.0, PivotKind.LOW, 5),
        _pivot(10, 110.0, PivotKind.HIGH, 15),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(30, 120.0, PivotKind.HIGH, 35),
        _pivot(40, 105.0, PivotKind.LOW, 45),
        _pivot(50, 115.0, PivotKind.HIGH, 55),
        _pivot(60, 108.0, PivotKind.LOW, 65),
        _pivot(70, 125.0, PivotKind.HIGH, 75),
        _pivot(80, 118.0, PivotKind.LOW, 85),
        _pivot(90, 130.0, PivotKind.HIGH, 95),
    ]


def _atr(n: int = 100) -> np.ndarray:
    return np.full(n, 10.0, dtype=np.float64)


def _close(n: int = 100) -> np.ndarray:
    values = np.full(n, 100.0, dtype=np.float64)
    values[45] = 100.0
    values[75] = 120.0
    return values


def test_amplitude_bucket_boundaries() -> None:
    assert amplitude_bucket(1.99) == "<2"
    assert amplitude_bucket(2.0) == "2-4"
    assert amplitude_bucket(3.99) == "2-4"
    assert amplitude_bucket(4.0) == "4-8"
    assert amplitude_bucket(7.99) == "4-8"
    assert amplitude_bucket(8.0) == ">=8"


def test_builds_windows_for_each_leg_count() -> None:
    spec = AtlasSpec(leg_counts=(3, 4), horizons=(3,))
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene(),
        _atr(),
        settled_index=99,
        spec=spec,
    )

    assert len(scan.visible_pivots) == 10
    assert len(scan.windows) == 6 + 5, "首个高点标签为 NA 的窗口被跳过"
    first = next(
        window
        for window in scan.windows
        if window.anchor_position == 4 and window.leg_count == 3
    )
    assert first.anchor_kind is PivotKind.LOW
    assert first.pattern == "HL:<2|HH:2-4|HL:<2"
    assert [token.label for token in first.tokens] == [
        PivotLabel.HL,
        PivotLabel.HH,
        PivotLabel.HL,
    ]
    assert first.confirm_index == 45


def test_labels_use_previous_same_kind_pivots() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene(),
        _atr(),
        settled_index=99,
        spec=spec,
    )

    assert scan.labels[1] is PivotLabel.NA
    assert scan.labels[3] is PivotLabel.HH
    assert scan.labels[5] is PivotLabel.LH
    assert scan.labels[2] is PivotLabel.HL


def test_forward_net_displacement_and_up_sign() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene(),
        _atr(),
        settled_index=99,
        spec=spec,
    )
    window = next(
        item
        for item in scan.windows
        if item.anchor_position == 4 and item.leg_count == 3
    )

    forwards = measure_atlas_forward(
        scan,
        window,
        _close(),
        _atr(),
    )

    assert len(forwards) == 1
    outcome = forwards[0]
    assert outcome.observed is True
    assert outcome.up is True
    assert outcome.net_atr == pytest.approx((125.0 - 100.0) / 10.0)
    assert outcome.end_index == 70
    assert outcome.end_confirm_index == 75


def test_forward_is_censored_when_not_enough_future_pivots() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene(),
        _atr(),
        settled_index=99,
        spec=spec,
    )
    window = next(
        item
        for item in scan.windows
        if item.anchor_position == 7 and item.leg_count == 3
    )

    forwards = measure_atlas_forward(
        scan,
        window,
        _close(),
        _atr(),
    )

    assert forwards[0].observed is False
    assert forwards[0].up is None
    assert forwards[0].net_atr is None


def test_forward_excludes_unconfirmed_future_pivots() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    pivots = _scene()
    pivots[9] = _pivot(90, 130.0, PivotKind.HIGH, None)
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        pivots,
        _atr(),
        settled_index=99,
        spec=spec,
    )
    assert len(scan.visible_pivots) == 9
    window = next(
        item
        for item in scan.windows
        if item.anchor_position == 7 and item.leg_count == 3
    )

    forwards = measure_atlas_forward(
        scan,
        window,
        _close(),
        _atr(),
    )

    assert forwards[0].observed is False


def test_skips_window_with_invalid_atr() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    atr = _atr()
    atr[30] = np.nan
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene(),
        atr,
        settled_index=99,
        spec=spec,
    )

    assert all(
        30 not in [pivot.index for pivot in window.pivots[1:]]
        for window in scan.windows
    ), "ATR 无效的腿终点不应产出 token"


def test_empty_when_not_enough_pivots() -> None:
    spec = AtlasSpec(leg_counts=(3, 4), horizons=(3,))
    scan = build_atlas_windows(
        "ETHUSDT",
        "5m",
        _scene()[:3],
        _atr(),
        settled_index=99,
        spec=spec,
    )

    assert scan.windows == ()


def test_rejects_non_alternating_pivots() -> None:
    spec = AtlasSpec(leg_counts=(3,), horizons=(3,))
    pivots = _scene()
    pivots[2] = _pivot(20, 100.0, PivotKind.HIGH, 25)

    with pytest.raises(ValueError, match="交替"):
        build_atlas_windows(
            "ETHUSDT",
            "5m",
            pivots,
            _atr(),
            settled_index=99,
            spec=spec,
        )


def test_spec_validation() -> None:
    with pytest.raises(ValueError):
        AtlasSpec(leg_counts=())
    with pytest.raises(ValueError):
        AtlasSpec(horizons=())
    with pytest.raises(ValueError):
        AtlasSpec(amplitude_edges=(4.0, 2.0))
