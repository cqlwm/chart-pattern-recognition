"""L4.7 本地语料读取：只读 parquet，不触网。

路径约定：

- 5m：`.data/klines5m/{symbol}_5m.parquet`（补齐脚本写的两年缓存）
- 其他周期：`.data/{symbol}_{interval}.parquet`（2018 起的离线语料）

回测必须离线可复现：同一 spec 在不同时间跑，只要 `start/end` 相同结果就相同。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from pandas import DataFrame

from .errors import CorpusNotFoundError

_DATA_DIR = Path(".data")
_INTRADAY_5M_DIR = Path(".data/klines5m")
_COLUMNS = ("time", "open", "high", "low", "close", "volume")
_TRAIN_SHARE = 0.7


def corpus_path(symbol: str, interval: str, *, data_dir: Path = _DATA_DIR) -> Path:
    """定位本地语料文件（不判断是否存在）。"""
    if interval == "5m":
        return data_dir / "klines5m" / f"{symbol}_5m.parquet"
    return data_dir / f"{symbol}_{interval}.parquet"


def load_corpus(
    symbol: str,
    interval: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    data_dir: Path = _DATA_DIR,
) -> DataFrame:
    """读取语料并按 `[start, end]` 裁剪，返回升序去重的 OHLCV。

    Raises
    ------
    CorpusNotFoundError
        本地没有该 (symbol, interval) 的语料。
    """
    path = corpus_path(symbol, interval, data_dir=data_dir)
    if not path.exists():
        raise CorpusNotFoundError(
            f"本地没有 {symbol} {interval} 的行情语料，请先补齐：{path}"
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
