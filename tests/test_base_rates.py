"""基率池契约：格校验、门槛、策略字段拒绝、cell_id、序列化与去重。"""

from __future__ import annotations

import json
import math
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast

import pytest

from chart_pattern_recognition.research.base_rates import (
    DEFAULT_BASE_RATE_SPEC,
    STRATEGY_FIELDS,
    BaseRateCandidate,
    BaseRateCell,
    BaseRateError,
    BaseRateFamily,
    BaseRatePool,
    BaseRateSpec,
    BaseRateStatus,
    StrategyFieldError,
    assert_no_strategy_fields,
    candidate_to_dict,
    cell_from_dict,
    cell_report_dict,
    cell_to_dict,
    pool_from_dict,
    pool_to_dict,
    rank_candidates,
)
from chart_pattern_recognition.research.stats import wilson_interval

_SOURCE = "STRUCTURE_CONTAINMENT_usdm_5m.json"
_AT = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


def _cell(
    *,
    family: BaseRateFamily = BaseRateFamily.STRUCTURE_CONTAINMENT,
    market: str = "usdm",
    interval: str = "5m",
    condition: str = "上升笔包含事件",
    outcome: str = "顺势结构",
    window: str = "未来3笔",
    n: int = 100,
    successes: int = 40,
    baseline_n: int | None = 1000,
    baseline_rate: float | None = 0.3,
    breadth: float | None = None,
    leave_one_out_lift: float | None = None,
    discovery_lift: float | None = None,
    holdout_lift: float | None = None,
    source: str = _SOURCE,
) -> BaseRateCell:
    return BaseRateCell(
        family=family,
        market=market,
        interval=interval,
        condition=condition,
        outcome=outcome,
        window=window,
        n=n,
        successes=successes,
        baseline_n=baseline_n,
        baseline_rate=baseline_rate,
        breadth=breadth,
        leave_one_out_lift=leave_one_out_lift,
        discovery_lift=discovery_lift,
        holdout_lift=holdout_lift,
        source=source,
    )


def test_derived_values_match_contract() -> None:
    cell = _cell()
    assert cell.rate == pytest.approx(0.4), f"rate 应为 0.4，实际 {cell.rate}"
    assert cell.lift == pytest.approx(0.1), f"lift 应为 0.1，实际 {cell.lift}"
    assert cell.status(DEFAULT_BASE_RATE_SPEC.min_samples) is BaseRateStatus.OK
    assert cell.probability(DEFAULT_BASE_RATE_SPEC) == pytest.approx(0.4)
    assert cell.wilson == wilson_interval(40, 100), "CI 应复用 research.stats.wilson_interval"
    assert len(cell.cell_id) == 16
    assert all(ch in "0123456789abcdef" for ch in cell.cell_id), "cell_id 应为 16 位十六进制"


def test_min_samples_gate_withholds_probability() -> None:
    below = _cell(n=29, successes=10, baseline_n=None, baseline_rate=None)
    assert below.status(DEFAULT_BASE_RATE_SPEC.min_samples) is BaseRateStatus.INSUFFICIENT
    assert below.probability(DEFAULT_BASE_RATE_SPEC) is None, "n<30 不得给出可用概率"
    assert below.rate == pytest.approx(10 / 29), "原始计数比仍保留为描述字段"
    assert below.lift is None, "没有基线时 lift 为 None"

    at_threshold = _cell(n=30, successes=12)
    assert at_threshold.status(DEFAULT_BASE_RATE_SPEC.min_samples) is BaseRateStatus.OK
    assert at_threshold.probability(DEFAULT_BASE_RATE_SPEC) == pytest.approx(0.4)


