from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.research.evidence import load_evidence
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    ExitMode,
    Lifecycle,
    ParamSpec,
    SignalFrame,
)
from chart_pattern_recognition.strategy.registry import get_strategy
from chart_pattern_recognition.strategy.report import (
    record_for,
    run_suite,
    write_strategy_evidence,
)

_SPOT = Instrument(Market.SPOT, "BTCUSDT")


class _StopStrategy:
    """每 10 根开一次多单，1% 止损 / 2% 止盈，用来验证 R 口径。"""

    id = "stop_stub"
    name = "止损桩"
    description = "测试用"
    version = "1.0.0"
    family = "strategy-stop-stub"
    hypothesis_id = "STOP_STUB"
    requires_htf = False
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1h",)
    params: tuple[ParamSpec, ...] = ()
    exit_mode = ExitMode.STATIC

    def signals(
        self,
        frame: pd.DataFrame,
        params: Mapping[str, float],
        *,
        htf: pd.DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        n = len(frame)
        close = frame["close"].to_numpy(dtype=np.float64)
        entries = np.zeros(n, dtype=np.bool_)
        entries[::10] = True
        barriers = Barriers.empty(n)
        stop = barriers.stop.copy()
        target = barriers.target.copy()
        for index in np.flatnonzero(entries):
            stop[index] = close[index] * 0.99
            target[index] = close[index] * 1.02
        return SignalFrame(
            entry_long=entries,
            entry_short=np.zeros(n, dtype=np.bool_),
            exit_long=np.zeros(n, dtype=np.bool_),
            exit_short=np.zeros(n, dtype=np.bool_),
            barriers=Barriers(stop=stop, target=target, deadline=barriers.deadline),
        )


def _frame(length: int = 240) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 5.0 * np.sin(index / 4.0)
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + 0.8,
            "low": close - 0.8,
            "close": close,
            "volume": 10.0,
        }
    )


def test_r_based_strategy_writes_r_mean_and_no_baseline() -> None:
    strategy = _StopStrategy()
    result = run_suite(strategy, [(_SPOT, "1h", _frame())], {})

    record = record_for(
        strategy,
        result,
        spec_hash="abc123",
        data_start="2024-11-01",
        data_end="2026-11-01",
        params={},
    )

    assert record.hypothesis_id == "STOP_STUB"
    assert record.mean == pytest.approx(result.all_stats.mean_r)
    assert record.baseline_n is None and record.baseline_mean is None
    assert record.lift is None and record.p_value is None and record.p_adjusted is None
    assert record.extras["r_based"] is True
    assert record.extras["corpus"] == ["binance:spot:BTCUSDT:1h"]
    counts = cast("dict[str, int]", record.extras["exit_counts"])
    assert counts["stop"] + counts["target"] > 0


def test_percent_only_strategy_falls_back_and_marks_it() -> None:
    strategy = get_strategy("alpha_breakout_flip")
    result = run_suite(strategy, [(_SPOT, "1h", _frame())], {})
    record = record_for(
        strategy,
        result,
        spec_hash="abc123",
        data_start="2024-11-01",
        data_end="2026-11-01",
        params={"atr_period": 8.0, "atr_multiple": 1.0, "invert": 0.0},
    )

    assert record.mean == pytest.approx(result.all_stats.mean_net)
    assert record.extras["r_based"] is False


def test_write_strategy_evidence_roundtrips(tmp_path: Path) -> None:
    strategy = _StopStrategy()
    result = run_suite(strategy, [(_SPOT, "1h", _frame())], {})
    record = record_for(
        strategy,
        result,
        spec_hash="abc123",
        data_start="2024-11-01",
        data_end="2026-11-01",
        params={},
    )
    path = tmp_path / "strategies.json"

    write_strategy_evidence(
        [record],
        data_start="2024-11-01",
        data_end="2026-11-01",
        path=path,
        generated_at="2026-11-02T00:00:00+00:00",
    )

    loaded = load_evidence(path)
    assert len(loaded.records) == 1
    assert loaded.records[0].hypothesis_id == "STOP_STUB"
    assert loaded.schema_version == 3


def test_empty_suite_produces_insufficient_tier() -> None:
    strategy = _StopStrategy()

    class _NoTrade(_StopStrategy):
        def signals(
            self,
            frame: pd.DataFrame,
            params: Mapping[str, float],
            *,
            htf: pd.DataFrame | None = None,
        ) -> SignalFrame:
            del htf
            return SignalFrame.empty(len(frame))

    result = run_suite(_NoTrade(), [(_SPOT, "1h", _frame())], {})
    record = record_for(
        strategy,
        result,
        spec_hash="abc123",
        data_start="2024-11-01",
        data_end="2026-11-01",
        params={},
    )

    assert record.n == 0
    assert record.tier is EvidenceTier.INSUFFICIENT
