"""收敛顺势三笔结构统计的聚合、渲染与缓存读取测试。"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from chart_pattern_recognition.analysis.convergence import ConvergenceDirection
from chart_pattern_recognition.analysis.structure_stats import WindowShape
from chart_pattern_recognition.evaluation.convergence_follow_structure import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    FollowFrameAnalysis,
    FollowOutcome,
    FollowSample,
)
from chart_pattern_recognition.evaluation.convergence_follow_structure_report import (
    aggregate,
    load_analyses,
    render_markdown,
)

_START = 1_700_000_000
_STEP = 3_600


def _sample(
    *,
    symbol: str = "AAAUSDT",
    interval: str = "4h",
    group: str = GROUP_4PT,
    direction: ConvergenceDirection = ConvergenceDirection.UP,
    outcome: FollowOutcome = FollowOutcome.SUCCESS,
    shape: WindowShape | None = WindowShape.RISING,
    bars_to_confirm: int | None = 30,
) -> FollowSample:
    judged = outcome is not FollowOutcome.CENSORED
    confirm_bar = (
        None if not judged or bars_to_confirm is None else 10 + bars_to_confirm
    )
    return FollowSample(
        symbol=symbol,
        interval=interval,
        group=group,
        direction=direction,
        trigger_bar=10,
        trigger_time=_START + 10 * _STEP,
        trigger_close=106.0,
        trigger_level=105.0,
        outcome=outcome,
        shape=shape if judged else None,
        breakout_leg_start_bar=6,
        window_end_bar=None if confirm_bar is None else confirm_bar - 1,
        confirm_bar=confirm_bar,
        bars_to_confirm=bars_to_confirm if judged else None,
    )


def _analysis(
    symbol: str,
    interval: str,
    *,
    samples: tuple[FollowSample, ...] = (),
    episodes: int | None = None,
    triggers: int | None = None,
    skipped_duplicate: int = 0,
) -> FollowFrameAnalysis:
    return FollowFrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=1000,
        first_time=_START,
        last_time=_START + 1000 * _STEP,
        episodes=episodes if episodes is not None else len(samples),
        triggers=triggers if triggers is not None else len(samples),
        samples=samples,
        skipped_duplicate=skipped_duplicate,
    )


def _fixture_analyses() -> list[FollowFrameAnalysis]:
    return [
        _analysis(
            "AAAUSDT",
            "4h",
            samples=(
                _sample(direction=ConvergenceDirection.UP, outcome=FollowOutcome.SUCCESS, shape=WindowShape.RISING, bars_to_confirm=30),
                _sample(direction=ConvergenceDirection.UP, outcome=FollowOutcome.FAILED, shape=WindowShape.FALLING, bars_to_confirm=40),
                _sample(group=GROUP_6PT, direction=ConvergenceDirection.UP, outcome=FollowOutcome.SUCCESS, shape=WindowShape.RISING, bars_to_confirm=50),
                _sample(direction=ConvergenceDirection.DOWN, outcome=FollowOutcome.CENSORED, shape=None, bars_to_confirm=None),
            ),
            episodes=6,
            triggers=5,
            skipped_duplicate=1,
        ),
        _analysis(
            "BBBUSDT",
            "4h",
            samples=(
                _sample(direction=ConvergenceDirection.DOWN, outcome=FollowOutcome.SUCCESS, shape=WindowShape.FALLING, bars_to_confirm=20),
                _sample(direction=ConvergenceDirection.UP, outcome=FollowOutcome.SUCCESS, shape=WindowShape.RISING, bars_to_confirm=40),
            ),
            episodes=2,
            triggers=2,
        ),
        _analysis(
            "CCCUSDT",
            "4h",
            samples=(
                _sample(direction=ConvergenceDirection.DOWN, outcome=FollowOutcome.FAILED, shape=WindowShape.CONVERGING, bars_to_confirm=25),
                _sample(direction=ConvergenceDirection.DOWN, outcome=FollowOutcome.FAILED, shape=WindowShape.EXPANDING, bars_to_confirm=25),
                _sample(direction=ConvergenceDirection.DOWN, outcome=FollowOutcome.FAILED, shape=None, bars_to_confirm=25),
            ),
            episodes=3,
            triggers=3,
        ),
        _analysis("DDDUSDT", "1d"),
    ]


def test_aggregate_counts_and_order_intervals_by_preference() -> None:
    summary = aggregate(_fixture_analyses())
    intervals = [item.coverage.interval for item in summary.intervals]
    assert intervals == ["1d", "4h"]

    one_day = summary.intervals[0]
    assert one_day.coverage.episodes == 0
    assert one_day.coverage.samples == 0
    assert one_day.rows == ()

    four_hour = summary.intervals[1].coverage
    assert four_hour.symbols == 3
    assert four_hour.bars_median == 1000
    assert four_hour.episodes == 11
    assert four_hour.triggers == 10
    assert four_hour.samples == 9
    assert four_hour.skipped_duplicate == 1
    assert four_hour.censored == 1


def test_aggregate_success_rate_and_shape_breakdown() -> None:
    summary = aggregate(_fixture_analyses())
    rows = {
        (row.group, row.direction): row for row in summary.intervals[1].rows
    }
    assert set(rows) == {
        ("all", "up"),
        (GROUP_4PT, "up"),
        (GROUP_6PT, "up"),
        ("all", "down"),
        (GROUP_4PT, "down"),
    }

    all_up = rows[("all", "up")]
    assert all_up.n == 4
    assert all_up.success == 3
    assert np.isclose(all_up.success_rate or 0.0, 0.75)
    assert (all_up.rising, all_up.falling) == (3, 1)
    assert (all_up.converging, all_up.expanding, all_up.no_shape) == (0, 0, 0)
    assert all_up.censored == 0
    assert np.isclose(all_up.mean_bars_to_confirm or 0.0, 40.0)

    four_pt_up = rows[(GROUP_4PT, "up")]
    assert four_pt_up.n == 3
    assert four_pt_up.success == 2
    assert np.isclose(four_pt_up.success_rate or 0.0, 2 / 3)
    assert (four_pt_up.rising, four_pt_up.falling) == (2, 1)
    assert np.isclose(four_pt_up.mean_bars_to_confirm or 0.0, (30 + 40 + 40) / 3)

    six_pt_up = rows[(GROUP_6PT, "up")]
    assert six_pt_up.n == 1
    assert six_pt_up.rising == 1

    all_down = rows[("all", "down")]
    assert all_down.n == 4, "删失样本不进分母：向下已判定 4 条"
    assert all_down.success == 1
    assert np.isclose(all_down.success_rate or 0.0, 0.25)
    assert (all_down.rising, all_down.falling) == (0, 1)
    assert (all_down.converging, all_down.expanding, all_down.no_shape) == (
        1,
        1,
        1,
    )
    assert all_down.censored == 1
    assert np.isclose(all_down.mean_bars_to_confirm or 0.0, (20 + 25 + 25 + 25) / 4)


def test_aggregate_overall_pools_all_intervals() -> None:
    summary = aggregate(_fixture_analyses())
    pooled = {(row.group, row.direction): row for row in summary.overall}
    assert pooled[("all", "up")].n == 4
    assert pooled[("all", "up")].success == 3
    assert pooled[("all", "down")].n == 4
    assert pooled[("all", "down")].censored == 1


def test_aggregate_reports_4to6_group_separately() -> None:
    sample = _sample(
        group=GROUP_4TO6,
        outcome=FollowOutcome.FAILED,
        shape=WindowShape.CONVERGING,
        bars_to_confirm=15,
    )
    summary = aggregate([_analysis("AAAUSDT", "4h", samples=(sample,))])
    rows = {
        (row.group, row.direction): row for row in summary.intervals[0].rows
    }
    assert set(rows) == {("all", "up"), (GROUP_4TO6, "up")}
    assert rows[(GROUP_4TO6, "up")].converging == 1


def test_aggregate_omits_success_rate_when_only_censored() -> None:
    censored = _sample(
        outcome=FollowOutcome.CENSORED, shape=None, bars_to_confirm=None
    )
    summary = aggregate([_analysis("AAAUSDT", "4h", samples=(censored,))])
    row = summary.intervals[0].rows[0]
    assert row.n == 0
    assert row.success_rate is None
    assert row.mean_bars_to_confirm is None
    assert row.censored == 1


def test_render_markdown_contains_core_sections_and_values() -> None:
    summary = aggregate(_fixture_analyses())
    markdown = render_markdown(
        summary, generated_at=datetime(2026, 12, 27, tzinfo=UTC)
    )
    for token in (
        "# 收敛区间突破内部首个顶点后走出顺势三笔结构统计",
        "## 口径",
        "## 数据覆盖",
        "### 1d",
        "### 4h",
        "全部",
        "4点",
        "6点（首发）",
        "向上",
        "向下",
        "无触发样本。",
    ):
        assert token in markdown, f"报告缺少片段：{token}"
    row = next(
        line
        for line in markdown.splitlines()
        if line.startswith("| 全部 | 向上 | 4 | 3 | 75.0%")
    )
    assert "| 3 | 1 | 0 | 0 | 0 |" in row
    assert "40.0" in row
    assert "`4→6升级` 组为 0 样本" in markdown, "缺失分组应有说明"


def test_render_markdown_handles_interval_without_samples() -> None:
    summary = aggregate([_analysis("DDDUSDT", "1d")])
    markdown = render_markdown(
        summary, generated_at=datetime(2026, 12, 27, tzinfo=UTC)
    )
    assert "### 1d" in markdown
    assert "无触发样本。" in markdown


def test_report_payload_is_json_serializable() -> None:
    summary = aggregate(_fixture_analyses())
    payload = {
        "generated_at": datetime(2026, 12, 27, tzinfo=UTC).isoformat(),
        "summary": asdict(summary),
    }
    parsed = json.loads(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    assert parsed["summary"]["intervals"][1]["coverage"]["samples"] == 9


def test_load_analyses_reads_cached_parquet_and_skips_short_frames(
    tmp_path: Path,
) -> None:
    from tests.test_convergence_replay import wave_frame

    market_dir = tmp_path / "usdm"
    market_dir.mkdir(parents=True)
    frame = wave_frame(
        [10.0, 8.0, 6.0, 4.0, 3.0], tail=[103, 106, 110, 115, 120, 125, 130]
    )
    frame.to_parquet(market_dir / "AAAUSDT_1h.parquet", index=False)
    frame.iloc[:50].to_parquet(market_dir / "SHORTUSDT_1h.parquet", index=False)
    analyses = load_analyses(
        cache_dir=tmp_path, market="usdm", intervals=["1h"], min_bars=60
    )
    assert [item.symbol for item in analyses] == ["AAAUSDT"]
    assert analyses[0].interval == "1h"