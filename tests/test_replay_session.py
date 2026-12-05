"""L4.10 逐根回放·市场视图：预计算 ≡ 物理截断、帧幂等、滑窗反例、按时间定位。

三道门禁：
1. 等价：`ReplaySession.frame(i)` 走的是「整段预计算 + 可见性过滤」，必须与
   `snapshot_from_frame(df, as_of_index=i)` 的物理截断逐位一致（`snapshot_hash`）。
2. 幂等：同一下标两次取帧相同，与缓存无关。
3. 反例：EMA 有无穷记忆，只算最近 W 根得不到同一结果——钉死「必须整段预计算、不能滑窗」。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.snapshot import (
    snapshot_from_frame,
    snapshot_hash,
)
from chart_pattern_recognition.replay import ReplaySession

_EPOCH = 1_700_000_000
_INTERVAL = 300


def _frame(length: int = 400, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 + rng.normal(0.0, 1.0, size=length).cumsum()
    spread = np.abs(rng.normal(1.0, 0.3, size=length))
    return pd.DataFrame(
        {
            "time": _EPOCH + np.arange(length, dtype=np.int64) * _INTERVAL,
            "open": close - rng.normal(0.0, 0.3, size=length),
            "high": close + spread,
            "low": close - spread,
            "close": close,
            "volume": rng.uniform(50.0, 150.0, size=length),
        }
    )


# ---- 门禁 1：预计算 ≡ 物理截断 ----


@pytest.mark.parametrize("index", [0, 1, 120, 250, 398])
def test_frame_equals_physical_truncation(index: int) -> None:
    df = _frame(400)
    session = ReplaySession(df, symbol="BTCUSDT", interval="5m")

    frame = session.frame(index)

    assert frame.index == index
    assert frame.snapshot.as_of_index == index
    assert snapshot_hash(frame.snapshot) == snapshot_hash(
        snapshot_from_frame(df, "BTCUSDT", "5m", as_of_index=index)
    ), f"第 {index} 帧与物理截断不一致"


def test_frame_passes_indicator_params_through() -> None:
    df = _frame(400)
    session = ReplaySession(
        df, symbol="ETHUSDT", interval="15m", atr_multiple=1.5, period=13, ema_period=50
    )

    frame = session.frame(350)

    assert frame.snapshot.symbol == "ETHUSDT"
    assert frame.snapshot.interval == "15m"
    assert snapshot_hash(frame.snapshot) == snapshot_hash(
        snapshot_from_frame(
            df, "ETHUSDT", "15m", as_of_index=350, atr_multiple=1.5, period=13, ema_period=50
        )
    )


# ---- 门禁 2：帧幂等 ----


def test_same_index_gives_same_frame_with_or_without_cache() -> None:
    df = _frame(300)
    cached = ReplaySession(df, symbol="BTCUSDT", interval="5m", cache_size=4)
    uncached = ReplaySession(df, symbol="BTCUSDT", interval="5m", cache_size=0)

    for session in (cached, uncached):
        first = session.frame(200)
        second = session.frame(200)
        assert snapshot_hash(first.snapshot) == snapshot_hash(second.snapshot), (
            "同一游标两次取帧必须相同"
        )

    assert cached.frame(200) is cached.frame(200), "缓存命中应返回同一帧对象"
    assert uncached.frame(200) is not uncached.frame(200), "cache_size=0 不应缓存"


# ---- 门禁 3：左端截断反例 ----


def test_sliding_window_is_not_equivalent_to_full_history() -> None:
    df = _frame(600)
    window = 300
    session = ReplaySession(df, symbol="BTCUSDT", interval="5m")

    last = session.length - 1
    full = session.frame(last).snapshot
    truncated = snapshot_from_frame(
        df.iloc[df.shape[0] - window :], "BTCUSDT", "5m", as_of_index=window - 1
    )

    assert full.regime.ema_distance_atr is not None, "整段预计算后 EMA 应已就绪"
    assert truncated.regime.ema_distance_atr is not None, "窗口 300 > ema_period 200，EMA 应已就绪"
    assert truncated.regime.ema_distance_atr != pytest.approx(
        full.regime.ema_distance_atr, rel=1e-6
    ), "只算最近 300 根竟然与整段一致，反例失效"
    assert snapshot_hash(full) == snapshot_hash(
        snapshot_from_frame(df, "BTCUSDT", "5m", as_of_index=last)
    )


# ---- 边界：长度、空行情、时间轴 ----


def test_length_excludes_unsettled_last_bar() -> None:
    assert ReplaySession(_frame(400), symbol="BTCUSDT", interval="5m").length == 399
    assert ReplaySession(_frame(1), symbol="BTCUSDT", interval="5m").length == 1
    assert ReplaySession(_frame(2), symbol="BTCUSDT", interval="5m").length == 1


def test_empty_frame_is_rejected() -> None:
    with pytest.raises(ValueError, match="行情为空"):
        ReplaySession(_frame(0), symbol="BTCUSDT", interval="5m")


def test_missing_time_axis_is_rejected() -> None:
    with pytest.raises(ValueError, match="时间轴"):
        ReplaySession(_frame(50).drop(columns=["time"]), symbol="BTCUSDT", interval="5m")


def test_non_monotonic_time_axis_is_rejected() -> None:
    df = _frame(50)
    times = df["time"].to_numpy().copy()
    times[10] = times[0] - 1

    with pytest.raises(ValueError, match="非递减"):
        ReplaySession(df.assign(time=times), symbol="BTCUSDT", interval="5m")


@pytest.mark.parametrize("index", [-1, 399, 400])
def test_frame_index_out_of_range_is_rejected(index: int) -> None:
    session = ReplaySession(_frame(400), symbol="BTCUSDT", interval="5m")

    with pytest.raises(ValueError, match="越界"):
        session.frame(index)


def test_times_exposes_replayable_axis_read_only() -> None:
    df = _frame(10)
    session = ReplaySession(df, symbol="BTCUSDT", interval="5m")

    assert session.times.tolist() == df["time"].to_numpy()[:9].tolist()
    with pytest.raises(ValueError):
        session.times[0] = 0  # type: ignore[index]


# ---- 按时间定位 ----


def test_seek_maps_timestamp_to_last_bar_not_after_it() -> None:
    session = ReplaySession(_frame(100), symbol="BTCUSDT", interval="5m")

    assert session.seek(_EPOCH + _INTERVAL * 40) == 40, "恰好命中一根的开盘时间"
    assert session.seek(_EPOCH + _INTERVAL * 40 + 150) == 40, "落在两根之间取前一根"
    assert session.seek(_EPOCH - 10_000) == 0, "早于首根夹到 0"
    assert session.seek(_EPOCH + _INTERVAL * 10_000) == 98, "晚于末根夹到最后一根可回放 K 线"


@pytest.mark.parametrize("tz", [None, "UTC"])
def test_datetime_time_axis_matches_scalar_conversion(tz: str | None) -> None:
    stamps = pd.date_range("2026-01-01", periods=60, freq="5min", tz=tz)
    df = _frame(60).drop(columns=["time"]).assign(datetime=stamps)
    session = ReplaySession(df, symbol="BTCUSDT", interval="5m")

    for index in (0, 7, 58):
        assert session.frame(index).time == int(stamps[index].timestamp())
