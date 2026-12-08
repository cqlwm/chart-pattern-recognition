"""COIN 24h 排序横截面：探索性、组合级、按时间块 bootstrap。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation.coin_panel_report import Panel
from chart_pattern_recognition.evaluation.coin_xs_report import (
    XsSpec,
    cross_section,
    load_panel,
    rebalance_indices,
    render_markdown,
    write_report,
)


def _panel(close: np.ndarray, times: list[int]) -> Panel:
    symbols = tuple(f"S{index}USDT" for index in range(close.shape[1]))
    return Panel(
        times=np.asarray(times, dtype=np.int64),
        symbols=symbols,
        close=close,
        quote_volume=np.full_like(close, 5_000_000.0),
        onboard_s=np.zeros(close.shape[1], dtype=np.int64),
    )


def test_rebalance_indices_respects_lookback_and_hold() -> None:
    times = [index * 14_400 for index in range(20)]

    assert rebalance_indices(times, every_bars=6, lookback=6, hold=6) == [
        6,
        12,
    ]


def test_cross_section_goes_long_losers_short_winners() -> None:
    trailing = np.arange(20, dtype=np.float64)
    forward = -trailing * 0.01
    close = np.vstack(
        [
            np.ones(20, dtype=np.float64),
            1.0 + trailing,
            (1.0 + trailing) * (1.0 + forward),
        ]
    )
    panel = _panel(close, [0, 14_400, 28_800])

    report = cross_section(
        panel,
        np.ones_like(close, dtype=np.bool_),
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    assert report.n_periods == 1
    period = report.periods[0]
    assert period.long_n == 2
    assert period.short_n == 2
    assert period.gross == pytest.approx(0.18)
    assert period.net == pytest.approx(0.18 - 0.0028)
    assert report.mean_gross == pytest.approx(0.18)


def test_cross_section_skips_periods_with_too_few_eligible() -> None:
    close = np.ones((3, 4), dtype=np.float64)
    mask = np.zeros_like(close, dtype=np.bool_)
    mask[1, :2] = True
    panel = _panel(close, [0, 14_400, 28_800])

    report = cross_section(
        panel,
        mask,
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    assert report.n_periods == 0
    assert report.periods == ()


def test_cross_section_ignores_nan_rows() -> None:
    close = np.ones((3, 4), dtype=np.float64)
    close[2, 0] = np.nan
    mask = np.ones_like(close, dtype=np.bool_)
    panel = _panel(close, [0, 14_400, 28_800])

    report = cross_section(
        panel,
        mask,
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    assert report.n_periods == 0, "只有 3 个有效品种，少于 2×2"


def test_render_and_write(tmp_path: Path) -> None:
    trailing = np.arange(20, dtype=np.float64)
    close = np.vstack(
        [
            np.ones(20, dtype=np.float64),
            1.0 + trailing,
            (1.0 + trailing) * (1.0 - trailing * 0.01),
        ]
    )
    panel = _panel(close, [0, 14_400, 28_800])
    report = cross_section(
        panel,
        np.ones_like(close, dtype=np.bool_),
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    text = render_markdown(report)
    path = write_report(report, tmp_path)

    assert "探索性" in text
    assert "survivor-conditional" in text
    assert "资金费" in text
    payload = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert payload["schema"] == "coin-xs-v1"
    assert payload["n_periods"] == 1


def test_yearly_split_keeps_periods_inside_their_year() -> None:
    close = np.vstack(
        [
            np.ones(20, dtype=np.float64),
            1.0 + np.arange(20, dtype=np.float64),
            2.0 + np.arange(20, dtype=np.float64),
            3.0 + np.arange(20, dtype=np.float64),
        ]
    )
    times = [
        1_591_056_000,  # 2020-06-01
        1_591_142_400,  # 2020-06-02
        1_622_592_000,  # 2021-06-01
        1_622_678_400,  # 2021-06-02
    ]
    panel = _panel(close, times)

    report = cross_section(
        panel,
        np.ones_like(close, dtype=np.bool_),
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    assert report.n_periods == 2
    assert [row.year for row in report.yearly] == [2020, 2021]
    assert report.yearly[0].periods == 1
    assert report.yearly[1].periods == 1
    assert report.yearly[0].mean_net == pytest.approx(
        report.periods[0].net
    )
    assert report.yearly[1].mean_net == pytest.approx(
        report.periods[1].net
    )


def test_render_markdown_shows_yearly_table() -> None:
    close = np.vstack(
        [
            np.ones(20, dtype=np.float64),
            1.0 + np.arange(20, dtype=np.float64),
            2.0 + np.arange(20, dtype=np.float64),
            3.0 + np.arange(20, dtype=np.float64),
        ]
    )
    panel = _panel(
        close,
        [1_591_056_000, 1_591_142_400, 1_622_592_000, 1_622_678_400],
    )
    report = cross_section(
        panel,
        np.ones_like(close, dtype=np.bool_),
        spec=XsSpec(every_bars=1, lookback=1, hold=1, min_per_side=2),
    )

    text = render_markdown(report)

    assert "## 分年" in text
    assert "| 2020 |" in text
    assert "| 2021 |" in text


def test_load_panel_reads_wide_tables(tmp_path: Path) -> None:
    close = pd.DataFrame(
        {"time": [0, 14_400], "AUSDT": [1.0, 2.0], "BUSDT": [1.0, 0.5]}
    )
    volume = pd.DataFrame(
        {"time": [0, 14_400], "AUSDT": [1.0, 2.0], "BUSDT": [1.0, 0.5]}
    )
    close.to_parquet(tmp_path / "coin_4h_close.parquet", index=False)
    volume.to_parquet(
        tmp_path / "coin_4h_quote_volume.parquet", index=False
    )
    (tmp_path / "coin_4h_manifest.json").write_text(
        json.dumps(
            {
                "symbols": ["AUSDT", "BUSDT"],
                "onboard_s": [0, 0],
                "bars": 2,
            }
        ),
        encoding="utf-8",
    )

    panel = load_panel(tmp_path)

    assert panel.symbols == ("AUSDT", "BUSDT")
    assert panel.close.shape == (2, 2)
    assert panel.times.tolist() == [0, 14_400]
