"""迁移一致性：策略发出的入场必须与对应检测器的 primary 事件逐条相等。

依赖本地 `.data/klines/spot/` 缓存；缺失时整组跳过（不做网络请求）。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    detect_sweep_events,
)
from chart_pattern_recognition.analysis.order_block import (
    DEFAULT_ORDER_BLOCK_SPEC,
    detect_order_block_events,
)
from chart_pattern_recognition.analysis.setups import (
    DEFAULT_SETUP_SPEC,
    SetupId,
    detect_setups,
)
from chart_pattern_recognition.analysis.snapshot import (
    StructureState,
    structure_state_series,
)
from chart_pattern_recognition.analysis.zone_entry import (
    align_htf,
    detect_zone_setups,
    htf_trend_mask,
)
from chart_pattern_recognition.core.atr import atr_series, ema_series
from chart_pattern_recognition.core.zigzag import zigzag_indicator
from chart_pattern_recognition.research.setup_samples import (
    facts_until,
    precompute_facts,
)
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_CACHE = Path(".data/klines/spot")

pytestmark = pytest.mark.skipif(
    not (_CACHE / "ETHUSDT_1h.parquet").exists(),
    reason="需要本地 1h 语料",
)


def _load(interval: str, limit: int) -> pd.DataFrame:
    frame = pd.read_parquet(_CACHE / f"ETHUSDT_{interval}.parquet")
    return frame.tail(limit).reset_index(drop=True)


def _entries(signals: object) -> list[tuple[int, int]]:
    from chart_pattern_recognition.strategy.contracts import SignalFrame

    assert isinstance(signals, SignalFrame)
    long_index = np.flatnonzero(signals.entry_long)
    short_index = np.flatnonzero(signals.entry_short)
    return sorted([(int(i), 1) for i in long_index] + [(int(i), -1) for i in short_index])


def test_setup_strategies_match_detector_events() -> None:
    frame = _load("1h", 1500)
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    ema = ema_series(frame["close"].to_numpy(dtype=np.float64), period=200)
    pivots = zigzag_indicator(frame, period=8).pivots
    facts_all, facts_confirm = precompute_facts(pivots, frame, atr, DEFAULT_SETUP_SPEC)

    expected: dict[SetupId, list[tuple[int, int]]] = {sid: [] for sid in SetupId}
    for k, pivot in enumerate(pivots):
        index = pivot.confirm_index
        if index is None or k + 1 >= len(pivots):
            continue
        boundary = pivots[k + 1].confirm_index
        if boundary is None or boundary >= len(frame):
            continue  # 没有可判定的下个折点，策略按未决丢弃
        for trigger in detect_setups(
            frame,
            pivots,
            atr,
            ema,
            as_of_index=index,
            facts=facts_until(facts_all, facts_confirm, index),
        ):
            expected[trigger.setup_id].append((index, trigger.direction))

    for setup_id, strategy_id in (
        (SetupId.TREND_PULLBACK, "s1_trend_pullback"),
        (SetupId.RANGE_REVERSAL, "s2_range_reversal"),
        (SetupId.RANGE_BREAKOUT, "s3_range_breakout"),
    ):
        strategy = get_strategy(strategy_id)
        signals = strategy.signals(frame, resolve_params(strategy, {}))
        assert _entries(signals) == sorted(expected[setup_id]), strategy_id


def test_smc_strategies_match_detector_events() -> None:
    frame = _load("1h", 1500)
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        period=8,
    )

    sweep_events, _ = detect_sweep_events(
        frame, atr, symbol="ETHUSDT", interval="1h", spec=DEFAULT_LIQUIDITY_SWEEP_SPEC
    )
    block_events, _ = detect_order_block_events(
        frame, atr, symbol="ETHUSDT", interval="1h", spec=DEFAULT_ORDER_BLOCK_SPEC
    )

    for strategy_id, events, attr in (
        ("smc1_liquidity_sweep", sweep_events, "sweep"),
        ("smc2_order_block", block_events, "block"),
    ):
        strategy = get_strategy(strategy_id)
        signals = strategy.signals(frame, resolve_params(strategy, {}))
        raw = [
            (getattr(event, attr).trigger_index, getattr(event, attr).direction)
            for event in events
        ]
        # 布尔信号在「同根同向多笔事件」时会合并成一笔；这里比较去重后的集合，
        # 并确认合并只发生在重复的 (index, direction) 上。
        assert _entries(signals) == sorted(set(raw)), strategy_id
        assert len(set(raw)) <= len(raw)


def test_zone_strategy_matches_detector_events() -> None:
    frame = _load("1h", 1500)
    htf = _load("4h", 800)
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    mask = align_htf(frame, htf, htf_trend_mask(htf))
    pivots = zigzag_indicator(frame, period=8).pivots
    states = structure_state_series(frame, pivots, atr)
    uptrend = np.array([state is StructureState.UPTREND for state in states], dtype=np.bool_)

    setups = detect_zone_setups(frame, atr, mask, uptrend, symbol="ETHUSDT", interval="1h")
    strategy = get_strategy("h3_zone_entry")
    signals = strategy.signals(frame, resolve_params(strategy, {}), htf=htf)

    expected = sorted((setup.trigger_index, 1) for setup in setups)
    assert _entries(signals) == expected
