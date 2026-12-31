"""L4.0 评估底座：把一个已确认的结构段折叠成一行可交易样本。

口径见 `.memory/04-evaluation.md`。核心假设：

1. 一个已确认段 = 一行样本，样本天然非重叠。
2. 入场价 = `confirm_index` 根收盘价；`pivot.price` 是过去的极值，不可能成交。
3. 结果用**三重屏障**判定：以入场 ATR 为风险单位，止盈/止损/段末三档，先到者为准。
4. 不依赖任何策略状态机——每段是一笔独立的假设性交易。

纯函数：不碰网络、不读盘，ATR 与 EMA 由调用方传入。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from ..core.zigzag import PivotKind, ZigzagPivot

_close = "close"
_high = "high"
_low = "low"


class Outcome(StrEnum):
    """三重屏障的结果。"""

    TARGET = "target"
    STOP = "stop"
    TIMEOUT = "timeout"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class EpisodeConfig:
    """评估口径参数。

    Attributes
    ----------
    tp_atr : float
        止盈屏障距离，以入场 ATR 为单位。
    sl_atr : float
        止损屏障距离，以入场 ATR 为单位。
    fee : float
        单边 taker 手续费率。
    slippage : float
        单边滑点率。
    vol_window : int
        regime 波动率分位的回溯窗口（根），不含当前根。
    vol_bands : tuple[float, float]
        vol 分位的两档切分点。
    """

    tp_atr: float = 2.0
    sl_atr: float = 1.0
    fee: float = 0.0005
    slippage: float = 0.0002
    vol_window: int = 500
    vol_bands: tuple[float, float] = (1.0 / 3.0, 2.0 / 3.0)


DEFAULT_EPISODE_CONFIG = EpisodeConfig()


@dataclass(frozen=True, slots=True)
class Episode:
    """一个已确认结构段的三重屏障记录。"""

    symbol: str
    interval: str
    episode_id: str
    pivot_index: int
    pivot_kind: PivotKind
    confirm_index: int
    direction: int
    entry_price: float
    atr_at_entry: float
    segment_bars: int | None
    tp_price: float | None
    sl_price: float | None
    outcome: Outcome
    exit_index: int | None
    exit_price: float | None
    r_gross: float | None
    r_net: float | None
    mfe_atr: float | None
    mae_atr: float | None
    label_atr: float | None
    label_sign: int | None
    regime: str


def build_episodes(
    df: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    symbol: str,
    interval: str,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
    ema: ArrayLike | None = None,
) -> list[Episode]:
    """把折点序列与行情折叠成 Episode 列表。

    Parameters
    ----------
    df : DataFrame
        必须包含 `close / high / low`。
    pivots : Sequence[ZigzagPivot]
        按时间升序排列的折点；最后一个通常未确认，不产生 episode。
    atr : ArrayLike
        与行情等长的 ATR，作为风险单位与归一化分母。
    symbol, interval : str
        仅用于生成 `episode_id` 与分组。
    config : EpisodeConfig, optional
        屏障距离与成本参数。
    ema : ArrayLike, optional
        与行情等长的 EMA，用于 regime 的趋势维度；缺省时该维度为 `trend_na`。

    Returns
    -------
    list[Episode]
        每行对应一个已确认段；无有效段时为空列表。

    Raises
    ------
    ValueError
        `atr` / `ema` 长度不一致、`confirm_index` 越界、或 ATR 非正。
    """
    close, high, low, atr_arr, ema_arr = _series(df, atr, ema)

    episodes: list[Episode] = []
    for k in range(len(pivots) - 1):
        pivot = pivots[k]
        confirm_index = pivot.confirm_index
        if confirm_index is None:
            raise ValueError(f"第 {k} 个折点未确认，不能作为 episode 起点")
        if not 0 <= confirm_index < len(close):
            raise ValueError(
                f"confirm_index={confirm_index} 越界（行情长度 {len(close)}）"
            )

        episodes.append(
            _build_one(
                pivot=pivot,
                confirm_index=confirm_index,
                boundary=pivots[k + 1].confirm_index,
                direction=-int(pivot.kind),
                close=close,
                high=high,
                low=low,
                atr=atr_arr,
                ema=ema_arr,
                symbol=symbol,
                interval=interval,
                config=config,
            )
        )

    return episodes


def build_episode(
    df: DataFrame,
    *,
    pivot: ZigzagPivot,
    confirm_index: int,
    boundary: int | None,
    direction: int,
    atr: ArrayLike,
    symbol: str,
    interval: str,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
    ema: ArrayLike | None = None,
) -> Episode:
    """按显式方向构造一个 episode。

    与 `build_episodes` 共用同一套屏障与成本口径；区别只在方向由调用方给出。
    `build_episodes` 用 ``-pivot.kind``（折点反转），setup 评估可传突破方向。

    Raises
    ------
    ValueError
        `direction` 不是 +1/-1、下标越界、`boundary` 不合法或 ATR 非正。
    """
    if direction not in (-1, 1):
        raise ValueError(f"direction 必须是 +1 或 -1，实际 {direction}")

    close, high, low, atr_arr, ema_arr = _series(df, atr, ema)
    n = len(close)
    if not 0 <= confirm_index < n:
        raise ValueError(f"confirm_index={confirm_index} 越界（行情长度 {n}）")
    if not 0 <= pivot.index < confirm_index:
        raise ValueError(
            f"pivot.index={pivot.index} 必须落在 [0, confirm_index={confirm_index})"
        )
    if boundary is not None and not confirm_index < boundary < n:
        raise ValueError(
            f"boundary={boundary} 必须落在 (confirm_index={confirm_index}, {n})"
        )

    return _build_one(
        pivot=pivot,
        confirm_index=confirm_index,
        boundary=boundary,
        direction=direction,
        close=close,
        high=high,
        low=low,
        atr=atr_arr,
        ema=ema_arr,
        symbol=symbol,
        interval=interval,
        config=config,
    )


def _series(
    df: DataFrame,
    atr: ArrayLike,
    ema: ArrayLike | None,
) -> tuple[
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64] | None,
]:
    close = df[_close].to_numpy(dtype=np.float64)
    high = df[_high].to_numpy(dtype=np.float64)
    low = df[_low].to_numpy(dtype=np.float64)
    n = close.shape[0]

    atr_arr = np.asarray(atr, dtype=np.float64)
    if atr_arr.shape[0] != n:
        raise ValueError(f"atr 长度 {atr_arr.shape[0]} 与行情长度 {n} 不一致")

    ema_arr: NDArray[np.float64] | None = None
    if ema is not None:
        ema_arr = np.asarray(ema, dtype=np.float64)
        if ema_arr.shape[0] != n:
            raise ValueError(f"ema 长度 {ema_arr.shape[0]} 与行情长度 {n} 不一致")

    return close, high, low, atr_arr, ema_arr


def _build_one(
    *,
    pivot: ZigzagPivot,
    confirm_index: int,
    boundary: int | None,
    direction: int,
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    atr: NDArray[np.float64],
    ema: NDArray[np.float64] | None,
    symbol: str,
    interval: str,
    config: EpisodeConfig,
) -> Episode:
    c = confirm_index
    entry_price = float(close[c])

    atr_c = float(atr[c])
    if not np.isfinite(atr_c) or atr_c <= 0:
        raise ValueError(f"idx={c} 的 ATR 非正或非有限，无法归一化")

    tp_price = entry_price + direction * config.tp_atr * atr_c
    sl_price = entry_price - direction * config.sl_atr * atr_c

    outcome = Outcome.UNRESOLVED
    exit_index: int | None = None
    exit_price: float | None = None
    r_gross: float | None = None
    r_net: float | None = None
    mfe_atr: float | None = None
    mae_atr: float | None = None
    label_atr: float | None = None
    label_sign: int | None = None

    if boundary is not None:
        outcome, exit_index, exit_price = _resolve_barriers(
            start=c,
            boundary=boundary,
            direction=direction,
            high=high,
            low=low,
            close=close,
            tp_price=tp_price,
            sl_price=sl_price,
        )

        r_gross = direction * (exit_price - entry_price) / atr_c
        cost_price = entry_price * (2 * config.fee + 2 * config.slippage)
        r_net = r_gross - cost_price / atr_c

        mfe, mae = _excursions(
            start=c,
            end=exit_index,
            entry_price=entry_price,
            direction=direction,
            high=high,
            low=low,
        )
        mfe_atr = mfe / atr_c
        mae_atr = mae / atr_c

        label_atr = direction * (float(close[boundary]) - entry_price) / atr_c
        if label_atr > 0:
            label_sign = 1
        elif label_atr < 0:
            label_sign = -1

    return Episode(
        symbol=symbol,
        interval=interval,
        episode_id=f"{symbol}:{interval}:{c}",
        pivot_index=pivot.index,
        pivot_kind=pivot.kind,
        confirm_index=c,
        direction=direction,
        entry_price=entry_price,
        atr_at_entry=atr_c,
        segment_bars=None if boundary is None else boundary - c,
        tp_price=None if boundary is None else tp_price,
        sl_price=None if boundary is None else sl_price,
        outcome=outcome,
        exit_index=exit_index,
        exit_price=exit_price,
        r_gross=r_gross,
        r_net=r_net,
        mfe_atr=mfe_atr,
        mae_atr=mae_atr,
        label_atr=label_atr,
        label_sign=label_sign,
        regime=regime_at(close, ema, atr, c, config),
    )


def _resolve_barriers(
    *,
    start: int,
    boundary: int,
    direction: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    tp_price: float,
    sl_price: float,
) -> tuple[Outcome, int, float]:
    """从入场后一根开始逐根判定，先到者为准。

    同一根同时触及止盈与止损时，**按止损成交**：没有分笔数据就无法知道先后，
    取保守假设。
    """
    for j in range(start + 1, boundary + 1):
        hit_tp = (
            float(high[j]) >= tp_price
            if direction > 0
            else float(low[j]) <= tp_price
        )
        hit_sl = (
            float(low[j]) <= sl_price
            if direction > 0
            else float(high[j]) >= sl_price
        )
        if hit_sl:
            return Outcome.STOP, j, sl_price
        if hit_tp:
            return Outcome.TARGET, j, tp_price

    return Outcome.TIMEOUT, boundary, float(close[boundary])


def _excursions(
    *,
    start: int,
    end: int,
    entry_price: float,
    direction: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
) -> tuple[float, float]:
    """区间 [start, end] 内的最大有利 / 不利偏移（价格单位，含入场根）。"""
    window_high = float(np.max(high[start : end + 1]))
    window_low = float(np.min(low[start : end + 1]))
    if direction > 0:
        mfe = window_high - entry_price
        mae = entry_price - window_low
    else:
        mfe = entry_price - window_low
        mae = window_high - entry_price
    return max(mfe, 0.0), max(mae, 0.0)


def regime_at(
    close: NDArray[np.float64],
    ema: NDArray[np.float64] | None,
    atr: NDArray[np.float64],
    c: int,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> str:
    """波动率分位 + 均线位置的 regime 标签，只使用 `c` 之前的数据。"""
    current = float(atr[c] / close[c])
    start = max(0, c - config.vol_window)
    history = atr[start:c] / close[start:c]
    history = history[np.isfinite(history)]

    if history.size == 0:
        vol = "vol_na"
    else:
        rank = float(np.count_nonzero(history < current)) / float(history.size)
        low_band, high_band = config.vol_bands
        if rank < low_band:
            vol = "vol_low"
        elif rank < high_band:
            vol = "vol_mid"
        else:
            vol = "vol_high"

    if ema is None:
        trend = "trend_na"
    else:
        ema_c = float(ema[c])
        if not np.isfinite(ema_c):
            trend = "trend_na"
        else:
            trend = "above" if float(close[c]) > ema_c else "below"

    return f"{vol}/{trend}"
