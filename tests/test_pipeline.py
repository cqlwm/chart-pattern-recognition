"""L4.0 管线测试：指标 → 折点 → ATR/EMA → Episode 的胶水层。

胶水层只做拼装，不得重复实现任何一层逻辑，也不得依赖遗留的 L2 信号模块。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.atr import atr_series, ema_series
from chart_pattern_recognition.pipelines.pipeline import build_dataset
from chart_pattern_recognition.research.episodes import (
    EpisodeConfig,
    Outcome,
)


def _trend_frame(n: int = 1200) -> pd.DataFrame:
    """上行趋势叠加震荡：EMA200 有效后能产生多次结构段。"""
    i = np.arange(n, dtype=np.float64)
    close = 100.0 + 0.08 * i + 6.0 * np.sin(i / 9.0)
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=n, freq="h"),
            "high": close + 0.6,
            "low": close - 0.6,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


# ---------------------------------------------------------------------------
# 衍生序列
# ---------------------------------------------------------------------------


def test_atr_series_matches_input_length_and_warms_up() -> None:
    frame = _trend_frame(300)

    atr = atr_series(frame["high"], frame["low"], frame["close"], period=8)

    assert atr.shape[0] == len(frame)
    assert int(np.count_nonzero(np.isnan(atr))) == 8, "ATR 前 period 根为 NaN"
    assert np.all(atr[8:] > 0), "warmup 之后 ATR 必须为正"


def test_ema_series_matches_input_length_and_warms_up() -> None:
    frame = _trend_frame(400)

    ema = ema_series(frame["close"], period=200)

    assert ema.shape[0] == len(frame)
    assert int(np.count_nonzero(np.isnan(ema))) == 199
    assert np.all(np.isfinite(ema[199:]))


# ---------------------------------------------------------------------------
# build_dataset
# ---------------------------------------------------------------------------


def test_dataset_contains_indicators_pivots_and_episodes() -> None:
    dataset = build_dataset(_trend_frame(), symbol="SYNUSDT", interval="1h")

    assert "alpha_value" in dataset.df.columns
    assert "zigzag" in dataset.df.columns
    assert len(dataset.pivots) >= 2
    assert len(dataset.episodes) == len(dataset.pivots) - 1
    assert dataset.atr.shape[0] == len(dataset.df)
    assert dataset.ema.shape[0] == len(dataset.df)


def test_no_dependency_on_legacy_signal_columns() -> None:
    dataset = build_dataset(_trend_frame(), symbol="SYNUSDT", interval="1h")

    assert "long_entry" not in dataset.df.columns, "评估层不得再依赖 V2 的信号列"
    assert "ema200" not in dataset.df.columns


def test_episodes_produce_barrier_outcomes() -> None:
    dataset = build_dataset(_trend_frame(), symbol="SYNUSDT", interval="1h")

    resolved = [e for e in dataset.episodes if e.outcome is not Outcome.UNRESOLVED]
    assert len(resolved) > 10, "趋势行情里应有多段可判定的样本"
    assert all(e.r_net is not None for e in resolved)
    assert all(e.outcome in {Outcome.TARGET, Outcome.STOP, Outcome.TIMEOUT} for e in resolved)


def test_resolved_episodes_exit_inside_their_own_segment() -> None:
    dataset = build_dataset(_trend_frame(), symbol="SYNUSDT", interval="1h")

    resolved = [e for e in dataset.episodes if e.outcome is not Outcome.UNRESOLVED]
    assert len(resolved) > 10
    for episode in resolved:
        assert episode.segment_bars is not None
        assert episode.exit_index is not None
        assert episode.confirm_index < episode.exit_index
        assert episode.exit_index <= episode.confirm_index + episode.segment_bars


def test_build_dataset_does_not_mutate_input_frame() -> None:
    frame = _trend_frame(400)
    original = list(frame.columns)

    build_dataset(frame, symbol="SYNUSDT", interval="1h")

    assert list(frame.columns) == original


def test_symbol_and_interval_flow_into_episode_ids() -> None:
    dataset = build_dataset(_trend_frame(400), symbol="BNBUSDT", interval="4h")

    assert dataset.episodes
    assert all(e.episode_id.startswith("BNBUSDT:4h:") for e in dataset.episodes)


def test_episode_config_is_passed_through() -> None:
    frame = _trend_frame()
    default = build_dataset(frame, symbol="SYNUSDT", interval="1h")
    costly = build_dataset(
        frame,
        symbol="SYNUSDT",
        interval="1h",
        episode_config=EpisodeConfig(fee=0.01, slippage=0.0),
    )

    base = next(
        e
        for e in default.episodes
        if e.outcome is Outcome.TARGET and e.r_net is not None
    )
    worse = next(e for e in costly.episodes if e.episode_id == base.episode_id)

    assert worse.r_net is not None
    assert base.r_net is not None
    assert worse.r_net < base.r_net, "手续费提高必须压低净 R"


def test_barrier_widths_change_the_outcome() -> None:
    frame = _trend_frame()
    wide = build_dataset(
        frame,
        symbol="SYNUSDT",
        interval="1h",
        episode_config=EpisodeConfig(tp_atr=10.0, sl_atr=10.0),
    )

    assert any(e.outcome is Outcome.TIMEOUT for e in wide.episodes), (
        "屏障放到 10 ATR，应有大量段末超时"
    )


def test_build_dataset_is_deterministic() -> None:
    frame = _trend_frame(400)

    first = build_dataset(frame, "SYNUSDT", "1h")
    second = build_dataset(frame, "SYNUSDT", "1h")

    assert first.episodes == second.episodes
    assert [p.index for p in first.pivots] == [p.index for p in second.pivots]


def test_missing_required_column_raises() -> None:
    frame = _trend_frame(400).drop(columns=["volume"])

    with pytest.raises(KeyError):
        build_dataset(frame, symbol="SYNUSDT", interval="1h")
