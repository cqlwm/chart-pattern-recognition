"""L4 执行成本：点差快照、止损穿价、重定价。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.evaluation import execution_cost as ec


def _bars(
    open_: list[float], high: list[float], low: list[float], close: list[float],
    atr: float,
) -> ec.Bars:
    n = len(close)
    return ec.Bars(
        times=np.arange(n, dtype=np.int64),
        open=np.asarray(open_, dtype=np.float64),
        high=np.asarray(high, dtype=np.float64),
        low=np.asarray(low, dtype=np.float64),
        close=np.asarray(close, dtype=np.float64),
        atr=np.full(n, atr, dtype=np.float64),
    )


def test_spread_bp_uses_mid_price() -> None:
    assert ec.spread_bp(bid=100.0, ask=100.02) == pytest.approx(2.0, abs=1e-3)
    assert ec.spread_bp(bid=100.0, ask=100.0) == pytest.approx(0.0)


def test_spread_bp_rejects_crossed_or_invalid() -> None:
    with pytest.raises(ValueError):
        ec.spread_bp(bid=100.0, ask=99.9)
    with pytest.raises(ValueError):
        ec.spread_bp(bid=0.0, ask=1.0)


def test_parse_quotes_filters_symbols_and_sorts() -> None:
    payload = [
        {"symbol": "ETHUSDT", "bidPrice": "2000.0", "askPrice": "2000.2",
         "time": 10},
        {"symbol": "BTCUSDT", "bidPrice": "50000.0", "askPrice": "50001.0",
         "time": 11},
        {"symbol": "OTHERUSDT", "bidPrice": "1.0", "askPrice": "1.1",
         "time": 12},
    ]

    quotes = ec.parse_quotes(payload, ("BTCUSDT", "ETHUSDT"))

    assert [item.symbol for item in quotes] == ["BTCUSDT", "ETHUSDT"]
    assert quotes[0].bid == pytest.approx(50_000.0)
    assert quotes[1].time == 10


def test_stop_gap_counts_open_gap_beyond_stop() -> None:
    # 空单：入场 100、止损 102（2 ATR × 1）；下一根跳空开在 103
    bars = _bars(
        [100.0, 103.0, 103.0],
        [100.0, 104.0, 104.0],
        [100.0, 102.0, 102.0],
        [100.0, 103.0, 103.0],
        1.0,
    )

    gap = ec.stop_gap_bp(bars, 0, -1, stop_atr=2.0, horizon=5)

    assert gap == pytest.approx((103.0 - 102.0) / 102.0 * 10_000.0)


def test_stop_gap_is_zero_when_bar_opens_before_stop() -> None:
    # 空单：止损 102；下一根开 101，盘中最高 102.5
    bars = _bars(
        [100.0, 101.0, 101.0],
        [100.0, 102.5, 102.5],
        [100.0, 100.5, 100.5],
        [100.0, 101.0, 101.0],
        1.0,
    )

    gap = ec.stop_gap_bp(bars, 0, -1, stop_atr=2.0, horizon=5)

    assert gap == pytest.approx(0.0)


def test_stop_gap_returns_none_when_target_hit_first() -> None:
    # 空单：目标 98、止损 102；下一根先跌到 97
    bars = _bars(
        [100.0, 99.0, 99.0],
        [100.0, 99.0, 99.0],
        [100.0, 97.0, 97.0],
        [100.0, 97.0, 97.0],
        1.0,
    )

    assert ec.stop_gap_bp(bars, 0, -1, stop_atr=2.0, horizon=5) is None


def test_reprice_net_r_subtracts_extra_cost_in_r() -> None:
    # 24bp 额外成本、止损 2.4% → 0.1R
    value = ec.reprice_net_r(r_net=0.288, extra_bp=24.0, stop_pct=0.024)

    assert value == pytest.approx(0.288 - 0.1)


def test_scenario_rows_differ_between_taker_and_maker_entry() -> None:
    rows = ec.scenario_rows(
        base_r=0.288, stop_pct=0.024, spread_p50=1.5, gap_p50=6.0
    )

    assert [row.name for row in rows] == ["baseline", "taker", "maker_entry"]
    assert rows[0].net_r == pytest.approx(0.288)
    assert rows[1].net_r < rows[0].net_r
    assert rows[2].net_r > rows[1].net_r


def test_render_marks_paper_and_lists_scenarios() -> None:
    report = ec.ExecutionReport(
        quotes=(
            ec.BookTicker(
                symbol="BTCUSDT", bid=50_000.0, ask=50_001.0, time=1
            ),
        ),
        gaps={
            "BTCUSDT": ec.GapStats(
                symbol="BTCUSDT",
                n=10,
                gap_p50=0.0,
                gap_p90=4.0,
                gap_share=0.2,
                over_p50=8.0,
                over_p90=30.0,
            )
        },
        rows=(
            ec.ScenarioRow(
                name="baseline", extra_bp=0.0, net_r=0.288, note="14bp"
            ),
        ),
        base_r=0.288,
        stop_pct=0.024,
        n_samples=207,
        generated_at="2026-12-08T00:00:00+00:00",
    )

    text = ec.render_markdown(report)

    assert "L4 执行成本" in text
    assert "不是证据" in text
    assert "BTCUSDT" in text
    assert "baseline" in text
