"""`evaluation/alpha_double_break_fvg_report.py` 的数据与汇总测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.alpha_double_break_fvg_report import (
    COST,
    fvg_effect,
    resample_5m_to_15m,
    summarize_arm,
)
from chart_pattern_recognition.strategy.contracts import ExitKind, StrategyTrade


def _five_minute_frame(bars: int) -> pd.DataFrame:
    """从 2025-01-01 00:00 UTC 起的连续 5m K 线。"""
    start = int(pd.Timestamp("2025-01-01", tz="UTC").timestamp())
    rows: list[dict[str, float | int]] = []
    for index in range(bars):
        base = 100.0 + index
        rows.append(
            {
                "time": start + index * 300,
                "open": base,
                "high": base + 1.0,
                "low": base - 0.5,
                "close": base + 0.5,
                "volume": float(index + 1),
            }
        )
    return pd.DataFrame(rows)


def test_resample_5m_to_15m_aggregates_ohlc_and_volume() -> None:
    frame = _five_minute_frame(6)

    out = resample_5m_to_15m(frame)

    assert len(out) == 2
    first = out.iloc[0]
    assert first["open"] == pytest.approx(100.0)
    assert first["high"] == pytest.approx(103.0)
    assert first["low"] == pytest.approx(99.5)
    assert first["close"] == pytest.approx(102.5)
    assert first["volume"] == pytest.approx(1.0 + 2.0 + 3.0)
    second = out.iloc[1]
    assert second["open"] == pytest.approx(103.0)
    assert second["high"] == pytest.approx(106.0)
    assert second["low"] == pytest.approx(102.5)
    assert second["close"] == pytest.approx(105.5)
    assert second["volume"] == pytest.approx(4.0 + 5.0 + 6.0)
    assert out["time"].tolist() == [
        int(pd.Timestamp("2025-01-01", tz="UTC").timestamp()),
        int(pd.Timestamp("2025-01-01 00:15", tz="UTC").timestamp()),
    ]


def test_resample_5m_to_15m_drops_incomplete_bucket() -> None:
    frame = _five_minute_frame(4)

    out = resample_5m_to_15m(frame)

    assert len(out) == 1, "第二个 15m 桶只有 1 根 5m，必须丢弃"


def _trade(
    *,
    symbol: str,
    entry_time: int,
    direction: int,
    exit_kind: ExitKind,
    entry: float = 100.0,
    exit_price: float = 106.0,
    risk: float = 2.0,
    bars: int = 4,
) -> StrategyTrade:
    gross = direction * (exit_price / entry - 1.0)
    net = gross - COST.round_trip
    r_gross = direction * (exit_price - entry) / risk
    r_net = r_gross - entry * COST.round_trip / risk
    return StrategyTrade(
        symbol=symbol,
        market=Market.SPOT,
        direction=direction,
        entry_index=0,
        exit_index=bars,
        entry_time=entry_time,
        exit_time=entry_time + bars * 900,
        entry_price=entry,
        exit_price=exit_price,
        bars=bars,
        gross=gross,
        net=net,
        notional=1.0,
        mfe=0.1,
        mae=-0.05,
        risk=risk,
        r_gross=r_gross,
        r_net=r_net,
        exit_kind=exit_kind,
    )


def test_summarize_arm_counts_exits_cost_and_split() -> None:
    trades = [
        _trade(
            symbol="BTCUSDT",
            entry_time=1_000,
            direction=1,
            exit_kind=ExitKind.TARGET,
            exit_price=106.0,
        ),
        _trade(
            symbol="BTCUSDT",
            entry_time=2_000,
            direction=1,
            exit_kind=ExitKind.STOP,
            exit_price=98.0,
        ),
        _trade(
            symbol="ETHUSDT",
            entry_time=3_000,
            direction=-1,
            exit_kind=ExitKind.REVERSE,
            exit_price=104.0,
        ),
        _trade(
            symbol="ETHUSDT",
            entry_time=4_000,
            direction=-1,
            exit_kind=ExitKind.TARGET,
            exit_price=94.0,
        ),
    ]

    summary = summarize_arm(
        "fvg_on_3r",
        fvg_enabled=1,
        target_rr=3.0,
        trades=trades,
        split_time=3_000,
    )

    assert summary.n == 4
    assert summary.target_rate == pytest.approx(0.5)
    assert summary.stop_rate == pytest.approx(0.25)
    assert summary.reverse_rate == pytest.approx(0.25)
    assert summary.n_long == 2
    assert summary.n_short == 2
    assert summary.positive_symbols == 2
    assert summary.cost_r_median == pytest.approx(100.0 * COST.round_trip / 2.0)
    assert summary.train_n == 2, "entry_time < split_time 的两笔归 train"
    assert summary.holdout_n == 2
    expected = float(np.mean([trade.r_net for trade in trades if trade.r_net is not None]))
    assert summary.mean_r == pytest.approx(expected)


def test_fvg_effect_reports_positive_lift() -> None:
    on = [
        _trade(
            symbol="BTCUSDT",
            entry_time=1_000,
            direction=1,
            exit_kind=ExitKind.TARGET,
            exit_price=106.0,
        ),
        _trade(
            symbol="ETHUSDT",
            entry_time=2_000,
            direction=1,
            exit_kind=ExitKind.TARGET,
            exit_price=106.0,
        ),
    ]
    off = [
        _trade(
            symbol="BTCUSDT",
            entry_time=1_000,
            direction=1,
            exit_kind=ExitKind.STOP,
            exit_price=98.0,
        ),
        _trade(
            symbol="ETHUSDT",
            entry_time=2_000,
            direction=1,
            exit_kind=ExitKind.STOP,
            exit_price=98.0,
        ),
    ]

    effect = fvg_effect("3r", on, off)

    assert effect.n_on == 2
    assert effect.n_off == 2
    assert effect.lift > 0.0
    assert effect.ci_low == pytest.approx(effect.lift, abs=1e-9), (
        "两组各自无方差时，bootstrap 差值应恒等于 lift"
    )
