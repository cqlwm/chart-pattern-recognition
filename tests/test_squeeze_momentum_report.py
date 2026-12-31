"""挤压动量基率扫描（squeeze-momentum-scan-v1）测试。"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.atr import atr_series
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.squeeze_momentum import (
    SqueezeState,
    squeeze_momentum,
)
from chart_pattern_recognition.evaluation.corpus import market_path
from chart_pattern_recognition.evaluation.squeeze_momentum_report import (
    BaselineKey,
    BaselineKind,
    CellSpec,
    CellStatus,
    MomentumQuadrant,
    ScanFamily,
    ScanResult,
    ScanSpec,
    SqueezeRun,
    StateSummary,
    SymbolCellTally,
    SymbolFacts,
    SymbolTallyResult,
    aggregate,
    build_facts,
    build_payload,
    lift_interval,
    main,
    momentum_quadrants,
    release_events,
    render_markdown,
    squeeze_runs,
    tally_facts,
)
from chart_pattern_recognition.research.stats import wilson_interval


def _bars_from_close(
    closes: np.ndarray,
    *,
    start: int = 1_700_000_000,
    step: int = 3600,
) -> pd.DataFrame:
    close = np.asarray(closes, dtype=np.float64)
    time = start + np.arange(close.size, dtype=np.int64) * step
    return pd.DataFrame(
        {
            "time": time,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.ones(close.size, dtype=np.float64),
        }
    )


def _random_walk_bars(length: int, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    returns = rng.normal(0.0, 0.01, size=length)
    close = 100.0 * np.exp(np.cumsum(returns))
    spread = np.abs(rng.normal(0.0, 0.005, size=length)) * close + 0.05
    high = close + spread
    low = close - spread
    time = 1_700_000_000 + np.arange(length, dtype=np.int64) * 4 * 3600
    return pd.DataFrame(
        {
            "time": time,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.ones(length, dtype=np.float64),
        }
    )


def _synthetic_facts() -> SymbolFacts:
    """10 根手工样本：2025 年 6 根 + 2026 年 4 根，含一次完整挤压释放。"""
    time = np.array(
        [1735689600 + i * 3600 for i in range(6)]
        + [1767225600 + i * 3600 for i in range(4)],
        dtype=np.int64,
    )
    close = np.array([10, 10, 10, 11, 12, 11, 10, 9, 9.5, 10], dtype=np.float64)
    atr = np.array([1, 1, 1, 1, 1, 1.0, 1.5, 1.2, 1.0, 1.0], dtype=np.float64)
    momentum = np.array(
        [np.nan, np.nan, 1.0, 2.0, 1.5, 0.5, -0.5, -1.0, -0.5, 0.5],
        dtype=np.float64,
    )
    state = np.array([0, 0, 1, 1, 1, -1, -1, -1, -1, -1], dtype=np.int8)
    return SymbolFacts(
        symbol="TESTUSDT",
        time=time,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=momentum_quadrants(momentum),
    )


def _test_spec(**overrides: object) -> ScanSpec:
    base = ScanSpec(windows=(1, 2), min_samples=3, min_breadth_n=1, long_squeeze_bars=3)
    return replace(base, **overrides) if overrides else base


def _find_cell(
    tally: SymbolTallyResult,
    family: ScanFamily,
    condition: str,
    outcome: str,
    window_bars: int,
) -> SymbolCellTally | None:
    for cell_spec, counts in tally.cells.items():
        if (
            cell_spec.family == family
            and cell_spec.condition == condition
            and cell_spec.outcome == outcome
            and cell_spec.window_bars == window_bars
        ):
            return counts
    return None


# ---------------------------------------------------------------------------
# 规则原语
# ---------------------------------------------------------------------------


def test_momentum_quadrants_match_pine_rules() -> None:
    values = np.array(
        [np.nan, 0.0, 1.0, 2.0, 1.5, 0.0, -1.0, -0.5, 0.5],
        dtype=np.float64,
    )
    quadrants = momentum_quadrants(values)
    assert quadrants.dtype == np.int8
    assert quadrants.tolist() == [
        int(MomentumQuadrant.INVALID),
        int(MomentumQuadrant.DOWN_RECOVER),  # 0.0：<=0 且不低于 prev(0) → 暗红
        int(MomentumQuadrant.UP_RISE),
        int(MomentumQuadrant.UP_RISE),
        int(MomentumQuadrant.UP_FALL),  # 1.5 < 2.0 → 深绿
        int(MomentumQuadrant.DOWN_FALL),  # 0.0 < 1.5 → 红
        int(MomentumQuadrant.DOWN_FALL),
        int(MomentumQuadrant.DOWN_RECOVER),  # -0.5 >= -1.0 → 暗红
        int(MomentumQuadrant.UP_RISE),  # 0.5 > -0.5 且 >0 → 亮绿
    ]


def test_momentum_quadrants_rejects_non_vector() -> None:
    with pytest.raises(ValueError):
        momentum_quadrants(np.zeros((2, 2), dtype=np.float64))


def test_squeeze_runs_and_release_events() -> None:
    state = np.array([0, 1, 1, 1, -1, 0, 1, 1, 0, -1, 1], dtype=np.int8)
    runs = squeeze_runs(state)
    assert runs == (
        SqueezeRun(start=1, end=3, released=True),
        SqueezeRun(start=6, end=7, released=False),  # 后面是 NONE，不算释放
        SqueezeRun(start=10, end=10, released=False),  # 样本末仍在挤压
    )
    assert runs[0].duration == 3
    events = release_events(state)
    assert len(events) == 1
    assert (events[0].index, events[0].duration) == (4, 3)


def test_squeeze_runs_rejects_non_vector() -> None:
    with pytest.raises(ValueError):
        squeeze_runs(np.zeros((3, 1), dtype=np.int8))


def test_lift_interval_matches_wald_formula() -> None:
    interval = lift_interval(45, 60, 80, 200)
    assert interval is not None
    low, high = interval
    p1 = 45 / 60
    p0 = 80 / 200
    half = 1.96 * math.sqrt(p1 * (1 - p1) / 60 + p0 * (1 - p0) / 200)
    assert low == pytest.approx(p1 - p0 - half)
    assert high == pytest.approx(p1 - p0 + half)
    assert lift_interval(0, 0, 1, 2) is None
    assert lift_interval(1, 2, 0, 0) is None
    # 方差为 0 时退化为点
    assert lift_interval(0, 10, 0, 10) == (0.0, 0.0)


def test_spec_fingerprint_tracks_parameters() -> None:
    base = ScanSpec()
    assert base.fingerprint() == ScanSpec().fingerprint()
    assert len(base.fingerprint()) == 16
    assert base.bb_multiple == 1.5, "默认 BB 倍数必须对齐原 Pine 实际口径"
    assert base.fingerprint() != replace(base, bb_multiple=2.0).fingerprint()
    assert base.fingerprint() != replace(base, windows=(3, 5)).fingerprint()


# ---------------------------------------------------------------------------
# facts 构建与因果性
# ---------------------------------------------------------------------------


def test_build_facts_aligns_with_indicator_and_atr() -> None:
    bars = _random_walk_bars(300)
    facts = build_facts("BTCUSDT", bars, ScanSpec())
    expected = squeeze_momentum(
        bars["high"].to_numpy(),
        bars["low"].to_numpy(),
        bars["close"].to_numpy(),
        bb_length=20,
        bb_mult=1.5,
        kc_length=20,
        kc_mult=1.5,
        use_true_range=True,
    )
    np.testing.assert_allclose(facts.momentum, expected.momentum, equal_nan=True)
    np.testing.assert_array_equal(facts.state, expected.state)
    np.testing.assert_array_equal(facts.quadrant, momentum_quadrants(expected.momentum))
    np.testing.assert_allclose(
        facts.atr,
        atr_series(bars["high"], bars["low"], bars["close"], period=14),
        equal_nan=True,
    )
    finite = np.flatnonzero(np.isfinite(facts.momentum))
    assert int(finite[0]) == 38  # 2 * kc_length - 2


def test_build_facts_requires_columns() -> None:
    bars = _bars_from_close(np.linspace(1.0, 2.0, 5)).drop(columns=["high"])
    with pytest.raises(ValueError):
        build_facts("X", bars, ScanSpec())
    with pytest.raises(ValueError):
        build_facts("X", _bars_from_close(np.array([], dtype=np.float64)), ScanSpec())


def test_release_events_are_causal_under_future_mutation() -> None:
    bars = _random_walk_bars(600, seed=11)
    spec = ScanSpec()
    facts_a = build_facts("BTCUSDT", bars, spec)
    events_a = release_events(facts_a.state)
    assert events_a, "随机样本应至少出现一次 ON→OFF 释放"
    cut = int(events_a[len(events_a) // 2].index)

    mutated = bars.copy()
    future = mutated.index > cut
    for column in ("open", "high", "low", "close"):
        mutated.loc[future, column] = mutated.loc[future, column] * 3.0
    facts_b = build_facts("BTCUSDT", mutated, spec)

    np.testing.assert_allclose(
        facts_a.momentum[: cut + 1], facts_b.momentum[: cut + 1], equal_nan=True
    )
    np.testing.assert_array_equal(facts_a.state[: cut + 1], facts_b.state[: cut + 1])
    np.testing.assert_allclose(
        facts_a.atr[: cut + 1], facts_b.atr[: cut + 1], equal_nan=True
    )
    np.testing.assert_array_equal(
        facts_a.quadrant[: cut + 1], facts_b.quadrant[: cut + 1]
    )
    events_b_before = [e for e in release_events(facts_b.state) if e.index <= cut]
    events_a_before = [e for e in events_a if e.index <= cut]
    assert events_b_before == events_a_before


# ---------------------------------------------------------------------------
# 计数：手工样本逐格核对
# ---------------------------------------------------------------------------


def test_tally_facts_matches_hand_computed_counts() -> None:
    facts = _synthetic_facts()
    tally = tally_facts(facts, _test_spec())

    assert tally.bar_count == 10
    assert tally.momentum_start == 2
    assert tally.momentum_bars == 7, "最后一根未收盘 K 线不计入动量有效根数"
    assert tally.state_counts == {
        SqueezeState.ON: 3,
        SqueezeState.NONE: 0,
        SqueezeState.OFF: 4,
    }
    assert tally.runs == (SqueezeRun(start=2, end=4, released=True),)

    # 基线的 k=1 手工结果（已排除未收盘的最后一根）：上涨 3/6、下跌 3/6、ATR 上升 1/6
    up = tally.baselines[BaselineKey(BaselineKind.UP, 1)]
    down = tally.baselines[BaselineKey(BaselineKind.DOWN, 1)]
    atr_up = tally.baselines[BaselineKey(BaselineKind.ATR_UP, 1)]
    assert (up.n, up.successes) == (6, 3)
    assert (down.n, down.successes) == (6, 3)
    assert (atr_up.n, atr_up.successes) == (6, 1)
    assert up.by_year[2025] == (4, 2)  # k=1 窗口 i=2..7 中 2025 有 4 根、命中 2
    assert up.by_year[2026] == (2, 1)

    expansion = _find_cell(tally, ScanFamily.EXPANSION, "挤压释放", "ATR14上升", 1)
    assert expansion is not None and (expansion.n, expansion.successes) == (1, 1)
    long_expansion = _find_cell(
        tally, ScanFamily.EXPANSION, "挤压释放·持续≥3根", "ATR14上升", 2
    )
    assert long_expansion is not None and (
        long_expansion.n,
        long_expansion.successes,
    ) == (
        1,
        1,
    )
    # 窗 2 的普通释放格与长挤压格同源（1/1），但两者是独立的格
    expansion_k2 = _find_cell(tally, ScanFamily.EXPANSION, "挤压释放", "ATR14上升", 2)
    assert expansion_k2 is not None and (expansion_k2.n, expansion_k2.successes) == (
        1,
        1,
    )
    # 释放方向：动量 0.5 > 0 → 上涨，close[6]=10 < 11 → 失败
    direction = _find_cell(
        tally, ScanFamily.RELEASE_DIRECTION, "挤压释放·动量为正", "上涨", 1
    )
    assert direction is not None and (direction.n, direction.successes) == (1, 0)

    # 四态（k=1，i=2..7，已排除最后一根）
    assert _counts(
        _find_cell(tally, ScanFamily.QUADRANT, "动量四态·亮绿", "上涨", 1)
    ) == (2, 2)
    assert _counts(
        _find_cell(tally, ScanFamily.QUADRANT, "动量四态·深绿", "上涨", 1)
    ) == (2, 0)
    assert _counts(
        _find_cell(tally, ScanFamily.QUADRANT, "动量四态·红", "下跌", 1)
    ) == (2, 1)
    assert _find_cell(tally, ScanFamily.QUADRANT, "动量四态·暗红", "下跌", 1) is None

    # 翻色与过零
    assert _counts(
        _find_cell(tally, ScanFamily.FLIP, "动量转弱·亮绿→深绿", "下跌", 1)
    ) == (1, 1)
    assert _counts(
        _find_cell(tally, ScanFamily.ZERO_CROSS, "动量下穿零轴", "下跌", 1)
    ) == (1, 1)


def test_tally_facts_respects_long_squeeze_threshold() -> None:
    tally = tally_facts(_synthetic_facts(), _test_spec(long_squeeze_bars=4))
    assert (
        _find_cell(tally, ScanFamily.EXPANSION, "挤压释放·持续≥4根", "ATR14上升", 1)
        is None
    )
    # 普通释放格不受影响
    assert _counts(
        _find_cell(tally, ScanFamily.EXPANSION, "挤压释放", "ATR14上升", 1)
    ) == (1, 1)


def test_tally_facts_ignores_unclosed_last_bar() -> None:
    facts = _synthetic_facts()
    last = facts.close.size - 1
    mutated = replace(
        facts,
        close=np.where(np.arange(facts.close.size) == last, 999.0, facts.close),
        atr=np.where(np.arange(facts.atr.size) == last, 999.0, facts.atr),
        state=np.where(
            np.arange(facts.state.size) == last, int(SqueezeState.ON), facts.state
        ),
    )

    base = tally_facts(facts, _test_spec())
    changed = tally_facts(mutated, _test_spec())

    assert changed.cells == base.cells, "最后一根未收盘 K 线不得改变事件格统计"
    assert changed.baselines == base.baselines, "最后一根未收盘 K 线不得改变基线统计"
    assert changed.state_counts == base.state_counts
    assert changed.runs == base.runs
    assert changed.momentum_bars == base.momentum_bars


def test_tally_facts_excludes_event_whose_window_touches_last_bar() -> None:
    n = 40
    times = (1_700_000_000 + np.arange(n, dtype=np.int64) * 4 * 3600).astype(np.int64)
    close = np.full(n, 100.0, dtype=np.float64)
    atr = np.full(n, 10.0, dtype=np.float64)
    atr[39] = 20.0  # 仅最后一根结果更高；旧实现会把它读入结果窗
    momentum = np.full(n, np.nan, dtype=np.float64)
    momentum[10:] = 1.0
    state = np.full(n, int(SqueezeState.OFF), dtype=np.int8)
    state[26:34] = int(SqueezeState.ON)  # 持续 8 根，释放根 34
    state[34] = int(SqueezeState.OFF)
    facts = SymbolFacts(
        symbol="TESTUSDT",
        time=times,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=momentum_quadrants(momentum),
    )

    tally = tally_facts(
        facts, _test_spec(windows=(5,), long_squeeze_bars=8)
    )

    assert (
        _find_cell(
            tally,
            ScanFamily.EXPANSION,
            "挤压释放·持续≥8根",
            "ATR14上升",
            5,
        )
        is None
    ), "结果窗终点落在最后一根未收盘 K 线的释放事件必须剔除"


def test_tally_facts_state_runs_exclude_pre_momentum_squeeze() -> None:
    facts = _synthetic_facts()
    state = facts.state.copy()
    state[0] = int(SqueezeState.ON)
    state[1] = int(SqueezeState.OFF)  # 0..0 段在动量有效起点 2 之前已释放

    tally = tally_facts(replace(facts, state=state), _test_spec())

    assert tally.runs == (SqueezeRun(start=2, end=4, released=True),), (
        "状态画像不得计入动量 warmup 期间的挤压段"
    )


def test_tally_facts_on_short_series_is_empty() -> None:
    bars = _bars_from_close(np.linspace(10.0, 11.0, 12))
    facts = build_facts("SHORT", bars, ScanSpec())
    tally = tally_facts(facts, ScanSpec())
    assert tally.momentum_start is None
    assert tally.momentum_bars == 0
    assert tally.cells == {}
    assert tally.baselines == {}
    assert tally.state_counts == {}
    assert tally.runs == ()


def _counts(cell: SymbolCellTally | None) -> tuple[int, int]:
    assert cell is not None
    return (cell.n, cell.successes)


# ---------------------------------------------------------------------------
# 聚合：rate / Wilson / lift / 广度 / 分段 / 雷达 / INSUFFICIENT
# ---------------------------------------------------------------------------


def _tally(
    symbol: str,
    *,
    cell: SymbolCellTally,
    baseline: SymbolCellTally,
    cell_spec: CellSpec,
    baseline_key: BaselineKey,
) -> SymbolTallyResult:
    return SymbolTallyResult(
        symbol=symbol,
        bar_count=100,
        momentum_start=10,
        momentum_bars=90,
        first_time=1735689600,
        last_time=1767225600,
        state_counts={SqueezeState.ON: 0, SqueezeState.NONE: 0, SqueezeState.OFF: 90},
        runs=(),
        cells={cell_spec: cell},
        baselines={baseline_key: baseline},
    )


def _year_counts(*pairs: tuple[int, int, int]) -> dict[int, tuple[int, int]]:
    return {year: (n, successes) for year, n, successes in pairs}


def _split_tallies() -> tuple[ScanSpec, CellSpec, list[SymbolTallyResult]]:
    spec = replace(ScanSpec(), windows=(5,), min_samples=30, min_breadth_n=10)
    cell_spec = CellSpec(
        family=ScanFamily.EXPANSION,
        condition="挤压释放",
        outcome="ATR14上升",
        window_bars=5,
        baseline=BaselineKey(BaselineKind.ATR_UP, 5),
    )
    baseline_key = BaselineKey(BaselineKind.ATR_UP, 5)
    a = _tally(
        "AAAUSDT",
        cell=SymbolCellTally(n=30, successes=24, by_year=_year_counts((2025, 30, 24))),
        baseline=SymbolCellTally(
            n=100, successes=40, by_year=_year_counts((2025, 100, 40))
        ),
        cell_spec=cell_spec,
        baseline_key=baseline_key,
    )
    b = _tally(
        "BBBUSDT",
        cell=SymbolCellTally(n=30, successes=21, by_year=_year_counts((2026, 30, 21))),
        baseline=SymbolCellTally(
            n=100, successes=40, by_year=_year_counts((2026, 100, 40))
        ),
        cell_spec=cell_spec,
        baseline_key=baseline_key,
    )
    return spec, cell_spec, [a, b]


def test_aggregate_computes_rate_ci_lift_breadth_and_split() -> None:
    spec, _, tallies = _split_tallies()
    result = aggregate(Market.SPOT, "4h", spec, tallies)
    assert len(result.cells) == 1
    cell = result.cells[0]
    assert (cell.n, cell.successes) == (60, 45)
    assert cell.status is CellStatus.OK
    assert cell.rate == pytest.approx(0.75)
    wilson = wilson_interval(45, 60)
    assert wilson is not None
    assert (cell.wilson_low, cell.wilson_high) == pytest.approx(wilson)
    assert (cell.baseline_n, cell.baseline_successes) == (200, 80)
    assert cell.baseline_rate == pytest.approx(0.40)
    assert cell.lift == pytest.approx(0.35)
    interval = lift_interval(45, 60, 80, 200)
    assert interval is not None
    assert (cell.lift_ci_low, cell.lift_ci_high) == pytest.approx(interval)
    assert (cell.positive_symbols, cell.eligible_symbols) == (2, 2)
    assert cell.breadth == pytest.approx(1.0)
    assert cell.symbols == 2
    assert cell.discovery_lift == pytest.approx(0.80 - 0.40)
    assert cell.holdout_lift == pytest.approx(0.70 - 0.40)
    assert result.radar == (cell,)
    assert result.insufficient_cells == 0

    # 状态汇总：90+90 根有效 bar，全是 OFF
    assert result.state.valid_bars == 180
    assert result.state.off_bars == 180
    assert result.state.on_bars == 0
    assert result.state.mean_duration is None
    assert len(result.symbols) == 2
    assert result.symbols[0].symbol == "AAAUSDT"


def test_aggregate_insufficient_cell_hides_probabilities() -> None:
    spec, _cell_spec, tallies = _split_tallies()
    spec = replace(spec, min_samples=100)
    result = aggregate(Market.SPOT, "4h", spec, tallies)
    cell = result.cells[0]
    assert cell.status is CellStatus.INSUFFICIENT
    assert (cell.n, cell.successes) == (60, 45)
    assert (cell.baseline_n, cell.baseline_successes) == (200, 80)
    for field in (
        "rate",
        "wilson_low",
        "wilson_high",
        "baseline_rate",
        "lift",
        "lift_ci_low",
        "lift_ci_high",
        "breadth",
        "discovery_lift",
        "holdout_lift",
    ):
        assert getattr(cell, field) is None, field
    assert cell.positive_symbols == 0
    assert cell.eligible_symbols == 0
    assert result.radar == ()
    assert result.insufficient_cells == 1


def test_aggregate_breadth_handles_small_symbols_and_negative_lift() -> None:
    spec, cell_spec, tallies = _split_tallies()
    # 把 BBBUSDT 的样本数降到 min_breadth_n 以下：可测品种只剩 AAAUSDT
    tiny = SymbolCellTally(n=5, successes=0, by_year=_year_counts((2026, 5, 0)))
    small_baseline = SymbolCellTally(
        n=10, successes=5, by_year=_year_counts((2026, 10, 5))
    )
    tallies[1] = replace(
        tallies[1],
        cells={cell_spec: tiny},
        baselines={BaselineKey(BaselineKind.ATR_UP, 5): small_baseline},
    )
    spec = replace(spec, min_samples=30, min_breadth_n=10)
    result = aggregate(Market.SPOT, "4h", spec, tallies)
    cell = result.cells[0]
    assert (cell.n, cell.successes) == (35, 24)
    assert (cell.positive_symbols, cell.eligible_symbols) == (1, 1)
    assert cell.breadth == pytest.approx(1.0)
    assert cell.holdout_lift == pytest.approx(0.0 - 0.5)
    # 60 个样本的 lift CI 仍为正，但 holdout 为负 → 不进雷达
    assert cell.lift_ci_low is not None and cell.lift_ci_low > 0
    assert result.radar == ()


def test_aggregate_handles_missing_baseline_and_empty_tallies() -> None:
    spec, _cell_spec, tallies = _split_tallies()
    tallies[0] = replace(tallies[0], baselines={})
    result = aggregate(Market.SPOT, "4h", spec, tallies)
    cell = result.cells[0]
    assert cell.status is CellStatus.OK
    assert cell.baseline_n == 100
    assert cell.baseline_rate == pytest.approx(0.40)

    spec0 = ScanSpec()
    empty_tally = SymbolTallyResult(
        symbol="NONE",
        bar_count=5,
        momentum_start=None,
        momentum_bars=0,
        first_time=1,
        last_time=2,
        state_counts={},
        runs=(),
        cells={},
        baselines={},
    )
    empty = aggregate(Market.SPOT, "4h", spec0, [empty_tally])
    assert empty.cells == ()
    assert empty.radar == ()
    assert empty.state.valid_bars == 0
    assert empty.symbols[0].symbol == "NONE"
    markdown = render_markdown(empty, generated_at="2026-12-30T00:00:00Z")
    assert "无" in markdown
    payload = build_payload(empty, generated_at="2026-12-30T00:00:00Z")
    assert payload["cells"] == []
    assert payload["insufficient_cells"] == 0


def test_aggregate_radar_sorted_by_lift_ci_low() -> None:
    spec = replace(ScanSpec(), windows=(5,), min_samples=30, min_breadth_n=10)
    baseline_key = BaselineKey(BaselineKind.UP, 5)

    def make_tally(
        symbol: str, *, condition: str, n: int, successes: int
    ) -> SymbolTallyResult:
        cell_spec = CellSpec(
            family=ScanFamily.QUADRANT,
            condition=condition,
            outcome="上涨",
            window_bars=5,
            baseline=baseline_key,
        )
        return _tally(
            symbol,
            cell=SymbolCellTally(
                n=n,
                successes=successes,
                by_year=_year_counts(
                    (2025, n // 2, successes // 2),
                    (2026, n - n // 2, successes - successes // 2),
                ),
            ),
            baseline=SymbolCellTally(
                n=400,
                successes=120,
                by_year=_year_counts((2025, 200, 60), (2026, 200, 60)),
            ),
            cell_spec=cell_spec,
            baseline_key=baseline_key,
        )

    weak = make_tally(
        "AAAUSDT", condition="动量四态·亮绿", n=40, successes=20
    )  # lift 0.2
    strong = make_tally(
        "BBBUSDT", condition="动量四态·深绿", n=40, successes=30
    )  # lift 0.45
    result = aggregate(Market.SPOT, "4h", spec, [weak, strong])
    assert len(result.cells) == 2
    assert len(result.radar) == 2
    assert result.radar[0].lift_ci_low is not None
    assert result.radar[1].lift_ci_low is not None
    assert result.radar[0].lift_ci_low > result.radar[1].lift_ci_low


# ---------------------------------------------------------------------------
# 渲染与 CLI
# ---------------------------------------------------------------------------


def _result_for_render() -> ScanResult:
    spec, _, tallies = _split_tallies()
    tally = tallies[0]
    tally = replace(
        tally,
        runs=(
            SqueezeRun(start=1, end=3, released=True),
            SqueezeRun(start=5, end=12, released=True),
            SqueezeRun(start=20, end=21, released=False),
        ),
        state_counts={SqueezeState.ON: 13, SqueezeState.NONE: 0, SqueezeState.OFF: 77},
    )
    return aggregate(Market.SPOT, "4h", spec, [tally, tallies[1]])


def test_render_markdown_contains_state_radar_and_cells() -> None:
    result = _result_for_render()
    markdown = render_markdown(result, generated_at="2026-12-30T00:00:00Z")
    assert "# 挤压动量基率扫描 · spot 4h" in markdown
    assert "squeeze-momentum-scan-v1" in markdown
    assert result.spec.fingerprint() in markdown
    assert "## 1. 状态画像" in markdown
    assert "挤压释放" in markdown
    assert "ATR14上升" in markdown
    assert "## 2. 雷达候选" in markdown
    assert "## 3. 全部可测格" in markdown
    assert "INSUFFICIENT" in markdown
    assert "不写" in markdown  # 纪律声明
    # 状态画像数字：3 段、已释放 2 段、最长 8 根
    assert "已释放" in markdown
    assert "AAAUSDT" in markdown


def test_build_payload_is_json_serialisable() -> None:
    result = _result_for_render()
    payload = build_payload(result, generated_at="2026-12-30T00:00:00Z")
    encoded = json.dumps(payload, ensure_ascii=False)
    decoded: dict[str, Any] = json.loads(encoded)
    assert decoded["version"] == "squeeze-momentum-scan-v1"
    assert decoded["market"] == "spot"
    assert decoded["interval"] == "4h"
    assert decoded["spec"]["fingerprint"] == result.spec.fingerprint()
    assert decoded["spec"]["bb_multiple"] == 1.5
    assert len(decoded["cells"]) == 1
    assert decoded["cells"][0]["family"] == "squeeze_expansion"
    assert decoded["cells"][0]["status"] == "OK"
    assert decoded["radar"] and "挤压释放" in decoded["radar"][0]
    assert decoded["state"]["squeeze_runs"] == 3
    assert decoded["symbols"][0]["symbol"] == "AAAUSDT"


def test_main_writes_study_report_files(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    bars = _random_walk_bars(400, seed=5)
    path = market_path("BTCUSDT", "4h", Market.SPOT, data_dir=data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(path, index=False)

    output_dir = tmp_path / "out"
    code = main(
        [
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(output_dir),
            "--market",
            "spot",
            "--intervals",
            "4h",
            "--symbols",
            "BTCUSDT,MISSINGUSDT,坏符号",
        ]
    )
    assert code == 0
    md_path = output_dir / "SQUEEZE_MOMENTUM_spot_4h.md"
    json_path = output_dir / "SQUEEZE_MOMENTUM_spot_4h.json"
    assert md_path.exists() and json_path.exists()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["market"] == "spot"
    assert payload["interval"] == "4h"
    assert [row["symbol"] for row in payload["symbols"]] == ["BTCUSDT"]
    assert payload["symbols"][0]["bars"] == 400
    assert "squeeze-momentum-scan-v1" in md_path.read_text(encoding="utf-8")

    # 显式覆写为 2.0 时走单独文件，不覆盖默认（原 Pine 1.5）口径报告
    code = main(
        [
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(output_dir),
            "--market",
            "spot",
            "--intervals",
            "4h",
            "--symbols",
            "BTCUSDT",
            "--bb-multiple",
            "2.0",
        ]
    )
    assert code == 0
    wide_path = output_dir / "SQUEEZE_MOMENTUM_spot_4h_bb2.json"
    assert wide_path.exists()
    wide_payload = json.loads(wide_path.read_text(encoding="utf-8"))
    assert wide_payload["spec"]["bb_multiple"] == 2.0
    assert wide_payload["spec"]["fingerprint"] != payload["spec"]["fingerprint"]


def test_main_skips_interval_without_data(tmp_path: Path) -> None:
    code = main(
        [
            "--data-dir",
            str(tmp_path / "data"),
            "--output-dir",
            str(tmp_path / "out"),
            "--market",
            "spot",
            "--intervals",
            "4h",
            "--symbols",
            "BTCUSDT",
        ]
    )
    assert code == 0
    assert not (tmp_path / "out" / "SQUEEZE_MOMENTUM_spot_4h.md").exists()


def test_scan_family_enum_values_are_stable() -> None:
    assert [family.value for family in ScanFamily] == [
        "squeeze_expansion",
        "squeeze_release_direction",
        "squeeze_quadrant",
        "squeeze_flip",
        "squeeze_zero_cross",
    ]


def test_state_summary_dataclass_defaults() -> None:
    summary = StateSummary(
        valid_bars=0,
        on_bars=0,
        none_bars=0,
        off_bars=0,
        squeeze_runs=0,
        released_runs=0,
        long_release_events=0,
        mean_duration=None,
        median_duration=None,
        p90_duration=None,
        max_duration=None,
    )
    assert summary.long_release_events == 0
