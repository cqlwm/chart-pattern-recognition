"""收敛形态基率：事件提取、统一括号与聚合。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.evaluation.convergence_base_rate import (
    ConvergenceEvent,
    PatternSide,
    load_bars,
    render_markdown,
    scan_symbol,
    simulate,
    spec_hash,
    summarize,
    to_events,
)


def _match(
    kind: PatternKind,
    direction: PatternDirection,
    *,
    status: PatternStatus = PatternStatus.CONFIRMED,
    confirmed_at_index: int | None = 12,
) -> PatternMatch:
    return PatternMatch(
        id=f"{kind.value}-0-10",
        kind=kind,
        direction=direction,
        status=status,
        forming_reason=None,
        score=0.8,
        start_index=0,
        end_index=10,
        confirmed_at_index=confirmed_at_index,
        points=(),
        guides=(),
    )


def _bars(count: int = 80) -> pd.DataFrame:
    values = np.full(count, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def _event(*, direction: int = 1) -> ConvergenceEvent:
    return ConvergenceEvent(
        symbol="BTCUSDT",
        kind=PatternKind.SYMMETRIC_TRIANGLE,
        direction=direction,
        entry_index=10,
        entry=100.0,
        atr=2.0,
        score=0.8,
    )


def test_to_events_keeps_only_confirmed_convergence() -> None:
    close = np.full(80, 100.0)
    patterns = (
        _match(PatternKind.SYMMETRIC_TRIANGLE, PatternDirection.BULLISH),
        _match(PatternKind.RISING_WEDGE, PatternDirection.BEARISH),
        _match(PatternKind.DOUBLE_TOP, PatternDirection.BEARISH),
        _match(
            PatternKind.SYMMETRIC_TRIANGLE,
            PatternDirection.BULLISH,
            status=PatternStatus.FORMING,
            confirmed_at_index=None,
        ),
        _match(PatternKind.FALLING_WEDGE, PatternDirection.NEUTRAL),
    )

    events = to_events("ETHUSDT", patterns, close, np.full(80, 2.0))

    assert len(events) == 2, "只保留已确认的三角/楔形且方向明确"
    assert events[0].kind is PatternKind.SYMMETRIC_TRIANGLE
    assert events[0].direction == 1
    assert events[0].entry_index == 12
    assert events[0].entry == 100.0
    assert events[1].kind is PatternKind.RISING_WEDGE
    assert events[1].direction == -1


def test_simulate_same_bar_stop_wins() -> None:
    bars = _bars()
    bars.loc[11, ["open", "high", "low", "close"]] = [100.0, 103.0, 97.0, 102.0]
    trade = simulate(_event(), bars, PatternSide.BREAKOUT, 2.0)

    assert trade.direction == 1
    assert trade.exit_reason == "stop", "同根触及止损与目标时止损优先"
    assert trade.r_gross == pytest.approx(-1.0)


def test_simulate_target_hits_rr() -> None:
    bars = _bars()
    bars.loc[11, ["open", "high", "low", "close"]] = [100.0, 105.0, 99.5, 104.0]
    trade = simulate(_event(), bars, PatternSide.BREAKOUT, 2.0)

    assert trade.exit_reason == "target"
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.r_net < trade.r_gross, "净收益必须扣除成本"


def test_contra_uses_inverse_direction() -> None:
    bars = _bars()
    bars.loc[11, ["open", "high", "low", "close"]] = [100.0, 101.0, 95.0, 96.0]
    trade = simulate(_event(), bars, PatternSide.CONTRA, 2.0)

    assert trade.direction == -1, "对照应与形态方向相反"


def test_summarize_outputs_all_kind_side_rr() -> None:
    bars = _bars()
    trade = simulate(_event(), bars, PatternSide.BREAKOUT, 2.0)

    summaries = summarize((trade,))

    assert len(summaries) == 12, "3 种形态 × 2 方向 × 2R/3R"
    selected = next(
        item
        for item in summaries
        if item.kind is PatternKind.SYMMETRIC_TRIANGLE
        and item.side is PatternSide.BREAKOUT
        and item.rr == 2.0
    )
    assert selected.filled == 1
    assert selected.mean_r is not None
    assert selected.edge is not None


def test_scan_symbol_flat_bars_has_no_pattern() -> None:
    events = scan_symbol("BTCUSDT", _bars())

    assert events == [], "平坦行情不应产生收敛形态"


def test_render_contains_core_columns() -> None:
    bars = _bars()
    trade = simulate(_event(), bars, PatternSide.BREAKOUT, 2.0)
    summaries = summarize((trade,))
    text = render_markdown(summaries, 1, "2026-12-03 00:00 UTC")

    assert "收敛形态基率" in text
    assert "对照" in text
    assert "超额" in text


def test_load_bars_resamples_1h_to_2h(tmp_path: Path) -> None:
    bars = _bars(20)
    bars.loc[0, ["high", "low", "close"]] = [103.0, 98.0, 102.0]
    bars.loc[1, ["high", "low", "close"]] = [104.0, 97.0, 101.0]
    spot_dir = tmp_path / "klines" / "spot"
    spot_dir.mkdir(parents=True)
    bars.to_parquet(spot_dir / "BTCUSDT_1h.parquet", index=False)

    loaded = load_bars(tmp_path, "BTCUSDT", "2h", Market.SPOT)

    assert loaded is not None
    assert len(loaded) == 10
    assert loaded["open"].iloc[0] == bars["open"].iloc[0]
    assert loaded["high"].iloc[0] == 104.0
    assert loaded["low"].iloc[0] == 97.0
    assert loaded["close"].iloc[0] == 101.0


def test_spec_hash_is_stable_hex() -> None:
    fingerprint = spec_hash()

    assert len(fingerprint) == 16
    assert all(ch in "0123456789abcdef" for ch in fingerprint)
    assert fingerprint == spec_hash(), "同一规则必须得到同一指纹"
