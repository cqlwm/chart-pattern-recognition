"""缠论结构分析。

Phase 1：AlphaTrendZigzag 折点 → 笔。
Phase 2：笔 → 线段。
Phase 3：线段 → 中枢 → 走势。
Phase 4：走势 → 背驰 → 三类买卖点。
口径见 `.memory/55-chanlun-indicator-spec.md`。
"""

from .bi import build_bis
from .model import (
    Bi,
    BiDirection,
    ChanlunResult,
    ChanlunSignal,
    Divergence,
    DivergenceKind,
    Segment,
    SignalKind,
    TrendKind,
    TrendSpan,
    Zhongshu,
    ZhongshuRelation,
)
from .pipeline import CHANLUN_VERSION, chanlun_analysis, chanlun_from_zigzag
from .segment import build_segments
from .signals import build_divergences, build_signals
from .zhongshu import build_trends, build_zhongshus, zhongshu_relation

__all__ = [
    "CHANLUN_VERSION",
    "Bi",
    "BiDirection",
    "ChanlunResult",
    "ChanlunSignal",
    "Divergence",
    "DivergenceKind",
    "Segment",
    "SignalKind",
    "TrendKind",
    "TrendSpan",
    "Zhongshu",
    "ZhongshuRelation",
    "build_bis",
    "build_divergences",
    "build_segments",
    "build_signals",
    "build_trends",
    "build_zhongshus",
    "chanlun_analysis",
    "chanlun_from_zigzag",
    "zhongshu_relation",
]
