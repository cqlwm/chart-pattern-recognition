"""纯文本渲染：CJK 对齐表格、终端 K 线、as-of 报告。

所有函数只返回字符串，不打印、不读盘；命令层负责写 stdout。
终端图默认无色，使用 `█/▒/│/H/L` 区分方向与结构，便于日志重定向与 AI 读取。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.labels import PivotLabel
from ..core.instruments import Market
from ..core.patterns import PATTERN_NAMES, PatternMatch
from ..core.zigzag import PivotKind, ZigzagPivot
from .errors import CliError, ExitCode
from .loader import CacheEntry
from .timeparse import format_time
from .view import AnalysisView

_PRICE_AXIS_WIDTH = 10
_SPARK = "▁▂▃▄▅▆▇█"
_FILLED = "█"
_HOLLOW = "▒"
_WICK = "│"


def display_width(text: str) -> int:
    """终端显示宽度；CJK 宽字符按 2 列。"""
    width = 0
    for char in text:
        width += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return width


def pad(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐；超宽时截断到 `width`（保留左侧）。"""
    current = display_width(text)
    if current > width:
        return _truncate(text, width)
    gap = width - current
    return (" " * gap + text) if align == "right" else (text + " " * gap)


def _truncate(text: str, width: int) -> str:
    out: list[str] = []
    used = 0
    for char in text:
        char_width = 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
        if used + char_width > width:
            break
        out.append(char)
        used += char_width
    return "".join(out)


def format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    aligns: Sequence[str] | None = None,
) -> str:
    """等宽表格；`--` 分隔行，空行显示 `（无）`。"""
    if not rows:
        return "（无）"
    if aligns is None:
        aligns = ["left"] * len(headers)
    if len(aligns) != len(headers):
        raise ValueError("aligns 长度必须与 headers 一致")
    widths = [display_width(header) for header in headers]
    for row in rows:
        if len(row) != len(headers):
            raise ValueError("每行列数必须与 headers 一致")
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], display_width(cell))
    header_line = "  ".join(
        pad(header, widths[index], aligns[index])
        for index, header in enumerate(headers)
    )
    separator = "  ".join("-" * widths[index] for index in range(len(headers)))
    body = [
        "  ".join(
            pad(cell, widths[index], aligns[index])
            for index, cell in enumerate(row)
        )
        for row in rows
    ]
    return "\n".join([header_line, separator, *body])


@dataclass(frozen=True, slots=True)
class CandleChart:
    """终端 K 线的渲染参数。"""

    width: int = 100
    height: int = 20
    volume: bool = True
    tz: str = "UTC"


DEFAULT_CANDLE_CHART = CandleChart()


