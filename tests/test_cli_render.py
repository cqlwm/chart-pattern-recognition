from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.cli.errors import CliError, ExitCode
from chart_pattern_recognition.cli.loader import CacheEntry
from chart_pattern_recognition.cli.render import (
    CandleChart,
    display_width,
    format_table,
    render_cache,
    render_candles,
    render_chart,
    require_rows,
)
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _frame(bars: int = 30) -> pd.DataFrame:
    times = [1_700_000_000 + index * 300 for index in range(bars)]
    base = [100.0 + (index % 7) for index in range(bars)]
    return pd.DataFrame(
        {
            "time": times,
            "open": base,
            "high": [value + 1.0 for value in base],
            "low": [value - 1.0 for value in base],
            "close": [value + 0.5 for value in base],
            "volume": [10.0 + index for index in range(bars)],
        }
    )


def test_format_table_aligns_cjk_display_width() -> None:
    table = format_table(
        ["名称", "状态", "n"],
        [["对称三角形", "confirmed", "12"], ["双顶", "forming", "3"]],
        aligns=["left", "left", "right"],
    )
    lines = table.splitlines()
    assert lines[0].startswith("名称")
    widths = {display_width(line) for line in lines}
    assert len(widths) == 1, f"所有行显示宽度应一致，实际 {widths}"


def test_render_candles_contains_structure_markers() -> None:
    frame = _frame()
    pivots = [
        ZigzagPivot(
            index=10,
            datetime=pd.Timestamp("2023-11-14T00:00:00Z"),
            price=109.0,
            kind=PivotKind.HIGH,
            confirmed=True,
            confirm_index=12,
        ),
        ZigzagPivot(
            index=20,
            datetime=pd.Timestamp("2023-11-14T00:00:00Z"),
            price=98.0,
            kind=PivotKind.LOW,
            confirmed=False,
            confirm_index=None,
        ),
    ]
    output = render_candles(
        frame,
        pivots=pivots,
        levels=[(100.0, "support")],
        guides=[(5, 25, 110.0, 104.0, "upper")],
        as_of_index=20,
        chart=CandleChart(width=70, height=14, tz="UTC"),
    )
    assert "H" in output
    assert "l" in output, "未确认折点应使用小写"
    assert "~" in output, "形态轨道应使用 ~ 叠加"
    assert "▲" in output, "as-of 标记应出现"
    assert "成交量" in output
    assert "价位:" in output


def test_render_chart_plain_has_no_warning() -> None:
    text, warning = render_chart(
        _frame(),
        engine="plain",
        symbol="ETHUSDT",
        interval="5m",
        chart=CandleChart(width=70, height=14),
    )
    assert warning is None
    assert "│" in text


def test_render_chart_plotext_falls_back_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "plotext", None)
    text, warning = render_chart(
        _frame(),
        engine="plotext",
        symbol="ETHUSDT",
        interval="5m",
        chart=CandleChart(width=60, height=12),
    )
    assert warning is not None
    assert "plotext" in warning
    assert "成交量" in text, "回退后应是 plain 图"


def test_render_chart_empty_frame() -> None:
    empty = _frame().iloc[0:0]
    assert render_candles(empty) == "（无 K 线）"


def test_render_cache_and_require_rows(tmp_path: Path) -> None:
    entry = CacheEntry(
        market=Market.SPOT,
        symbol="ETHUSDT",
        interval="5m",
        bars=4,
        first_time=0,
        last_time=900,
        gaps=0,
        missing_bars=0,
        file_bytes=1024,
        earliest_verified=None,
        path=tmp_path / "ETHUSDT_5m.parquet",
    )
    output = render_cache([entry])
    assert "ETHUSDT" in output
    assert "1KB" in output
    assert "（无缓存）" == render_cache([])

    with pytest.raises(CliError) as error:
        require_rows(_frame(10), minimum=20)
    assert error.value.code is ExitCode.WARMUP