def test_zero_samples_cell() -> None:
    empty = _cell(n=0, successes=0, baseline_n=None, baseline_rate=None)
    assert empty.rate is None
    assert empty.wilson is None
    assert empty.status(30) is BaseRateStatus.INSUFFICIENT
    assert empty.probability(DEFAULT_BASE_RATE_SPEC) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"n": -1}, "n 不能为负"),
        ({"successes": -1}, "successes 必须在 [0, n] 内"),
        ({"successes": 101}, "successes 必须在 [0, n] 内"),
        ({"baseline_n": None}, "baseline_n 与 baseline_rate 必须同时给或同时缺省"),
        ({"baseline_rate": None}, "baseline_n 与 baseline_rate 必须同时给或同时缺省"),
        ({"baseline_n": 0}, "baseline_n 必须 >= 1"),
        ({"baseline_rate": 1.5}, "baseline_rate 必须在 [0, 1] 内"),
        ({"baseline_rate": math.nan}, "baseline_rate 必须在 [0, 1] 内"),
        ({"condition": "  "}, "condition 不能为空"),
        ({"outcome": ""}, "outcome 不能为空"),
        ({"window": ""}, "window 不能为空"),
        ({"market": ""}, "market 不能为空"),
        ({"interval": ""}, "interval 不能为空"),
    ],
)
def test_invalid_cells_are_rejected(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(BaseRateError, match=re.escape(message)):
        replace(_cell(), **overrides)


def test_cell_id_depends_only_on_definition() -> None:
    base = _cell()
    same_definition = _cell(
        n=7, successes=1, baseline_n=None, baseline_rate=None, source="other.json"
    )
    assert same_definition.cell_id == base.cell_id, "计数与来源不进入 cell_id"

    changed = [
        _cell(family=BaseRateFamily.CONVERGENCE_FOLLOW),
        _cell(market="spot"),
        _cell(interval="4h"),
        _cell(condition="下降笔包含事件"),
        _cell(outcome="顺向结构（含区间方向）"),
        _cell(window="未来5笔"),
    ]
    ids = {base.cell_id, *(cell.cell_id for cell in changed)}
    assert len(ids) == len(changed) + 1, "任一定义字段变化都应产生新的 cell_id"


def test_strategy_fields_are_forbidden_anywhere_in_payload() -> None:
    required = {"stop_loss", "take_profit", "holding_period", "cost", "position_size"}
    assert required <= STRATEGY_FIELDS
    for field in (
        "stop_loss",
        "take_profit",
        "holding_period",
        "cost",
        "position_size",
        "entry_price",
    ):
        nested = {"cells": [{"condition": "x", field: 1}]}
        with pytest.raises(StrategyFieldError, match=field):
            assert_no_strategy_fields(nested)

    with pytest.raises(StrategyFieldError, match="target"):
        cell_from_dict(
            {
                "family": "structure_containment",
                "market": "usdm",
                "interval": "5m",
                "condition": "c",
                "outcome": "o",
                "window": "w",
                "n": 1,
                "successes": 0,
                "baseline_n": None,
                "baseline_rate": None,
                "source": "",
                "target": 2.0,
            }
        )

    valid = pool_to_dict(
        BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(_cell(),)),
        generated_at=_AT,
    )
    assert_no_strategy_fields(valid)  # 合法池文档不得包含策略字段


def test_cell_dict_round_trip_and_missing_field() -> None:
    cell = _cell()
    data = cell_to_dict(cell)
    assert "rate" not in data, "契约字典只放计数与定义"
    assert cell_from_dict(data) == cell

    broken = dict(data)
    del broken["window"]
    with pytest.raises(BaseRateError, match="缺少字段 window"):
        cell_from_dict(broken)


