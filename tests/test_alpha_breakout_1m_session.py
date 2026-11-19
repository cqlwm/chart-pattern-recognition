from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from chart_pattern_recognition.evaluation.alpha_breakout_1m_session import (
    Session,
    annotate,
    boundary_exit_gross,
    cluster_bootstrap_ci,
    session_of,
    session_table,
    summarize_session,
)
from chart_pattern_recognition.evaluation.alpha_breakout_5m import Trade


def _ts(day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 5, day, hour, minute, tzinfo=UTC).timestamp())


def _trade(
    *,
    symbol: str = "BTCUSDT",
    direction: int = 1,
    entry_time: int = 0,
    exit_time: int = 60,
    gross: float = 0.001,
    bars: int = 1,
) -> Trade:
    return Trade(
        symbol=symbol,
        direction=direction,
        entry_time=entry_time,
        exit_time=exit_time,
        entry_price=100.0,
        exit_price=100.0 * (1.0 + gross * direction),
        entry_index=0,
        exit_index=bars,
        bars=bars,
        gross=gross,
        net=gross,
    )


def test_session_of_returns_expected_session_for_every_hour() -> None:
    expected = (
        [Session.ASIA] * 7
        + [Session.EUROPE] * 6
        + [Session.US] * 8
        + [Session.LATE] * 3
    )
    for hour, want in enumerate(expected):
        assert session_of(_ts(18, hour)) is want, f"{hour:02d}:00 UTC 应属于 {want}"


def test_session_of_boundaries_are_half_open() -> None:
    assert session_of(_ts(18, 6, 59)) is Session.ASIA
    assert session_of(_ts(18, 7, 0)) is Session.EUROPE
    assert session_of(_ts(18, 12, 59)) is Session.EUROPE
    assert session_of(_ts(18, 13, 0)) is Session.US
    assert session_of(_ts(18, 20, 59)) is Session.US
    assert session_of(_ts(18, 21, 0)) is Session.LATE
    assert session_of(_ts(18, 23, 59)) is Session.LATE
    assert session_of(_ts(19, 0, 0)) is Session.ASIA


def test_annotate_marks_cross_session_trades() -> None:
    rows = annotate(
        [
            _trade(entry_time=_ts(18, 10), exit_time=_ts(18, 10, 30)),
            _trade(entry_time=_ts(18, 6, 50), exit_time=_ts(18, 7, 10)),
        ]
    )

    assert rows[0].session is Session.EUROPE
    assert rows[0].exit_session is Session.EUROPE
    assert rows[0].cross_session is False
    assert rows[1].session is Session.ASIA
    assert rows[1].exit_session is Session.EUROPE
    assert rows[1].cross_session is True


def test_annotate_preserves_trade_payload() -> None:
    trade = _trade(
        symbol="ETHUSDT",
        direction=-1,
        entry_time=_ts(18, 15),
        exit_time=_ts(18, 15, 20),
        gross=-0.004,
        bars=20,
    )
    row = annotate([trade])[0]

    assert (row.symbol, row.direction, row.entry_time, row.exit_time) == (
        "ETHUSDT",
        -1,
        _ts(18, 15),
        _ts(18, 15, 20),
    )
    assert row.gross == pytest.approx(-0.004)
    assert row.bars == 20
    assert row.entry_hour == 15
    assert row.entry_date == "2026-05-18"
    assert row.entry_month == "2026-05"


def test_summarize_session_reports_counts_and_means() -> None:
    rows = annotate(
        [
            _trade(entry_time=_ts(18, 8), exit_time=_ts(18, 8, 5), gross=0.01, bars=5),
            _trade(entry_time=_ts(18, 8, 10), exit_time=_ts(18, 8, 15), gross=-0.02, bars=5),
            _trade(entry_time=_ts(18, 8, 20), exit_time=_ts(18, 8, 25), gross=0.03, bars=5),
        ]
    )

    stats = summarize_session(rows, Session.EUROPE, n_boot=200, seed=1)

    assert stats.trades == 3
    assert stats.wins == 2
    assert stats.win_rate == pytest.approx(2 / 3)
    assert stats.mean_gross == pytest.approx(0.02 / 3)
    assert stats.median_gross == pytest.approx(0.01)
    assert stats.total_gross == pytest.approx(0.02)
    assert stats.cross_share == 0.0
    assert stats.mean_bars == 5.0
    assert stats.median_bars == 5.0


def test_summarize_session_rejects_empty_selection() -> None:
    with pytest.raises(ValueError, match="没有"):
        summarize_session([], Session.US)


def test_summarize_session_cross_share_uses_exit_session() -> None:
    rows = annotate(
        [
            _trade(entry_time=_ts(18, 6, 0), exit_time=_ts(18, 6, 5)),
            _trade(entry_time=_ts(18, 6, 10), exit_time=_ts(18, 6, 15)),
            _trade(entry_time=_ts(18, 6, 50), exit_time=_ts(18, 7, 10)),
        ]
    )

    stats = summarize_session(rows, Session.ASIA, n_boot=100, seed=1)

    assert stats.cross_share == pytest.approx(1 / 3)


