"""结构基率扫描：统一括号、同根先止损、聚合与输出。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.evaluation.samples import SampleRecord
from chart_pattern_recognition.evaluation.structure_scan import (
    BracketResult,
    StructureSample,
    evaluate,
    render_markdown,
    summarize,
)
from chart_pattern_recognition.evaluation.trade_review import ReviewFrame


def _record(**overrides: object) -> SampleRecord:
    base: dict[str, object] = {
        "sample_id": "S1_TREND_PULLBACK:BTCUSDT:1h:0",
        "hypothesis_id": "S1_TREND_PULLBACK",
        "version": "setup-v1",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "direction": 1,
        "trigger_index": 10,
        "trigger_time": 0,
        "entry": 100.0,
        "stop": 98.0,
        "target": 104.0,
        "outcome": "target",
        "exit_index": 12,
        "exit_time": 7200,
        "exit_price": 104.0,
        "r_net": 2.0,
        "r_gross": 2.0,
        "mfe_atr": 2.5,
        "mae_atr": 0.5,
        "label_atr": 2.0,
        "label_sign": 1,
        "bars_held": 2,
        "regime": "vol_mid/above",
        "extras": {"atr_at_entry": 2.0},
    }
    base.update(overrides)
    return SampleRecord(**base)  # type: ignore[arg-type]


def _frame(count: int = 30) -> ReviewFrame:
    values = np.full(count, 100.0)
    bars = pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * 3600,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )
    return ReviewFrame(
        interval="1h",
        bars=bars,
        pivots=(),
        atr=np.full(count, 2.0, dtype=np.float64),
        ema=np.full(count, np.nan, dtype=np.float64),
    )


def _sample(
    record: SampleRecord | None = None,
    *,
    atr: float = 2.0,
    entry_index: int = 10,
    frame: ReviewFrame | None = None,
) -> StructureSample:
    return StructureSample(
        hypothesis=(record or _record()).hypothesis_id,
        record=record or _record(),
        frame=frame or _frame(),
        entry_index=entry_index,
        atr=atr,
        original_rr=2.0,
    )


def test_evaluate_target_and_cost() -> None:
    frame = _frame()
    frame.bars.loc[11, ["open", "high", "low", "close"]] = [100, 105, 99.5, 104]
    result = evaluate(_sample(frame=frame), 2.0)

    assert result.exit_reason == "target"
    assert result.r_gross == 2.0
    assert result.r_net < 2.0
    assert result.bars_held == 1


def test_evaluate_same_bar_stop_wins() -> None:
    frame = _frame()
    frame.bars.loc[11, ["open", "high", "low", "close"]] = [100, 105, 97, 104]
    result = evaluate(_sample(frame=frame), 2.0)

    assert result.exit_reason == "stop"
    assert result.r_gross == -1.0


def test_summarize_uses_unique_sample_count() -> None:
    result2 = BracketResult(
        sample_id="a",
        hypothesis="S1",
        symbol="BTCUSDT",
        direction=1,
        entry_time=1,
        rr=2.0,
        exit_reason="target",
        bars_held=1,
        r_gross=2.0,
        r_net=2.0 - 0.1,
        atr_pct=0.02,
        cost_atr=0.1,
    )
    result3 = BracketResult(
        sample_id="a",
        hypothesis="S1",
        symbol="BTCUSDT",
        direction=1,
        entry_time=1,
        rr=3.0,
        exit_reason="target",
        bars_held=2,
        r_gross=3.0,
        r_net=3.0 - 0.1,
        atr_pct=0.02,
        cost_atr=0.1,
    )
    summary = summarize([result2, result3])["S1"]

    assert summary.n == 1
    assert summary.win2 == 1.0
    assert summary.win3 == 1.0
    assert summary.edge2 is not None and summary.edge2 > 0.0
    assert summary.edge3 is not None and summary.edge3 > 0.0


def test_render_contains_ranking_and_notes() -> None:
    summary = summarize([])
    text = render_markdown(summary, generated_at="2026-10-31 00:00 UTC")
    assert "结构基率扫描" in text
    assert "2R 超额" in text