def render_candles(
    frame: pd.DataFrame,
    *,
    pivots: Sequence[ZigzagPivot] = (),
    levels: Sequence[tuple[float, str]] = (),
    guides: Sequence[tuple[int, int, float, float, str]] = (),
    as_of_index: int | None = None,
    chart: CandleChart = DEFAULT_CANDLE_CHART,
) -> str:
    """把 OHLCV 画成等宽终端 K 线。

    每列是若干根 K 线的降采样：`open=首根`、`close=末根`、`high=max`、`low=min`。
    上涨实体 `█`、下跌实体 `▒`、影线 `│`；折点 `H/L`（未确认用小写）。
    """
    if frame.empty:
        return "（无 K 线）"
    columns = min(max(20, chart.width - _PRICE_AXIS_WIDTH - 2), len(frame))
    height = max(8, chart.height)
    buckets = _bucket_frame(frame, columns)
    low = float(buckets["low"].min())
    high = float(buckets["high"].max())
    accepted_levels = _nearby_levels(low, high, levels)
    for price, _ in accepted_levels:
        low = min(low, price)
        high = max(high, price)
    span = high - low
    if span <= 0.0:
        span = max(abs(high) * 0.002, 1e-9)
    low -= span * 0.03
    high += span * 0.03
    grid = [[" " for _ in range(columns)] for _ in range(height)]

    def row_of(price: float) -> int:
        row = round((high - price) / (high - low) * (height - 1))
        return min(height - 1, max(0, row))

    for price, _ in accepted_levels:
        row = row_of(price)
        for column in range(columns):
            if grid[row][column] == " ":
                grid[row][column] = "─"

    for start_index, end_index, start_price, end_price, _ in guides:
        _draw_segment(
            grid,
            _column_of(start_index, len(frame), columns),
            row_of(start_price),
            _column_of(end_index, len(frame), columns),
            row_of(end_price),
            "~",
        )

    for column in range(columns):
        bucket = buckets.iloc[column]
        open_row = row_of(float(bucket["open"]))
        close_row = row_of(float(bucket["close"]))
        high_row = row_of(float(bucket["high"]))
        low_row = row_of(float(bucket["low"]))
        for row in range(high_row, low_row + 1):
            if grid[row][column] == " ":
                grid[row][column] = _WICK
        body_top = min(open_row, close_row)
        body_bottom = max(open_row, close_row)
        glyph = _FILLED if float(bucket["close"]) >= float(bucket["open"]) else _HOLLOW
        for row in range(body_top, body_bottom + 1):
            grid[row][column] = glyph

    for pivot in pivots:
        column = _column_of(pivot.index, len(frame), columns)
        row = row_of(pivot.price)
        glyph = "H" if pivot.kind is PivotKind.HIGH else "L"
        if not pivot.confirmed:
            glyph = glyph.lower()
        grid[row][column] = glyph

    axis_step = max(1, (height - 1) // 4)
    label_rows = set(range(0, height, axis_step))
    last_label = max(label_rows)
    if height - 1 - last_label >= 2:
        label_rows.add(height - 1)
    lines: list[str] = []
    for row in range(height):
        if row in label_rows:
            price = high - row / (height - 1) * (high - low)
            label = pad(f"{price:9.2f}", _PRICE_AXIS_WIDTH, "right")
        else:
            label = " " * _PRICE_AXIS_WIDTH
        lines.append(f"{label}│{''.join(grid[row])}│")

    axis_line = " " * _PRICE_AXIS_WIDTH + "└" + "─" * columns + "┘"
    marker = [" "] * columns
    if as_of_index is not None and 0 <= as_of_index < len(frame):
        marker[_column_of(as_of_index, len(frame), columns)] = "▲"
    lines.append(axis_line)
    lines.append(" " * _PRICE_AXIS_WIDTH + " " + "".join(marker))
    lines.append(" " * _PRICE_AXIS_WIDTH + " " + _time_labels(buckets, columns, chart.tz))
    if chart.volume:
        volumes = buckets["volume"].to_numpy(dtype=np.float64)
        lines.append(f"{'成交量':<{_PRICE_AXIS_WIDTH}}{_sparkline(volumes)}")
    if accepted_levels:
        legend = " · ".join(
            f"{price:.2f}({label})" for price, label in accepted_levels
        )
        lines.append(f"价位: {legend}")
    return "\n".join(lines)


def _bucket_frame(frame: pd.DataFrame, columns: int) -> pd.DataFrame:
    """把行情按列降采样；保留每列 open/high/low/close/volume/time。"""
    n = len(frame)
    if columns >= n:
        return pd.DataFrame(
            {
                "open": frame["open"].to_numpy(dtype=np.float64),
                "high": frame["high"].to_numpy(dtype=np.float64),
                "low": frame["low"].to_numpy(dtype=np.float64),
                "close": frame["close"].to_numpy(dtype=np.float64),
                "volume": frame["volume"].to_numpy(dtype=np.float64),
                "time": frame["time"].to_numpy(dtype=np.int64),
            }
        )
    edges = np.linspace(0, n, columns + 1, dtype=np.int64)
    rows: list[dict[str, float | int]] = []
    for index in range(columns):
        low = int(edges[index])
        high = int(edges[index + 1])
        if high <= low:
            high = low + 1
        chunk = frame.iloc[low:high]
        rows.append(
            {
                "open": float(chunk["open"].iloc[0]),
                "high": float(chunk["high"].max()),
                "low": float(chunk["low"].min()),
                "close": float(chunk["close"].iloc[-1]),
                "volume": float(chunk["volume"].sum()),
                "time": int(chunk["time"].iloc[0]),
            }
        )
    return pd.DataFrame(rows)


def _column_of(index: int, bars: int, columns: int) -> int:
    return min(columns - 1, max(0, int(index * columns / max(1, bars))))


def _draw_segment(
    grid: list[list[str]],
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    glyph: str,
) -> None:
    """Bresenham 直线；只填充空格，不覆盖已有 K 线。"""
    dx = abs(x2 - x1)
    dy = -abs(y2 - y1)
    sx = 1 if x1 < x2 else -1
    sy = 1 if y1 < y2 else -1
    error = dx + dy
    while True:
        if (
            0 <= y1 < len(grid)
            and 0 <= x1 < len(grid[0])
            and grid[y1][x1] == " "
        ):
            grid[y1][x1] = glyph
        if x1 == x2 and y1 == y2:
            break
        double = 2 * error
        if double >= dy:
            error += dy
            x1 += sx
        if double <= dx:
            error += dx
            y1 += sy


def _nearby_levels(
    low: float,
    high: float,
    levels: Sequence[tuple[float, str]],
) -> list[tuple[float, str]]:
    span = high - low
    if span <= 0.0:
        span = max(abs(high) * 0.002, 1e-9)
    return [
        (price, label)
        for price, label in levels
        if isfinite(price) and low - span * 0.5 <= price <= high + span * 0.5
    ]


def _time_labels(
    buckets: pd.DataFrame,
    columns: int,
    tz: str,
) -> str:
    labels = [" "] * columns
    step = max(6, columns // 8)
    last_end = 0
    for column in range(0, columns, step):
        text = format_time(int(buckets["time"].iloc[column]), tz, "%H:%M")
        if column + len(text) > columns or column < last_end:
            continue
        labels[column : column + len(text)] = list(text)
        last_end = column + len(text) + 1
    return "".join(labels)


def _sparkline(values: NDArray[np.float64]) -> str:
    if values.size == 0:
        return ""
    low = float(values.min())
    high = float(values.max())
    if high <= low:
        return _SPARK[3] * values.size
    out: list[str] = []
    for value in values:
        index = int((value - low) / (high - low) * (len(_SPARK) - 1))
        out.append(_SPARK[max(0, min(len(_SPARK) - 1, index))])
    return "".join(out)


def render_chart(
    frame: pd.DataFrame,
    *,
    engine: str,
    symbol: str,
    interval: str,
    pivots: Sequence[ZigzagPivot] = (),
    levels: Sequence[tuple[float, str]] = (),
    guides: Sequence[tuple[int, int, float, float, str]] = (),
    as_of_index: int | None = None,
    chart: CandleChart = DEFAULT_CANDLE_CHART,
    colorless: bool = False,
) -> tuple[str, str | None]:
    """选择图表后端；plotext 失败时回退 plain，并返回 warning。"""
    plain = render_candles(
        frame,
        pivots=pivots,
        levels=levels,
        guides=guides,
        as_of_index=as_of_index,
        chart=chart,
    )
    if engine != "plotext":
        return plain, None
    try:
        from .plotext_chart import render_plotext
    except ImportError:
        return plain, "plotext 不可用；已回退 plain"
    try:
        text = render_plotext(
            frame,
            symbol=symbol,
            interval=interval,
            pivots=pivots,
            levels=levels,
            guides=guides,
            as_of_index=as_of_index,
            width=chart.width,
            height=chart.height,
            tz=chart.tz,
            colorless=colorless,
        )
    except CliError as exc:
        return plain, exc.message
    except Exception as exc:  # noqa: BLE001 - 可选的展示后端，不能让主命令失败
        return plain, f"plotext 渲染失败，已回退 plain：{exc}"
    return text, None


def pattern_guides(
    view: AnalysisView,
) -> list[tuple[int, int, float, float, str]]:
    """最近一个形态的轨道，供终端图叠加。"""
    if not view.patterns:
        return []
    pattern = view.patterns[0]
    return [
        (
            guide.start_index,
            guide.end_index,
            guide.start_price,
            guide.end_price,
            guide.role.value,
        )
        for guide in pattern.guides
    ]


def render_analysis(
    view: AnalysisView,
    *,
    chart: CandleChart = DEFAULT_CANDLE_CHART,
    max_patterns: int = 8,
    show_chart: bool = True,
    engine: str = "plain",
    colorless: bool = False,
    warnings: list[str] | None = None,
) -> str:
    """完整 as-of 报告：数据、regime、结构、关键位、折点、形态与 K 线。"""
    snapshot = view.snapshot
    frame = view.window.frame
    tz = chart.tz
    as_of_time = snapshot.as_of_time
    lines: list[str] = []
    lines.append(
        f"{snapshot.symbol} {snapshot.interval} · "
        f"{format_time(int(frame['time'].iloc[0]), tz)} → "
        f"{format_time(int(frame['time'].iloc[-1]), tz)} {tz}"
    )
    lines.append(
        f"bars {len(frame)} · market {view.window.market.value} · "
        f"source {view.window.source} · "
        f"as_of {format_time(int(as_of_time), tz) if as_of_time is not None else 'NA'}"
    )
    atr_pct = snapshot.regime.atr_pct
    lines.append(
        f"last {snapshot.last_price:.4f} · alpha "
        f"{'NA' if snapshot.alpha_value is None else f'{snapshot.alpha_value:.4f}'} · "
        f"trend {_trend_label(snapshot.regime.trend.value)} · "
        f"vol {_vol_label(snapshot.regime.vol.value)} · "
        f"atr {_pct(atr_pct)}"
    )
    lines.append(
        f"structure {_state_label(snapshot.structure.state.value)} · "
        f"last_high {_label(snapshot.structure.last_high_label)} · "
        f"last_low {_label(snapshot.structure.last_low_label)}"
    )

    lines.append("")
    lines.append("关键位")
    lines.append(
        format_table(
            ["price", "kind", "source", "dist_atr", "time"],
            [
                [
                    f"{level.price:.4f}",
                    "support" if level.kind.value == "support" else "resistance",
                    level.source.value,
                    "NA" if level.distance_atr is None else f"{level.distance_atr:+.2f}",
                    format_time(level.time, tz) if level.time is not None else "NA",
                ]
                for level in snapshot.levels
            ],
            aligns=["right", "left", "left", "right", "left"],
        )
    )

    lines.append("")
    lines.append("折点")
    times = np.asarray(frame["time"], dtype=np.int64)
    pivot_rows: list[list[str]] = []
    for fact in snapshot.structure.pivots:
        confirm = (
            format_time(int(times[fact.confirm_index]), tz, "%m-%d %H:%M")
            if fact.confirm_index is not None and 0 <= fact.confirm_index < len(times)
            else "NA"
        )
        pivot_rows.append(
            [
                format_time(int(fact.time), tz, "%m-%d %H:%M")
                if fact.time is not None
                else "NA",
                "high" if fact.kind is PivotKind.HIGH else "low",
                f"{fact.price:.4f}",
                fact.label.value,
                "NA" if fact.amplitude_atr is None else f"{fact.amplitude_atr:.2f}",
                confirm,
            ]
        )
    lines.append(
        format_table(
            ["time", "kind", "price", "label", "amp_atr", "confirm"],
            pivot_rows,
            aligns=["left", "left", "right", "left", "right", "left"],
        )
    )

    lines.append("")
    lines.append(f"形态 {len(view.patterns)}")
    if view.patterns:
        recent = list(reversed(view.patterns[:max_patterns]))
        lines.append(
            format_table(
                ["name", "status", "dir", "score", "start", "end", "confirmed"],
                [
                    [
                        PATTERN_NAMES[pattern.kind],
                        pattern.status.value,
                        pattern.direction.value,
                        f"{pattern.score:.2f}",
                        format_time(int(times[pattern.start_index]), tz, "%m-%d %H:%M"),
                        format_time(int(times[pattern.end_index]), tz, "%m-%d %H:%M"),
                        (
                            format_time(int(times[pattern.confirmed_at_index]), tz, "%m-%d %H:%M")
                            if pattern.confirmed_at_index is not None
                            else "NA"
                        ),
                    ]
                    for pattern in recent
                ],
                aligns=["left", "left", "left", "right", "left", "left", "left"],
            )
        )
    else:
        lines.append("（无）")

    if show_chart:
        lines.append("")
        lines.append("K 线")
        pivots = view.inputs.pivots
        levels = [(level.price, level.kind.value[:4]) for level in snapshot.levels[:5]]
        text, warning = render_chart(
            frame,
            engine=engine,
            symbol=snapshot.symbol,
            interval=snapshot.interval,
            pivots=pivots,
            levels=levels,
            guides=pattern_guides(view),
            as_of_index=view.as_of_index,
            chart=chart,
            colorless=colorless,
        )
        if warning is not None and warnings is not None:
            warnings.append(warning)
        lines.append(text)
    return "\n".join(lines)


def render_patterns(
    view: AnalysisView,
    patterns: Sequence[PatternMatch],
    *,
    tz: str = "UTC",
) -> str:
    """形态明细：每个形态一段，包含关键点与骨架线。"""
    if not patterns:
        return "（无形态）"
    times = np.asarray(view.window.frame["time"], dtype=np.int64)
    blocks: list[str] = []
    for number, pattern in enumerate(patterns, start=1):
        blocks.append(
            f"#{number} {pattern.id} · {PATTERN_NAMES[pattern.kind]} · "
            f"{pattern.status.value} · {pattern.direction.value} · score {pattern.score:.2f}"
        )
        confirmed = (
            format_time(int(times[pattern.confirmed_at_index]), tz)
            if pattern.confirmed_at_index is not None
            else "NA"
        )
        blocks.append(
            f"  区间 {format_time(int(times[pattern.start_index]), tz)} → "
            f"{format_time(int(times[pattern.end_index]), tz)} · 确认 {confirmed}"
        )
        points = " · ".join(
            f"{point.role.value} {point.price:.4f}@"
            f"{format_time(int(times[point.index]), tz, '%m-%d %H:%M')}"
            f"({'H' if point.kind is PivotKind.HIGH else 'L'})"
            for point in pattern.points
        )
        blocks.append(f"  关键点 {points}")
        lines = " · ".join(
            f"{guide.role.value} {guide.start_price:.4f}→{guide.end_price:.4f}"
            for guide in pattern.guides
        )
        blocks.append(f"  轨道 {lines}")
    return "\n".join(blocks)


def render_cache(entries: Sequence[CacheEntry], *, tz: str = "UTC") -> str:
    """缓存盘点表。"""
    if not entries:
        return "（无缓存）"
    rows: list[list[str]] = []
    for entry in entries:
        rows.append(
            [
                entry.market.value,
                entry.symbol,
                entry.interval,
                str(entry.bars),
                format_time(entry.first_time, tz) if entry.first_time is not None else "NA",
                format_time(entry.last_time, tz) if entry.last_time is not None else "NA",
                str(entry.gaps),
                str(entry.missing_bars),
                _bytes(entry.file_bytes),
            ]
        )
    return format_table(
        ["market", "symbol", "interval", "bars", "first", "last", "gaps", "missing", "size"],
        rows,
        aligns=["left", "left", "left", "right", "left", "left", "right", "right", "right"],
    )


def _bytes(value: int) -> str:
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f}MB"
    if value >= 1024:
        return f"{value / 1024:.0f}KB"
    return f"{value}B"


def _pct(value: float | None) -> str:
    return "NA" if value is None else f"{value:.2%}"


def _trend_label(value: str) -> str:
    return {"above": "价上", "below": "价下", "na": "NA"}.get(value, value)


def _vol_label(value: str) -> str:
    return {"low": "低", "mid": "中", "high": "高", "na": "NA"}.get(value, value)


def _state_label(value: str) -> str:
    return {
        "uptrend": "上升",
        "downtrend": "下降",
        "range": "区间",
        "unknown": "未知",
    }.get(value, value)


def _label(value: PivotLabel | None) -> str:
    return "NA" if value is None else value.value


_MARKET_LABELS: dict[Market, str] = {
    Market.SPOT: "现货",
    Market.USDM: "U 本位永续",
    Market.COINM: "币本位永续（暂不支持）",
}


def market_label(market: Market) -> str:
    """展示用市场名称。"""
    return _MARKET_LABELS[market]


def require_rows(frame: pd.DataFrame, minimum: int = 20) -> None:
    """数据质量门槛；不足时抛 warmup 错误。"""
    if len(frame) < minimum:
        raise CliError(
            f"行情仅 {len(frame)} 根，至少需要 {minimum} 根才能计算结构",
            ExitCode.WARMUP,
        )