def test_pool_round_trip_and_derived_document_fields() -> None:
    ok = _cell()
    thin = _cell(
        family=BaseRateFamily.CONVERGENCE_FOLLOW,
        interval="all",
        condition="收敛区间突破内部首个顶点·全部·向上",
        outcome="顺势三笔",
        window="突破腿+后两笔（三笔结构）",
        n=5,
        successes=2,
        baseline_n=None,
        baseline_rate=None,
        source="CONVERGENCE_FOLLOW_STRUCTURE_usdm.json",
    )
    pool = BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(thin, ok))
    document = pool_to_dict(pool, generated_at=_AT)
    assert document["version"] == "base-rate-v4"
    assert document["min_samples"] == 30
    assert document["generated_at"] == _AT.isoformat()

    serialized = json.dumps(document, ensure_ascii=False, sort_keys=True)
    parsed = pool_from_dict(cast(dict[str, object], json.loads(serialized)))
    assert parsed == pool, "pool_to_dict → JSON → pool_from_dict 应无损 round-trip"

    rows: dict[str, dict[str, object]] = {}
    for item in cast(list[object], document["cells"]):
        row = cast(dict[str, object], item)
        rows[cast(str, row["cell_id"])] = row

    ok_row = rows[ok.cell_id]
    assert ok_row["status"] == "ok"
    assert cast(float, ok_row["rate"]) == pytest.approx(0.4)
    ci = wilson_interval(40, 100)
    assert ci is not None
    assert cast(float, ok_row["ci_low"]) == pytest.approx(ci[0])
    assert cast(float, ok_row["ci_high"]) == pytest.approx(ci[1])
    assert cast(float, ok_row["lift"]) == pytest.approx(0.1)

    thin_row = rows[thin.cell_id]
    assert thin_row["status"] == "insufficient"
    assert thin_row["rate"] is None, "不足门槛的格不得给出概率"
    assert thin_row["ci_low"] is None and thin_row["ci_high"] is None
    assert thin_row["lift"] is None
    assert thin_row["n"] == 5 and thin_row["successes"] == 2, "计数仍照常保留"


def test_pool_rejects_duplicate_cells() -> None:
    cell = _cell()
    with pytest.raises(BaseRateError, match="cell_id 重复"):
        BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(cell, cell))


def test_pool_sorts_cells_deterministically() -> None:
    a = _cell(family=BaseRateFamily.CONVERGENCE_FOLLOW, interval="all", condition="c", outcome="a")
    b = _cell(family=BaseRateFamily.STRUCTURE_CONTAINMENT, interval="5m", condition="c", outcome="b")
    c = _cell(family=BaseRateFamily.STRUCTURE_CONTAINMENT, interval="1d", condition="c", outcome="c")
    d = _cell(family=BaseRateFamily.STRUCTURE_CONTAINMENT, interval="5m", condition="c", outcome="a")
    pool = BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(d, b, c, a))
    assert [cell.cell_id for cell in pool.sorted_cells()] == [
        a.cell_id,
        c.cell_id,
        d.cell_id,
        b.cell_id,
    ], "排序键应为 family → market → interval → condition → window → outcome"

    first = pool_to_dict(pool, generated_at=_AT)
    second = pool_to_dict(
        BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=tuple(reversed((d, b, c, a)))),
        generated_at=_AT,
    )
    assert first == second, "同集合不同插入顺序应生成相同文档"


def test_spec_validation() -> None:
    with pytest.raises(BaseRateError, match="version 不能为空"):
        BaseRateSpec(version="")
    with pytest.raises(BaseRateError, match=re.escape("min_samples 必须 >= 1")):
        BaseRateSpec(min_samples=0)
    assert BaseRateSpec().version == "base-rate-v4"
    assert BaseRateSpec().min_samples == 30


def test_squeeze_expansion_family_round_trips() -> None:
    cell = _cell(
        family=BaseRateFamily.SQUEEZE_EXPANSION,
        market="spot",
        interval="4h",
        condition="挤压释放·持续≥8根",
        outcome="ATR14上升",
        window="未来5根",
        n=2151,
        successes=1200,
        baseline_n=145852,
        baseline_rate=0.4023,
        breadth=1.0,
        discovery_lift=0.10,
        holdout_lift=0.07,
        source="SQUEEZE_MOMENTUM_spot_4h.json",
    )
    pool = BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(cell,))
    document = pool_to_dict(pool, generated_at=_AT)
    rows = cast(list[dict[str, object]], document["cells"])
    assert [row["family"] for row in rows] == ["squeeze_expansion"]
    assert rows[0]["outcome"] == "ATR14上升"
    restored = pool_from_dict(cast(dict[str, object], json.loads(json.dumps(document))))
    assert restored == pool

