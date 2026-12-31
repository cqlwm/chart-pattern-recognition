from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.data import (
    corpus_path,
    frame_bounds,
    load_corpus,
    split_index,
)
from chart_pattern_recognition.strategy.errors import CorpusNotFoundError

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_ETH = Instrument(Market.SPOT, "ETHUSDT")
_SOL = Instrument(Market.SPOT, "SOLUSDT")


def _write(path: Path, times: list[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    values = np.arange(len(times), dtype=np.float64) + 100.0
    pd.DataFrame(
        {
            "time": np.array(times, dtype=np.int64),
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": values,
        }
    ).to_parquet(path, index=False)


def test_corpus_path_includes_market(tmp_path: Path) -> None:
    assert corpus_path(_SPOT, "5m", data_dir=tmp_path) == (
        tmp_path / "spot" / "BTCUSDT_5m.parquet"
    )
    assert corpus_path(_SPOT, "1h", data_dir=tmp_path) == (
        tmp_path / "spot" / "BTCUSDT_1h.parquet"
    )


def test_load_corpus_clips_window_and_sorts(tmp_path: Path) -> None:
    _write(tmp_path / "spot" / "BTCUSDT_1h.parquet", [300, 100, 200, 200, 400])
    start = datetime.fromtimestamp(200, tz=UTC)
    end = datetime.fromtimestamp(300, tz=UTC)

    frame = load_corpus(_SPOT, "1h", start=start, end=end, data_dir=tmp_path)

    assert frame["time"].tolist() == [200, 300], "去重 + 排序 + 裁剪"


def test_load_corpus_reads_nested_market_directory(tmp_path: Path) -> None:
    _write(tmp_path / "spot" / "ETHUSDT_5m.parquet", [100, 200])

    frame = load_corpus(_ETH, "5m", data_dir=tmp_path)

    assert len(frame) == 2


def test_missing_corpus_raises_with_expected_path(tmp_path: Path) -> None:
    with pytest.raises(CorpusNotFoundError, match="binance:spot:SOLUSDT 5m"):
        load_corpus(_SOL, "5m", data_dir=tmp_path)


def test_split_index_is_70_30_and_never_empty() -> None:
    assert split_index(100) == 70
    assert split_index(2) == 1
    assert split_index(0) == 0


def test_frame_bounds_are_utc() -> None:
    frame = pd.DataFrame({"time": np.array([0, 3600], dtype=np.int64)})

    start, end = frame_bounds(frame)

    assert start == datetime(1970, 1, 1, tzinfo=UTC)
    assert end == datetime(1970, 1, 1, 1, tzinfo=UTC)
