"""出场对照：同根先止损、成本口径、结构止损上限与部分止盈跟踪。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.exit_variants import (
    DEFAULT_VARIANTS,
    ExitVariant,
    SampleInput,
    StopMode,
    VariantTrade,
    build_sample_input,
    render_markdown,
    run_study,
    simulate,
)
from chart_pattern_recognition.evaluation.samples import (
    SampleOutcome,
    SampleRecord,
)
from chart_pattern_recognition.evaluation.trade_review import ReviewFrame

_ENTRY_TIME = 50 * 3600


def _bars(count: int = 80) -> pd.DataFrame:
    values = np.full(count, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 0.5,
            "low": values - 0.5,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def _frame(bars: pd.DataFrame) -> ReviewFrame:
    count = len(bars)
    return ReviewFrame(
        interval="1h",
        bars=bars,
        pivots=(),
        atr=np.full(count, 2.0, dtype=np.float64),
        ema=np.full(count, 100.0, dtype=np.float64),
    )


def _record(**overrides: object) -> SampleRecord:
    base: dict[str, object] = {
        "sample_id": "S3_RANGE_BREAKOUT:BTCUSDT:1h:180000",
        "hypothesis_id": "S3_RANGE_BREAKOUT",
        "version": "setup-v1",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "direction": 1,
        "trigger_index": 50,
        "trigger_time": _ENTRY_TIME,
        "entry": 115.0,
        "stop": 113.0,
        "target": 119.0,
        "outcome": SampleOutcome.TARGET,
        "exit_index": 53,
        "exit_time": 53 * 3600,
        "exit_price": 119.0,
        "r_net": 1.92,
        "r_gross": 2.0,
        "mfe_atr": 2.25,
        "mae_atr": 0.1,
        "label_atr": 2.0,
        "label_sign": 1,
        "bars_held": 3,
        "regime": "vol_mid/above",
        "extras": {"range_high": 110.0, "range_low": 100.0},
    }
    base.update(overrides)
    return SampleRecord(**base)  # type: ignore[arg-type]


def _sample(bars: pd.DataFrame, **overrides: object) -> SampleInput:
    record = _record(**overrides)
    return SampleInput(
        record=record,
        entry_index=50,
        entry=float(bars["close"].iloc[50]),
        atr=2.0,
        range_high=110.0,
        range_low=100.0,
        frame=_frame(bars),
    )


def _entry_bars() -> pd.DataFrame:
    bars = _bars()
    bars.loc[50, ["open", "high", "low", "close"]] = [114.0, 115.2, 113.8, 115.0]
    for index in range(51, 70):
        bars.loc[index, ["open", "high", "low", "close"]] = [
            115.0,
            115.5,
            114.5,
            115.0,
        ]
    return bars


def test_fixed_baseline_matches_two_atr_minus_cost() -> None:
    bars = _entry_bars()
    bars.loc[53, ["open", "high", "low", "close"]] = [116.0, 119.5, 115.8, 118.5]
    trade = simulate(_sample(bars), ExitVariant("fixed_1_2"), max_bars=10)

    assert trade.traded
    assert trade.exit_reason == "target"
    assert trade.r_gross == pytest.approx(2.0)
    assert trade.r_net == pytest.approx(2.0 - 115.0 * 0.0014 / 2.0)
    assert trade.bars_held == 3


def test_wide_stop_survives_when_narrow_stop_hits() -> None:
    bars = _entry_bars()
    bars.loc[51, ["open", "high", "low", "close"]] = [115.0, 115.5, 112.5, 112.8]
    bars.loc[52, ["open", "high", "low", "close"]] = [112.8, 119.5, 112.5, 118.0]
    sample = _sample(bars)

    narrow = simulate(sample, ExitVariant("fixed_1_2"), max_bars=10)
    wide = simulate(
        sample, ExitVariant("fixed_1p5_2", stop_atr=1.5), max_bars=10
    )

    assert narrow.exit_reason == "stop"
    assert narrow.r_gross == pytest.approx(-1.0)
    assert wide.exit_reason == "target"
    assert wide.r_gross == pytest.approx(2.0)


def test_same_bar_stop_wins_over_target() -> None:
    bars = _entry_bars()
    bars.loc[51, ["open", "high", "low", "close"]] = [115.0, 119.5, 112.5, 118.0]
    trade = simulate(_sample(bars), ExitVariant("fixed_1_2"), max_bars=10)
    assert trade.exit_reason == "stop"
    assert trade.r_gross == pytest.approx(-1.0)


def test_close_invalidation_exits_before_stop() -> None:
    bars = _bars()
    bars.loc[50, ["open", "high", "low", "close"]] = [111.0, 111.9, 110.5, 111.4]
    bars.loc[51, ["open", "high", "low", "close"]] = [111.4, 111.9, 109.5, 109.8]
    bars.loc[52, ["open", "high", "low", "close"]] = [109.8, 110.2, 109.3, 109.9]
    sample = SampleInput(
        record=_record(entry=111.4, stop=109.4, target=115.4),
        entry_index=50,
        entry=111.4,
        atr=2.0,
        range_high=110.0,
        range_low=100.0,
        frame=_frame(bars),
    )

    baseline = simulate(sample, ExitVariant("fixed_1_2"), max_bars=10)
    reentry = simulate(
        sample, ExitVariant("fixed_1_2_reentry", close_invalidation=True), max_bars=10
    )

    assert baseline.exit_reason == "stop"
    assert reentry.exit_reason == "reentry"
    assert reentry.r_net > baseline.r_net


def test_structural_stop_cap_skips_late_entry() -> None:
    bars = _entry_bars()
    sample = _sample(bars)  # entry 115, boundary 110, risk 2.75 ATR
    capped = simulate(
        sample,
        ExitVariant("struct_cap", stop_mode=StopMode.STRUCT, max_risk_atr=1.5),
        max_bars=10,
    )
    uncapped = simulate(
        sample,
        ExitVariant("struct_open", stop_mode=StopMode.STRUCT),
        max_bars=10,
    )

    assert not capped.traded
    assert capped.skip_reason == "risk_above_cap"
    assert uncapped.traded
    assert uncapped.risk_atr == pytest.approx(2.75)


def test_partial_trail_captures_continuation() -> None:
    bars = _entry_bars()
    bars.loc[51, ["open", "high", "low", "close"]] = [115.0, 119.5, 114.8, 119.0]
    bars.loc[52, ["open", "high", "low", "close"]] = [119.0, 123.0, 118.8, 122.5]
    bars.loc[53, ["open", "high", "low", "close"]] = [122.5, 126.0, 122.0, 125.5]
    bars.loc[54, ["open", "high", "low", "close"]] = [125.5, 126.5, 123.0, 124.0]
    trade = simulate(
        _sample(bars),
        ExitVariant(
            "partial_trail",
            partial=0.5,
            trail_atr=1.0,
        ),
        max_bars=10,
    )

    assert trade.tp1_hit
    assert trade.exit_reason in ("trail", "partial_timeout")
    assert trade.r_gross > 2.0


def test_study_summary_and_render_are_stable() -> None:
    bars = _entry_bars()
    bars.loc[53, ["open", "high", "low", "close"]] = [116.0, 119.5, 115.8, 118.5]
    sample = _sample(bars)
    study = run_study((sample,), DEFAULT_VARIANTS[:2], max_bars=10)

    assert len(study.summaries) == 2
    assert study.summaries[0].variant == "fixed_1_2"
    assert study.summaries[0].traded == 1
    assert study.summaries[0].win_rate == 1.0
    assert isinstance(study.trades[0], VariantTrade)

    first = render_markdown(
        study,
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="synthetic",
    )
    second = render_markdown(
        study,
        hypothesis_id="S3_RANGE_BREAKOUT",
        generated_at="2026-10-31 00:00 UTC",
        source="synthetic",
    )
    assert first == second
    assert "## 汇总" in first
    assert "`fixed_1_2`" in first


def test_build_sample_input_uses_entry_close() -> None:
    bars = _entry_bars()
    record = _record()
    sample = build_sample_input(record, _frame(bars))
    assert sample.entry_index == 50
    assert sample.entry == pytest.approx(115.0)
    assert sample.atr == pytest.approx(2.0)
