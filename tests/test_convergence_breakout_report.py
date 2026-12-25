"""收敛突破统计的聚合、渲染与缓存读取测试。"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceDirection,
    ConvergenceLevel,
    ConvergenceState,
)
from chart_pattern_recognition.evaluation.convergence_breakout import (
    GROUP_4PT,
    GROUP_4TO6,
    GROUP_6PT,
    BaselineSummary,
    BreakoutSample,
    ControlSample,
    FrameAnalysis,
    WindowOutcome,
)
from chart_pattern_recognition.evaluation.convergence_breakout_report import (
    aggregate,
    load_analyses,
    render_markdown,
)

_START = 1_700_000_000
_STEP = 3_600


def _windows(values: dict[int, tuple[float, float, bool]]) -> tuple[WindowOutcome, ...]:
    return tuple(
        WindowOutcome(
            bars=bars,
            ret_pct=ret,
            signed_ret_pct=ret,
            unit_multiple=multiple,
            hit=hit,
        )
        for bars, (ret, multiple, hit) in values.items()
    )


def _sample(
    *,
    symbol: str,
    interval: str,
    group: str,
    direction: ConvergenceDirection,
    signed: dict[int, tuple[float, float, bool]],
    stage_at_breakout: int = 0,
    stage_at_horizon: int | None = 1,
    reach_1x: bool | None = True,
    false_breakout: bool | None = False,
    reverse_break: bool | None = False,
    mfe_pct: float | None = 2.0,
    mae_pct: float | None = 1.0,
    mfe_width: float | None = 0.5,
    mae_width: float | None = 0.25,
) -> BreakoutSample:
    stage_gain = (
        None
        if stage_at_horizon is None
        else max(0, stage_at_horizon - stage_at_breakout)
    )
    return BreakoutSample(
        symbol=symbol,
        interval=interval,
        group=group,
        direction=direction,
        breakout_bar=10,
        breakout_time=_START + 10 * _STEP,
        entry=100.0,
        width=10.0,
        width_atr=4.0,
        level_at_breakout=(
            ConvergenceLevel.CONFIRMED_6PT
            if group == GROUP_6PT
            else ConvergenceLevel.WARNING_4PT
        ),
        upgraded_later=False,
        stage_at_breakout=stage_at_breakout,
        stage_at_horizon=stage_at_horizon,
        stage_gain_at_horizon=stage_gain,
        windows=_windows(signed),
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        mfe_width=mfe_width,
        mae_width=mae_width,
        reach_1x=reach_1x,
        bars_to_1x=5 if reach_1x else None,
        false_breakout=false_breakout,
        bars_to_false=3 if false_breakout else None,
        reverse_break=reverse_break,
    )


def _control(symbol: str, interval: str, state: ConvergenceState) -> ControlSample:
    return ControlSample(
        symbol=symbol,
        interval=interval,
        terminal_state=state,
        terminal_bar=20,
        terminal_time=_START + 20 * _STEP,
        entry=100.0,
        atr=2.0,
        windows=_windows({1: (1.0, 0.5, True), 5: (-2.0, -1.0, False)}),
        mfe_up_pct=4.0,
        mfe_down_pct=3.0,
        reach_up_1atr=True,
        reach_down_1atr=True,
    )


def _analysis(
    symbol: str,
    interval: str,
    *,
    breakouts: tuple[BreakoutSample, ...] = (),
    controls: tuple[ControlSample, ...] = (),
    episodes: int | None = None,
    censored_open: int = 0,
) -> FrameAnalysis:
    return FrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=1000,
        first_time=_START,
        last_time=_START + 1000 * _STEP,
        episodes=episodes if episodes is not None else len(breakouts) + len(controls),
        breakouts=breakouts,
        controls=controls,
        censored_open=censored_open,
        baseline=BaselineSummary(
            windows={1: (999, 0.1, 0.52), 5: (995, 0.5, 0.55)},
            mfe_up_pct=2.5,
            mfe_down_pct=2.4,
        ),
    )


def _fixture_analyses() -> list[FrameAnalysis]:
    up_a = _sample(
        symbol="AAAUSDT",
        interval="4h",
        group=GROUP_4PT,
        direction=ConvergenceDirection.UP,
        signed={1: (1.0, 0.1, True), 5: (2.0, 0.2, True)},
        stage_at_breakout=0,
        stage_at_horizon=2,
        reach_1x=True,
        false_breakout=False,
    )
    up_b = _sample(
        symbol="BBBUSDT",
        interval="4h",
        group=GROUP_4PT,
        direction=ConvergenceDirection.UP,
        signed={1: (-1.0, -0.1, False), 5: (0.0, 0.0, False)},
        stage_at_breakout=1,
        stage_at_horizon=1,
        reach_1x=False,
        false_breakout=True,
        reverse_break=True,
        mfe_pct=1.0,
        mae_pct=3.0,
    )
    down_c = _sample(
        symbol="AAAUSDT",
        interval="4h",
        group=GROUP_6PT,
        direction=ConvergenceDirection.DOWN,
        signed={1: (-2.0, -0.2, False), 5: (3.0, 0.3, True)},
        stage_at_breakout=2,
        stage_at_horizon=2,
        reach_1x=True,
    )
    control_expired = _control("AAAUSDT", "4h", ConvergenceState.EXPIRED)
    control_invalid = _control("BBBUSDT", "4h", ConvergenceState.INVALIDATED)
    return [
        _analysis(
            "AAAUSDT",
            "4h",
            breakouts=(up_a, down_c),
            controls=(control_expired,),
            censored_open=1,
        ),
        _analysis(
            "BBBUSDT",
            "4h",
            breakouts=(up_b,),
            controls=(control_invalid,),
        ),
        _analysis("CCCUSDT", "1d"),
    ]


def test_aggregate_counts_and_order_intervals_by_preference() -> None:
    summary = aggregate(_fixture_analyses())
    intervals = [item.coverage.interval for item in summary.intervals]
    assert intervals == ["1d", "4h"]
    one_day = summary.intervals[0]
    assert one_day.coverage.episodes == 0
    assert one_day.breakouts == ()
    assert one_day.controls == ()

    four_hour = summary.intervals[1]
    cov = four_hour.coverage
    assert cov.symbols == 2
    assert cov.bars_median == 1000
    assert cov.episodes == 5
    assert cov.breakouts == 3
    assert cov.controls == 2
    assert cov.censored == 1


def test_aggregate_window_statistics_mean_median_hit_rate_and_units() -> None:
    summary = aggregate(_fixture_analyses())
    four_hour = summary.intervals[1]
    row = next(
        item
        for item in four_hour.breakouts
        if item.group == GROUP_4PT and item.direction == "up"
    )
    assert row.n == 2
    window_1 = next(w for w in row.windows if w.bars == 1)
    window_5 = next(w for w in row.windows if w.bars == 5)
    assert np.isclose(window_1.mean_ret_pct or 0.0, 0.0)
    assert np.isclose(window_1.median_ret_pct or 0.0, 0.0)
    assert np.isclose(window_1.hit_rate or 0.0, 0.5)
    assert np.isclose(window_1.mean_unit or 0.0, 0.0)
    assert np.isclose(window_5.mean_ret_pct or 0.0, 1.0)
    assert np.isclose(window_5.hit_rate or 0.0, 0.5)
    # 未出现的窗口（10/20 根）n 为 0，统计量为 None
    window_20 = next(w for w in row.windows if w.bars == 20)
    assert window_20.n == 0
    assert window_20.mean_ret_pct is None


def test_aggregate_event_summary() -> None:
    summary = aggregate(_fixture_analyses())
    row = next(
        item
        for item in summary.intervals[1].breakouts
        if item.group == GROUP_4PT and item.direction == "up"
    )
    event = row.events
    assert event is not None
    assert event.n == 2
    assert np.isclose(event.mfe_pct or 0.0, 1.5)
    assert np.isclose(event.mae_pct or 0.0, 2.0)
    assert np.isclose(event.reach_rate or 0.0, 0.5)
    assert np.isclose(event.false_rate or 0.0, 0.5)
    assert np.isclose(event.reverse_rate or 0.0, 0.5)
    assert np.isclose(event.mean_bars_to_target or 0.0, 5.0)
    assert np.isclose(event.mean_bars_to_false or 0.0, 3.0)
    assert np.isclose(event.mean_stage_horizon or 0.0, 1.5)
    assert np.isclose(event.stage_gain_rate or 0.0, 0.5)


def test_aggregate_stage_buckets_for_up_direction() -> None:
    summary = aggregate(_fixture_analyses())
    rows = [
        row
        for row in summary.intervals[1].stages
        if row.direction == "up" and row.dimension == "at_breakout"
    ]
    buckets = {row.bucket: row for row in rows}
    assert buckets["0"].n == 1
    assert buckets["1"].n == 1
    assert "2+" not in buckets
    gain_rows = {
        row.bucket: row
        for row in summary.intervals[1].stages
        if row.direction == "up" and row.dimension == "gain_in_horizon"
    }
    assert gain_rows["有新增"].n == 1
    assert gain_rows["无新增"].n == 1


def test_aggregate_controls_split_by_terminal_state_and_all() -> None:
    summary = aggregate(_fixture_analyses())
    controls = {row.state: row for row in summary.intervals[1].controls}
    assert set(controls) == {"expired", "invalidated", "all"}
    assert controls["all"].n == 2
    assert controls["expired"].n == 1
    window_1 = next(w for w in controls["all"].windows if w.bars == 1)
    assert np.isclose(window_1.mean_ret_pct or 0.0, 1.0)
    # 对照组命中为上涨占比
    assert np.isclose(window_1.hit_rate or 0.0, 1.0)
    assert np.isclose(controls["all"].mfe_up_pct or 0.0, 4.0)
    assert np.isclose(controls["all"].reach_up_rate or 0.0, 1.0)


def test_aggregate_baseline_weights_frames_by_bar_count() -> None:
    analyses = [
        _analysis("AAAUSDT", "4h"),
        _analysis("BBBUSDT", "4h"),
    ]
    # 改第二个标的的 bar 数与基准，验证加权合并
    analyses[1] = FrameAnalysis(
        symbol="BBBUSDT",
        interval="4h",
        bars=3000,
        first_time=_START,
        last_time=_START + 3000 * _STEP,
        episodes=0,
        breakouts=(),
        controls=(),
        censored_open=0,
        baseline=BaselineSummary(
            windows={1: (2999, 1.1, 0.72), 5: (2995, 1.5, 0.62)},
            mfe_up_pct=3.5,
            mfe_down_pct=3.4,
        ),
    )
    summary = aggregate(analyses)
    base = summary.intervals[0].baseline
    assert base.symbols == 2
    assert base.n_bars == 4000
    mean_1, up_1 = base.windows["1"]
    assert np.isclose(mean_1 or 0.0, (0.1 * 999 + 1.1 * 2999) / 3998)
    assert np.isclose(up_1 or 0.0, (0.52 * 999 + 0.72 * 2999) / 3998)
    assert np.isclose(base.mfe_up_pct or 0.0, 3.0)


def test_render_markdown_contains_core_sections_and_values() -> None:
    summary = aggregate(_fixture_analyses())
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 25, tzinfo=UTC))
    for token in (
        "# 收敛区间突破后未来走势统计",
        "## 口径",
        "## 数据覆盖",
        "### 1d",
        "### 4h",
        "固定窗口收益",
        "固定窗口平均区间高度倍数",
        "事件指标",
        "折点突破等级（辅助维度）",
        "对照组（未突破即终结，无方向）",
        "无方向基准",
        "4点",
        "6点（首发）",
        "向上",
        "向下",
        "无边界突破样本。",
    ):
        assert token in markdown, f"报告缺少片段：{token}"
    row = next(
        line for line in markdown.splitlines() if line.startswith("| 4点 | 向上 | 2 |")
    )
    assert "+0.00% (50.0%)" in row
    assert "+1.00% (50.0%)" in row


def test_render_markdown_notes_groups_with_zero_samples() -> None:
    summary = aggregate(_fixture_analyses())
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 25, tzinfo=UTC))
    four_hour = markdown.split("### 4h", 1)[1].split("### 1h", 1)[0]
    note = "> 注：本周期回放中 `4→6升级` 组为 0 样本，表格不列该组。"
    assert note in four_hour, f"缺样本分组应有说明，实际：\n{four_hour[:600]}"
    one_day = markdown.split("### 1d", 1)[1].split("### 4h", 1)[0]
    assert "组为 0 样本" not in one_day


def test_render_markdown_omits_note_when_all_groups_present() -> None:
    signed = {1: (1.0, 0.5, True), 5: (2.0, 1.0, True)}
    breakouts = tuple(
        _sample(
            symbol="DDDUSDT",
            interval="1d",
            group=group,
            direction=ConvergenceDirection.UP,
            signed=signed,
        )
        for group in (GROUP_4PT, GROUP_6PT, GROUP_4TO6)
    )
    summary = aggregate([_analysis("DDDUSDT", "1d", breakouts=breakouts)])
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 25, tzinfo=UTC))
    assert "组为 0 样本" not in markdown
    assert "| 4→6升级 | 向上 | 1 |" in markdown


def test_render_markdown_handles_interval_without_breakouts() -> None:
    summary = aggregate([_analysis("CCCUSDT", "1d")])
    markdown = render_markdown(summary, generated_at=datetime(2026, 12, 25, tzinfo=UTC))
    assert "### 1d" in markdown
    assert "无边界突破样本。" in markdown
    assert "无方向基准" in markdown


def test_report_payload_is_json_serializable() -> None:
    summary = aggregate(_fixture_analyses())
    payload = {
        "generated_at": datetime(2026, 12, 25, tzinfo=UTC).isoformat(),
        "summary": asdict(summary),
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    parsed = json.loads(text)
    assert parsed["summary"]["intervals"][1]["coverage"]["breakouts"] == 3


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