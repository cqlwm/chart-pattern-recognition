"""L0.2 指标表的合并与清洗：client 与 store 共用同一套列语义。"""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd
from pandas import DataFrame

from .contracts import MetricSpec, empty_metric_frame


def merge_metric_frames(spec: MetricSpec, frames: Sequence[DataFrame]) -> DataFrame:
    """按 `time` 合并去重（后值覆盖前值），升序返回固定列。"""
    non_empty = [frame for frame in frames if not frame.empty]
    if not non_empty:
        return empty_metric_frame(spec)

    merged = pd.concat(non_empty, ignore_index=True).loc[:, list(spec.columns)]
    merged["time"] = merged["time"].astype("int64")
    for _, internal in spec.fields:
        merged[internal] = merged[internal].astype("float64")
    return (
        merged.drop_duplicates("time", keep="last")
        .sort_values("time")
        .reset_index(drop=True)
    )
