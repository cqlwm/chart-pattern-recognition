"""ORB-NY 诊断报告：汇总、季度 bootstrap、安慰剂 lift 与升级闸门。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.session_range import (
    DEFAULT_ORB_SPEC,
    OrbBreakout,
    OrbTrade,
    SessionRange,
)
from chart_pattern_recognition.evaluation.orb_report import (
    OrbCoverage,
    OrbGate,
    OrbLift,
    OrbSummary,
    decide_verdict,
    evaluate_gate,
    load_bars,
    main,
    placebo_lift,
    quarterly_bootstrap_ci,
    render_markdown,
    summarize_trades,
)


def _trade(
    *,
    session: str = "ny",
    symbol: str = "BTCUSDT",
    year: int = 2025,
    month: int = 1,
    r_net: float = 1.0,
    outcome: BarrierKind = BarrierKind.TARGET,
    reward_r: float = 2.0,
) -> OrbTrade:
    session_range = SessionRange(
        session_date=date(year, month, 15),
        upper=110.0,
        lower=90.0,
        start_index=0,
        end_index=11,
        bars=12,
    )
    entry_time = int(datetime(year, month, 15, 14, 30, tzinfo=UTC).timestamp())
    breakout = OrbBreakout(
        range=session_range,
        direction=1,
        entry_index=12,
        entry_time=entry_time,
        entry_price=100.0,
        stop_price=90.0,
        risk=10.0,
        risk_atr=1.0,
    )
    return OrbTrade(
        symbol=symbol,
        session=session,
        breakout=breakout,
        reward_r=reward_r,
        outcome=outcome,
        exit_index=13,
        exit_time=entry_time + 300,
        exit_price=110.0,
        r_gross=r_net + 0.02,
        r_net=r_net,
        cost_r=0.02,
        bars_held=1,
    )


def _summary(
    *,
    session: str,
    reward_r: float = 2.0,
    n: int = 0,
    mean_r_net: float | None = None,
    win_rate: float | None = None,
    ci_low: float | None = None,
    breadth: int = 0,
    y2025_mean_r: float | None = None,
    y2026_mean_r: float | None = None,
) -> OrbSummary:
    return OrbSummary(
        session=session,
        reward_r=reward_r,
        n=n,
        wins=0,
        win_rate=win_rate,
        mean_r_net=mean_r_net,
        mean_cost_r=0.02,
        ci_low=ci_low,
        ci_high=None,
        breadth=breadth,
        symbols=8,
        y2025_n=0,
        y2025_win_rate=None,
        y2025_mean_r=y2025_mean_r,
        y2026_n=0,
        y2026_win_rate=None,
        y2026_mean_r=y2026_mean_r,
    )


def _lift(
    *,
    reward_r: float = 2.0,
    mean_r_lift: float | None = 0.1,
    win_rate_lift: float | None = 0.05,
) -> OrbLift:
    return OrbLift(
        reward_r=reward_r,
        ny_mean_r_net=0.3,
        placebo_mean_r_net=0.2,
        mean_r_lift=mean_r_lift,
        ny_win_rate=0.55,
        placebo_win_rate=0.5,
        win_rate_lift=win_rate_lift,
    )


def _gate(
    *,
    passed: bool = True,
    beats_placebo: bool = True,
    n_ok: bool = True,
    breadth_ok: bool = True,
    sign_consistent: bool = True,
) -> OrbGate:
    return OrbGate(
        reward_r=2.0,
        n_ok=n_ok,
        mean_positive=True,
        ci_positive=True,
        breadth_ok=breadth_ok,
        beats_placebo=beats_placebo,
        sign_consistent=sign_consistent,
        passed=passed,
    )


def test_summarize_counts_rates_and_years() -> None:
    trades = [
        _trade(symbol="BTCUSDT", year=2025, month=1, r_net=1.972),
        _trade(symbol="ETHUSDT", year=2025, month=4, r_net=1.972),
        _trade(symbol="BTCUSDT", year=2025, month=7, r_net=-1.028, outcome=BarrierKind.STOP),
        _trade(symbol="SOLUSDT", year=2026, month=1, r_net=1.972),
        _trade(symbol="SOLUSDT", year=2026, month=4, r_net=-1.028, outcome=BarrierKind.STOP),
        _trade(symbol="BTCUSDT", year=2026, month=7, r_net=-1.028, outcome=BarrierKind.STOP),
    ]

    summary = summarize_trades(
        trades,
        session="ny",
        reward_r=2.0,
        breadth_min_n=1,
        n_boot=200,
        seed=7,
    )

    assert summary.n == 6
    assert summary.wins == 3
    assert summary.win_rate == pytest.approx(0.5)
    assert summary.mean_r_net == pytest.approx(0.472)
    assert summary.mean_cost_r == pytest.approx(0.02)
    assert summary.breadth == 2, "ETH 与 SOL 的品种均值为正"
    assert summary.symbols == 3
    assert summary.y2025_n == 3
    assert summary.y2025_win_rate == pytest.approx(2 / 3)
    assert summary.y2025_mean_r == pytest.approx(0.972)
    assert summary.y2026_n == 3
    assert summary.y2026_win_rate == pytest.approx(1 / 3)
    assert summary.y2026_mean_r == pytest.approx(-0.028)
    assert summary.ci_low is not None
    assert summary.ci_high is not None
    assert summary.mean_r_net is not None
    assert summary.ci_low <= summary.mean_r_net <= summary.ci_high


def test_summarize_filters_session_and_reward() -> None:
    trades = [
        _trade(session="ny", reward_r=2.0),
        _trade(session="ny", reward_r=1.0),
        _trade(session="pre_ny", reward_r=2.0),
    ]

    summary = summarize_trades(trades, session="ny", reward_r=2.0)

    assert summary.n == 1
    assert summary.symbols == 1


def test_summarize_empty_trades() -> None:
    summary = summarize_trades([], session="ny", reward_r=2.0)

    assert summary.n == 0
    assert summary.wins == 0
    assert summary.win_rate is None
    assert summary.mean_r_net is None
    assert summary.mean_cost_r is None
    assert summary.ci_low is None and summary.ci_high is None
    assert summary.breadth == 0
    assert summary.symbols == 0
    assert summary.y2025_mean_r is None
    assert summary.y2026_mean_r is None


def test_quarterly_bootstrap_ci_identical_values() -> None:
    trades = [
        _trade(month=1, r_net=1.0),
        _trade(month=4, r_net=1.0),
        _trade(month=7, r_net=1.0),
        _trade(month=10, r_net=1.0),
    ]

    low, high = quarterly_bootstrap_ci(trades, n_boot=200, seed=7)

    assert low == pytest.approx(1.0)
    assert high == pytest.approx(1.0)


def test_quarterly_bootstrap_ci_single_quarter_returns_mean() -> None:
    trades = [
        _trade(month=1, r_net=1.0),
        _trade(month=2, r_net=-1.0),
        _trade(month=3, r_net=0.0),
    ]

    low, high = quarterly_bootstrap_ci(trades, n_boot=200, seed=7)

    assert low == pytest.approx(0.0)
    assert high == pytest.approx(0.0)


def test_quarterly_bootstrap_ci_empty() -> None:
    assert quarterly_bootstrap_ci([], n_boot=10, seed=7) == (None, None)


def test_placebo_lift_uses_average_of_three_sessions() -> None:
    summaries = [
        _summary(session="ny", n=300, mean_r_net=0.5, win_rate=0.6),
        _summary(session="pre_ny", n=300, mean_r_net=0.2, win_rate=0.4),
        _summary(session="post_ny", n=300, mean_r_net=0.1, win_rate=0.5),
        _summary(session="london", n=300, mean_r_net=0.3, win_rate=0.3),
    ]

    lift = placebo_lift(summaries, reward_r=2.0)

    assert lift.ny_mean_r_net == pytest.approx(0.5)
    assert lift.placebo_mean_r_net == pytest.approx(0.2)
    assert lift.mean_r_lift == pytest.approx(0.3)
    assert lift.placebo_win_rate == pytest.approx(0.4)
    assert lift.win_rate_lift == pytest.approx(0.2)


def test_placebo_lift_without_ny_returns_none() -> None:
    summaries = [_summary(session="pre_ny", mean_r_net=0.2, win_rate=0.4)]

    lift = placebo_lift(summaries, reward_r=2.0)

    assert lift.ny_mean_r_net is None
    assert lift.mean_r_lift is None
    assert lift.win_rate_lift is None


def test_gate_passes_all_conditions() -> None:
    ny = _summary(
        session="ny",
        n=250,
        mean_r_net=0.2,
        win_rate=0.55,
        ci_low=0.05,
        breadth=6,
        y2025_mean_r=0.1,
        y2026_mean_r=0.3,
    )

    gate = evaluate_gate(ny, _lift(mean_r_lift=0.1))

    assert gate.n_ok
    assert gate.mean_positive
    assert gate.ci_positive
    assert gate.breadth_ok
    assert gate.beats_placebo
    assert gate.sign_consistent
    assert gate.passed


def test_gate_fails_without_placebo_lift() -> None:
    ny = _summary(
        session="ny",
        n=250,
        mean_r_net=0.2,
        ci_low=0.05,
        breadth=6,
        y2025_mean_r=0.1,
        y2026_mean_r=0.3,
    )

    gate = evaluate_gate(ny, _lift(mean_r_lift=-0.01))

    assert not gate.beats_placebo
    assert not gate.passed


def test_gate_fails_when_years_disagree() -> None:
    ny = _summary(
        session="ny",
        n=250,
        mean_r_net=0.2,
        ci_low=0.05,
        breadth=6,
        y2025_mean_r=0.1,
        y2026_mean_r=-0.3,
    )

    gate = evaluate_gate(ny, _lift())

    assert not gate.sign_consistent
    assert not gate.passed


def test_gate_fails_on_sample_and_breadth() -> None:
    ny = _summary(
        session="ny",
        n=199,
        mean_r_net=0.2,
        ci_low=0.05,
        breadth=4,
        y2025_mean_r=0.1,
        y2026_mean_r=0.3,
    )

    gate = evaluate_gate(ny, _lift())

    assert not gate.n_ok
    assert not gate.breadth_ok
    assert not gate.passed


def test_gate_fails_when_ci_touches_zero() -> None:
    ny = _summary(
        session="ny",
        n=250,
        mean_r_net=0.2,
        ci_low=0.0,
        breadth=6,
        y2025_mean_r=0.1,
        y2026_mean_r=0.3,
    )

    gate = evaluate_gate(ny, _lift())

    assert not gate.ci_positive
    assert not gate.passed


def test_verdict_kills_without_placebo_lift() -> None:
    ny = _summary(session="ny", n=300, mean_r_net=0.2, ci_low=0.05)
    gate = _gate(passed=False, beats_placebo=False)

    assert "KILLED" in decide_verdict(ny, _lift(mean_r_lift=-0.1), gate)


def test_verdict_holds_when_sample_is_insufficient() -> None:
    ny = _summary(session="ny", n=50, mean_r_net=0.2, ci_low=0.05)
    gate = _gate(passed=False, n_ok=False)

    assert "HOLD" in decide_verdict(ny, _lift(), gate)


def test_verdict_passes_when_all_gates_hold() -> None:
    ny = _summary(session="ny", n=300, mean_r_net=0.2, ci_low=0.05)
    gate = _gate()

    assert "PASS" in decide_verdict(ny, _lift(), gate)


def test_render_markdown_contains_rules_and_verdict() -> None:
    summaries = [
        _summary(session="ny", n=300, mean_r_net=0.2, win_rate=0.55, ci_low=0.05),
        _summary(session="pre_ny", n=300, mean_r_net=0.1, win_rate=0.5),
        _summary(session="post_ny", n=300, mean_r_net=0.05, win_rate=0.45),
        _summary(session="london", n=300, mean_r_net=0.0, win_rate=0.4),
    ]

    markdown = render_markdown(
        market="usdm",
        generated_at="2026-12-10 00:00 UTC",
        sessions=(DEFAULT_ORB_SPEC,),
        coverages=[
            OrbCoverage(
                session="ny",
                symbol="BTCUSDT",
                days=500,
                ranges=480,
                entries=300,
            )
        ],
        summaries=summaries,
        lifts=[_lift()],
        gates=[_gate()],
        verdict_text="PASS（旧样本诊断；需 forward 确认）",
    )

    assert "# 纽约开盘区间突破" in markdown
    assert "## 覆盖" in markdown
    assert "## 升级门槛" in markdown
    assert "PASS（旧样本诊断；需 forward 确认）" in markdown
    assert "09:30" in markdown
    assert "14bp" in markdown


def _write_synthetic_symbol(directory: Path, symbol: str) -> None:
    start = int(datetime(2025, 1, 6, tzinfo=UTC).timestamp())
    n = 5 * 288
    times = start + np.arange(n, dtype=np.int64) * 300
    frame = pd.DataFrame(
        {
            "time": times,
            "open": np.full(n, 95.0, dtype=np.float64),
            "high": np.full(n, 100.0, dtype=np.float64),
            "low": np.full(n, 90.0, dtype=np.float64),
            "close": np.full(n, 95.0, dtype=np.float64),
            "volume": np.full(n, 1.0, dtype=np.float64),
        }
    )
    for day in range(5):
        base = day * 288
        frame.loc[base + 187, "high"] = 101.5
        frame.loc[base + 187, "low"] = 95.0
        frame.loc[base + 187, "close"] = 101.0
        frame.loc[base + 188, "high"] = 124.0
        frame.loc[base + 188, "low"] = 100.0
        frame.loc[base + 188, "close"] = 123.0
    directory.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(directory / f"{symbol}_5m.parquet", index=False)


def test_main_writes_report(tmp_path: Path) -> None:
    kline_dir = tmp_path / "klines" / "usdm"
    _write_synthetic_symbol(kline_dir, "BTCUSDT")
    output_dir = tmp_path / "out"

    code = main(
        [
            "--data-dir",
            str(tmp_path),
            "--output-dir",
            str(output_dir),
            "--symbols",
            "BTCUSDT",
        ]
    )

    assert code == 0
    markdown_path = output_dir / "ORB_NY_usdm_5m.md"
    json_path = output_dir / "ORB_NY_usdm_5m.json"
    assert markdown_path.exists()
    assert json_path.exists()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["market"] == "usdm"
    assert len(payload["summaries"]) == 12
    ny_2r = next(
        item
        for item in payload["summaries"]
        if item["session"] == "ny" and item["reward_r"] == 2.0
    )
    assert ny_2r["n"] == 5
    assert ny_2r["wins"] == 5
    assert "KILLED" in markdown_path.read_text(encoding="utf-8") or "HOLD" in (
        markdown_path.read_text(encoding="utf-8")
    )


def test_load_bars_missing_returns_none(tmp_path: Path) -> None:
    from chart_pattern_recognition.core.instruments import Market

    assert load_bars(tmp_path, "BTCUSDT", "5m", Market.USDM) is None
