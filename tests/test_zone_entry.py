"""H3 区间入场：因果对齐、几何、屏障与成本。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.zone_entry import (
    DEFAULT_ZONE_ENTRY_SPEC,
    ZoneEntrySpec,
    align_htf,
    detect_zone_setups,
    htf_trend_mask,
    simulate_zone_trade,
)


def _frame(
    rows: list[tuple[float, float, float]],
    *,
    start_time: int = 1_700_000_000,
    step: int = 3600,
) -> pd.DataFrame:
    time = np.arange(len(rows), dtype=np.int64) * step + start_time
    return pd.DataFrame(
        {
            "time": time,
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[0] for r in rows],
            "volume": np.full(len(rows), 1000.0),
        }
    )


def _setup_rows() -> list[tuple[float, float, float]]:
    """一根宽幅下探定出腿低，随后窄幅上推，最后回撤到 40%。"""
    rows: list[tuple[float, float, float]] = [
        (100.0, 101.0, 99.0),
        (100.0, 101.0, 99.0),
        (100.0, 101.0, 99.0),
        (96.0, 96.4, 95.0),
        (100.0, 100.4, 99.6),
    ]
    # 窄幅上推：每根都在创新高，但上一根的回调 < 1 ATR，腿低不被重置
    close = 102.0
    while close <= 110.0:
        rows.append((close, close + 0.2, close - 0.2))
        close = round(close + 0.4, 2)
    # 回撤：(110 - 104) / (110 - 95) = 0.40
    rows.append((107.0, 107.2, 106.8))
    rows.append((105.0, 105.2, 104.8))
    rows.append((104.2, 104.4, 104.0))
    rows.append((104.0, 104.2, 103.8))
    return rows


def _detect(rows: list[tuple[float, float, float]], *, htf: bool = True):
    frame = _frame(rows)
    atr = np.full(len(rows), 2.0, dtype=np.float64)
    mask = np.full(len(rows), htf, dtype=bool)
    return detect_zone_setups(
        frame,
        atr,
        mask,
        np.ones(len(rows), dtype=bool),
        symbol="TESTUSDT",
        interval="1h",
    )


def test_detects_single_setup_with_expected_geometry() -> None:
    setups = _detect(_setup_rows())

    assert len(setups) == 1, f"应该只触发一次，实际 {len(setups)}"
    setup = setups[0]
    assert setup.leg_high == pytest.approx(110.2)
    assert setup.leg_low == pytest.approx(95.0)
    assert setup.depth == pytest.approx((110.2 - 104.0) / (110.2 - 95.0), abs=1e-6)
    assert 0.382 <= setup.depth <= 0.618
    assert setup.leg_atr == pytest.approx((110.2 - 95.0) / 2.0)
    assert setup.entry_price == pytest.approx(104.2)
    assert setup.stop_price == pytest.approx(104.2 - 1.5 * 2.0)
    assert setup.target_price == pytest.approx(110.2 + (110.2 - 95.0))
    assert setup.r_multiple == pytest.approx(
        (setup.target_price - setup.entry_price) / setup.risk
    )


def test_no_setup_when_pullback_exceeds_band() -> None:
    rows = _setup_rows()[:-2] + [(99.0, 99.2, 98.8)]

    assert _detect(rows) == (), "回撤超过 61.8% 不应触发"


def test_no_setup_when_htf_is_not_uptrend() -> None:
    assert _detect(_setup_rows(), htf=False) == ()


def test_no_setup_when_low_timeframe_is_not_uptrend() -> None:
    frame = _frame(_setup_rows())
    atr = np.full(len(frame), 2.0, dtype=np.float64)

    setups = detect_zone_setups(
        frame,
        atr,
        np.ones(len(frame), dtype=bool),
        np.zeros(len(frame), dtype=bool),
        symbol="TESTUSDT",
        interval="1h",
    )

    assert setups == (), "1h 结构不是 uptrend 时不得触发"


def test_no_setup_when_leg_is_too_long() -> None:
    spec = ZoneEntrySpec(leg_max_atr=3.0)
    frame = _frame(_setup_rows())
    atr = np.full(len(frame), 2.0, dtype=np.float64)
    mask = np.ones(len(frame), dtype=bool)

    setups = detect_zone_setups(
        frame,
        atr,
        mask,
        np.ones(len(frame), dtype=bool),
        symbol="TESTUSDT",
        interval="1h",
        spec=spec,
    )

    assert setups == (), "腿长 7.5 ATR 超过上限 3 ATR"


def test_detection_is_deterministic() -> None:
    assert _detect(_setup_rows()) == _detect(_setup_rows())


def test_empty_input_returns_empty() -> None:
    frame = _frame([(100.0, 101.0, 99.0)])
    setups = detect_zone_setups(
        frame,
        np.full(1, 2.0),
        np.ones(1, dtype=bool),
        np.ones(1, dtype=bool),
        symbol="TESTUSDT",
        interval="1h",
    )

    assert setups == ()


def test_htf_mask_requires_price_above_rising_ema() -> None:
    n = 60
    closes = np.concatenate([np.linspace(100.0, 80.0, 30), np.linspace(80.0, 140.0, 30)])
    frame = pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 14400,
            "open": closes,
            "high": closes + 1.0,
            "low": closes - 1.0,
            "close": closes,
            "volume": np.full(n, 1000.0),
        }
    )

    mask = htf_trend_mask(frame, ema_period=10, slope_lookback=1)

    assert mask.dtype == np.bool_
    assert not mask[-1] or closes[-1] > closes[-2]
    assert not mask[0], "第一根没有 EMA，必须是 False"
    assert mask[-1], "价格在上升 EMA 上方应为 True"


def test_align_htf_uses_only_completed_bars() -> None:
    h1 = pd.DataFrame(
        {
            "time": np.arange(12, dtype=np.int64) * 3600,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1.0,
        }
    )
    h4 = pd.DataFrame({"time": np.arange(3, dtype=np.int64) * 14400})
    mask4 = np.array([False, True, False])

    aligned = align_htf(h1, h4, mask4)

    assert list(aligned[:4]) == [False, False, False, False], "第一小时没有已收盘 4h"
    assert list(aligned[4:8]) == [False, False, False, False], "用的是第 0 根 4h"
    assert list(aligned[8:]) == [True, True, True, True], "4h 收盘后才切换"


def test_simulate_hits_target() -> None:
    setup = _detect(_setup_rows())[0]
    frame = _frame(_setup_rows())
    rows = frame.to_dict("records")
    insert_at = setup.trigger_index + 1
    rows.insert(insert_at, {
        "time": int(frame["time"].iloc[insert_at - 1]) + 3600,
        "open": setup.entry_price,
        "high": setup.target_price + 1.0,
        "low": setup.entry_price,
        "close": setup.target_price,
        "volume": 1.0,
    })
    frame = pd.DataFrame(rows)

    outcome = simulate_zone_trade(frame, setup)

    assert outcome.outcome == "target"
    assert outcome.exit_price == pytest.approx(setup.target_price)
    assert outcome.r_gross == pytest.approx(setup.r_multiple)


def test_simulate_prefers_stop_on_same_bar() -> None:
    setup = _detect(_setup_rows())[0]
    frame = _frame(_setup_rows())
    rows = frame.to_dict("records")
    rows.append({
        "time": int(frame["time"].iloc[-1]) + 3600,
        "open": setup.entry_price,
        "high": setup.target_price + 1.0,
        "low": setup.stop_price - 1.0,
        "close": setup.entry_price,
        "volume": 1.0,
    })
    frame = pd.DataFrame(rows)

    outcome = simulate_zone_trade(frame, setup)

    assert outcome.outcome == "stop", "同根双触发按止损"
    assert outcome.r_gross == pytest.approx(-1.0)


def test_simulate_subtracts_costs() -> None:
    setup = _detect(_setup_rows())[0]
    frame = _frame(_setup_rows()).copy()
    idx = setup.trigger_index
    frame.loc[len(frame)] = {
        "time": int(frame["time"].iloc[idx]) + 3600,
        "open": setup.entry_price,
        "high": setup.target_price + 1.0,
        "low": setup.entry_price,
        "close": setup.target_price,
        "volume": 1.0,
    }

    outcome = simulate_zone_trade(frame, setup, fee=0.001, slippage=0.0005)

    cost = setup.entry_price * 2 * (0.001 + 0.0005) / setup.risk
    assert outcome.r_net == pytest.approx(outcome.r_gross - cost)


def test_default_spec_is_v1() -> None:
    assert DEFAULT_ZONE_ENTRY_SPEC.version == "zone-entry-v1"
    assert DEFAULT_ZONE_ENTRY_SPEC.depth_min == 0.382
    assert DEFAULT_ZONE_ENTRY_SPEC.depth_max == 0.618
    assert DEFAULT_ZONE_ENTRY_SPEC.stop_atr == 1.5
    assert DEFAULT_ZONE_ENTRY_SPEC.target_leg_mult == 1.0
