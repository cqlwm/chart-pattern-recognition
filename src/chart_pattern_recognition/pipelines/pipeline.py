"""管线：把 L1~L4.0 串成一次调用。

只做拼装，不重复任何一层逻辑：
- 指标与折点交给 `zigzag_indicator`（唯一事实来源）
- ATR / EMA 交给 `atr.py`
- Episode 交给 `build_episodes`

持有全部中间结果，让回测、报告、组合统计拿到一致的输入。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.atr import atr_series, ema_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from ..research.episodes import (
    DEFAULT_EPISODE_CONFIG,
    Episode,
    EpisodeConfig,
    build_episodes,
)

_EMA_PERIOD = 200


@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    """一段行情的完整评估输入与输出。

    Attributes
    ----------
    df : DataFrame
        携带 AlphaTrend 指标列与 `zigzag` 折线列的副本。
    pivots : list[ZigzagPivot]
        折点序列，末折点通常未确认。
    atr : NDArray[np.float64]
        与 `df` 等长的 ATR，warmup 区为 NaN。
    ema : NDArray[np.float64]
        与 `df` 等长的 EMA200，仅用于 regime 分层。
    episodes : list[Episode]
        每行对应一个已确认段。
    """

    symbol: str
    interval: str
    df: DataFrame
    pivots: list[ZigzagPivot]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]
    episodes: list[Episode]


def build_dataset(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    atr_multiple: float = 1.0,
    period: int = 8,
    episode_config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> EvaluationDataset:
    """从 OHLCV 生成指标、折点、ATR、EMA 与 Episode。

    Parameters
    ----------
    df : DataFrame
        必须包含 `high, low, close, volume`；可选 `datetime`。
    symbol, interval : str
        用于 `episode_id` 与分组，不做校验（校验在 API 边界）。
    atr_multiple, period : optional
        透传给 AlphaTrend；`period` 同时作为 ATR 周期，保证归一化口径一致。
    episode_config : EpisodeConfig, optional
        屏障与成本参数。

    Returns
    -------
    EvaluationDataset
        入参 `df` 不会被修改。
    """
    result = zigzag_indicator(df, atr_multiple=atr_multiple, period=period)
    enriched = result.df

    atr = atr_series(
        enriched["high"],
        enriched["low"],
        enriched["close"],
        period=period,
    )
    ema = ema_series(enriched["close"], period=_EMA_PERIOD)

    episodes = build_episodes(
        df=enriched,
        pivots=result.pivots,
        atr=atr,
        symbol=symbol,
        interval=interval,
        config=episode_config,
        ema=ema,
    )

    return EvaluationDataset(
        symbol=symbol,
        interval=interval,
        df=enriched,
        pivots=result.pivots,
        atr=atr,
        ema=ema,
        episodes=episodes,
    )
