"""单笔路径统计：行情偏移、持仓偏移、屏障截断与形态判定。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.strategy.contracts import ExitKind, PathShape
from chart_pattern_recognition.strategy.path import measure_path


def _measure(
    *,
    high: list[float],
    low: list[float],
    entry_index: int = 1,
    exit_index: int = 2,
    entry_price: float = 100.0,
    exit_price: float = 101.0,
    direction: int = 1,
    risk: float | None = 2.0,
    exit_kind: ExitKind = ExitKind.SIGNAL,
):
    return measure_path(
        high=np.asarray(high, dtype=np.float64),
        low=np.asarray(low, dtype=np.float64),
        entry_index=entry_index,
        exit_index=exit_index,
        entry_price=entry_price,
        exit_price=exit_price,
        direction=direction,
        risk=risk,
        exit_kind=exit_kind,
    )


def test_entry_bar_is_excluded_from_position_excursion() -> None:
    """入场根是入场前行情，只能进入行情偏移，不能进入持仓偏移。"""
    metrics = _measure(
        high=[90.0, 110.0, 102.0, 105.0],
        low=[80.0, 90.0, 95.0, 99.0],
        entry_index=1,
        exit_index=3,
        exit_price=103.0,
    )

    assert metrics.mfe == pytest.approx(0.10), "行情最高 110 相对入场 100"
    assert metrics.mae == pytest.approx(-0.10), "行情最低 90 相对入场 100"
    assert metrics.mfe_pct == pytest.approx(0.05), "持仓最高 105 相对入场 100"
    assert metrics.mae_pct == pytest.approx(-0.05), "持仓最低 95 相对入场 100"
    assert metrics.mfe_r == pytest.approx(2.5), "持仓最高 105，5 个价格点 / 2 点风险"
    assert metrics.mae_r == pytest.approx(-2.5), "持仓最低 95，5 个价格点 / 2 点风险"
    assert metrics.bars_to_mae == 1, "最低点出现在入场后第一根"
    assert metrics.bars_to_mfe == 2, "最高点出现在入场后第二根"
    assert metrics.path_shape is PathShape.ADVERSE_FIRST


def test_target_exit_caps_favorable_excursion_at_target() -> None:
    metrics = _measure(
        high=[100.0, 100.0, 110.0],
        low=[100.0, 100.0, 99.0],
        entry_index=1,
        exit_index=2,
        exit_price=104.0,
        risk=2.0,
        exit_kind=ExitKind.TARGET,
    )

    assert metrics.mfe == pytest.approx(0.10), "行情偏移不受屏障影响"
    assert metrics.mfe_pct == pytest.approx(0.04), "止盈 104 已离场"
    assert metrics.mae_pct == pytest.approx(-0.01)
    assert metrics.mfe_r == pytest.approx(2.0), "止盈 104 已离场，不能记成 5R"
    assert metrics.mae_r == pytest.approx(-0.5)


def test_stop_exit_caps_adverse_excursion_at_stop() -> None:
    metrics = _measure(
        high=[100.0, 100.0, 101.0],
        low=[100.0, 100.0, 90.0],
        entry_index=1,
        exit_index=2,
        exit_price=97.0,
        risk=3.0,
        exit_kind=ExitKind.STOP,
    )

    assert metrics.mae == pytest.approx(-0.10), "行情偏移保留击穿后的最低价"
    assert metrics.mae_pct == pytest.approx(-0.03), "止损 97 已离场"
    assert metrics.mfe_pct == pytest.approx(0.01)
    assert metrics.mae_r == pytest.approx(-1.0), "止损 97 已离场，不能记成 -3.33R"
    assert metrics.mfe_r == pytest.approx(1.0 / 3.0)


def test_short_path_is_mirrored() -> None:
    metrics = _measure(
        high=[100.0, 100.0, 104.0, 101.0],
        low=[100.0, 100.0, 99.0, 95.0],
        entry_index=1,
        exit_index=3,
        exit_price=99.0,
        direction=-1,
        risk=2.0,
    )

    assert metrics.mfe == pytest.approx(0.05), "空头有利方向是最低价 95"
    assert metrics.mae == pytest.approx(-0.04), "空头不利方向是最高价 104"
    assert metrics.mfe_pct == pytest.approx(0.05)
    assert metrics.mae_pct == pytest.approx(-0.04)
    assert metrics.mfe_r == pytest.approx(2.5)
    assert metrics.mae_r == pytest.approx(-2.0)
    assert metrics.bars_to_mae == 1
    assert metrics.bars_to_mfe == 2
    assert metrics.path_shape is PathShape.ADVERSE_FIRST


@pytest.mark.parametrize(
    ("high", "low", "expected"),
    [
        ([100.0, 100.0, 106.0, 99.0], [100.0, 100.0, 101.0, 95.0], PathShape.FAVORABLE_FIRST),
        ([100.0, 100.0, 101.0, 106.0], [100.0, 100.0, 95.0, 99.0], PathShape.ADVERSE_FIRST),
        ([100.0, 100.0, 106.0], [100.0, 100.0, 95.0], PathShape.SAME_BAR),
        ([100.0, 100.0, 106.0, 107.0], [100.0, 100.0, 101.0, 102.0], PathShape.FAVORABLE_ONLY),
        ([100.0, 100.0, 99.0, 98.0], [100.0, 100.0, 95.0, 94.0], PathShape.ADVERSE_ONLY),
        ([100.0, 100.0, 100.0], [100.0, 100.0, 100.0], PathShape.FLAT),
    ],
)
def test_path_shape_classification(
    high: list[float], low: list[float], expected: PathShape
) -> None:
    metrics = _measure(
        high=high,
        low=low,
        entry_index=1,
        exit_index=len(high) - 1,
        exit_price=100.0,
    )

    assert metrics.path_shape is expected


def test_missing_risk_keeps_percentage_and_drops_r() -> None:
    metrics = _measure(
        high=[100.0, 100.0, 105.0],
        low=[100.0, 100.0, 95.0],
        entry_index=1,
        exit_index=2,
        risk=None,
    )

    assert metrics.mfe == pytest.approx(0.05)
    assert metrics.mae == pytest.approx(-0.05)
    assert metrics.mfe_pct == pytest.approx(0.05)
    assert metrics.mae_pct == pytest.approx(-0.05)
    assert metrics.mfe_r is None
    assert metrics.mae_r is None
    assert metrics.bars_to_mfe == 1
    assert metrics.bars_to_mae == 1
    assert metrics.path_shape is PathShape.SAME_BAR


def test_trade_closed_on_entry_bar_has_flat_position_path() -> None:
    metrics = _measure(
        high=[100.0, 101.0],
        low=[100.0, 99.0],
        entry_index=1,
        exit_index=1,
        risk=2.0,
    )

    assert metrics.mfe == pytest.approx(0.01)
    assert metrics.mae == pytest.approx(-0.01)
    assert metrics.mfe_pct == pytest.approx(0.0)
    assert metrics.mae_pct == pytest.approx(0.0)
    assert metrics.mfe_r == pytest.approx(0.0)
    assert metrics.mae_r == pytest.approx(0.0)
    assert metrics.bars_to_mfe == 0
    assert metrics.bars_to_mae == 0
    assert metrics.path_shape is PathShape.FLAT


def test_no_adverse_move_clamps_to_zero() -> None:
    metrics = _measure(
        high=[100.0, 100.0, 105.0],
        low=[100.0, 100.0, 101.0],
        entry_index=1,
        exit_index=2,
        risk=2.0,
    )

    assert metrics.mfe == pytest.approx(0.05)
    assert metrics.mae == pytest.approx(0.0), "最低价高于入场价时没有逆势，不能记成正数"
    assert metrics.mae_pct == pytest.approx(0.0)
    assert metrics.mae_r == pytest.approx(0.0)


def test_measure_path_is_pure_and_repeatable() -> None:
    def measure():
        return _measure(
            high=[100.0, 100.0, 105.0],
            low=[100.0, 100.0, 95.0],
            entry_index=1,
            exit_index=2,
            risk=2.0,
        )

    assert measure() == measure()


def test_invalid_direction_is_rejected() -> None:
    with pytest.raises(ValueError, match="direction"):
        _measure(high=[100.0, 100.0], low=[100.0, 100.0], entry_index=0, exit_index=1, direction=0)


def test_exit_before_entry_is_rejected() -> None:
    with pytest.raises(ValueError, match="entry_index"):
        _measure(high=[100.0, 100.0], low=[100.0, 100.0], entry_index=1, exit_index=0)


def test_index_outside_frame_is_rejected() -> None:
    with pytest.raises(ValueError, match="exit_index"):
        _measure(high=[100.0, 100.0], low=[100.0, 100.0], entry_index=0, exit_index=2)


def test_non_positive_risk_is_rejected() -> None:
    with pytest.raises(ValueError, match="risk"):
        _measure(
            high=[100.0, 100.0],
            low=[100.0, 100.0],
            entry_index=0,
            exit_index=1,
            risk=0.0,
        )


def test_non_positive_price_is_rejected() -> None:
    with pytest.raises(ValueError, match="entry_price"):
        _measure(
            high=[100.0, 100.0],
            low=[100.0, 100.0],
            entry_index=0,
            exit_index=1,
            entry_price=0.0,
        )
