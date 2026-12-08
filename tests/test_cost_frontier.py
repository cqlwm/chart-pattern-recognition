"""成本前沿：同一入场 × 止损宽度 × 盈亏比的净 R 曲面。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.evaluation import cost_frontier as cf
from chart_pattern_recognition.evaluation.excess_r import Frame


def _frame(high: list[float], low: list[float], close: list[float], atr: float) -> Frame:
    n = len(close)
    return Frame(
        times=np.arange(n, dtype=np.int64),
        high=np.asarray(high, dtype=np.float64),
        low=np.asarray(low, dtype=np.float64),
        close=np.asarray(close, dtype=np.float64),
        atr=np.full(n, atr, dtype=np.float64),
    )


def test_spec_grid_is_five_by_four_and_frozen() -> None:
    cells = cf.cells()

    assert len(cells) == 20
    assert [cells[index].stop_atr for index in range(0, 20, 4)] == [
        0.5,
        1.0,
        2.0,
        3.0,
        5.0,
    ]
    assert [item.ratio for item in cells[:4]] == [1.0, 2.0, 3.0, 5.0]
    assert cf.SPEC.interval == "4h"


def test_summarize_cell_reports_gross_cost_and_net() -> None:
    trades = (
        cf.CellTrade(gross=2.0, cost=0.14, stop_pct=0.01),
        cf.CellTrade(gross=-1.0, cost=0.14, stop_pct=0.02),
    )

    cell = cf.summarize_cell(1.0, 2.0, "long", trades)

    assert cell.n == 2
    assert cell.mean_gross == pytest.approx(0.5)
    assert cell.mean_cost == pytest.approx(0.14)
    assert cell.mean_net == pytest.approx(0.36)
    assert cell.win_rate == pytest.approx(0.5)
    assert cell.median_stop_pct == pytest.approx(0.015)
    assert cell.gross_se == pytest.approx(1.5)


def test_summarize_cell_marks_empty_cell() -> None:
    cell = cf.summarize_cell(5.0, 5.0, "short", ())

    assert cell.n == 0
    assert cell.mean_net == 0.0
    assert cell.gross_se == 0.0


def test_survivors_only_include_positive_net_with_enough_samples() -> None:
    cells = (
        cf.Cell(stop_atr=1.0, ratio=2.0, direction="long", n=30,
                median_stop_pct=0.01, mean_cost=0.14, mean_gross=0.20,
                mean_net=0.06, gross_se=0.05, win_rate=0.4),
        cf.Cell(stop_atr=2.0, ratio=2.0, direction="long", n=30,
                median_stop_pct=0.02, mean_cost=0.07, mean_gross=0.10,
                mean_net=0.03, gross_se=0.05, win_rate=0.4),
        cf.Cell(stop_atr=3.0, ratio=3.0, direction="short", n=29,
                median_stop_pct=0.03, mean_cost=0.047, mean_gross=0.50,
                mean_net=0.45, gross_se=0.05, win_rate=0.4),
        cf.Cell(stop_atr=5.0, ratio=5.0, direction="long", n=30,
                median_stop_pct=0.05, mean_cost=0.028, mean_gross=0.01,
                mean_net=-0.02, gross_se=0.05, win_rate=0.3),
    )

    survivors = cf.survivors(cells)

    assert [(item.stop_atr, item.ratio) for item in survivors] == [
        (1.0, 2.0),
        (2.0, 2.0),
    ]


def test_simulate_cell_wider_stop_lowers_cost_in_r() -> None:
    frame = _frame(
        [100.0, 101.0, 101.0, 101.0],
        [100.0, 99.0, 99.0, 99.0],
        [100.0, 100.0, 100.0, 100.0],
        1.0,
    )

    narrow = cf.simulate_cell(frame, 0, 1, stop_atr=1.0, ratio=2.0)
    wide = cf.simulate_cell(frame, 0, 1, stop_atr=2.0, ratio=2.0)

    assert narrow is not None and wide is not None
    assert narrow.cost == pytest.approx(0.14)
    assert wide.cost == pytest.approx(0.07)
    assert wide.stop_pct == pytest.approx(0.02)


def test_simulate_cell_rejects_invalid_atr() -> None:
    frame = _frame(
        [100.0, 100.0], [100.0, 100.0], [100.0, 100.0], 0.0
    )

    assert cf.simulate_cell(frame, 0, 1, stop_atr=1.0, ratio=2.0) is None


def test_render_contains_matrix_and_caveats() -> None:
    report = cf.FrontierReport(
        cells=(
            cf.Cell(stop_atr=1.0, ratio=2.0, direction="long", n=40,
                    median_stop_pct=0.01, mean_cost=0.14, mean_gross=0.05,
                    mean_net=-0.09, gross_se=0.05, win_rate=0.4),
        ),
        n_events=77,
        generated_at="2026-12-08T00:00:00+00:00",
    )

    text = cf.render_markdown(report)

    assert "成本前沿" in text
    assert "1837c834afee3068" in text
    assert "净 R 矩阵（多头）" in text
    assert "净 R 矩阵（空头）" in text
    assert "不做假设检验" in text
    assert "77" in text
