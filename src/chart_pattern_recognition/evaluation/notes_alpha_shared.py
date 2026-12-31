"""5m AlphaTrend 共享数据与趋势段工具（C73 / C37 共用）。

口径见 `.memory/76-preregistration-notes-pyramid.md` 与
`.memory/77-preregistration-notes-rebreak.md`。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.alpha_trend_indicator import alpha_trend_indicator

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")
ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
COST = 0.0014

DATA_START = "2025-02-01T00:00:00+00:00"
DATA_END = "2026-12-19T00:00:00+00:00"
WINDOW_START = int(datetime(2025, 2, 1, 0, 0, tzinfo=UTC).timestamp())
WINDOW_END = int(datetime(2026, 12, 19, 0, 0, tzinfo=UTC).timestamp())
SPLIT_TS = int(datetime(2026, 5, 1, 0, 0, tzinfo=UTC).timestamp())
DAY_SECONDS = 86_400


@dataclass(frozen=True, slots=True)
class TrendSegment:
    direction: int
    start_idx: int
    end_idx: int  # inclusive


def load_alpha_5m(data_dir: Path, symbol: str) -> pd.DataFrame:
    """读取 5m 缓存 → 全量计算 AlphaTrend → 裁剪到研究窗口。"""
    path = data_dir / "klines" / "usdm" / f"{symbol}_5m.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少行情缓存: {path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    frame = alpha_trend_indicator(frame, atr_multiple=ATR_MULTIPLE, period=ALPHA_PERIOD)
    frame = frame[
        (frame["time"] >= WINDOW_START) & (frame["time"] < WINDOW_END)
    ]
    return frame.reset_index(drop=True)


def sign_array(trend: np.ndarray) -> np.ndarray:
    return np.sign(np.asarray(trend, dtype=np.int64)).astype(np.int64)


def build_segments(trend: np.ndarray) -> list[TrendSegment]:
    """把 sign(trend) 的连续同号区间切成趋势段（忽略 trend==0 的 warmup）。"""
    signs = sign_array(trend)
    n = int(signs.size)
    segments: list[TrendSegment] = []
    idx = 0
    while idx < n:
        direction = int(signs[idx])
        if direction == 0:
            idx += 1
            continue
        start = idx
        while idx + 1 < n and int(signs[idx + 1]) == direction:
            idx += 1
        segments.append(
            TrendSegment(direction=direction, start_idx=start, end_idx=idx)
        )
        idx += 1
    return segments
