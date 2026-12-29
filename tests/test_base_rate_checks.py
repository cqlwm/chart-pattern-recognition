"""基率池核验补齐：全 bar 基线同口径、品种广度与分年分段。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

import numpy as np
import pytest

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceDirection,
    ConvergenceLevel,
)
from chart_pattern_recognition.evaluation.base_rate_checks import (
    CHECKS_VERSION,
    CheckCell,
    FrameTally,
    WindowTally,
    checks_to_payload,
    convergence_breakout_checks,
    tally_frame,
)
from chart_pattern_recognition.evaluation.convergence_breakout import (
    BreakoutSample,
    WindowOutcome,
    baseline_summary,
)


def _ts(year: int, month: int = 6, day: int = 1, hour: int = 0) -> int:
    return int(datetime(year, month, day, hour, tzinfo=UTC).timestamp())


def _sample(
    symbol: str,
    *,
    time: int,
    hits: dict[int, bool],
    group: str = "6pt",
    direction: ConvergenceDirection = ConvergenceDirection.DOWN,
    interval: str = "4h",
) -> BreakoutSample:
    windows = tuple(
        WindowOutcome(
            bars=bars,
            ret_pct=0.0,
            signed_ret_pct=0.0,
            unit_multiple=0.0,
            hit=hit,
        )
        for bars, hit in hits.items()
    )
    return BreakoutSample(
        symbol=symbol,
        interval=interval,
        group=group,
        direction=direction,
        breakout_bar=0,
        breakout_time=time,
        entry=1.0,
        width=0.1,
        width_atr=1.0,
        level_at_breakout=ConvergenceLevel.CONFIRMED_6PT,
        upgraded_later=False,
        stage_at_breakout=1,
        stage_at_horizon=1,
        stage_gain_at_horizon=0,
        windows=windows,
        mfe_pct=None,
        mae_pct=None,
        mfe_width=None,
        mae_width=None,
        reach_1x=None,
        bars_to_1x=None,
        false_breakout=None,
        bars_to_false=None,
        reverse_break=None,
    )


def _tally(
    symbol: str,
    *,
    interval: str = "4h",
    bars: int = 5,
    n: int,
    up: int,
    year_n: dict[int, int],
    year_up: dict[int, int],
) -> FrameTally:
    return FrameTally(
        symbol=symbol,
        interval=interval,
        by_bars={
            bars: WindowTally(
                n=n,
                up=up,
                year_n=year_n,
                year_up=year_up,
            )
        },
    )


def test_tally_frame_matches_baseline_summary() -> None:
    rng = np.random.default_rng(7)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, 60)))
    times = _ts(2025, 1, 1) + np.arange(60, dtype=np.int64) * 3600
    tally = tally_frame("A", "4h", close, times)
    base = baseline_summary(close, windows=(1, 3, 5))
    for bars in (1, 3, 5):
        expected_n, _, expected_up_rate = base.windows[bars]
        window = tally.by_bars[bars]
        assert window.n == expected_n
        assert window.up / window.n == pytest.approx(expected_up_rate)


def test_tally_frame_splits_by_utc_year() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    times = np.array(
        [
            _ts(2024, 12, 31, 23),
            _ts(2025, 1, 1, 0),
            _ts(2025, 1, 1, 1),
            _ts(2025, 1, 1, 2),
            _ts(2025, 1, 1, 3),
        ],
        dtype=np.int64,
    )
    tally = tally_frame("A", "4h", close, times, windows=(2,))
    window = tally.by_bars[2]
    assert (window.n, window.up) == (3, 3)
    assert dict(window.year_n) == {2024: 1, 2025: 2}
    assert dict(window.year_up) == {2024: 1, 2025: 2}


def _scenario() -> tuple[tuple[FrameTally, ...], tuple[BreakoutSample, ...]]:
    """三个有基线的品种 + 一个无基线的品种；事件覆盖两年。"""
    tallies = (
        # 总基线：n=210，up=105 → 向下无条件基线 0.5
        _tally("A", n=100, up=50, year_n={2025: 60, 2026: 40}, year_up={2025: 24, 2026: 24}),
        _tally("B", n=100, up=50, year_n={2025: 60, 2026: 40}, year_up={2025: 36, 2026: 24}),
        _tally("C", n=10, up=5, year_n={2025: 5, 2026: 5}, year_up={2025: 2, 2026: 3}),
        # 其它周期的计数不得混入 4h
        _tally("A", interval="1d", n=999, up=0, year_n={2025: 999}, year_up={2025: 0}),
    )
    events: list[BreakoutSample] = []
    # A：12 个事件 9 命中（2025 6/8，2026 3/4）→ 品种命中率 0.75 > 自身基线 0.5
    for index in range(12):
        in_2025 = index < 8
        hit = index < 6 if in_2025 else index - 8 < 3
        events.append(
            _sample(
                "A",
                time=_ts(2025 if in_2025 else 2026, 3, 1 + index),
                hits={5: hit},
            )
        )
    # B：10 个事件 5 命中（2025 3/6，2026 2/4）→ 命中率 0.5，不高于自身基线
    for index in range(10):
        in_2025 = index < 6
        hit = index < 3 if in_2025 else index - 6 < 2
        events.append(
            _sample(
                "B",
                time=_ts(2025 if in_2025 else 2026, 3, 1 + index),
                hits={5: hit},
            )
        )
    # C：9 个事件 3 命中 → 样本量 < 10，不参与广度判定，但计入格内品种数
    for index in range(9):
        in_2025 = index < 5
        hit = index < 2 if in_2025 else index - 5 < 1
        events.append(
            _sample(
                "C",
                time=_ts(2025 if in_2025 else 2026, 3, 1 + index),
                hits={5: hit},
            )
        )
    # D：10 个事件全命中，但没有任何基线可算 → 不进正品种
    for index in range(10):
        events.append(
            _sample("D", time=_ts(2026, 4, 1 + index), hits={5: True})
        )
    # 干扰项：周期/分组/方向/窗口不同的样本不得混入
    events.append(_sample("A", interval="1d", time=_ts(2025, 3, 1), hits={5: True}))
    events.append(_sample("A", group="4pt", time=_ts(2025, 3, 1), hits={5: True}))
    events.append(
        _sample(
            "A",
            direction=ConvergenceDirection.UP,
            time=_ts(2025, 3, 1),
            hits={5: True},
        )
    )
    events.append(_sample("A", time=_ts(2025, 3, 1), hits={10: True}))
    return tallies, tuple(events)


def _target_cell(cells: Sequence[CheckCell]) -> CheckCell:
    matches = [
        cell
        for cell in cells
        if (cell.group, cell.direction, cell.bars) == ("6pt", "down", 5)
    ]
    assert len(matches) == 1
    return matches[0]


def test_checks_compute_lift_breadth_and_year_split() -> None:
    tallies, events = _scenario()
    cells = convergence_breakout_checks(
        tallies, events, interval="4h", breadth_min_n=10, year_min_n=10
    )
    cell = _target_cell(cells)
    assert (cell.group, cell.direction, cell.bars) == ("6pt", "down", 5)
    assert (cell.n, cell.baseline_n) == (41, 210)
    assert cell.hit_rate == pytest.approx(27 / 41)
    assert cell.baseline_rate == pytest.approx(0.5)
    assert cell.lift == pytest.approx(27 / 41 - 0.5)
    assert (cell.positive_symbols, cell.eligible_symbols, cell.symbols) == (1, 2, 4)
    assert cell.breadth == pytest.approx(0.25)
    # 留一品种 lift 下限 = 剔除 D（无基线、10 个事件全命中）后的 lift：17/31 − 0.5
    assert cell.leave_one_out_lift == pytest.approx(17 / 31 - 0.5)
    assert (cell.discovery_n, cell.holdout_n) == (19, 22)
    discovery_base = 1.0 - 62 / 125
    holdout_base = 1.0 - 51 / 85
    assert cell.discovery_lift == pytest.approx(11 / 19 - discovery_base)
    assert cell.holdout_lift == pytest.approx(16 / 22 - holdout_base)


def test_checks_mark_year_split_missing_below_year_min() -> None:
    tallies, events = _scenario()
    cells = convergence_breakout_checks(
        tallies, events, interval="4h", breadth_min_n=10, year_min_n=20
    )
    cell = _target_cell(cells)
    assert cell.discovery_lift is None, "2025 只有 19 个事件 < 20"
    assert cell.holdout_lift == pytest.approx(16 / 22 - (1.0 - 51 / 85))


def test_checks_breadth_is_none_when_no_symbol_reaches_min_n() -> None:
    tallies, events = _scenario()
    cells = convergence_breakout_checks(
        tallies, events, interval="4h", breadth_min_n=20, year_min_n=10
    )
    cell = _target_cell(cells)
    assert cell.eligible_symbols == 0
    assert cell.positive_symbols == 0
    assert cell.breadth is None, "没有品种达到最小样本量时广度不可测，不能报 0"


def test_leave_one_out_lift_removes_symbol_bars_from_baseline() -> None:
    """留一折必须同时扣该品种的 bar：基线差异越大，留一下限越由它决定。"""
    tallies = (
        _tally("A", n=100, up=90, year_n={2025: 100}, year_up={2025: 90}),
        _tally("B", n=100, up=10, year_n={2025: 100}, year_up={2025: 10}),
    )
    events = (
        _sample("A", direction=ConvergenceDirection.UP, time=_ts(2025, 3, 1), hits={5: True}),
        _sample("B", direction=ConvergenceDirection.UP, time=_ts(2025, 3, 2), hits={5: True}),
    )
    cells = convergence_breakout_checks(
        tallies, events, interval="4h", breadth_min_n=10, year_min_n=10
    )
    cell = next(
        item
        for item in cells
        if (item.group, item.direction, item.bars) == ("6pt", "up", 5)
    )
    # 剔 A 后剩 B 的 1 个命中，基线 B 的 up 率 0.1 → lift 0.9
    # 剔 B 后剩 A 的 1 个命中，基线 A 的 up 率 0.9 → lift 0.1
    assert cell.leave_one_out_lift == pytest.approx(0.1), "必须扣掉被剔品种自己的 bar 基线"


def test_leave_one_out_lift_is_none_when_only_one_symbol_has_events() -> None:
    tallies = (
        _tally("A", n=10, up=5, year_n={2025: 10}, year_up={2025: 5}),
        _tally("B", n=10, up=5, year_n={2025: 10}, year_up={2025: 5}),
    )
    events = tuple(
        _sample("A", time=_ts(2025, 3, 1 + index), hits={5: hit})
        for index, hit in enumerate((True, False))
    )
    cells = convergence_breakout_checks(
        tallies, events, interval="4h", breadth_min_n=10, year_min_n=10
    )
    cell = _target_cell(cells)
    assert cell.n == 2
    assert cell.leave_one_out_lift is None, "剔除唯一品种后没有样本，留一 lift 不可测"


def test_checks_return_empty_without_matching_events() -> None:
    tallies, events = _scenario()
    assert convergence_breakout_checks(tallies, events, interval="1h") == ()


def test_checks_payload_has_expected_shape() -> None:
    tallies, events = _scenario()
    cells = convergence_breakout_checks(tallies, events, interval="4h")
    target = _target_cell(cells)
    payload = checks_to_payload(
        (target,),
        market="usdm",
        generated_at="2026-12-30T00:00:00+00:00",
    )
    assert payload["version"] == CHECKS_VERSION
    assert payload["market"] == "usdm"
    rows = cast(list[object], payload["cells"])
    assert len(rows) == 1
    row = cast(dict[str, object], rows[0])
    for key in (
        "interval",
        "group",
        "direction",
        "bars",
        "n",
        "hit_rate",
        "baseline_n",
        "baseline_rate",
        "lift",
        "breadth",
        "leave_one_out_lift",
        "positive_symbols",
        "eligible_symbols",
        "symbols",
        "discovery_lift",
        "discovery_n",
        "holdout_lift",
        "holdout_n",
    ):
        assert key in row, f"缺少字段 {key}"