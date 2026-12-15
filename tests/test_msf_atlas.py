"""MSF 证伪 atlas：格子编码、边界、判定与纯统计。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.market_structure import LegDegree
from chart_pattern_recognition.analysis.structure_events import StructureEventKind
from chart_pattern_recognition.analysis.structure_stats import WindowShape
from chart_pattern_recognition.evaluation.msf_atlas import (
    ALPHA,
    CELLS,
    MIN_N,
    SESOI,
    CellState,
    Fact,
    FactCell,
    bias_code,
    degree_code,
    direction_code,
    distance_code,
    kind_code,
    latest_known_position,
    m_for_fdr,
    overlap_code,
    permutation_p,
    shape_code,
    since_code,
    verdict_for,
)
from chart_pattern_recognition.evaluation.stats import block_bootstrap_ci


def test_cell_contains_uses_half_open_bounds() -> None:
    cell = FactCell(Fact.OVERLAP, "narrow", low=0.0, high=0.25)

    assert cell.contains(0.0) is True
    assert cell.contains(0.2499) is True
    assert cell.contains(0.25) is False, "上界必须开区间"
    assert cell.contains(None) is False, "缺失事实不得落进任何桶"


def test_direction_and_kind_codes_are_fixed() -> None:
    assert direction_code(-1) == 0.0
    assert direction_code(1) == 1.0
    assert kind_code(StructureEventKind.BOS) == 0.0
    assert kind_code(StructureEventKind.CHOCH) == 1.0
    with pytest.raises(ValueError):
        direction_code(0)


def test_bias_and_shape_codes_cover_four_shapes() -> None:
    assert [bias_code(value) for value in (-1, 0, 1)] == [0.0, 1.0, 2.0]
    assert shape_code(WindowShape.RISING) == 0.0
    assert shape_code(WindowShape.FALLING) == 1.0
    assert shape_code(WindowShape.CONVERGING) == 2.0
    assert shape_code(WindowShape.EXPANDING) == 3.0
    with pytest.raises(ValueError):
        bias_code(2)


def test_overlap_degree_distance_and_since_edges_match_prereg() -> None:
    assert overlap_code(None) == -1.0
    assert overlap_code(0.2499) == 0.0
    assert overlap_code(0.25) == 1.0
    assert overlap_code(0.7499) == 1.0
    assert overlap_code(0.75) == 2.0

    assert degree_code(None) == -1.0
    assert degree_code(LegDegree.MINOR) == 0.0
    assert degree_code(LegDegree.SMALL) == 1.0
    assert degree_code(LegDegree.MEDIUM) == 2.0
    assert degree_code(LegDegree.LARGE) == 3.0
    assert degree_code(LegDegree.MAJOR) == 4.0

    assert distance_code(0.2499) == 0.0
    assert distance_code(0.25) == 1.0
    assert distance_code(0.75) == 2.0

    assert since_code(2) == 0.0
    assert since_code(3) == 1.0
    assert since_code(10) == 1.0
    assert since_code(11) == 2.0


def test_grid_is_capped_at_preregistered_27_cells() -> None:
    assert len(CELLS) == 27, "预注册写死 27 格，不得增删"
    ids = {cell.cell_id for cell in CELLS}
    hashes = {cell.spec_hash for cell in CELLS}
    assert len(ids) == 27, f"格子 ID 重复：{len(ids)}"
    assert len(hashes) == 27, "不同格子必须有不同 spec_hash"
    assert all(len(value) == 16 for value in hashes)


def test_latest_known_position_is_strictly_before_bar() -> None:
    known = [5, 10, 20]

    assert latest_known_position(known, 5) is None, "同一根的确认不可用"
    assert latest_known_position(known, 6) == 0
    assert latest_known_position(known, 10) == 0, "同一根的确认不可用"
    assert latest_known_position(known, 11) == 1
    assert latest_known_position(known, 21) == 2


def _check(
    *,
    n: int = MIN_N,
    mean: float = SESOI,
    ci_low: float = 0.001,
    excess_low: float = 0.001,
    p_adj: float | None = 0.01,
) -> tuple[CellState, str]:
    return verdict_for(
        n=n,
        mean=mean,
        ci_low=ci_low,
        excess_low=excess_low,
        p_adj=p_adj,
    )


def test_verdict_requires_all_six_checks() -> None:
    state, reason = _check()
    assert state is CellState.SURVIVES, reason

    cases = {
        "n": _check(n=MIN_N - 1),
        "mean": _check(mean=0.0),
        "ci": _check(ci_low=0.0),
        "excess": _check(excess_low=0.0),
        "fdr": _check(p_adj=ALPHA),
        "sesoi": _check(mean=SESOI - 1e-9),
    }
    for name, (state, reason) in cases.items():
        expected = CellState.INSUFFICIENT if name == "n" else CellState.KILLED
        assert state is expected, f"{name} 未按预期杀死：{reason}"


def test_missing_adjusted_p_is_killed_not_survived() -> None:
    state, _ = verdict_for(
        n=MIN_N, mean=SESOI, ci_low=0.001, excess_low=0.001, p_adj=None
    )

    assert state is CellState.KILLED


def test_permutation_p_separates_clear_effect() -> None:
    values = [1.0] * 10 + [-1.0] * 10
    treated = [True] * 10 + [False] * 10
    strata = [("BTCUSDT", 2024)] * 20

    p_value = permutation_p(values, treated, strata, n_perm=200, seed=7)

    assert p_value < 0.05, f"完全分离的两组应给出小 p，实际 {p_value}"


def test_permutation_p_returns_one_when_no_stratum_has_both_arms() -> None:
    values = [1.0, 2.0, 3.0]
    treated = [True, True, True]
    strata = [("A", 2024), ("A", 2024), ("B", 2024)]

    assert permutation_p(values, treated, strata, n_perm=10, seed=1) == 1.0


def test_permutation_p_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError):
        permutation_p([1.0], [True, False], [("A", 2024)], n_perm=10)


def test_block_bootstrap_ci_of_constant_is_constant() -> None:
    low, high = block_bootstrap_ci([(0, 2.0), (1, 2.0), (2, 2.0)], block_seconds=1, seed=7)

    assert low == pytest.approx(2.0)
    assert high == pytest.approx(2.0)


def test_block_bootstrap_ci_empty_is_zero() -> None:
    assert block_bootstrap_ci([], block_seconds=1, seed=7) == (0.0, 0.0)


def test_m_for_fdr_is_union_of_grid_and_ledger_hashes() -> None:
    hashes = [cell.spec_hash for cell in CELLS]

    assert m_for_fdr(hashes, []) == 27
    assert m_for_fdr(hashes, [hashes[0], "deadbeefdeadbeef"]) == 28