def test_summarize_session_ci_brackets_mean() -> None:
    rows = annotate(
        [
            _trade(entry_time=_ts(day, 15), exit_time=_ts(day, 15, 5), gross=gross)
            for day, gross in ((18, 0.01), (19, -0.005), (20, 0.02), (21, 0.0))
        ]
    )

    stats = summarize_session(rows, Session.US, n_boot=400, seed=3)

    assert stats.ci_low <= stats.mean_gross <= stats.ci_high


def test_session_table_keeps_fixed_order_and_skips_missing() -> None:
    rows = annotate(
        [
            _trade(entry_time=_ts(18, 2)),
            _trade(entry_time=_ts(18, 15)),
            _trade(entry_time=_ts(18, 15, 30)),
        ]
    )

    table = session_table(rows, n_boot=100, seed=1)

    assert [row.session for row in table] == [Session.ASIA, Session.US]


def test_session_table_on_empty_input_returns_nothing() -> None:
    assert session_table([], n_boot=10, seed=1) == ()


def test_cluster_bootstrap_ci_is_deterministic() -> None:
    dates = ["2026-05-18", "2026-05-18", "2026-05-19", "2026-05-19"]
    values = np.array([0.01, -0.01, 0.02, 0.00], dtype=np.float64)

    first = cluster_bootstrap_ci(dates, values, n_boot=500, seed=7)
    second = cluster_bootstrap_ci(dates, values, n_boot=500, seed=7)

    assert first == pytest.approx(second)


def test_cluster_bootstrap_ci_brackets_sample_mean() -> None:
    rng = np.random.default_rng(0)
    dates = [f"2026-05-{day:02d}" for day in range(1, 31) for _ in range(4)]
    values = rng.normal(0.001, 0.01, len(dates))

    ci_low, ci_high = cluster_bootstrap_ci(dates, values, n_boot=500, seed=3)

    mean = float(values.mean())
    assert ci_low <= mean <= ci_high


def test_cluster_bootstrap_ci_with_one_day_collapses_to_mean() -> None:
    dates = ["2026-05-18"] * 4
    values = np.array([0.01, 0.02, -0.01, 0.00], dtype=np.float64)

    ci_low, ci_high = cluster_bootstrap_ci(dates, values, n_boot=100, seed=1)

    assert ci_low == pytest.approx(float(values.mean()))
    assert ci_high == pytest.approx(float(values.mean()))


def test_cluster_bootstrap_ci_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="长度"):
        cluster_bootstrap_ci(
            ["2026-05-18"], np.array([0.01, 0.02], dtype=np.float64), n_boot=10, seed=1
        )


def test_cluster_bootstrap_ci_rejects_empty_input() -> None:
    with pytest.raises(ValueError, match="不能为空"):
        cluster_bootstrap_ci([], np.array([], dtype=np.float64), n_boot=10, seed=1)


def test_cluster_bootstrap_ci_rejects_non_positive_boot_count() -> None:
    with pytest.raises(ValueError, match="n_boot"):
        cluster_bootstrap_ci(
            ["2026-05-18"], np.array([0.01], dtype=np.float64), n_boot=0, seed=1
        )


def test_boundary_exit_returns_gross_when_within_session() -> None:
    trade = _trade(entry_time=_ts(18, 10), exit_time=_ts(18, 10, 30), gross=0.012)
    times = np.array([_ts(18, 10), _ts(18, 10, 30)], dtype=np.int64)
    close = np.array([100.0, 101.2], dtype=np.float64)

    assert boundary_exit_gross(trade, times, close) == pytest.approx(0.012)


def test_boundary_exit_cuts_at_last_bar_before_session_end() -> None:
    trade = _trade(entry_time=_ts(18, 6, 58), exit_time=_ts(18, 7, 10), gross=0.10)
    times = np.array(
        [_ts(18, 6, 57), _ts(18, 6, 58), _ts(18, 6, 59), _ts(18, 7, 0)],
        dtype=np.int64,
    )
    close = np.array([100.0, 100.0, 105.0, 110.0], dtype=np.float64)

    cut = boundary_exit_gross(trade, times, close)

    assert cut == pytest.approx(0.05), "应在 06:59 收盘 105 强平，而不是等到 07:10"


def test_boundary_exit_falls_back_when_boundary_bar_is_missing() -> None:
    trade = _trade(entry_time=_ts(18, 6, 58), exit_time=_ts(18, 7, 10), gross=0.10)
    times = np.array([_ts(18, 6, 58)], dtype=np.int64)
    close = np.array([100.0], dtype=np.float64)

    assert boundary_exit_gross(trade, times, close) == pytest.approx(0.10)


def test_boundary_exit_handles_short_direction() -> None:
    trade = _trade(
        direction=-1,
        entry_time=_ts(18, 6, 58),
        exit_time=_ts(18, 7, 10),
        gross=0.10,
    )
    times = np.array([_ts(18, 6, 58), _ts(18, 6, 59)], dtype=np.int64)
    close = np.array([100.0, 95.0], dtype=np.float64)

    cut = boundary_exit_gross(trade, times, close)

    assert cut == pytest.approx(0.05), "空头在 95 强平，赚 5%"
