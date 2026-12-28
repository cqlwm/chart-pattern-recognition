"""收敛区间候选交易模式探索报告（聚合 / 渲染 / 缓存读取）测试。"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from chart_pattern_recognition.evaluation.convergence_setups import (
    SetupFrameAnalysis,
    SetupTrade,
)
from chart_pattern_recognition.evaluation.convergence_setups_report import (
    ARM_ORDER,
    aggregate,
    load_analyses,
    render_markdown,
)

_START = 1_700_000_000
_STEP = 14_400


def _trade(
    arm: str,
    rr: float,
    *,
    r_net: float,
    exit_reason: str = "target",
    breakout_direction: str = "up",
    entry_time: int = _START,
    entry_bar: int = 10,
    bars_held: int = 12,
    symbol: str = "AAAUSDT",
    interval: str = "4h",
) -> SetupTrade:
    return SetupTrade(
        symbol=symbol,
        interval=interval,
        group="4pt",
        arm=arm,
        breakout_direction=breakout_direction,
        direction=1,
        rr=rr,
        entry_bar=entry_bar,
        entry_time=entry_time,
        entry=100.0,
        atr=10.0,
        exit_reason=exit_reason,
        bars_held=bars_held,
        r_gross=r_net + 0.014,
        r_net=r_net,
    )


def _analysis(
    symbol: str,
    interval: str,
    *,
    trades: tuple[SetupTrade, ...] = (),
    bars: int = 1000,
    episodes: int = 3,
    follow_triggers: int = 3,
    follow_success: int = 1,
    reverse_success: int = 1,
    skipped: int = 0,
) -> SetupFrameAnalysis:
    return SetupFrameAnalysis(
        symbol=symbol,
        interval=interval,
        bars=bars,
        first_time=_START,
        last_time=_START + bars * _STEP,
        episodes=episodes,
        follow_triggers=follow_triggers,
        follow_success=follow_success,
        reverse_success=reverse_success,
        trades=trades,
        skipped=skipped,
    )


def _fixture() -> list[SetupFrameAnalysis]:
    day = 86_400
    return [
        _analysis(
            "AAAUSDT",
            "4h",
            trades=(
                _trade("stage_break", 2.0, r_net=1.986),
                _trade(
                    "stage_break",
                    2.0,
                    r_net=-1.014,
                    exit_reason="stop",
                    entry_time=_START + 40 * day,
                ),
                _trade("stage_break", 3.0, r_net=2.986),
                _trade("stage_fade", 2.0, r_net=-1.014, exit_reason="stop"),
                _trade(
                    "follow_confirm",
                    2.0,
                    r_net=1.986,
                    breakout_direction="down",
                    entry_time=_START + 80 * day,
                ),
                _trade(
                    "reverse_confirm",
                    2.0,
                    r_net=-0.014,
                    exit_reason="timeout",
                    breakout_direction="down",
                ),
            ),
            skipped=2,
        ),
        _analysis(
            "BBBUSDT",
            "4h",
            trades=(
                _trade("stage_break", 2.0, r_net=0.986, entry_time=_START + 90 * day),
                _trade("stage_break", 3.0, r_net=-1.014, exit_reason="stop"),
            ),
            bars=500,
        ),
        _analysis("CCCUSDT", "1d", bars=200),
    ]


def test_aggregate_orders_intervals_and_coverage() -> None:
    summary = aggregate(_fixture())
    assert [item.coverage.interval for item in summary.intervals] == ["1d", "4h"]

    one_day = summary.intervals[0].coverage
    assert one_day.symbols == 1
    assert one_day.bars_median == 200
    assert one_day.trades == 0

    four_hour = summary.intervals[1].coverage
    assert four_hour.symbols == 2
    assert four_hour.bars_median == 750
    assert four_hour.episodes == 6
    assert four_hour.follow_triggers == 6
    assert four_hour.follow_success == 2
    assert four_hour.reverse_success == 2
    assert four_hour.trades == 8
    assert four_hour.skipped == 2


def test_aggregate_rows_cover_all_arms_with_zero_rows() -> None:
    summary = aggregate(_fixture())
    rows = summary.intervals[1].rows
    assert len(rows) == len(ARM_ORDER) * 2
    by_key = {(row.arm, row.rr): row for row in rows}
    assert set(by_key) == {
        (arm, rr) for arm in ARM_ORDER for rr in (2.0, 3.0)
    }
    empty = by_key[("boundary_break", 2.0)]
    assert empty.n == 0
    assert empty.hit_rate is None
    assert empty.mean_r_net is None
    assert empty.ci_low is None


def test_aggregate_stage_break_row_values() -> None:
    summary = aggregate(_fixture())
    rows = {(row.arm, row.rr): row for row in summary.intervals[1].rows}
    row = rows[("stage_break", 2.0)]
    assert row.n == 3
    assert row.hits == 2
    assert row.stops == 1
    assert row.timeouts == 0
    assert row.hit_rate is not None
    assert np.isclose(row.hit_rate, 2 / 3)
    assert row.mean_r_net is not None
    assert np.isclose(row.mean_r_net, (1.986 - 1.014 + 0.986) / 3)
    assert row.ci_low is not None and row.ci_high is not None
    assert row.ci_low <= row.mean_r_net <= row.ci_high
    assert row.mean_bars is not None
    assert np.isclose(row.mean_bars, 12.0)

    row3 = rows[("stage_break", 3.0)]
    assert row3.n == 2
    assert row3.hits == 1
    assert row3.stops == 1
    assert row3.hit_rate is not None
    assert np.isclose(row3.hit_rate, 0.5)

    fade = rows[("stage_fade", 2.0)]
    assert fade.n == 1
    assert fade.stops == 1
    assert fade.hit_rate == 0.0


def test_aggregate_overall_pools_intervals() -> None:
    summary = aggregate(_fixture())
    by_key = {(row.arm, row.rr): row for row in summary.overall}
    assert len(summary.overall) == len(ARM_ORDER) * 2
    assert by_key[("stage_break", 2.0)].n == 3
    assert by_key[("stage_break", 3.0)].n == 2
    assert by_key[("follow_confirm", 3.0)].n == 0
    assert by_key[("follow_confirm", 3.0)].hit_rate is None


def test_aggregate_direction_split() -> None:
    summary = aggregate(_fixture())
    by_key = {
        (row.arm, row.rr, row.breakout_direction): row
        for row in summary.by_direction
    }
    assert ("stage_break", 2.0, "up") in by_key
    assert ("follow_confirm", 2.0, "down") in by_key
    assert ("follow_confirm", 2.0, "up") not in by_key, "0 样本的方向不输出"
    assert by_key[("follow_confirm", 2.0, "down")].n == 1
    assert by_key[("stage_break", 2.0, "up")].n == 3
    down = by_key[("reverse_confirm", 2.0, "down")]
    assert down.n == 1
    assert down.hit_rate == 0.0
    assert np.isclose(down.mean_r_net or 0.0, -0.014)


def test_aggregate_empty_returns_empty_summary() -> None:
    summary = aggregate([])
    assert summary.intervals == ()
    assert summary.overall == ()
    assert summary.by_direction == ()


def test_render_markdown_contains_sections_and_rows() -> None:
    summary = aggregate(_fixture())
    markdown = render_markdown(
        summary, generated_at=datetime(2026, 12, 28, tzinfo=UTC)
    )
    for token in (
        "# 收敛区间候选交易模式探索",
        "## 口径",
        "## 数据覆盖",
        "## 全周期合计",
        "## 分突破方向",
        "## 分周期",
        "### 4h",
        "### 1d",
        "stage_break",
        "stage_fade",
        "follow_confirm",
        "reverse_confirm",
        "boundary_break",
        "向上",
        "向下",
    ):
        assert token in markdown, f"报告缺少片段：{token}"
    row = next(
        line
        for line in markdown.splitlines()
        if line.startswith("| stage_break | 2.0 | 3 | 66.7%")
    )
    assert "| 66.7% | 1 | 0 | +0.653 |" in row
    assert "无交易样本。" in markdown


def test_render_markdown_handles_no_trades() -> None:
    summary = aggregate([_analysis("CCCUSDT", "1d")])
    markdown = render_markdown(
        summary, generated_at=datetime(2026, 12, 28, tzinfo=UTC)
    )
    assert "### 1d" in markdown
    assert "无交易样本。" in markdown


def test_report_payload_is_json_serializable() -> None:
    summary = aggregate(_fixture())
    payload = {
        "generated_at": datetime(2026, 12, 28, tzinfo=UTC).isoformat(),
        "summary": asdict(summary),
    }
    parsed = json.loads(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    assert parsed["summary"]["intervals"][1]["coverage"]["trades"] == 8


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
    assert len(analyses[0].trades) > 0