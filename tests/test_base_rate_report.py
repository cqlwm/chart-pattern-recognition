"""基率池报告：三份源报告适配对拍、Markdown 渲染、CLI 写出与幂等。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from chart_pattern_recognition.evaluation.base_rate_report import (
    build_pool,
    cells_from_convergence_breakout,
    cells_from_convergence_follow,
    cells_from_convergence_reverse,
    cells_from_squeeze_expansion,
    cells_from_structure_atlas,
    cells_from_structure_containment,
    cells_from_volume_breakout,
    main,
    render_markdown,
)
from chart_pattern_recognition.research.base_rates import (
    DEFAULT_BASE_RATE_SPEC,
    BaseRateCell,
    BaseRateError,
    BaseRateFamily,
    BaseRatePool,
    BaseRateStatus,
    assert_no_strategy_fields,
    pool_from_dict,
    rank_candidates,
)

_AT = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


def _containment_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "interval": "5m",
        "baselines": [
            {
                "direction": 1,
                "horizon": 3,
                "pivot_kind": "HIGH",
                "n": 1000,
                "trend_rate": 0.30,
                "broad_rate": 0.35,
                "shapes": {},
            },
            {
                "direction": -1,
                "horizon": 3,
                "pivot_kind": "LOW",
                "n": 900,
                "trend_rate": 0.28,
                "broad_rate": 0.33,
                "shapes": {},
            },
        ],
        "overall": [
            {
                "direction": 1,
                "horizon": 3,
                "n": 200,
                "trend_hit": 70,
                "broad_hit": 90,
                "breakout_hit": 60,
                "positive_symbols": 6,
                "eligible_symbols": 8,
            },
            {
                "direction": -1,
                "horizon": 3,
                "n": 150,
                "trend_hit": 45,
                "broad_hit": 70,
                "breakout_hit": 50,
            },
        ],
    }


def _follow_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "method": {
            "summary": {
                "intervals": [
                    {
                        "coverage": {"interval": "1d"},
                        "rows": [
                            {
                                "interval": "1d",
                                "group": "all",
                                "direction": "up",
                                "n": 40,
                                "success": 10,
                                "success_rate": 0.25,
                            },
                            {
                                "interval": "1d",
                                "group": "4pt",
                                "direction": "down",
                                "n": 20,
                                "success": 8,
                                "success_rate": 0.40,
                            },
                        ],
                    }
                ],
                "overall": [
                    {
                        "interval": "all",
                        "group": "4to6",
                        "direction": "up",
                        "n": 25,
                        "success": 6,
                        "success_rate": 0.24,
                    }
                ],
            }
        },
    }


def _reverse_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "method": {
            "summary": {
                "intervals": [
                    {
                        "coverage": {"interval": "4h"},
                        "rows": [
                            {
                                "interval": "4h",
                                "group": "6pt",
                                "direction": "down",
                                "n": 31,
                                "success": 12,
                                "success_rate": 12 / 31,
                            }
                        ],
                    }
                ],
                "overall": [
                    {
                        "interval": "all",
                        "group": "all",
                        "direction": "up",
                        "n": 60,
                        "success": 30,
                        "success_rate": 0.5,
                    }
                ],
            }
        },
    }


def _write_sources(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    fixtures = {
        "STRUCTURE_CONTAINMENT_usdm_5m.json": _containment_payload(),
        "CONVERGENCE_FOLLOW_STRUCTURE_usdm.json": _follow_payload(),
        "CONVERGENCE_REVERSE_BREAK_usdm.json": _reverse_payload(),
        "UNRELATED_REPORT.json": {"hello": "world"},
    }
    for name, payload in fixtures.items():
        (directory / name).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )


def test_structure_containment_cells_match_source_rows() -> None:
    cells = cells_from_structure_containment(
        _containment_payload(), source="STRUCTURE_CONTAINMENT_usdm_5m.json"
    )
    assert len(cells) == 6, "2 行 × 3 个结果 = 6 格"

    by_key = {(cell.condition, cell.outcome): cell for cell in cells}
    trend = by_key[("上升笔包含事件", "顺势结构")]
    assert (trend.family, trend.market, trend.interval) == (
        BaseRateFamily.STRUCTURE_CONTAINMENT,
        "usdm",
        "5m",
    )
    assert trend.window == "未来3笔"
    assert (trend.n, trend.successes) == (200, 70)
    assert trend.rate == pytest.approx(0.35), "应等于源报告 trend_hit / n"
    assert (trend.baseline_n, trend.baseline_rate) == (1000, 0.30)
    assert trend.lift == pytest.approx(0.05)
    assert trend.breadth == pytest.approx(0.75), "顺势结构格带品种广度 positive/eligible"

    broad = by_key[("上升笔包含事件", "顺向结构（含区间方向）")]
    assert (broad.n, broad.successes) == (200, 90)
    assert broad.baseline_rate == 0.35
    assert broad.lift == pytest.approx(0.10)

    breakout = by_key[("上升笔包含事件", "收盘突破结构边界")]
    assert (breakout.n, breakout.successes) == (200, 60)
    assert breakout.baseline_n is None and breakout.baseline_rate is None
    assert breakout.lift is None, "源报告未给突破对照基线"
    assert broad.breadth is None and breakout.breadth is None, "广度只属于顺势结构口径"

    down = by_key[("下降笔包含事件", "顺势结构")]
    assert (down.n, down.successes) == (150, 45)
    assert (down.baseline_n, down.baseline_rate) == (900, 0.28)
    assert down.source == "STRUCTURE_CONTAINMENT_usdm_5m.json"
    assert down.breadth is None, "源行缺 breadth 字段时记 None"


def test_convergence_follow_cells_cover_intervals_and_overall() -> None:
    cells = cells_from_convergence_follow(
        _follow_payload(), source="CONVERGENCE_FOLLOW_STRUCTURE_usdm.json"
    )
    assert len(cells) == 3
    by_key = {(cell.interval, cell.condition): cell for cell in cells}

    one_day = by_key[("1d", "收敛区间突破内部首个顶点·全部·向上")]
    assert one_day.family is BaseRateFamily.CONVERGENCE_FOLLOW
    assert one_day.market == "usdm"
    assert one_day.window == "突破腿+后两笔（三笔结构）"
    assert one_day.outcome == "顺势三笔"
    assert (one_day.n, one_day.successes) == (40, 10)
    assert one_day.rate == pytest.approx(0.25)
    assert one_day.baseline_n is None and one_day.baseline_rate is None

    down = by_key[("1d", "收敛区间突破内部首个顶点·4点·向下")]
    assert (down.n, down.successes) == (20, 8)

    overall = by_key[("all", "收敛区间突破内部首个顶点·4→6升级·向上")]
    assert (overall.n, overall.successes) == (25, 6), "全周期合计行 interval 为 all"


def test_convergence_reverse_cells_use_reverse_window() -> None:
    cells = cells_from_convergence_reverse(
        _reverse_payload(), source="CONVERGENCE_REVERSE_BREAK_usdm.json"
    )
    assert len(cells) == 2
    by_key = {(cell.interval, cell.condition): cell for cell in cells}

    four_hour = by_key[("4h", "收敛区间突破内部首个顶点·6点（首发）·向下")]
    assert four_hour.family is BaseRateFamily.CONVERGENCE_REVERSE_BREAK
    assert four_hour.window == "两根反向腿"
    assert four_hour.outcome == "反向突破对侧内部顶点"
    assert (four_hour.n, four_hour.successes) == (31, 12)

    overall = by_key[("all", "收敛区间突破内部首个顶点·全部·向上")]
    assert (overall.n, overall.successes) == (60, 30)


def test_build_pool_reads_only_known_reports(tmp_path: Path) -> None:
    _write_sources(tmp_path)
    build = build_pool(tmp_path)
    assert build.sources == (
        "CONVERGENCE_FOLLOW_STRUCTURE_usdm.json",
        "CONVERGENCE_REVERSE_BREAK_usdm.json",
        "STRUCTURE_CONTAINMENT_usdm_5m.json",
    ), f"应只收三份已知报告，实际 {build.sources}"
    assert len(build.pool.cells) == 11, "6 + 3 + 2 格"


def test_build_pool_missing_dir_is_empty(tmp_path: Path) -> None:
    build = build_pool(tmp_path / "missing")
    assert build.sources == ()
    assert build.pool.cells == ()


def test_render_markdown_is_deterministic_and_marks_insufficient(tmp_path: Path) -> None:
    _write_sources(tmp_path)
    pool = build_pool(tmp_path).pool
    markdown = render_markdown(pool, generated_at=_AT)
    assert markdown == render_markdown(pool, generated_at=_AT), "同一输入应逐字节相同"
    assert "基率池（base-rate-v4）" in markdown
    assert "顺势三笔" in markdown and "反向突破对侧内部顶点" in markdown
    assert "样本不足" in markdown, "n=20/25 的格应标样本不足"
    assert "2026-12-29 08:00 UTC" in markdown

    insufficient = [
        cell for cell in pool.cells if cell.status(pool.spec.min_samples) is BaseRateStatus.INSUFFICIENT
    ]
    assert insufficient, "夹具里应有不足门槛的格"
    for cell in insufficient:
        assert cell.probability(pool.spec) is None


def test_cli_writes_artifacts_and_is_idempotent(tmp_path: Path) -> None:
    review = tmp_path / "review"
    _write_sources(review)
    output = tmp_path / "out"
    assert main(["--review-dir", str(review), "--output-dir", str(output)]) == 0

    json_path = output / "BASE_RATES.json"
    md_path = output / "BASE_RATES.md"
    assert json_path.exists() and md_path.exists()
    first_doc = cast(
        dict[str, object], json.loads(json_path.read_text(encoding="utf-8"))
    )
    assert first_doc["version"] == "base-rate-v4"
    assert first_doc["min_samples"] == 30
    assert len(cast(list[object], first_doc["cells"])) == 11
    assert_no_strategy_fields(first_doc)  # 产物不得出现策略字段

    assert main(["--review-dir", str(review), "--output-dir", str(output)]) == 0
    second_doc = cast(
        dict[str, object], json.loads(json_path.read_text(encoding="utf-8"))
    )
    assert first_doc["cells"] == second_doc["cells"], "重复运行 cells 应完全一致"
    assert first_doc["candidates"] == second_doc["candidates"], "候选也应幂等"
    pool = build_pool(review).pool
    assert pool_from_dict(first_doc) == pool, "JSON 文档应可无损还原池"


def test_cli_without_sources_returns_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["--review-dir", str(empty), "--output-dir", str(tmp_path / "out")]) == 1

def _atlas_payload() -> dict[str, object]:
    # 组 (high, 3, 3)：n=10+40=50，up=2+30=32 → 基线 0.64
    return {
        "market": "usdm",
        "interval": "1h",
        "cells": [
            {
                "anchor_kind": "high",
                "pattern": "P1",
                "leg_count": 3,
                "horizon": 3,
                "n": 10,
                "up": 2,
                "up_rate": 0.2,
                "baseline_rate": 0.64,
                "breadth": 1,
                "symbols": 2,
                "discovery_lift": None,
                "holdout_lift": None,
            },
            {
                "anchor_kind": "high",
                "pattern": "P2",
                "leg_count": 3,
                "horizon": 3,
                "n": 40,
                "up": 30,
                "up_rate": 0.75,
                "baseline_rate": 0.64,
                "breadth": 3,
                "symbols": 4,
                "discovery_lift": 0.15,
                "holdout_lift": 0.08,
            },
        ],
    }


def _volume_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "interval": "1h",
        "quiet": [
            {
                "direction": 1,
                "horizon": 1,
                "n": 152,
                "positive": 146,
                "positive_rate": 146 / 152,
                "confirm_positive": 54,
                "confirm_rate": 54 / 152,
            }
        ],
        "surge": [
            {
                "direction": 1,
                "horizon": 1,
                "n": 628,
                "positive": 606,
                "positive_rate": 606 / 628,
                "confirm_positive": 244,
                "confirm_rate": 244 / 628,
            }
        ],
    }


def _conv_breakout_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "method": {
            "summary": {
                "intervals": [
                    {
                        "coverage": {"interval": "1d"},
                        "baseline": {
                            "n_bars": 1000,
                            "windows": {"1": [0.01, 0.46], "3": [0.02, 0.40]},
                        },
                        "breakouts": [
                            {
                                "group": "4pt",
                                "direction": "up",
                                "n": 112,
                                "windows": [
                                    {"bars": 1, "n": 112, "hit_rate": 0.5},
                                    {"bars": 3, "n": 110, "hit_rate": 0.6},
                                ],
                            },
                            {
                                "group": "4pt",
                                "direction": "down",
                                "n": 50,
                                "windows": [{"bars": 1, "n": 50, "hit_rate": 0.4}],
                            },
                        ],
                    }
                ]
            }
        },
    }


def test_structure_atlas_filters_small_cells_and_aggregates_baseline() -> None:
    cells = cells_from_structure_atlas(
        _atlas_payload(), source="STRUCTURE_ATLAS_usdm_1h.json", min_samples=30
    )
    assert len(cells) == 1, "只收 n >= min_samples 的格（P1 n=10 不入池）"
    cell = cells[0]
    assert cell.family is BaseRateFamily.STRUCTURE_ATLAS
    assert cell.condition == "结构图谱·高锚点·3腿·P2"
    assert cell.outcome == "净位移向上（>0 ATR）"
    assert cell.window == "未来3笔"
    assert (cell.n, cell.successes) == (40, 30)
    assert (cell.baseline_n, cell.baseline_rate) == (50, 0.64), "基线 n 为全组 n 之和"
    assert cell.breadth == pytest.approx(0.75), "广度 = breadth / symbols"
    assert (cell.discovery_lift, cell.holdout_lift) == (0.15, 0.08)

    loose = cells_from_structure_atlas(
        _atlas_payload(), source="STRUCTURE_ATLAS_usdm_1h.json", min_samples=5
    )
    assert len(loose) == 2

    broken = _atlas_payload()
    cast(list[dict[str, object]], broken["cells"])[1]["baseline_rate"] = 0.65
    with pytest.raises(BaseRateError, match="基线不一致"):
        cells_from_structure_atlas(broken, source="x.json", min_samples=30)


def _squeeze_cell(
    *,
    family: str = "squeeze_expansion",
    condition: str = "挤压释放",
    outcome: str = "ATR14上升",
    window_bars: int = 5,
    n: int = 200,
    successes: int = 100,
    baseline_n: int = 10_000,
    baseline_successes: int = 4_000,
    status: str = "OK",
    breadth: float | None = 0.875,
    positive_symbols: int = 7,
    eligible_symbols: int = 8,
    discovery_lift: float | None = 0.12,
    holdout_lift: float | None = 0.08,
    symbols: int = 8,
) -> dict[str, object]:
    ok = status == "OK"
    rate = successes / n if ok and n > 0 else None
    baseline_rate = baseline_successes / baseline_n if ok and baseline_n > 0 else None
    return {
        "family": family,
        "condition": condition,
        "outcome": outcome,
        "window": f"未来{window_bars}根",
        "window_bars": window_bars,
        "n": n,
        "successes": successes,
        "rate": rate,
        "wilson_low": 0.0 if ok else None,
        "wilson_high": 1.0 if ok else None,
        "baseline_n": baseline_n,
        "baseline_successes": baseline_successes,
        "baseline_rate": baseline_rate,
        "lift": (
            None if rate is None or baseline_rate is None else rate - baseline_rate
        ),
        "lift_ci_low": 0.03 if ok else None,
        "lift_ci_high": 0.17 if ok else None,
        "status": status,
        "breadth": breadth,
        "positive_symbols": positive_symbols,
        "eligible_symbols": eligible_symbols,
        "discovery_lift": discovery_lift,
        "holdout_lift": holdout_lift,
        "symbols": symbols,
    }


def _squeeze_payload() -> dict[str, object]:
    return {
        "version": "squeeze-momentum-scan-v1",
        "market": "usdm",
        "interval": "4h",
        "spec": {"bb_multiple": 2.0, "windows": [3, 5, 10], "min_samples": 30},
        "cells": [
            _squeeze_cell(condition="挤压释放", window_bars=5),
            _squeeze_cell(
                condition="挤压释放·持续≥8根",
                window_bars=10,
                n=60,
                successes=42,
                breadth=1.0,
                positive_symbols=8,
                eligible_symbols=8,
                discovery_lift=0.25,
                holdout_lift=0.35,
            ),
            _squeeze_cell(
                condition="挤压释放",
                window_bars=3,
                n=10,
                successes=4,
                status="INSUFFICIENT",
                breadth=None,
                positive_symbols=0,
                eligible_symbols=0,
                discovery_lift=None,
                holdout_lift=None,
            ),
            {
                # 方向类族即使结构不同也不得入池（应在读字段前按 family 跳过）
                "family": "squeeze_quadrant",
                "condition": "亮绿·上升",
                "outcome": "未来上涨",
                "window": "未来5根",
                "window_bars": 5,
                "n": 999,
                "successes": 500,
                "rate": 500 / 999,
            },
        ],
    }


def test_squeeze_expansion_maps_robust_family_only() -> None:
    cells = cells_from_squeeze_expansion(
        _squeeze_payload(), source="SQUEEZE_MOMENTUM_usdm_4h.json"
    )
    assert len(cells) == 2, "只收 squeeze_expansion 的可测格；方向类与不足门槛格不入池"
    by_key = {(cell.condition, cell.window): cell for cell in cells}

    release = by_key[("挤压释放", "未来5根")]
    assert release.family is BaseRateFamily.SQUEEZE_EXPANSION
    assert (release.market, release.interval) == ("usdm", "4h")
    assert release.outcome == "ATR14上升"
    assert (release.n, release.successes) == (200, 100)
    assert (release.baseline_n, release.baseline_rate) == (10_000, 0.4)
    assert release.breadth == pytest.approx(0.875)
    assert (release.discovery_lift, release.holdout_lift) == (0.12, 0.08)
    assert release.source == "SQUEEZE_MOMENTUM_usdm_4h.json"
    assert release.lift == pytest.approx(0.1)

    long_release = by_key[("挤压释放·持续≥8根", "未来10根")]
    assert (long_release.n, long_release.successes) == (60, 42)
    assert long_release.breadth == pytest.approx(1.0)
    assert (long_release.discovery_lift, long_release.holdout_lift) == (0.25, 0.35)


def test_squeeze_expansion_rejects_inconsistent_fields() -> None:
    def _broken(field: str, value: object, match: str) -> None:
        payload = _squeeze_payload()
        first = cast(list[dict[str, object]], payload["cells"])[0]
        first[field] = value
        with pytest.raises(BaseRateError, match=match):
            cells_from_squeeze_expansion(payload, source="x.json")

    _broken("rate", 0.51, "计数与 rate 不一致")
    _broken("baseline_rate", 0.41, "基线计数与 baseline_rate 不一致")
    _broken("baseline_rate", None, "缺基线")
    _broken("window", "未来7根", "测量窗与 window_bars 不一致")
    _broken("breadth", 0.5, "广度与品种计数不一致")


def test_build_pool_reads_default_squeeze_report_only(tmp_path: Path) -> None:
    (tmp_path / "SQUEEZE_MOMENTUM_usdm_4h.json").write_text(
        json.dumps(_squeeze_payload(), ensure_ascii=False), encoding="utf-8"
    )
    # 敏感性 / 自定义窗口变体带参数后缀，不入池（否则同名格 cell_id 重复）
    for name in (
        "SQUEEZE_MOMENTUM_usdm_4h_bb2.json",
        "SQUEEZE_MOMENTUM_usdm_4h_k3-5.json",
    ):
        (tmp_path / name).write_text(json.dumps({"hello": 1}), encoding="utf-8")

    build = build_pool(tmp_path)
    assert build.sources == ("SQUEEZE_MOMENTUM_usdm_4h.json",)
    assert len(build.pool.cells) == 2
    squeeze = [
        cell
        for cell in build.pool.cells
        if cell.family is BaseRateFamily.SQUEEZE_EXPANSION
    ]
    assert len(squeeze) == 2

    candidates = rank_candidates(build.pool)
    assert len(candidates) == 2
    assert all(item.unchecked == () for item in candidates), (
        "源报告已带广度与分段，无需 sidecar 核验"
    )
    markdown = render_markdown(build.pool, generated_at=_AT)
    assert "挤压动量 · 释放后波动扩张（squeeze_expansion）" in markdown


def test_volume_breakout_cells_use_quiet_as_baseline() -> None:
    cells = cells_from_volume_breakout(
        _volume_payload(), source="VOLUME_BREAKOUT_usdm_1h.json"
    )
    assert len(cells) == 4, "2 组 × (同向离开 / 确认时离开)"
    by_key = {(cell.condition, cell.outcome): cell for cell in cells}

    surge_leave = by_key[("放量突破摆动点·向上", "同向离开（方向化为正）")]
    assert surge_leave.family is BaseRateFamily.VOLUME_BREAKOUT
    assert surge_leave.window == "突破后第1个同向折点"
    assert (surge_leave.n, surge_leave.successes) == (628, 606)
    assert surge_leave.baseline_n == 152
    assert surge_leave.baseline_rate == pytest.approx(146 / 152)

    surge_confirm = by_key[("放量突破摆动点·向上", "确认时离开（方向化为正）")]
    assert surge_confirm.window == "第1个同向折点确认时"
    assert surge_confirm.successes == 244
    assert surge_confirm.baseline_rate == pytest.approx(54 / 152)

    quiet_leave = by_key[("非放量突破摆动点·向上", "同向离开（方向化为正）")]
    assert (quiet_leave.n, quiet_leave.successes) == (152, 146)
    assert quiet_leave.baseline_rate is None and quiet_leave.baseline_n is None

    broken = _volume_payload()
    cast(list[dict[str, object]], broken["surge"])[0]["positive_rate"] = 0.5
    with pytest.raises(BaseRateError, match="计数与 rate 不一致"):
        cells_from_volume_breakout(broken, source="x.json")


def test_convergence_breakout_restores_counts_and_directional_baseline() -> None:
    cells = cells_from_convergence_breakout(
        _conv_breakout_payload(), source="CONVERGENCE_BREAKOUT_usdm.json"
    )
    assert len(cells) == 3
    by_key = {(cell.condition, cell.window): cell for cell in cells}

    up_one = by_key[("收敛边界突破·4点·向上", "突破后1根")]
    assert up_one.family is BaseRateFamily.CONVERGENCE_BREAKOUT
    assert up_one.interval == "1d" and up_one.market == "usdm"
    assert up_one.outcome == "方向化收益为正"
    assert (up_one.n, up_one.successes) == (112, 56), "由 hit_rate × n 还原成功数"
    assert (up_one.baseline_n, up_one.baseline_rate) == (1000, 0.46)
    assert up_one.lift == pytest.approx(0.04)

    up_three = by_key[("收敛边界突破·4点·向上", "突破后3根")]
    assert (up_three.n, up_three.successes) == (110, 66)
    assert up_three.baseline_rate == 0.40

    down_one = by_key[("收敛边界突破·4点·向下", "突破后1根")]
    assert down_one.baseline_rate == pytest.approx(0.54), "向下基线 = 1 - up_rate"
    assert down_one.lift == pytest.approx(0.4 - 0.54)

    broken = _conv_breakout_payload()
    intervals = cast(
        list[dict[str, object]],
        cast(dict[str, object], cast(dict[str, object], broken["method"])["summary"])["intervals"],
    )
    cast(list[dict[str, object]], intervals[0]["breakouts"])[0]["windows"] = [
        {"bars": 1, "n": 3, "hit_rate": 0.5}
    ]
    with pytest.raises(BaseRateError, match="无法还原整数成功数"):
        cells_from_convergence_breakout(broken, source="x.json")


def test_build_pool_recognizes_step2_sources_and_ignores_decoys(tmp_path: Path) -> None:
    fixtures = {
        "STRUCTURE_ATLAS_usdm_1h.json": _atlas_payload(),
        "VOLUME_BREAKOUT_usdm_1h.json": _volume_payload(),
        "CONVERGENCE_BREAKOUT_usdm.json": _conv_breakout_payload(),
        # 诱饵：名字相近但不是池来源，不得被误匹配
        "CONVERGENCE_BASE_RATE_usdm.json": {"hello": 1},
        "CONVERGENCE_SETUPS_usdm.json": {"hello": 2},
        "STRUCTURE_SCAN_usdm_5m.json": {"hello": 3},
        "BREAKOUT_FILTERS_usdm.json": {"hello": 4},
    }
    for name, payload in fixtures.items():
        (tmp_path / name).write_text(json.dumps(payload), encoding="utf-8")

    build = build_pool(tmp_path)
    assert build.sources == (
        "CONVERGENCE_BREAKOUT_usdm.json",
        "STRUCTURE_ATLAS_usdm_1h.json",
        "VOLUME_BREAKOUT_usdm_1h.json",
    )
    assert len(build.pool.cells) == 8, "1（图谱）+ 4（放量）+ 3（收敛突破）"


def _strong_volume_payload() -> dict[str, object]:
    """构造一个放量显著强于非放量的夹具（应进入候选）。"""
    return {
        "market": "usdm",
        "interval": "1h",
        "quiet": [
            {
                "direction": 1,
                "horizon": 1,
                "n": 400,
                "positive": 160,
                "positive_rate": 0.4,
                "confirm_positive": 120,
                "confirm_rate": 0.3,
            }
        ],
        "surge": [
            {
                "direction": 1,
                "horizon": 1,
                "n": 400,
                "positive": 320,
                "positive_rate": 0.8,
                "confirm_positive": 200,
                "confirm_rate": 0.5,
            }
        ],
    }


def test_candidates_written_to_json_and_markdown(tmp_path: Path) -> None:
    review = tmp_path / "review"
    review.mkdir()
    (review / "VOLUME_BREAKOUT_usdm_1h.json").write_text(
        json.dumps(_strong_volume_payload()), encoding="utf-8"
    )
    output = tmp_path / "out"
    assert main(["--review-dir", str(review), "--output-dir", str(output)]) == 0

    doc = cast(
        dict[str, object],
        json.loads((output / "BASE_RATES.json").read_text(encoding="utf-8")),
    )
    candidates = cast(list[dict[str, object]], doc["candidates"])
    assert len(candidates) == 2, "同向离开与确认时离开都应为候选"
    assert candidates[0]["outcome"] == "同向离开（方向化为正）", "按下限降序：离开在前"
    assert cast(float, candidates[0]["lift_ci_low"]) > cast(
        float, candidates[1]["lift_ci_low"]
    )
    assert candidates[0]["unchecked"] == ["breadth", "split"]
    assert_no_strategy_fields(doc)

    markdown = (output / "BASE_RATES.md").read_text(encoding="utf-8")
    assert "## 候选（lift 95% 下限 > 0，按下限降序）" in markdown
    assert "| 1 | volume_breakout |" in markdown
    assert "广度、分段" in markdown, "未核验项应显示中文标签"


def _checks_payload(
    *,
    breadth: float | None = 0.75,
    leave_one_out_lift: float | None = 0.04,
    n: int = 110,
    hit_rate: float = 0.6,
) -> dict[str, object]:
    return {
        "version": "base-rate-checks-v1",
        "market": "usdm",
        "generated_at": "2026-12-30T00:00:00+00:00",
        "discovery_year": 2025,
        "holdout_year": 2026,
        "breadth_min_n": 10,
        "year_min_n": 10,
        "cells": [
            {
                "interval": "1d",
                "group": "4pt",
                "direction": "up",
                "bars": 3,
                "n": n,
                "hit_rate": hit_rate,
                "baseline_n": 1000,
                "baseline_rate": 0.40,
                "lift": 0.2,
                "breadth": breadth,
                "leave_one_out_lift": leave_one_out_lift,
                "positive_symbols": 6,
                "symbols": 8,
                "discovery_lift": 0.10,
                "discovery_n": 60,
                "holdout_lift": 0.05,
                "holdout_n": 50,
            }
        ],
    }


def test_build_pool_applies_checks_sidecar_and_clears_unchecked(tmp_path: Path) -> None:
    (tmp_path / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (tmp_path / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload()), encoding="utf-8"
    )
    build = build_pool(tmp_path)
    assert build.sources == ("CONVERGENCE_BREAKOUT_usdm.json",), "sidecar 不得被当成来源报告"
    cells = {cell.cell_id: cell for cell in build.pool.cells}
    target = next(
        cell
        for cell in cells.values()
        if cell.window == "突破后3根" and "向上" in cell.condition
    )
    assert target.breadth == pytest.approx(0.75)
    assert target.discovery_lift == pytest.approx(0.10)
    assert target.holdout_lift == pytest.approx(0.05)

    candidates = rank_candidates(build.pool)
    assert len(candidates) == 1
    assert candidates[0].cell.cell_id == target.cell_id
    assert candidates[0].unchecked == (), "补齐后不再有未核验项"


def test_build_pool_clears_sparse_unchecked_via_leave_one_out_lift(
    tmp_path: Path,
) -> None:
    (tmp_path / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (tmp_path / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload(breadth=None, leave_one_out_lift=0.04)),
        encoding="utf-8",
    )
    build = build_pool(tmp_path)
    target = next(
        cell
        for cell in build.pool.cells
        if cell.window == "突破后3根" and "向上" in cell.condition
    )
    assert target.breadth is None, "广度不可测仍报 None，不得填成 0"
    assert target.leave_one_out_lift == pytest.approx(0.04)
    candidates = rank_candidates(build.pool)
    assert len(candidates) == 1
    assert candidates[0].cell.cell_id == target.cell_id
    assert candidates[0].unchecked == (), "留一品种 lift > 0 替代广度核验后不再记未核验"

    markdown = render_markdown(build.pool, generated_at=_AT)
    assert "留一 lift" in markdown, "候选表应列留一品种 lift"
    assert "| +4.0pp |" in markdown


def test_build_pool_rejects_sparse_cell_with_negative_leave_one_out_lift(
    tmp_path: Path,
) -> None:
    (tmp_path / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (tmp_path / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload(breadth=None, leave_one_out_lift=-0.02)),
        encoding="utf-8",
    )
    build = build_pool(tmp_path)
    assert rank_candidates(build.pool) == (), "留一品种 lift <= 0 的稀疏格不得留在候选里"


def test_build_pool_drops_candidate_when_checks_fail(tmp_path: Path) -> None:
    (tmp_path / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (tmp_path / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload(breadth=0.25)), encoding="utf-8"
    )
    build = build_pool(tmp_path)
    target = next(
        cell
        for cell in build.pool.cells
        if cell.window == "突破后3根" and "向上" in cell.condition
    )
    assert target.breadth == pytest.approx(0.25)
    assert rank_candidates(build.pool) == (), "广度 < 0.5 的格不得留在候选里"


def test_build_pool_ignores_checks_sidecar_from_other_snapshot(tmp_path: Path) -> None:
    (tmp_path / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (tmp_path / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload(n=111)), encoding="utf-8"
    )
    build = build_pool(tmp_path)
    target = next(
        cell
        for cell in build.pool.cells
        if cell.window == "突破后3根" and "向上" in cell.condition
    )
    assert target.breadth is None, "事件集对不上（n 不同）时不得回填"
    candidates = rank_candidates(build.pool)
    assert len(candidates) == 1
    assert candidates[0].unchecked == ("breadth", "split")


def test_render_markdown_truncates_large_family_and_candidate_table() -> None:
    cells = tuple(
        BaseRateCell(
            family=BaseRateFamily.STRUCTURE_ATLAS,
            market="usdm",
            interval="5m",
            condition=f"结构图谱·高锚点·3腿·P{i}|X:1-2",
            outcome="净位移向上（>0 ATR）",
            window="未来3笔",
            n=300 + i,
            successes=round(0.6 * (300 + i)),
            baseline_n=1000,
            baseline_rate=0.3,
            breadth=0.75,
            discovery_lift=0.05,
            holdout_lift=0.02,
            source="STRUCTURE_ATLAS_usdm_5m.json",
        )
        for i in range(130)
    )
    pool = BaseRatePool(spec=DEFAULT_BASE_RATE_SPEC, cells=cells)
    assert len(rank_candidates(pool)) == 130

    markdown = render_markdown(pool, generated_at=_AT)
    assert "本族共 130 格，仅列 lift 下限最高的前 30 格" in markdown
    assert "共 130 个候选，仅列前 50 个" in markdown
    assert "P100\\|X:1-2" in markdown, "模式串里的竖线在表格中应转义"
    assert "P100|X:1-2" not in markdown, "未转义的竖线会破坏表格列"
    table_rows = [line for line in markdown.splitlines() if line.startswith("| usdm |")]
    assert len(table_rows) == 30, "大家族表只显示前 30 行"
