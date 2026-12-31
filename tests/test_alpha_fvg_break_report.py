"""`evaluation/alpha_fvg_break_report.py` 的汇总与渲染测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.alpha_fvg_break_report import (
    COST,
    GroupSummary,
    Study,
    render_markdown,
    spec_hash,
    summarize_group,
    summarize_symbol,
)
from chart_pattern_recognition.strategy.contracts import ExitKind, StrategyTrade


def _frame(bars: int = 100) -> pd.DataFrame:
    start = int(pd.Timestamp("2025-01-01", tz="UTC").timestamp())
    times = start + np.arange(bars, dtype=np.int64) * 300
    close = np.full(bars, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(bars, 10.0),
        }
    )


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
        market=Market.USDM,
        direction=direction,
        entry_index=0,
        exit_index=bars,
        entry_time=entry_time,
        exit_time=entry_time + bars * 300,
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


def test_summarize_symbol_computes_r_exits_and_split() -> None:
    frame = _frame(100)
    start = int(frame["time"].iloc[0])
    split_time = int(frame["time"].iloc[70])
    trades = [
        _trade(
            symbol="BTCUSDT",
            entry_time=start + 300,
            direction=1,
            exit_kind=ExitKind.SIGNAL,
            exit_price=106.0,
        ),
        _trade(
            symbol="BTCUSDT",
            entry_time=split_time + 300,
            direction=1,
            exit_kind=ExitKind.STOP,
            exit_price=98.0,
        ),
        _trade(
            symbol="BTCUSDT",
            entry_time=split_time + 600,
            direction=-1,
            exit_kind=ExitKind.SIGNAL,
            exit_price=94.0,
        ),
    ]

    result = summarize_symbol("BTCUSDT", "majors", frame, trades)

    assert result.n == 3
    assert result.n_long == 2
    assert result.n_short == 1
    assert result.n_stop == 1
    assert result.n_signal == 2
    assert result.win_rate == pytest.approx(2 / 3)
    assert result.train_n == 1, "entry_time < split_time 归 train"
    assert result.holdout_n == 2
    expected = float(np.mean([trade.r_net for trade in trades if trade.r_net is not None]))
    assert result.mean_r == pytest.approx(expected)
    assert result.total_r == pytest.approx(
        float(sum(trade.r_net for trade in trades if trade.r_net is not None))
    )
    assert result.ci_low <= result.ci_high
    assert result.max_drawdown_r <= 0.0


def test_summarize_symbol_without_trades_returns_zeros() -> None:
    result = summarize_symbol("BTCUSDT", "majors", _frame(100), [])

    assert result.n == 0
    assert result.mean_r == 0.0
    assert result.win_rate == 0.0
    assert result.ci_low == 0.0
    assert result.ci_high == 0.0
    assert result.train_n == 0
    assert result.holdout_n == 0


def test_summarize_group_pools_trades_and_counts_breadth() -> None:
    frame = _frame(100)
    start = int(frame["time"].iloc[0])
    split_time = int(frame["time"].iloc[70])
    btc = [
        _trade(
            symbol="BTCUSDT",
            entry_time=start + 300,
            direction=1,
            exit_kind=ExitKind.SIGNAL,
            exit_price=106.0,
        ),
    ]
    eth = [
        _trade(
            symbol="ETHUSDT",
            entry_time=start + 600,
            direction=-1,
            exit_kind=ExitKind.STOP,
            exit_price=104.0,
        ),
    ]
    results = [
        summarize_symbol("BTCUSDT", "majors", frame, btc),
        summarize_symbol("ETHUSDT", "majors", frame, eth),
    ]

    group = summarize_group(
        "majors",
        results,
        {"BTCUSDT": btc, "ETHUSDT": eth},
        {"BTCUSDT": split_time, "ETHUSDT": split_time},
    )

    assert group.n == 2
    assert group.n_symbols == 2
    assert group.positive_symbols == 1, "只有 BTC 的净 R 均值为正"
    pooled = [t.r_net for t in btc + eth if t.r_net is not None]
    assert group.mean_r == pytest.approx(float(np.mean(pooled)))
    assert group.total_r == pytest.approx(float(sum(pooled)))


def test_spec_hash_is_stable_and_sensitive_to_params() -> None:
    params = {"atr_period": 8.0, "atr_multiple": 1.0, "htf_minutes": 1440.0}
    first = spec_hash(params, ("BTCUSDT", "ETHUSDT"), "2025-01-01", "2026-12-19")
    second = spec_hash(dict(params), ("BTCUSDT", "ETHUSDT"), "2025-01-01", "2026-12-19")
    changed = spec_hash(
        {**params, "atr_period": 9.0},
        ("BTCUSDT", "ETHUSDT"),
        "2025-01-01",
        "2026-12-19",
    )

    assert first == second
    assert first != changed


def test_render_markdown_contains_groups_symbols_and_exploratory_note() -> None:
    frame = _frame(100)
    start = int(frame["time"].iloc[0])
    trades = [
        _trade(
            symbol="BTCUSDT",
            entry_time=start + 300,
            direction=1,
            exit_kind=ExitKind.SIGNAL,
            exit_price=106.0,
        ),
    ]
    result = summarize_symbol("BTCUSDT", "majors", frame, trades)
    split_time = int(frame["time"].iloc[70])
    group = summarize_group(
        "majors",
        [result],
        {"BTCUSDT": trades},
        {"BTCUSDT": split_time},
    )
    study = Study(
        spec_hash="abc123",
        start="2025-01-01",
        end="2026-12-19",
        params={"atr_period": 8.0, "htf_minutes": 1440.0},
        symbols=("BTCUSDT",),
        results=(result,),
        groups=(group,),
    )

    markdown = render_markdown(study)

    assert "探索性" in markdown
    assert "BTCUSDT" in markdown
    assert "majors" in markdown
    assert "5m" in markdown and "1d" in markdown
    assert "abc123" in markdown


def test_render_markdown_handles_empty_study() -> None:
    empty_group = GroupSummary(
        name="majors",
        n_symbols=0,
        n=0,
        n_long=0,
        n_short=0,
        mean_r=0.0,
        median_r=0.0,
        total_r=0.0,
        win_rate=0.0,
        ci_low=0.0,
        ci_high=0.0,
        positive_symbols=0,
        n_stop=0,
        n_signal=0,
        train_n=0,
        train_mean_r=0.0,
        holdout_n=0,
        holdout_mean_r=0.0,
        max_drawdown_r=0.0,
    )
    study = Study(
        spec_hash="abc123",
        start="2025-01-01",
        end="2026-12-19",
        params={},
        symbols=(),
        results=(),
        groups=(empty_group,),
    )

    markdown = render_markdown(study)

    assert "无可用成交" in markdown
