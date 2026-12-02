"""内置策略集合。"""

from __future__ import annotations

from .alpha_fade_pyramid import AlphaFadePyramid
from .alpha_flip import AlphaBreakoutFlip
from .alpha_trend_pyramid import AlphaTrendPyramid
from .trendline import TrendlineBreakKeylevel

__all__ = [
    "AlphaBreakoutFlip",
    "AlphaFadePyramid",
    "AlphaTrendPyramid",
    "TrendlineBreakKeylevel",
]