def test_optional_diagnostics_do_not_change_cell_id() -> None:
    base = _cell()
    diagnosed = _cell(
        breadth=0.75,
        leave_one_out_lift=0.04,
        discovery_lift=0.04,
        holdout_lift=0.02,
    )
    assert diagnosed.cell_id == base.cell_id, "诊断字段不进 cell_id"
    data = cell_to_dict(diagnosed)
    assert data["breadth"] == 0.75
    assert data["leave_one_out_lift"] == 0.04
    assert data["discovery_lift"] == 0.04
    assert data["holdout_lift"] == 0.02
    assert cell_from_dict(data) == diagnosed


def test_leave_one_out_lift_must_stay_in_range() -> None:
    for bad in (1.5, -1.5, math.nan):
        with pytest.raises(
            BaseRateError, match=re.escape("leave_one_out_lift 必须在 [-1, 1] 内")
        ):
            replace(_cell(), leave_one_out_lift=bad)


def test_cell_from_dict_tolerates_missing_optional_diagnostics() -> None:
    data = cell_to_dict(_cell())
    for key in (
        "breadth",
        "leave_one_out_lift",
        "discovery_lift",
        "holdout_lift",
    ):
        del data[key]
    restored = cell_from_dict(data)
    assert restored == _cell(), "v1 字典（无诊断字段）应能还原为默认 None"


def test_lift_ci_matches_wald_formula() -> None:
    # p1=0.4 n=400；p0=0.3 baseline_n=1000
    cell = _cell(n=400, successes=160, baseline_n=1000, baseline_rate=0.3)
    interval = cell.lift_ci()
    assert interval is not None
    se = math.sqrt(0.4 * 0.6 / 400 + 0.3 * 0.7 / 1000)
    assert interval[0] == pytest.approx(0.1 - 1.96 * se)
    assert interval[1] == pytest.approx(0.1 + 1.96 * se)

    no_baseline = _cell(baseline_n=None, baseline_rate=None)
    assert no_baseline.lift_ci() is None
    empty = _cell(n=0, successes=0)
    assert empty.lift_ci() is None

    report = cell_report_dict(cell, DEFAULT_BASE_RATE_SPEC)
    assert cast(float, report["lift_ci_low"]) == pytest.approx(interval[0])
    assert cast(float, report["lift_ci_high"]) == pytest.approx(interval[1])

    thin = cell_report_dict(
        _cell(n=29, successes=20), DEFAULT_BASE_RATE_SPEC
    )
    assert thin["status"] == "insufficient"
    assert thin["lift_ci_low"] is None and thin["lift_ci_high"] is None


