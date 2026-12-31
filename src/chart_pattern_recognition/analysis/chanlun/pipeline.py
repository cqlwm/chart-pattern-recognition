"""缠论结构流水线：zigzag → 笔 → 线段 → 中枢 → 走势 → 背驰 → 买卖点。"""

from __future__ import annotations

import numpy as np
from pandas import DataFrame

from ...core.indicators import macd
from ...core.zigzag import ZigzagResult, zigzag_indicator
from .bi import build_bis
from .model import ChanlunResult
from .segment import build_segments
from .signals import build_divergences, build_signals
from .zhongshu import build_trends, build_zhongshus

__all__ = ["CHANLUN_VERSION", "chanlun_analysis", "chanlun_from_zigzag"]

CHANLUN_VERSION = "chanlun-v1"


def chanlun_from_zigzag(
    zigzag: ZigzagResult,
    df: DataFrame,
    *,
    version: str = CHANLUN_VERSION,
) -> ChanlunResult:
    """基于已算好的 zigzag 结果组装完整缠论结构。

    `bis` 包含末笔 provisional，供展示；线段/中枢/走势/背驰/买卖点只使用
    confirmed 笔与线段。
    """
    if len(df) != len(zigzag.df):
        raise ValueError("df 与 zigzag 的行情长度必须一致")

    bis = build_bis(zigzag.pivots)
    confirmed_bis = tuple(bi for bi in bis if bi.confirmed)
    segments = build_segments(confirmed_bis)
    zhongshus = build_zhongshus(segments)
    trends = build_trends(zhongshus)
    _, _, hist = macd(df["close"].to_numpy(dtype=np.float64))
    divergences = build_divergences(segments, zhongshus, hist)
    signals = build_signals(confirmed_bis, segments, zhongshus, divergences)
    return ChanlunResult(
        bis=tuple(bis),
        segments=segments,
        zhongshus=zhongshus,
        trends=trends,
        divergences=divergences,
        signals=signals,
        version=version,
    )


def chanlun_analysis(
    df: DataFrame,
    *,
    period: int = 8,
    atr_multiple: float = 1.0,
) -> ChanlunResult:
    """计算 AlphaTrendZigzag 并组装完整缠论结构。"""
    zigzag = zigzag_indicator(
        df, period=period, atr_multiple=atr_multiple
    )
    return chanlun_from_zigzag(zigzag, df)
