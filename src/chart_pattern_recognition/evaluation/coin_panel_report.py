"""COIN 面板：选样、4h 宽表、as-of 资格与覆盖报告。

只做数据层：从当前快照里选 COIN、下载/读取 4h K 线、拼成 time × symbol 宽表，
并按每个时点判定“上市满 30 天 + 30 天成交额中位数 ≥ $1M + 当前 close 有效”。

不计算收益、不做排序结论。口径见 `.memory/43-universe-census.md` 第八节。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.instruments import Instrument, InstrumentError
from ..derivatives.universe import (
    ContractInfo,
    ContractType,
    Ticker24h,
    UnderlyingType,
)
from ..market.binance import BinanceError
from ..market.quotes import load_ohlcv_range
from .universe_census_report import load_latest_snapshot

__all__ = [
    "Panel",
    "PanelSummary",
    "SymbolCoverage",
    "download_frames",
    "eligibility",
    "main",
    "render_markdown",
    "select_symbols",
    "summarize",
    "watch_panel",
    "wide_panel",
    "write_panel",
    "write_report",
]

SCHEMA = "coin-panel-v1"
INTERVAL = "4h"
BAR_HOURS = 4
TOP_N = 100
MIN_QUOTE_VOLUME = 1_000_000.0
MIN_HISTORY_DAYS = 30
LIQUIDITY_DAYS = 30
START_S = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())
PANEL_DIR = Path(".data/panels")
OUTPUT_DIR = Path(".data/trade-review")

Progress = Callable[[int, int, str], None]
Loader = Callable[[ContractInfo, str, int, int], pd.DataFrame]


@dataclass(frozen=True, slots=True)
class Panel:
    """time × symbol 的宽表；未上市/缺失为 NaN。"""

    times: NDArray[np.int64]
    symbols: tuple[str, ...]
    close: NDArray[np.float64]
    quote_volume: NDArray[np.float64]
    onboard_s: NDArray[np.int64]


@dataclass(frozen=True, slots=True)
class SymbolCoverage:
    """一个品种在面板里的覆盖。"""

    symbol: str
    bars: int
    first_s: int | None
    last_s: int | None
    median_quote_volume: float
    eligible_bars: int


@dataclass(frozen=True, slots=True)
class PanelSummary:
    """面板覆盖与资格汇总。"""

    n_symbols: int
    n_bars: int
    start: str
    end: str
    coverage: tuple[SymbolCoverage, ...]
    dropped: tuple[str, ...]
    eligible_min: int
    eligible_median: float
    eligible_max: int
    eligible_share: float


def select_symbols(
    contracts: Sequence[ContractInfo],
    tickers: Sequence[Ticker24h],
    *,
    top_n: int = TOP_N,
    min_quote_volume: float = MIN_QUOTE_VOLUME,
) -> tuple[ContractInfo, ...]:
    """COIN + TRADING + 当前成交额达标，按成交额降序取前 N。"""
    if top_n < 1:
        raise ValueError(f"top_n 必须 >= 1，实际 {top_n}")
    by_symbol = {ticker.symbol: ticker for ticker in tickers}
    candidates: list[tuple[float, ContractInfo]] = []
    for contract in contracts:
        if contract.underlying_type is not UnderlyingType.COIN:
            continue
        if contract.quote_asset != "USDT":
            continue
        if contract.contract_type is not ContractType.PERPETUAL:
            continue
        if not contract.is_trading:
            continue
        ticker = by_symbol.get(contract.symbol)
        if ticker is None or ticker.quote_volume < min_quote_volume:
            continue
        candidates.append((ticker.quote_volume, contract))
    candidates.sort(key=lambda pair: (-pair[0], pair[1].symbol))
    return tuple(contract for _, contract in candidates[:top_n])


def wide_panel(
    frames: Mapping[str, pd.DataFrame],
    contracts: Sequence[ContractInfo],
) -> Panel:
    """把逐品种 4h K 线对齐成宽表；缺失保持 NaN。"""
    times = sorted(
        {
            int(value)
            for frame in frames.values()
            for value in frame["time"].tolist()
        }
    )
    if not times:
        raise ValueError("没有任何 K 线，无法构建面板")
    index = pd.Index(times, name="time")
    closes: list[pd.Series] = []
    volumes: list[pd.Series] = []
    for contract in contracts:
        frame = frames.get(contract.symbol)
        if frame is None or frame.empty:
            closes.append(pd.Series(np.nan, index=index))
            volumes.append(pd.Series(np.nan, index=index))
            continue
        table = frame.set_index("time")
        closes.append(table["close"].reindex(index))
        volumes.append(
            (table["close"] * table["volume"]).reindex(index)
        )
    times_array = np.asarray(times, dtype=np.int64)
    close_array = np.column_stack(
        [series.to_numpy(dtype=np.float64) for series in closes]
    )
    volume_array = np.column_stack(
        [series.to_numpy(dtype=np.float64) for series in volumes]
    )
    onboard_s = np.asarray(
        [
            (contract.onboard_ms or 0) // 1000
            for contract in contracts
        ],
        dtype=np.int64,
    )
    return Panel(
        times=times_array,
        symbols=tuple(contract.symbol for contract in contracts),
        close=close_array,
        quote_volume=volume_array,
        onboard_s=onboard_s,
    )


def eligibility(
    panel: Panel,
    *,
    min_history_days: int = MIN_HISTORY_DAYS,
    liquidity_days: int = LIQUIDITY_DAYS,
    min_quote_volume: float = MIN_QUOTE_VOLUME,
) -> NDArray[np.bool_]:
    """每个 4h 时点的 as-of 资格：历史、成交额、当前价格三者同时满足。"""
    bars_per_day = 24 // BAR_HOURS
    liquidity_bars = liquidity_days * bars_per_day
    history_ok = panel.times[:, None] >= (
        panel.onboard_s[None, :] + min_history_days * 86_400
    )
    valid = np.isfinite(panel.close) & (panel.quote_volume > 0.0)
    rolling = (
        pd.DataFrame(panel.quote_volume)
        .rolling(liquidity_bars, min_periods=liquidity_bars)
        .median()
        .to_numpy(dtype=np.float64)
    )
    return history_ok & valid & (rolling >= min_quote_volume)


def watch_panel(panel: Panel, mask: NDArray[np.bool_]) -> Panel:
    """只保留整列 close 有效且至少有一次资格的品种。"""
    keep = np.isfinite(panel.close).all(axis=0) & mask.any(axis=0)
    return Panel(
        times=panel.times,
        symbols=tuple(
            symbol
            for symbol, include in zip(panel.symbols, keep, strict=True)
            if include
        ),
        close=panel.close[:, keep],
        quote_volume=panel.quote_volume[:, keep],
        onboard_s=panel.onboard_s[keep],
    )


def summarize(panel: Panel, mask: NDArray[np.bool_]) -> PanelSummary:
    """覆盖与资格汇总；不涉及收益。"""
    counts = mask.sum(axis=1)
    coverage: list[SymbolCoverage] = []
    dropped: list[str] = []
    for index, symbol in enumerate(panel.symbols):
        valid = np.isfinite(panel.close[:, index])
        eligible = int(mask[:, index].sum())
        if eligible == 0:
            dropped.append(symbol)
        times = panel.times[valid]
        coverage.append(
            SymbolCoverage(
                symbol=symbol,
                bars=int(valid.sum()),
                first_s=int(times[0]) if times.size else None,
                last_s=int(times[-1]) if times.size else None,
                median_quote_volume=float(
                    np.nanmedian(panel.quote_volume[valid, index])
                )
                if valid.any()
                else 0.0,
                eligible_bars=eligible,
            )
        )
    return PanelSummary(
        n_symbols=len(panel.symbols),
        n_bars=int(panel.times.size),
        start=_iso(int(panel.times[0])),
        end=_iso(int(panel.times[-1])),
        coverage=tuple(coverage),
        dropped=tuple(dropped),
        eligible_min=int(counts.min()) if counts.size else 0,
        eligible_median=float(np.median(counts)) if counts.size else 0.0,
        eligible_max=int(counts.max()) if counts.size else 0,
        eligible_share=float(mask.mean()) if mask.size else 0.0,
    )


def download_frames(
    contracts: Sequence[ContractInfo],
    *,
    interval: str,
    end_s: int,
    loader: Loader | None = None,
    on_progress: Progress | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """逐品种加载；单品种失败只记录，不中断批次。"""
    fetch = loader or _default_loader
    frames: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}
    total = len(contracts)
    for position, contract in enumerate(contracts, start=1):
        start_s = max(
            START_S,
            (contract.onboard_ms or 0) // 1000,
        )
        try:
            frame = fetch(contract, interval, start_s, end_s)
        except (BinanceError, InstrumentError, OSError) as exc:
            errors[contract.symbol] = str(exc)
            frame = pd.DataFrame()
        if frame.empty:
            errors.setdefault(contract.symbol, "empty")
        else:
            frames[contract.symbol] = frame
        if on_progress is not None:
            on_progress(position, total, contract.symbol)
    return frames, errors


def render_markdown(summary: PanelSummary) -> str:
    """渲染覆盖报告；明确不报收益。"""
    lines = [
        "# COIN 面板（4h）",
        "",
        f"- 口径：`.memory/43-universe-census.md` 第八节（`{SCHEMA}`）",
        f"- 区间：{summary.start} → {summary.end}",
        f"- 品种：{summary.n_symbols}；4h 根数：{summary.n_bars}",
        "- **不报收益，也不做排序结论。** 本报告只回答“面板能不能用、每个时点有多少品种可用”。",
        "- **survivor-conditional**：名单来自当前 exchangeInfo，退市品种不在面板里。",
        "- as-of 资格：上市满 30 天、30 天 4h 成交额中位数 ≥ $1M、当前 close 有效。",
        "",
        "## 资格汇总",
        "",
        "| 项 | 数值 |",
        "| --- | ---: |",
        f"| 每时点可用品种最少 | {summary.eligible_min} |",
        f"| 中位数 | {summary.eligible_median:.0f} |",
        f"| 最多 | {summary.eligible_max} |",
        f"| 资格格占比 | {summary.eligible_share:.1%} |",
        f"| 从未达标品种 | {len(summary.dropped)} |",
        "",
    ]
    if summary.dropped:
        lines.extend(
            [
                "从未达标的品种：",
                "",
                "`" + "`, `".join(summary.dropped[:50]) + "`",
                "",
            ]
        )
    lines.extend(
        [
            "## 品种覆盖",
            "",
            "| symbol | 有效根数 | 首根 | 末根 | 4h 成交额中位数 | 资格根数 |",
            "| --- | ---: | --- | --- | ---: | ---: |",
        ]
    )
    for item in sorted(
        summary.coverage,
        key=lambda row: row.median_quote_volume,
        reverse=True,
    ):
        lines.append(
            f"| {item.symbol} | {item.bars} | {_date(item.first_s)} | "
            f"{_date(item.last_s)} | {_money(item.median_quote_volume)} | "
            f"{item.eligible_bars} |"
        )
    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- 资格是逐时点判定的，不是“今天达标就整段可用”；回测必须按 mask 取数。",
            "- 当前名单缺少退市品种；任何排序研究都要写成 survivor-conditional。",
            "- 本面板不含资金费与点差；排序检验必须另立预注册并单独定义成本。",
            "- 股票/商品/外汇不在本面板；它们 100% 上市不足 1 年，暂不做回测。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_panel(panel: Panel, directory: Path = PANEL_DIR) -> Path:
    """写 close / quoteVolume 两个宽表与 manifest，返回目录。"""
    directory.mkdir(parents=True, exist_ok=True)
    close_frame = pd.DataFrame(panel.close, columns=panel.symbols)
    close_frame.insert(0, "time", panel.times)
    close_frame.to_parquet(directory / "coin_4h_close.parquet", index=False)
    volume_frame = pd.DataFrame(panel.quote_volume, columns=panel.symbols)
    volume_frame.insert(0, "time", panel.times)
    volume_frame.to_parquet(
        directory / "coin_4h_quote_volume.parquet", index=False
    )
    (directory / "coin_4h_manifest.json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "interval": INTERVAL,
                "symbols": list(panel.symbols),
                "onboard_s": panel.onboard_s.tolist(),
                "start": _iso(int(panel.times[0])),
                "end": _iso(int(panel.times[-1])),
                "bars": int(panel.times.size),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return directory


def write_report(
    summary: PanelSummary, directory: Path = OUTPUT_DIR
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "COIN_PANEL.md"
    path.write_text(render_markdown(summary), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "interval": INTERVAL,
                "start": summary.start,
                "end": summary.end,
                "summary": {
                    "symbols": summary.n_symbols,
                    "bars": summary.n_bars,
                    "eligible_min": summary.eligible_min,
                    "eligible_median": summary.eligible_median,
                    "eligible_max": summary.eligible_max,
                    "eligible_share": summary.eligible_share,
                    "dropped": list(summary.dropped),
                },
                "coverage": [
                    {
                        "symbol": item.symbol,
                        "bars": item.bars,
                        "first": _date(item.first_s),
                        "last": _date(item.last_s),
                        "median_quote_volume": item.median_quote_volume,
                        "eligible_bars": item.eligible_bars,
                    }
                    for item in summary.coverage
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main(top_n: int = TOP_N) -> None:
    snapshot = load_latest_snapshot()
    contracts = select_symbols(
        snapshot.contracts, snapshot.tickers, top_n=top_n
    )
    print(f"selected {len(contracts)} COIN symbols")
    end_s = int(time.time())

    def progress(position: int, total: int, symbol: str) -> None:
        if position % 10 == 0 or position == total:
            print(f"  {position}/{total} {symbol}")

    frames, errors = download_frames(
        contracts,
        interval=INTERVAL,
        end_s=end_s,
        on_progress=progress,
    )
    print(f"downloaded {len(frames)} symbols; failures {len(errors)}")
    for symbol, message in list(errors.items())[:10]:
        print(f"  ! {symbol}: {message}")
    panel = wide_panel(frames, contracts)
    mask = eligibility(panel)
    summary = summarize(panel, mask)
    directory = write_panel(panel)
    path = write_report(summary)
    print(f"panel: {directory}")
    print(f"written: {path}")
    print(
        f"bars {summary.n_bars} symbols {summary.n_symbols} "
        f"eligible {summary.eligible_min}/{summary.eligible_median:.0f}/"
        f"{summary.eligible_max} share {summary.eligible_share:.1%}"
    )


def _default_loader(
    contract: ContractInfo, interval: str, start_s: int, end_s: int
) -> pd.DataFrame:
    result = load_ohlcv_range(
        Instrument.usdm(contract.symbol), interval, start_s, end_s
    )
    return result.frame


def _iso(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def _date(stamp: int | None) -> str:
    if stamp is None:
        return "—"
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")


def _money(value: float) -> str:
    if value >= 1_000_000_000.0:
        return f"${value / 1_000_000_000.0:.2f}B"
    if value >= 1_000_000.0:
        return f"${value / 1_000_000.0:.2f}M"
    if value >= 1_000.0:
        return f"${value / 1_000.0:.1f}K"
    return f"${value:.0f}"


if __name__ == "__main__":
    main()