def test_rank_candidates_filters_and_sorts() -> None:
    strong = _cell(
        condition="强",
        n=400,
        successes=160,
        baseline_n=1000,
        baseline_rate=0.3,
        breadth=0.75,
        discovery_lift=0.05,
        holdout_lift=0.02,
    )
    weaker = _cell(
        condition="弱",
        n=200,
        successes=80,
        baseline_n=1000,
        baseline_rate=0.3,
        breadth=0.6,
        discovery_lift=0.02,
        holdout_lift=0.03,
    )
    no_diag = _cell(condition="缺诊断", n=400, successes=160)
    no_baseline = _cell(condition="无基线", baseline_n=None, baseline_rate=None)
    thin = _cell(condition="样本不足", n=29, successes=20)
    ci_crosses_zero = _cell(condition="区间过零", n=100, successes=40)
    narrow_breadth = _cell(condition="广度不足", n=400, successes=160, breadth=0.4)
    split_sign_flip = _cell(
        condition="分段反号", n=400, successes=160, discovery_lift=0.05, holdout_lift=-0.01
    )
    split_partial = _cell(
        condition="分段缺一项", n=400, successes=160, breadth=0.7, discovery_lift=0.05
    )

    pool = BaseRatePool(
        spec=DEFAULT_BASE_RATE_SPEC,
        cells=(
            no_baseline,
            ci_crosses_zero,
            narrow_breadth,
            split_sign_flip,
            weaker,
            thin,
            no_diag,
            split_partial,
            strong,
        ),
    )
    candidates = rank_candidates(pool)
    ids = [item.cell.cell_id for item in candidates]
    assert ids[0] == strong.cell_id, "lift 下限最高的排最前"
    assert weaker.cell_id in ids

    included = {item.cell.condition for item in candidates}
    assert "无基线" not in included
    assert "样本不足" not in included
    assert "区间过零" not in included
    assert "广度不足" not in included
    assert "分段反号" not in included
    assert "缺诊断" in included and "分段缺一项" in included

    by_condition = {item.cell.condition: item for item in candidates}
    assert by_condition["强"].unchecked == ()
    assert by_condition["缺诊断"].unchecked == ("breadth", "split")
    assert by_condition["分段缺一项"].unchecked == ("split",)
    assert by_condition["弱"].lift_ci_low > 0.0
    assert isinstance(by_condition["强"], BaseRateCandidate)

    lows = [item.lift_ci_low for item in candidates]
    assert lows == sorted(lows, reverse=True)

    payload = candidate_to_dict(candidates[0])
    assert payload["condition"] == "强"
    assert payload["lift_ci_low"] == pytest.approx(candidates[0].lift_ci_low)
    assert payload["unchecked"] == []

    with pytest.raises(BaseRateError, match="min_breadth"):
        rank_candidates(pool, min_breadth=1.2)


def test_rank_candidates_sparse_fallback_to_leave_one_out_lift() -> None:
    sparse_ok = _cell(
        condition="稀疏留一通过",
        n=400,
        successes=160,
        breadth=None,
        leave_one_out_lift=0.05,
        discovery_lift=0.05,
        holdout_lift=0.02,
    )
    sparse_negative = _cell(
        condition="稀疏留一为负",
        n=400,
        successes=160,
        breadth=None,
        leave_one_out_lift=-0.01,
        discovery_lift=0.05,
        holdout_lift=0.02,
    )
    breadth_wins = _cell(
        condition="广度不足但留一为正",
        n=400,
        successes=160,
        breadth=0.4,
        leave_one_out_lift=0.1,
        discovery_lift=0.05,
        holdout_lift=0.02,
    )
    pool = BaseRatePool(
        spec=DEFAULT_BASE_RATE_SPEC,
        cells=(sparse_ok, sparse_negative, breadth_wins),
    )
    candidates = rank_candidates(pool)
    by_condition = {item.cell.condition: item for item in candidates}
    assert list(by_condition) == ["稀疏留一通过"], (
        "广度不可测时留一品种 lift > 0 可替代核验；< 0 不得入候选；"
        "广度已知时仍以广度为准"
    )
    assert by_condition["稀疏留一通过"].unchecked == (), "留一品种核验通过后不再记未核验"

    payload = candidate_to_dict(by_condition["稀疏留一通过"])
    assert payload["leave_one_out_lift"] == pytest.approx(0.05)
    assert payload["breadth"] is None
    assert payload["unchecked"] == []

    # breadth 不可测且没有留一字段：仍记未核验，不得静默放行
    no_diag = _cell(
        condition="稀疏无留一",
        n=400,
        successes=160,
        breadth=None,
        leave_one_out_lift=None,
        discovery_lift=0.05,
        holdout_lift=0.02,
    )
    only = rank_candidates(BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=(no_diag,)))
    assert len(only) == 1
    assert only[0].unchecked == ("breadth",)
