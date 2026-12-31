from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.cli.errors import CliError, ExitCode
from chart_pattern_recognition.cli.loader import DataWindow
from chart_pattern_recognition.cli.view import build_view, to_dict
from chart_pattern_recognition.core.instruments import Market


def _frame(bars: int = 300) -> pd.DataFrame:
    index = np.arange(bars, dtype=np.float64)
    base = 100.0 + np.sin(index / 9.0) * 4.0 + index * 0.01
    close = base + np.sin(index / 3.0) * 0.5
    high = np.maximum(base, close) + 0.8
    low = np.minimum(base, close) - 0.8
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + np.arange(bars, dtype=np.int64) * 300,
            "open": base,
            "high": high,
            "low": low,
            "close": close,
            "volume": 100.0 + (index % 17),
        }
    )


def _window(frame: pd.DataFrame) -> DataWindow:
    return DataWindow(
        symbol="ETHUSDT",
        interval="5m",
        market=Market.SPOT,
        frame=frame,
        requested_start=int(frame["time"].iloc[0]),
        requested_end=int(frame["time"].iloc[-1]),
        source="cache",
    )


def test_build_view_and_json_contract() -> None:
    frame = _frame()
    view = build_view(_window(frame), as_of_index=len(frame) - 1)
    payload = to_dict(view)
    assert payload["symbol"] == "ETHUSDT"
    assert payload["as_of_index"] == len(frame) - 1
    assert payload["structure"]["state"] in {
        "uptrend",
        "downtrend",
        "range",
        "unknown",
    }
    assert isinstance(payload["patterns"], list)
    assert "quality" in payload
    encoded = json.dumps(payload, allow_nan=False)
    assert "NaN" not in encoded
    assert '"time_utc"' in encoded


def test_build_view_rejects_short_frame() -> None:
    frame = _frame(1)
    with pytest.raises(CliError) as error:
        build_view(_window(frame))
    assert error.value.code is ExitCode.DATA


def test_build_view_rejects_bad_as_of() -> None:
    frame = _frame(10)
    with pytest.raises(CliError) as error:
        build_view(_window(frame), as_of_index=10)
    assert error.value.code is ExitCode.USAGE
