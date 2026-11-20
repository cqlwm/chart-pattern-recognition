"""L4.7 离线语料读取：只读 parquet，不触网。

用途：CLI 与验收测试（`run_query` 不传 `frame` 时）走这里。
**API 不走这里**：`POST /api/backtest` 用 `server/quotes` 的 `.data/klines/`
缓存，和图表同一份数据，见 `.memory/03-coding-design.md`。

路径约定：`.data/klines/{market}/{symbol}_{interval}.parquet`。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from pandas import DataFrame

from ..instruments import Instrument, kline_cache_path
from ..intervals import interval_seconds
from ..server.klines_store import continuous_start
from .errors import CorpusNotFoundError

_CACHE_DIR = Path(".data/klines")
_COLUMNS = ("time", "open", "high", "low", "close", "volume")
_TRAIN_SHARE = 0.7


def corpus_path(
    instrument: Instrument,
    interval: str,
    *,
    data_dir: Path = _CACHE_DIR,
) -> Path:
    """定位本地语料文件（不判断是否存在）。"""
    return kline_cache_path(data_dir, instrument, interval)


def load_corpus(
    instrument: Instrument,
    interval: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    data_dir: Path = _CACHE_DIR,
) -> DataFrame:
    """读取语料并按 `[start, end]` 裁剪，返回升序去重的 OHLCV。

    窗口内存在无法补齐的空洞时，起点自动后移到最后一个空洞之后，更早的
    K 线不再返回；与 `server.quotes` 的行情读取规则一致。

    Raises
    ------
    CorpusNotFoundError
        本地没有该 instrument 的语料。
    """
    path = corpus_path(instrument, interval, data_dir=data_dir)
    if not path.exists():
        raise CorpusNotFoundError(
            f"本地没有 {instrument.key} {interval} 的行情语料，请先补齐：{path}"
        )
    frame = pd.read_parquet(path).reset_index(drop=True)
    missing = [name for name in _COLUMNS if name not in frame.columns]
    if missing:
        raise CorpusNotFoundError(f"{path} 缺少字段：{', '.join(missing)}")

    frame = (
        frame.loc[:, list(_COLUMNS)]
        .drop_duplicates(subset="time")
        .sort_values("time")
        .reset_index(drop=True)
    )
    if start is not None:
        frame = frame[frame["time"] >= int(start.timestamp())]
    if end is not None:
        frame = frame[frame["time"] <= int(end.timestamp())]
    frame = frame.reset_index(drop=True)
    if frame.empty:
        return frame

    times = frame["time"].to_numpy(dtype=np.int64)
    start_sec = int(times[0]) if start is None else int(start.timestamp())
    end_sec = int(times[-1]) if end is None else int(end.timestamp())
    resume = continuous_start(
        times, start_sec, end_sec, interval_seconds(interval)
    )
    if resume > start_sec:
        frame = frame[frame["time"] >= resume]
    return frame.reset_index(drop=True)


def split_index(length: int, train_share: float = _TRAIN_SHARE) -> int:
    """train/holdout 切点：前 `train_share` 归训练段。"""
    if length <= 0:
        return 0
    if not 0.0 < train_share < 1.0:
        raise ValueError(f"train_share 必须在 (0, 1) 内，实际 {train_share}")
    return max(1, min(length - 1, int(length * train_share)))


def frame_bounds(frame: DataFrame) -> tuple[datetime, datetime]:
    """返回语料的 UTC 起止时间（秒级精度）。"""
    times = frame["time"].to_numpy(dtype=np.int64)
    return (
        datetime.fromtimestamp(int(times[0]), tz=UTC),
        datetime.fromtimestamp(int(times[-1]), tz=UTC),
    )
