"""可选的 plotext 终端蜡烛图后端。

这个模块只在 `--engine plotext` 时被惰性导入；plotext 本身不进入默认依赖。
输出通过 `matrix.string(colorless=...)` 取得字符串，命令层仍然只负责打印。
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from math import isfinite
from typing import Any, cast

from pandas import DataFrame

from ..core.zigzag import PivotKind, ZigzagPivot
from .errors import CliError, ExitCode


def render_plotext(
    frame: DataFrame,
    *,
    symbol: str,
    interval: str,
    pivots: Sequence[ZigzagPivot] = (),
    levels: Sequence[tuple[float, str]] = (),
    guides: Sequence[tuple[int, int, float, float, str]] = (),
    as_of_index: int | None = None,
    width: int = 100,
    height: int = 20,
    tz: str = "UTC",
    colorless: bool = False,
) -> str:
    """用 plotext 画蜡烛图，并叠加折点、价位、形态轨道与 as-of。

    `plotext` 是可选依赖；缺失时抛 `CliError`，由 `render_chart` 回退到 plain。
    """
    if frame.empty:
        return "（无 K 线）"
    try:
        plt = cast(Any, importlib.import_module("plotext"))
    except ImportError as exc:
        raise CliError(
            "未安装 plotext；请运行 `uv sync --extra charts`，或改用 --engine plain",
            ExitCode.USAGE,
        ) from exc

    dates = frame["time"].to_numpy(dtype="int64")
    fig = plt.figure
    fig.clear()
    fig.theme("dark")
    fig.date("x").activate(form="%m-%d %H:%M", zone=0)
    fig.plot_size(max(40, int(width)), max(12, int(height)))

    style = "ohlc" if len(frame) > 180 else "candle"
    signal = fig.candlestick(
        {
            "date": dates.tolist(),
            "open": frame["open"].tolist(),
            "high": frame["high"].tolist(),
            "low": frame["low"].tolist(),
            "close": frame["close"].tolist(),
        },
        style=style,
    )
    fig.draw(signal)

    for price, _ in levels[:3]:
        if isfinite(price):
            fig.draw(
                fig.segment(
                    (int(dates[0]), int(dates[-1])),
                    (float(price), float(price)),
                    marker="dot",
                )
            )

    if as_of_index is not None and 0 <= as_of_index < len(dates):
        y_low = float(frame["low"].min())
        y_high = float(frame["high"].max())
        fig.draw(
            fig.segment(
                (int(dates[as_of_index]), int(dates[as_of_index])),
                (y_low, y_high),
                marker="dot",
            )
        )

    recent = [pivot for pivot in pivots if pivot.confirmed][-6:]
    for pivot in recent:
        if not 0 <= pivot.index < len(dates):
            continue
        glyph = "H" if pivot.kind is PivotKind.HIGH else "L"
        if not pivot.confirmed:
            glyph = glyph.lower()
        fig.draw(fig.text(int(dates[pivot.index]), float(pivot.price), glyph))

    for start, end, start_price, end_price, _ in guides:
        if not (0 <= start < len(dates) and 0 <= end < len(dates)):
            continue
        fig.draw(
            fig.segment(
                (int(dates[start]), int(dates[end])),
                (float(start_price), float(end_price)),
            )
        )

    fig.title(f"{symbol} {interval}")
    fig.label("price", "y")
    fig.label(tz, "x")
    matrix = fig.build()
    return cast(str, matrix.string(colorless=colorless))
