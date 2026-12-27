"""收敛反破统计的聚合、渲染与缓存读取测试。"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from chart_pattern_recognition.analysis.convergence import ConvergenceDirection
from chart_pattern_recognition.evaluation.convergence_reverse_break import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    ReverseBreakSample,
    ReverseFrameAnalysis,
    ReverseOutcome,
)
from chart_pattern_recognition.evaluation.convergence_reverse_break_report import (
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
    outcome: ReverseOutcome = ReverseOutcome.SUCCESS,
    hit_leg: int | None = 1,
    bars_to_hit: int | None = 5,
) -> ReverseBreakSample:
    success = outcome is ReverseOutcome.SUCCESS
    return ReverseBreakSample(
        symbol=symbol,
        interval=interval,
        group=group,
        direction=direction,
        trigger_bar=10,
        trigger_time=_START + 10 * _STEP,
        trigger_close=106.0,
        trigger_level=105.0,
        target_price=95.0,
        outcome=outcome,
        hit_leg=hit_leg if success else None,
        hit_bar=(
            None
            if not success or bars_to_hit is None
            else 10 + bars_to_hit
        ),
        bars_to_hit=bars_to_hit if success else None,
        first_leg_start_bar=12,
        window_end_bar=None if outcome is ReverseOutcome.CENSORED else 39,
    )


def _analysis(
    symbol: str,
    interval: str,
    *,
    samples: tuple[ReverseBreakSample, ...] = (),
    episodes: int | None = None,
    triggers: int | None = None,
    skipped_duplicate: int = 0,
) -> ReverseFrameAnalysis:
    return ReverseFrameAnalysis(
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


def _fixture_analyses() -> list[ReverseFrameAnalysis]:
    up_success_leg1 = _sample(
        symbol="AAAUSDT", direction=ConvergenceDirection.UP,
        outcome=ReverseOutcome.SUCCESS, hit_leg=1, bars_to_hit=5,
    )
    up_failed = _sample(
        symbol="AAAUSDT", direction=ConvergenceDirection.UP,
        outcome=ReverseOutcome.FAILED,
    )
    up_6pt_success_leg2 = _sample(
        symbol="AAAUSDT", group=GROUP_6PT, direction=ConvergenceDirection.UP,
        outcome=ReverseOutcome.SUCCESS, hit_leg=2, bars_to_hit=20,
    )
    down_censored = _sample(
        symbol="AAAUSDT", direction=ConvergenceDirection.DOWN,
        outcome=ReverseOutcome.CENSORED,
    )
    down_success_leg1 = _sample(
        symbol="BBBUSDT", direction=ConvergenceDirection.DOWN,
        outcome=ReverseOutcome.SUCCESS, hit_leg=1, bars_to_hit=3,
    )
    up_success_leg2 = _sample(
        symbol="BBBUSDT", direction=ConvergenceDirection.UP,
        outcome=ReverseOutcome.SUCCESS, hit_leg=2, bars_to_hit=7,
    )
    return [
        _analysis(
            "AAAUSDT",
            "4h",
            samples=(
                up_success_leg1,
                up_failed,
                up_6pt_success_leg2,
                down_censored,
            ),
            episodes=6,
            triggers=5,
            skipped_duplicate=1,
        ),
        _analysis(
            "BBBUSDT",
            "4h",
            samples=(down_success_leg1, up_success_leg2),
            episodes=2,
            triggers=2,
        ),
        _analysis("CCCUSDT", "1d"),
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
    assert four_hour.symbols == 2
    assert four_hour.bars_median == 1000
    assert four_hour.episodes == 8
    assert four_hour.triggers == 7
    assert four_hour.samples == 6
    assert four_hour.skipped_duplicate == 1
    assert four_hour.censored == 1


def test_aggregate_success_rate_excludes_censored() -> None:
    summary = aggregate(_fixture_analyses())
    four_hour = summary.intervals[1]
    rows = {
        (row.group, row.direction): row for row in four_hour.rows
    }
    assert set(rows) == {
        ("all", "up"),
        (GROUP_4PT, "up"),
        (GROUP_6PT, "up"),
        ("all", "down"),
        (GROUP_4PT, "down"),
    }

    all_up = rows[("all", "up")]
    assert all_up.n == 4, "删失样本不进分母：all/up 已判定 4 条"
    assert all_up.success == 3
    assert np.isclose(all_up.success_rate or 0.0, 0.75)
    assert all_up.leg1_hits == 1
    assert all_up.leg2_hits == 2
    assert np.isclose(all_up.mean_bars_to_hit or 0.0, (5 + 20 + 7) / 3)
    assert all_up.censored == 0

    four_pt_up = rows[(GROUP_4PT, "up")]
    assert four_pt_up.n == 3
    assert four_pt_up.success == 2
    assert np.isclose(four_pt_up.success_rate or 0.0, 2 / 3)
    assert four_pt_up.leg1_hits == 1
    assert four_pt_up.leg2_hits == 1
    assert np.isclose(four_pt_up.mean_bars_to_hit or 0.0, (5 + 7) / 2)

    six_pt_up = rows[(GROUP_6PT, "up")]
    assert six_pt_up.n == 1
    assert six_pt_up.leg2_hits == 1

    all_down = rows[("all", "down")]
    assert all_down.n == 1, "向下的删失样本不计入成功率分母"
    assert np.isclose(all_down.success_rate or 0.0, 1.0)
    assert all_down.censored == 1
    assert np.isclose(all_down.mean_bars_to_hit or 0.0, 3.0)


def test_aggregate_overall_pools_all_intervals() -> None:
    summary = aggregate(_fixture_analyses())
    pooled = {
        (row.group, row.direction): row for row in summary.overall
    }
    assert pooled[("all", "up")].n == 4
    assert pooled[("all", "up")].success == 3
    assert pooled[("all", "down")].n == 1
    assert pooled[("all", "down")].censored == 1


def test_aggregate_reports_4to6_group_separately() -> None:
    sample = _sample(
        group=GROUP_4TO6,
        outcome=ReverseOutcome.SUCCESS,
        hit_leg=1,
        bars_to_hit=4,
    )
    summary = aggregate([_analysis("AAAUSDT", "4h", samples=(sample,))])
    rows = {
        (row.group, row.direction): row for row in summary.intervals[0].rows
    }
    assert set(rows) == {("all", "up"), (GROUP_4TO6, "up")}
    assert rows[(GROUP_4TO6, "up")].n == 1
    assert rows[(GROUP_4TO6, "up")].success == 1


def test_aggregate_omits_success_rate_when_only_censored() -> None:
    censored = _sample(outcome=ReverseOutcome.CENSORED)
    summary = aggregate(
        [_analysis("AAAUSDT", "4h", samples=(censored,))]
    )
    row = summary.intervals[0].rows[0]
    assert row.n == 0
    assert row.success_rate is None
    assert row.mean_bars_to_hit is None
    assert row.censored == 1


def test_render_markdown_contains_core_sections_and_values() -> None:
    summary = aggregate(_fixture_analyses())
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 27, tzinfo=UTC))
    for token in (
        "# 收敛区间突破内部首个顶点后反向突破统计",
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
    assert "| 1 | 2 |" in row
    assert "10.7" in row
    assert "`4→6升级` 组为 0 样本" in markdown, "缺失分组应有说明"


def test_render_markdown_handles_interval_without_samples() -> None:
    summary = aggregate([_analysis("CCCUSDT", "1d")])
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 27, tzinfo=UTC))
    assert "### 1d" in markdown
    assert "无触发样本。" in markdown


def test_report_payload_is_json_serializable() -> None:
    summary = aggregate(_fixture_analyses())
    payload = {
        "generated_at": datetime(2026, 12, 27, tzinfo=UTC).isoformat(),
        "summary": asdict(summary),
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    parsed = json.loads(text)
    assert parsed["summary"]["intervals"][1]["coverage"]["samples"] == 6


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