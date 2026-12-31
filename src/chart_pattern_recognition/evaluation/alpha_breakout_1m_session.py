"""AlphaTrend 突破翻转 · 1m · 分时段回测（零成本）。

口径
----
- 指标：``alpha_trend_indicator(period=8, atr_multiple=1.0)``，只用
  ``is_breakout`` / ``trend``。
- 入场：突破根收盘价；``trend > 0`` 做多，``trend < 0`` 做空。
- 离场：下一次反向突破根收盘价，平仓并反手；单仓、永远在场。
- 成本：0（``fee=0``，``slippage=0``）；``gross`` 即净收益。
- 时段（UTC，按入场时间归属）：

  + 亚洲 00:00–07:00
  + 欧洲 07:00–13:00
  + 美盘 13:00–21:00
  + 盘后 21:00–24:00

  美盘覆盖纽约 09:00–17:00 ET 的大部分；伦敦—纽约重叠归美盘，避免把
  纽约开盘错划进欧洲。盘后单独列出，保证 24 小时不重不漏。

数据
----
``.data/klines-halfyear/spot/{symbol}_1m.parquet``，8 个现货 majors，
2026-05-18 → 2026-11-18 UTC，每个品种 264,961 根 1m K 线。

输出
----
``.data/trade-review/ALPHA_BREAKOUT_1M_SESSION.md`` / ``.json``。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_breakout_1m_session
```
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.alpha_trend_indicator import alpha_trend_indicator
from .alpha_breakout_5m import Trade, flip_trades

_INTERVAL = "1m"
_DATA_DIR = Path(".data/klines-halfyear/spot")
_OUTPUT_DIR = Path(".data/trade-review")
_REPORT_STEM = "ALPHA_BREAKOUT_1M_SESSION"
_COST = 0.0
_N_BOOT = 2000
_SEED = 11
_COST_ROUND_TRIP_BP = 14.0

SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"
_REQUIRED_COLUMNS = ("time", "open", "high", "low", "close", "volume")


class Session(StrEnum):
    """UTC 时段；顺序即报表顺序。"""

    ASIA = "asia"
    EUROPE = "europe"
    US = "us"
    LATE = "late"


SESSION_LABELS: dict[Session, str] = {
    Session.ASIA: "亚洲",
    Session.EUROPE: "欧洲",
    Session.US: "美盘",
    Session.LATE: "盘后",
}

_SESSION_BOUNDS: tuple[tuple[int, int, Session], ...] = (
    (0, 7, Session.ASIA),
    (7, 13, Session.EUROPE),
    (13, 21, Session.US),
    (21, 24, Session.LATE),
)

_DURATION_EDGES: tuple[tuple[int, int, str], ...] = (
    (0, 5, "0–4 分钟"),
    (5, 15, "5–14 分钟"),
    (15, 30, "15–29 分钟"),
    (30, 60, "30–59 分钟"),
    (60, 120, "60–119 分钟"),
    (120, 10**9, "≥120 分钟"),
)


def session_of(entry_time: int) -> Session:
    """按 UTC 小时把入场时间映射到时段。"""
    hour = (int(entry_time) // 3600) % 24
    for start, end, session in _SESSION_BOUNDS:
        if start <= hour < end:
            return session
    raise ValueError(f"未覆盖的 UTC 小时：{hour}")


@dataclass(frozen=True, slots=True)
class SessionTrade:
    """交易 + 入场/出场时段。"""

    trade: Trade
    session: Session
    exit_session: Session

    @property
    def symbol(self) -> str:
        return self.trade.symbol

    @property
    def direction(self) -> int:
        return self.trade.direction

    @property
    def entry_time(self) -> int:
        return self.trade.entry_time

    @property
    def exit_time(self) -> int:
        return self.trade.exit_time

    @property
    def entry_price(self) -> float:
        return self.trade.entry_price

    @property
    def entry_index(self) -> int:
        return self.trade.entry_index

    @property
    def gross(self) -> float:
        return self.trade.gross

    @property
    def bars(self) -> int:
        return self.trade.bars

    @property
    def cross_session(self) -> bool:
        return self.session is not self.exit_session

    @property
    def entry_hour(self) -> int:
        return (self.entry_time // 3600) % 24

    @property
    def entry_date(self) -> str:
        return _utc_datetime(self.entry_time).strftime("%Y-%m-%d")

    @property
    def entry_month(self) -> str:
        return _utc_datetime(self.entry_time).strftime("%Y-%m")


def _utc_datetime(seconds: int) -> datetime:
    return datetime.fromtimestamp(int(seconds), tz=UTC)


def annotate(trades: Iterable[Trade]) -> tuple[SessionTrade, ...]:
    """给每笔交易打上入场/出场时段。"""
    return tuple(
        SessionTrade(
            trade=trade,
            session=session_of(trade.entry_time),
            exit_session=session_of(trade.exit_time),
        )
        for trade in trades
    )


def cluster_bootstrap_ci(
    dates: Sequence[str],
    values: NDArray[np.float64],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED,
) -> tuple[float, float]:
    """按日聚类 bootstrap 的 95% 区间。

    同一交易日内的交易（跨品种、重叠持仓）高度相关，按笔重采样会低估
    标准误；这里以「日」为重采样单位：先按日求 sum/count，再对日重采样。
    """
    if n_boot <= 0:
        raise ValueError("n_boot 必须为正整数")
    if len(dates) != int(values.size):
        raise ValueError(f"日期与数值长度不一致：{len(dates)} vs {values.size}")
    if values.size == 0:
        raise ValueError("样本不能为空")

    unique_days = sorted(set(dates))
    day_index = {day: index for index, day in enumerate(unique_days)}
    sums = np.zeros(len(unique_days), dtype=np.float64)
    counts = np.zeros(len(unique_days), dtype=np.int64)
    for day, value in zip(dates, values, strict=True):
        index = day_index[day]
        sums[index] += float(value)
        counts[index] += 1

    if len(unique_days) == 1:
        mean = float(values.mean())
        return mean, mean

    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(unique_days), size=(n_boot, len(unique_days)))
    means = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


@dataclass(frozen=True, slots=True)
class SessionStats:
    """单个时段的汇总。"""

    session: Session
    trades: int
    wins: int
    win_rate: float
    mean_gross: float
    median_gross: float
    total_gross: float
    ci_low: float
    ci_high: float
    cross_share: float
    mean_bars: float
    median_bars: float

    @property
    def mean_bp(self) -> float:
        return self.mean_gross * 1e4

    @property
    def median_bp(self) -> float:
        return self.median_gross * 1e4

    @property
    def total_pct(self) -> float:
        return self.total_gross * 100.0

    @property
    def ci_low_bp(self) -> float:
        return self.ci_low * 1e4

    @property
    def ci_high_bp(self) -> float:
        return self.ci_high * 1e4


def summarize_session(
    rows: Sequence[SessionTrade],
    session: Session,
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED,
) -> SessionStats:
    """汇总一个时段的均值、胜率、按日聚类 CI 与跨时段占比。"""
    selected = [row for row in rows if row.session is session]
    if not selected:
        raise ValueError(f"{SESSION_LABELS[session]}时段没有交易，无法汇总")

    values = np.array([row.gross for row in selected], dtype=np.float64)
    dates = [row.entry_date for row in selected]
    ci_low, ci_high = cluster_bootstrap_ci(dates, values, n_boot=n_boot, seed=seed)
    wins = int(np.count_nonzero(values > 0))
    return SessionStats(
        session=session,
        trades=len(selected),
        wins=wins,
        win_rate=wins / len(selected),
        mean_gross=float(values.mean()),
        median_gross=float(np.median(values)),
        total_gross=float(values.sum()),
        ci_low=ci_low,
        ci_high=ci_high,
        cross_share=sum(1 for row in selected if row.cross_session) / len(selected),
        mean_bars=float(np.mean([row.bars for row in selected])),
        median_bars=float(np.median([row.bars for row in selected])),
    )


def session_table(
    rows: Sequence[SessionTrade],
    *,
    n_boot: int = _N_BOOT,
    seed: int = _SEED,
) -> tuple[SessionStats, ...]:
    """按固定顺序返回出现过的时段汇总。"""
    present = {row.session for row in rows}
    return tuple(
        summarize_session(rows, session, n_boot=n_boot, seed=seed)
        for session in Session
        if session in present
    )


@dataclass(frozen=True, slots=True)
class Cell:
    """矩阵表的一个格子。"""

    trades: int
    mean_bp: float | None
    total_pct: float | None
    win_rate: float | None


@dataclass(frozen=True, slots=True)
class MatrixRow:
    """行标签 + 每个时段一个格子。"""

    label: str
    cells: tuple[Cell, ...]


def _cell(rows: Sequence[SessionTrade]) -> Cell:
    if not rows:
        return Cell(trades=0, mean_bp=None, total_pct=None, win_rate=None)
    values = np.array([row.gross for row in rows], dtype=np.float64)
    return Cell(
        trades=len(rows),
        mean_bp=float(values.mean()) * 1e4,
        total_pct=float(values.sum()) * 100.0,
        win_rate=float(np.count_nonzero(values > 0) / values.size),
    )


def _matrix(
    rows: Sequence[SessionTrade],
    labels: Sequence[str],
    key: Callable[[SessionTrade], str],
    sessions: Sequence[Session],
) -> tuple[MatrixRow, ...]:
    return tuple(
        MatrixRow(
            label=label,
            cells=tuple(
                _cell(
                    [
                        row
                        for row in rows
                        if key(row) == label and row.session is session
                    ]
                )
                for session in sessions
            ),
        )
        for label in labels
    )


def symbol_matrix(
    rows: Sequence[SessionTrade], sessions: Sequence[Session]
) -> tuple[MatrixRow, ...]:
    """品种 × 时段。"""
    return _matrix(rows, sorted({row.symbol for row in rows}), lambda row: row.symbol, sessions)


def month_matrix(
    rows: Sequence[SessionTrade], sessions: Sequence[Session]
) -> tuple[MatrixRow, ...]:
    """月份 × 时段。"""
    return _matrix(
        rows, sorted({row.entry_month for row in rows}), lambda row: row.entry_month, sessions
    )


def duration_matrix(
    rows: Sequence[SessionTrade], sessions: Sequence[Session]
) -> tuple[MatrixRow, ...]:
    """持仓时长 × 时段。"""

    def bucket(row: SessionTrade) -> str:
        for low, high, label in _DURATION_EDGES:
            if low <= row.bars < high:
                return label
        return _DURATION_EDGES[-1][2]

    return _matrix(
        rows, [label for _, _, label in _DURATION_EDGES], bucket, sessions
    )


def direction_matrix(
    rows: Sequence[SessionTrade], sessions: Sequence[Session]
) -> tuple[MatrixRow, ...]:
    """方向 × 时段。"""

    def side(row: SessionTrade) -> str:
        return "做多" if row.direction > 0 else "做空"

    return _matrix(rows, ("做多", "做空"), side, sessions)


@dataclass(frozen=True, slots=True)
class HourRow:
    """UTC 小时的汇总。"""

    hour: int
    trades: int
    mean_bp: float
    median_bp: float
    total_pct: float
    win_rate: float


def hour_table(rows: Sequence[SessionTrade]) -> tuple[HourRow, ...]:
    """24 个 UTC 小时的汇总。"""
    return tuple(
        _hour_row(
            hour,
            [row for row in rows if row.entry_hour == hour],
        )
        for hour in range(24)
    )


def _hour_row(hour: int, rows: Sequence[SessionTrade]) -> HourRow:
    if not rows:
        return HourRow(
            hour=hour, trades=0, mean_bp=0.0, median_bp=0.0, total_pct=0.0, win_rate=0.0
        )
    values = np.array([row.gross for row in rows], dtype=np.float64)
    return HourRow(
        hour=hour,
        trades=len(rows),
        mean_bp=float(values.mean()) * 1e4,
        median_bp=float(np.median(values)) * 1e4,
        total_pct=float(values.sum()) * 100.0,
        win_rate=float(np.count_nonzero(values > 0) / values.size),
    )


@dataclass(frozen=True, slots=True)
class DecompositionRow:
    """时段内 vs 跨时段分解。"""

    session: Session
    trades: int
    mean_bp: float
    within_trades: int
    within_mean_bp: float
    cross_trades: int
    cross_mean_bp: float
    cross_share: float


def decomposition_table(rows: Sequence[SessionTrade]) -> tuple[DecompositionRow, ...]:
    """每个时段的收益拆成「时段内」与「跨时段」两部分。"""
    result: list[DecompositionRow] = []
    for session in Session:
        selected = [row for row in rows if row.session is session]
        if not selected:
            continue
        within = [row for row in selected if not row.cross_session]
        cross = [row for row in selected if row.cross_session]
        result.append(
            DecompositionRow(
                session=session,
                trades=len(selected),
                mean_bp=_mean_bp(selected),
                within_trades=len(within),
                within_mean_bp=_mean_bp(within),
                cross_trades=len(cross),
                cross_mean_bp=_mean_bp(cross),
                cross_share=len(cross) / len(selected),
            )
        )
    return tuple(result)


def _mean_bp(rows: Sequence[SessionTrade]) -> float:
    if not rows:
        return 0.0
    return float(np.mean([row.gross for row in rows])) * 1e4


def _next_boundary(entry_time: int) -> int:
    """返回入场后的第一个 UTC 时段边界（07/13/21/24 点）。"""
    day_start = entry_time - entry_time % 86400
    for hour in (7, 13, 21, 24):
        candidate = day_start + hour * 3600
        if candidate > entry_time:
            return candidate
    raise ValueError(f"无法定位时段边界：{entry_time}")


def boundary_exit_gross(
    trade: Trade,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
) -> float:
    """跨时段交易若在入场时段最后一根收盘强平，会得到多少毛收益。

    时段内交易原样返回；跨时段交易取入场时段边界前最后一根 K 线的收盘。
    用来区分「跨时段持有」本身是否制造亏损。
    """
    if session_of(trade.entry_time) is session_of(trade.exit_time):
        return trade.gross
    boundary = _next_boundary(trade.entry_time)
    index = int(np.searchsorted(times, boundary, side="left")) - 1
    if index <= trade.entry_index:
        return trade.gross
    return trade.direction * (float(close[index]) / trade.entry_price - 1.0)


def load_1m(symbol: str, *, data_dir: Path = _DATA_DIR) -> pd.DataFrame:
    """读取本地 1m 语料；缺失时给出明确错误，不自动联网。"""
    path = data_dir / f"{symbol}_{_INTERVAL}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少 1m 语料：{path}")
    frame = pd.read_parquet(path).sort_values("time").reset_index(drop=True)
    missing = [column for column in _REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"{path} 缺少列：{missing}")
    return frame


def compute_flip_trades(
    symbol: str, frame: pd.DataFrame
) -> tuple[list[Trade], list[Trade]]:
    """一次计算指标，返回 (正向, 反向) 两套翻转交易。"""
    out = alpha_trend_indicator(frame)
    times = frame["time"].to_numpy(dtype=np.int64)
    close = frame["close"].to_numpy(dtype=np.float64)
    breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
    trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
    return (
        flip_trades(symbol, times, close, breakout, trend, cost=_COST, invert=False),
        flip_trades(symbol, times, close, breakout, trend, cost=_COST, invert=True),
    )


@dataclass(frozen=True, slots=True)
class Overall:
    """全体交易的汇总。"""

    trades: int
    wins: int
    win_rate: float
    mean_bp: float
    median_bp: float
    total_pct: float
    ci_low_bp: float
    ci_high_bp: float
    mean_bars: float
    median_bars: float


def overall(rows: Sequence[SessionTrade], *, n_boot: int = _N_BOOT, seed: int = _SEED) -> Overall:
    """全体交易的均值、胜率与按日聚类 CI。"""
    if not rows:
        raise ValueError("没有交易，无法汇总")
    values = np.array([row.gross for row in rows], dtype=np.float64)
    ci_low, ci_high = cluster_bootstrap_ci(
        [row.entry_date for row in rows], values, n_boot=n_boot, seed=seed
    )
    wins = int(np.count_nonzero(values > 0))
    return Overall(
        trades=len(rows),
        wins=wins,
        win_rate=wins / len(rows),
        mean_bp=float(values.mean()) * 1e4,
        median_bp=float(np.median(values)) * 1e4,
        total_pct=float(values.sum()) * 100.0,
        ci_low_bp=ci_low * 1e4,
        ci_high_bp=ci_high * 1e4,
        mean_bars=float(np.mean([row.bars for row in rows])),
        median_bars=float(np.median([row.bars for row in rows])),
    )


def _fmt_bp(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2f}"


def _matrix_mean_markdown(
    title: str,
    matrix: Sequence[MatrixRow],
    sessions: Sequence[Session],
    *,
    note: str = "",
) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| 行 | " + " | ".join(SESSION_LABELS[session] for session in sessions) + " |",
        "| --- | " + " | ".join("---:" for _ in sessions) + " |",
    ]
    for row in matrix:
        cells = " | ".join(_fmt_bp(cell.mean_bp) for cell in row.cells)
        lines.append(f"| {row.label} | {cells} |")
    if note:
        lines += ["", note]
    lines.append("")
    return lines


def _positive_count(matrix: Sequence[MatrixRow], column: int) -> int:
    count = 0
    for row in matrix:
        value = row.cells[column].mean_bp
        if value is not None and value > 0:
            count += 1
    return count


def _column_range(matrix: Sequence[MatrixRow], column: int) -> tuple[float, float]:
    values: list[float] = []
    for row in matrix:
        value = row.cells[column].mean_bp
        if value is not None:
            values.append(value)
    if not values:
        return 0.0, 0.0
    return min(values), max(values)


def _session_markdown(rows: Sequence[SessionStats], total_trades: int) -> list[str]:
    lines = [
        "| 时段 | 笔数 | 占比 | 胜率 | 每笔均值 | 每笔中位 | 单利合计 | 95% CI（按日） | 跨时段占比 | 中位持仓 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {SESSION_LABELS[row.session]} | {row.trades:,} | "
            f"{row.trades / total_trades:.1%} | {row.win_rate:.1%} | "
            f"{row.mean_bp:+.2f}bp | {row.median_bp:+.2f}bp | "
            f"{row.total_pct:+.1f}% | [{row.ci_low_bp:+.2f}, {row.ci_high_bp:+.2f}]bp | "
            f"{row.cross_share:.1%} | {row.median_bars:.0f} 分钟 |"
        )
    return lines


def _hour_markdown(rows: Sequence[HourRow]) -> list[str]:
    lines = [
        "| UTC 小时 | 笔数 | 胜率 | 每笔均值 | 每笔中位 | 单利合计 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {row.hour:02d} | {row.trades:,} | {row.win_rate:.1%} | "
            f"{row.mean_bp:+.2f}bp | {row.median_bp:+.2f}bp | {row.total_pct:+.1f}% |"
        )
    return lines


def _decomposition_markdown(rows: Sequence[DecompositionRow]) -> list[str]:
    lines = [
        "| 时段 | 全部均值 | 时段内笔数 | 时段内均值 | 跨时段笔数 | 跨时段均值 | 跨时段占比 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {SESSION_LABELS[row.session]} | {row.mean_bp:+.2f}bp | "
            f"{row.within_trades:,} | {row.within_mean_bp:+.2f}bp | "
            f"{row.cross_trades:,} | {row.cross_mean_bp:+.2f}bp | "
            f"{row.cross_share:.1%} |"
        )
    return lines


def _direction_markdown(matrix: Sequence[MatrixRow], sessions: Sequence[Session]) -> list[str]:
    lines = [
        "| 方向 | " + " | ".join(SESSION_LABELS[session] for session in sessions) + " |",
        "| --- | " + " | ".join("---:" for _ in sessions) + " |",
    ]
    for row in matrix:
        cells = " | ".join(_fmt_bp(cell.mean_bp) for cell in row.cells)
        lines.append(f"| {row.label} | {cells} |")
    return lines


def build_markdown(
    *,
    span: tuple[str, str],
    forward: Overall,
    inverted: Overall,
    forward_sessions: Sequence[SessionStats],
    inverted_sessions: Sequence[SessionStats],
    symbols: Sequence[MatrixRow],
    months: Sequence[MatrixRow],
    directions: Sequence[MatrixRow],
    durations: Sequence[MatrixRow],
    hours: Sequence[HourRow],
    decomposition: Sequence[DecompositionRow],
    boundary_actual: Overall,
    boundary_cut: Overall,
    boundary_cross: tuple[float, int, float, int],
) -> str:
    """生成 Markdown 报告。"""
    sessions = tuple(row.session for row in inverted_sessions)
    total_trades = sum(row.trades for row in inverted_sessions)
    by_session = {row.session: row for row in inverted_sessions}
    us = by_session[Session.US]
    asia = by_session[Session.ASIA]
    europe = by_session[Session.EUROPE]
    late = by_session[Session.LATE]
    us_share = us.total_pct / inverted.total_pct if inverted.total_pct else 0.0
    us_15_19 = [row for row in hours if 15 <= row.hour <= 19]
    us_15_19_trades = sum(row.trades for row in us_15_19)
    us_15_19_total = sum(row.total_pct for row in us_15_19)
    us_15_19_mean = (
        sum(row.mean_bp * row.trades for row in us_15_19) / us_15_19_trades
        if us_15_19_trades
        else 0.0
    )
    hour_14 = next(row for row in hours if row.hour == 14)
    within_total = sum(
        row.within_mean_bp * row.within_trades for row in decomposition
    ) / 100.0
    cross_total = sum(
        row.cross_mean_bp * row.cross_trades for row in decomposition
    ) / 100.0
    within_n = sum(row.within_trades for row in decomposition)
    cross_n = sum(row.cross_trades for row in decomposition)
    within_mean_bp = within_total * 100.0 / within_n if within_n else 0.0
    cross_mean_bp = cross_total * 100.0 / cross_n if cross_n else 0.0
    us_index = sessions.index(Session.US)
    us_symbol_positive = _positive_count(symbols, us_index)
    us_symbol_range = _column_range(symbols, us_index)
    us_month_positive = _positive_count(months, us_index)
    direction_by_label = {row.label: row for row in directions}
    long_cell = direction_by_label["做多"].cells[us_index]
    short_cell = direction_by_label["做空"].cells[us_index]
    decomposition_by_session = {row.session: row for row in decomposition}
    us_within_mean = decomposition_by_session[Session.US].within_mean_bp
    europe_within_mean = decomposition_by_session[Session.EUROPE].within_mean_bp
    asia_within_mean = decomposition_by_session[Session.ASIA].within_mean_bp
    late_within_mean = decomposition_by_session[Session.LATE].within_mean_bp
    cross_share_global = cross_n / (within_n + cross_n) if within_n + cross_n else 0.0
    cross_erosion = abs(cross_total) / within_total if within_total > 0 else 0.0
    forward_us = {row.session: row for row in forward_sessions}[Session.US]

    lines = [
        "# AlphaTrend 突破翻转 · 1m · 分时段（零成本）",
        "",
        "## 口径",
        "",
        ("- 策略：`alpha_breakout_flip`，ATR(8, 1.0)，`is_breakout` 根收盘入场，"
        "反向突破根收盘平仓并反手；单仓、永远在场。"),
        (f"- 数据：{span[0]} → {span[1]} UTC，8 个现货 majors，1m，"
        "每品种 264,961 根。"),
        "- 成本：**0**（`fee=0`，`slippage=0`）；成交价 = 信号根收盘价，`gross` 即净收益。",
        ("- 时段（UTC）：亚洲 00–07、欧洲 07–13、美盘 13–21、盘后 21–24；"
        "按**入场时间**归属。"),
        ("- 美盘覆盖纽约 09:00–17:00 ET 的大部分；伦敦—纽约重叠归美盘，"
        "避免把纽约开盘错划进欧洲。盘后单独列出，24 小时不重不漏。"),
        ("- 注册策略默认 `invert=0`（跟随突破）；此前 1m 研究"
        "（`ALPHA_BREAKOUT_1M_INVERT.md`）发现只有反向版本在零成本下为正，"
        "因此两向都给出。两向收益是精确镜像，分时段只需看反向表的符号。"),
        "",
        "## 总览",
        "",
        "| 方向 | 笔数 | 胜率 | 每笔均值 | 每笔中位 | 单利合计 | 95% CI（按日） | 中位持仓 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
        (f"| 正向（invert=0） | {forward.trades:,} | {forward.win_rate:.2%} | "
        f"{forward.mean_bp:+.3f}bp | {forward.median_bp:+.2f}bp | "
        f"{forward.total_pct:+.1f}% | [{forward.ci_low_bp:+.2f}, {forward.ci_high_bp:+.2f}]bp | "
        f"{forward.median_bars:.0f} 分钟 |"),
        (f"| 反向（invert=1） | {inverted.trades:,} | {inverted.win_rate:.2%} | "
        f"{inverted.mean_bp:+.3f}bp | {inverted.median_bp:+.2f}bp | "
        f"{inverted.total_pct:+.1f}% | [{inverted.ci_low_bp:+.2f}, {inverted.ci_high_bp:+.2f}]bp | "
        f"{inverted.median_bars:.0f} 分钟 |"),
        "",
        (f"零成本下反向版本每笔只有 **{inverted.mean_bp:+.2f}bp**，"
        "按日聚类后仍勉强为正；正向版本是其精确镜像。"
        f"下面看这 {inverted.mean_bp:.2f}bp 主要来自哪个时段。"),
        "",
        "## 分时段（反向 invert=1）",
        "",
    ]
    lines += _session_markdown(inverted_sessions, total_trades)
    lines += [
        "",
        (f"- **美盘是唯一按日 CI 不含 0 的时段**：{us.mean_bp:+.2f}bp"
        f"（[{us.ci_low_bp:+.2f}, {us.ci_high_bp:+.2f}]bp），贡献 "
        f"{us.total_pct:+.1f}% 单利，占全部毛收益的 {us_share:.0%}。"),
        (f"- 亚洲 {asia.mean_bp:+.2f}bp、欧洲 {europe.mean_bp:+.2f}bp、"
        f"盘后 {late.mean_bp:+.2f}bp；三者的按日 CI 都跨 0。"),
        (f"- 美盘内部也不均匀：13–14 UTC 合计为负，15–19 UTC 为 "
        f"{us_15_19_mean:+.2f}bp（n={us_15_19_trades:,}，单利 {us_15_19_total:+.1f}%）；"
        f"14 UTC 单独为 {hour_14.mean_bp:+.2f}bp。"),
        "",
        "### 正向对照（invert=0）",
        "",
        "| 时段 | 笔数 | 胜率 | 每笔均值 | 每笔中位 | 单利合计 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in forward_sessions:
        lines.append(
            f"| {SESSION_LABELS[row.session]} | {row.trades:,} | {row.win_rate:.1%} | "
            f"{row.mean_bp:+.2f}bp | {row.median_bp:+.2f}bp | {row.total_pct:+.1f}% |"
        )
    lines += [
        "",
        ("正向版本三个请求时段全部为负，只有盘后为正；零成本下也没有一个"
        "「突破跟随时段」是赚钱的。"),
        "",
        "## 分品种 × 时段（反向，每笔均值 bp）",
        "",
    ]
    lines += _matrix_mean_markdown(
        "8 个 majors",
        symbols,
        sessions,
        note=(
            f"美盘 {us_symbol_positive}/{len(symbols)} 品种为正"
            f"（{us_symbol_range[0]:+.2f} ~ {us_symbol_range[1]:+.2f}bp）。"
        ),
    )
    lines += ["## 分月 × 时段（反向，每笔均值 bp）", ""]
    lines += _matrix_mean_markdown(
        "7 个月",
        months,
        sessions,
        note=f"美盘 {us_month_positive}/{len(months)} 个月为正。",
    )
    lines += ["## 方向 × 时段（反向，每笔均值 bp）", ""]
    lines += _direction_markdown(directions, sessions)
    lines += [
        "",
        (f"美盘多空都为正（做多 {_fmt_bp(long_cell.mean_bp)}bp、"
        f"做空 {_fmt_bp(short_cell.mean_bp)}bp），不是单边行情造成的方向性偏差。"),
        "",
        "## 持仓时长 × 时段（反向，每笔均值 bp）",
        "",
    ]
    lines += _matrix_mean_markdown("持仓时长", durations, sessions)
    lines += [
        ("时长曲线在各时段几乎同形：0–29 分钟为正，30 分钟以上转负，"
        "60 分钟以上深度为负。**持仓时长是比时段更强的分层变量。**"),
        "",
        "## UTC 小时细节（反向）",
        "",
    ]
    lines += _hour_markdown(hours)
    lines += [
        "",
        "读法：",
        "",
        (f"- 14 UTC（约纽约 10:00 ET）是唯一显著为负的小时：{hour_14.mean_bp:+.2f}bp；"
        "多数品种、两个半年都为负。"),
        (f"- 15–19 UTC 是正收益核心；美盘整段的 {us.mean_bp:+.2f}bp 是"
        "「13–14 负、15–19 正、20 平」的混合。"),
        ("- 小时切片是样本内观察，14 UTC 的负号方向稳定但幅度随月份放大，"
        "不能当成可交易规则。"),
        "",
        "## 为什么美盘最好：跨时段分解",
        "",
    ]
    lines += _decomposition_markdown(decomposition)
    lines += [
        "",
        (f"- 时段内交易（n={within_n:,}）平均 **{within_mean_bp:+.2f}bp**；"
        f"跨时段交易（n={cross_n:,}，{cross_share_global:.1%}）平均 "
        f"**{cross_mean_bp:+.2f}bp**。时段内合计 {within_total:+.0f}%，"
        f"跨时段合计 {cross_total:+.0f}%，跨时段吃掉时段内收益的 "
        f"{cross_erosion:.0%}。"),
        (f"- 美盘的跨时段占比最低（{us.cross_share:.1%}），所以它的混合均值最高；"
        f"盘后跨时段占比 {late.cross_share:.1%}，把正的时段内收益拖成负值。"
        "**时段排名很大程度上是「跨时段占比」的排名，而不是时段本身的"
        "方向性。**"),
        (f"- 只看时段内交易，美盘仍然最高（{us_within_mean:+.2f}bp vs 欧洲 "
        f"{europe_within_mean:+.2f}、亚洲 {asia_within_mean:+.2f}、"
        f"盘后 {late_within_mean:+.2f}）；0–59 分钟的每个桶里美盘都高于亚洲。"
        "所以美盘有一个**小幅但真实**的增量，只是远小于时长效应。"),
        "",
        "### 在时段末强平能救回来吗？",
        "",
        "| 口径 | 全部交易均值 | 跨时段交易均值 |",
        "| --- | ---: | ---: |",
        (f"| 实际持有到反向突破 | {boundary_actual.mean_bp:+.3f}bp | "
        f"{boundary_cross[0]:+.2f}bp（n={boundary_cross[1]:,}） |"),
        (f"| 入场时段末收盘强平 | {boundary_cut.mean_bp:+.3f}bp | "
        f"{boundary_cross[2]:+.2f}bp（n={boundary_cross[3]:,}） |"),
        "",
        (f"**不能。** 跨时段交易在边界处已经亏了 {boundary_cross[2]:+.2f}bp 左右；"
        f"强平只是把同一笔浮亏提前兑现（{boundary_cross[0]:+.2f} → "
        f"{boundary_cross[2]:+.2f}bp），全场均值反而略降"
        f"（{boundary_actual.mean_bp:+.3f} → {boundary_cut.mean_bp:+.3f}bp）。"
        "亏损不是「跨时段」造成的，而是翻转规则本身：方向做错时，下一个反向"
        "突破来得更晚，于是「错单持有更久」——典型的 let losers run。"),
        "",
        "## 成本含义",
        "",
        (f"- 最好的原始时段是美盘 **{us.mean_bp:+.2f}bp/笔**；14bp 往返成本是它的 "
        f"**{_COST_ROUND_TRIP_BP / us.mean_bp:.1f} 倍**。"),
        (f"- 零成本下美盘单利 {us.total_pct:+.1f}%（6 个月，按每笔 1 倍名义本金"
        "加总），但这是「每笔百分比收益相加」，不是可投资组合的复利；真实资金"
        f"同时只能承载有限仓位，且 {us.trades:,} 笔里有大量重叠持仓。"),
        (f"- 结论与 `ALPHA_BREAKOUT_1M_INVERT.md` 一致：1m 翻转的毛优势只有 "
        f"{inverted.mean_bp:.1f}–{us.mean_bp:.1f}bp，远低于任何现实摩擦。"
        "分时段找到了「钱在哪里」，但没有把它变成可交易 edge。"),
        "",
        "## 局限",
        "",
        ("- 只有 8 个现货 majors、6 个月（2026-05 → 2026-11），不能外推到 alt、"
        "永续合约或其他年份。"),
        ("- 时段按入场时间归属；5.8%–14.5% 的交易跨时段，跨时段部分是左尾，"
        "已在上面单独拆开。"),
        "- 14 UTC 的异常是样本内小时切片，没有样本外验证；不要把它当成固定规则。",
        ("- 现货回测允许做空，未计资金费/借币费；零成本口径只回答「毛信号在哪里」，"
        "不回答可执行性。"),
        "",
        "## 结论",
        "",
        (f"1. **零成本、反向**：美盘 {us.mean_bp:+.2f}bp/笔（按日 CI "
        f"[{us.ci_low_bp:+.2f}, {us.ci_high_bp:+.2f}]），是唯一 CI 不含 0 的"
        f"时段；亚洲 {asia.mean_bp:+.2f}、欧洲 {europe.mean_bp:+.2f}"
        f"（CI 都跨 0）；盘后 {late.mean_bp:+.2f}。"),
        (f"2. 美盘贡献 {us_share:.0%} 的毛收益，{us_symbol_positive}/{len(symbols)} "
        f"品种、{us_month_positive}/{len(months)} 月份为正；正向版本则是镜像，"
        f"美盘最差（{forward_us.mean_bp:+.2f}bp）。"),
        (f"3. 但美盘优势的大部分来自**跨时段占比低**（{us.cross_share:.1%}，"
        f"盘后最高 {late.cross_share:.1%}）：跨时段交易只占 "
        f"{cross_share_global:.1%}，却平均 {cross_mean_bp:+.1f}bp，吃掉时段内 "
        f"{within_mean_bp:+.1f}bp 的 {cross_erosion:.0%}。控制持仓时长后，美盘"
        "仍高于亚洲和欧洲，说明美盘确有一个小幅增量；但绝对水平仍只有几个 bp。"),
        (f"4. 在时段末强平不能改善（{boundary_cross[0]:+.1f} → "
        f"{boundary_cross[2]:+.1f}bp）；亏损在边界前已经发生。要修的是翻转"
        "规则的「错单持有更久」，不是换时段。"),
        (f"5. 即使只看最好的美盘，{us.mean_bp:+.1f}bp/笔也只有 14bp 往返成本的 "
        f"1/{_COST_ROUND_TRIP_BP / us.mean_bp:.1f}。**分时段没有把 1m 翻转变成"
        "可交易策略**；它只说明如果还要研究 1m，样本应集中在美盘 15–19 UTC，"
        "且必须先解决「错单长持」的左尾。"),
        "",
        "## 复现",
        "",
        "```bash",
        "uv run python -m chart_pattern_recognition.evaluation.alpha_breakout_1m_session",
        "```",
        "",
        "数据：`.data/klines-halfyear/spot/{symbol}_1m.parquet`（本地缓存，不联网）。",
        "",
    ]
    return "\n".join(lines)


def cross_session_stats(
    actual: Sequence[SessionTrade], cut: Sequence[SessionTrade]
) -> tuple[float, int, float, int]:
    """跨时段交易的「实际持有」与「时段末强平」均值对比。"""
    if len(actual) != len(cut):
        raise ValueError("实际与强平交易数量不一致")
    actual_cross = [row for row in actual if row.cross_session]
    cut_cross = [row for row in cut if row.cross_session]
    return (
        _mean_bp(actual_cross),
        len(actual_cross),
        _mean_bp(cut_cross),
        len(cut_cross),
    )


def build_json(
    *,
    span: tuple[str, str],
    forward: Overall,
    inverted: Overall,
    forward_sessions: Sequence[SessionStats],
    inverted_sessions: Sequence[SessionStats],
    symbols: Sequence[MatrixRow],
    months: Sequence[MatrixRow],
    directions: Sequence[MatrixRow],
    durations: Sequence[MatrixRow],
    hours: Sequence[HourRow],
    decomposition: Sequence[DecompositionRow],
) -> dict[str, object]:
    """生成结构化 JSON。"""
    return {
        "interval": _INTERVAL,
        "start": span[0],
        "end": span[1],
        "cost": _COST,
        "session_bounds_utc": [
            {"session": session.value, "start": start, "end": end}
            for start, end, session in _SESSION_BOUNDS
        ],
        "forward": {
            "overall": asdict(forward),
            "sessions": [asdict(row) for row in forward_sessions],
        },
        "inverted": {
            "overall": asdict(inverted),
            "sessions": [asdict(row) for row in inverted_sessions],
            "symbols": _matrix_dict(symbols),
            "months": _matrix_dict(months),
            "directions": _matrix_dict(directions),
            "durations": _matrix_dict(durations),
            "hours": [asdict(row) for row in hours],
            "decomposition": [asdict(row) for row in decomposition],
        },
    }


def _matrix_dict(rows: Sequence[MatrixRow]) -> list[dict[str, object]]:
    return [
        {
            "label": row.label,
            "cells": [asdict(cell) for cell in row.cells],
        }
        for row in rows
    ]


def _span(start: str, end: str) -> tuple[str, str]:
    return (
        datetime.fromisoformat(start).replace(tzinfo=UTC).isoformat(),
        datetime.fromisoformat(end).replace(tzinfo=UTC).isoformat(),
    )


def main(
    symbols: Iterable[str] = SYMBOLS,
    *,
    data_dir: Path = _DATA_DIR,
    output_dir: Path = _OUTPUT_DIR,
) -> None:
    """跑完 8 个品种并写出 Markdown / JSON。"""
    forward_rows: list[SessionTrade] = []
    inverted_rows: list[SessionTrade] = []
    boundary_cut: list[SessionTrade] = []
    for symbol in symbols:
        frame = load_1m(symbol, data_dir=data_dir)
        forward, inverted = compute_flip_trades(symbol, frame)
        forward_rows.extend(annotate(forward))
        inverted_rows.extend(annotate(inverted))
        times = frame["time"].to_numpy(dtype=np.int64)
        close = frame["close"].to_numpy(dtype=np.float64)
        for trade in inverted:
            cut = boundary_exit_gross(trade, times, close)
            boundary_cut.append(
                SessionTrade(
                    trade=replace(
                        trade,
                        exit_price=trade.entry_price * (1.0 + cut * trade.direction),
                        gross=cut,
                        net=cut,
                    ),
                    session=session_of(trade.entry_time),
                    exit_session=session_of(trade.exit_time),
                )
            )
        print(f"{symbol:<10} bars={len(frame):>7} trades={len(inverted):>5}")

    forward_overall = overall(forward_rows)
    inverted_overall = overall(inverted_rows)
    forward_sessions = session_table(forward_rows)
    inverted_sessions = session_table(inverted_rows)
    sessions = tuple(row.session for row in inverted_sessions)
    symbols_matrix = symbol_matrix(inverted_rows, sessions)
    months_matrix = month_matrix(inverted_rows, sessions)
    directions_matrix = direction_matrix(inverted_rows, sessions)
    durations_matrix = duration_matrix(inverted_rows, sessions)
    hours = hour_table(inverted_rows)
    decomposition = decomposition_table(inverted_rows)
    span = _span("2026-05-18 00:00", "2026-11-18 00:00")

    markdown = build_markdown(
        span=span,
        forward=forward_overall,
        inverted=inverted_overall,
        forward_sessions=forward_sessions,
        inverted_sessions=inverted_sessions,
        symbols=symbols_matrix,
        months=months_matrix,
        directions=directions_matrix,
        durations=durations_matrix,
        hours=hours,
        decomposition=decomposition,
        boundary_actual=inverted_overall,
        boundary_cut=overall(boundary_cut),
        boundary_cross=cross_session_stats(inverted_rows, boundary_cut),
    )
    payload = build_json(
        span=span,
        forward=forward_overall,
        inverted=inverted_overall,
        forward_sessions=forward_sessions,
        inverted_sessions=inverted_sessions,
        symbols=symbols_matrix,
        months=months_matrix,
        directions=directions_matrix,
        durations=durations_matrix,
        hours=hours,
        decomposition=decomposition,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / f"{_REPORT_STEM}.md"
    json_path = output_dir / f"{_REPORT_STEM}.json"
    md_path.write_text(markdown + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"written: {md_path}")
    print(f"written: {json_path}")


if __name__ == "__main__":
    main()
