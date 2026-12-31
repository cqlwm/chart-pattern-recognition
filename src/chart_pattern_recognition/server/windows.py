"""行情窗口装载与策略上位周期解析：路由层共用的数据边界。"""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import UTC, datetime

from fastapi import HTTPException
from pandas import DataFrame

from ..core.instruments import Instrument
from ..core.intervals import bar_open, bars_between, interval_approx_seconds
from ..market import quotes
from ..market.binance import OhlcvResult
from ..strategy import CorpusNotFoundError, Strategy, resolve_params
from .replay_schemas import ReplaySessionRequest
from .strategy_schemas import BacktestRequest

MAX_CHART_BARS = 50_000
MIN_CHART_BARS = 50
MAX_RANGE_BARS = 5_000


def start_bars(start_ts: int, interval: str, *, now: int | None = None) -> int:
    """把 start 时间戳换算成 `load_ohlcv` 的根数：覆盖 `[start, 最新]` 并留对齐余量。

    上限 `MAX_CHART_BARS` 与回测面板的最大窗口一致；起点太近时保底
    `MIN_CHART_BARS` 根，避免极限请求。
    """
    current = int(time.time()) if now is None else int(now)
    bars = max(0, bars_between(interval, int(start_ts), current) - 1) + 2
    return max(MIN_CHART_BARS, min(MAX_CHART_BARS, bars))


def validate_range(
    start: int,
    end: int,
    interval: str,
    *,
    max_bars: int,
) -> None:
    """校验闭区间；`/api/chart` 与 `/api/studies` 共用。"""
    if end <= start:
        raise HTTPException(status_code=422, detail="end 必须大于 start")
    estimated = bars_between(interval, start, end)
    if estimated > max_bars:
        raise HTTPException(
            status_code=422,
            detail=(
                f"区间过大：{interval} 约 {estimated} 根，"
                f"上限 {max_bars}；请缩小选区"
            ),
        )


def load_daily_ohlc_frame(
    instrument: Instrument,
    frame: DataFrame,
    *,
    closed_window: bool,
    now: int | None = None,
) -> DataFrame:
    """加载覆盖日内窗口首尾 UTC 自然日的 1d OHLC 帧。

    `load_ohlcv` 含当日未收盘日线，供主图（尾部贴住最新）使用；
    `load_ohlcv_range` 用于 `start/end` 闭区间窗口，只返回已收盘日线。
    """
    if frame.empty:
        return frame
    first_day = bar_open("1d", int(frame["time"].iloc[0]))
    last_day = bar_open("1d", int(frame["time"].iloc[-1]))
    if closed_window:
        return quotes.load_ohlcv_range(
            instrument, "1d", first_day, last_day
        ).frame
    current = int(time.time()) if now is None else int(now)
    days = max(bars_between("1d", first_day, max(last_day, current)), 2)
    return quotes.load_ohlcv(instrument, "1d", days).frame


def load_chart_window(
    instrument: Instrument,
    interval: str,
    *,
    limit: int,
    start: int | None,
    end: int | None,
) -> OhlcvResult:
    """按 `/api/chart` 的窗口语义读取同一帧，供 chart 与 studies 共用。"""
    if end is not None:
        if start is None:
            raise HTTPException(
                status_code=422, detail="end 需要与 start 一起使用"
            )
        validate_range(
            start,
            end,
            interval,
            max_bars=MAX_RANGE_BARS,
        )
        return quotes.load_ohlcv_range(instrument, interval, start, end)
    requested = start_bars(start, interval) if start is not None else limit
    return quotes.load_ohlcv(instrument, interval, requested)


def from_epoch(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=UTC)


def load_replay_frame(instrument: Instrument, request: ReplaySessionRequest) -> DataFrame:
    """回放窗口：`start`/`end`（UTC 秒）闭区间，否则最近 `bars` 根。"""
    if request.start is None and request.end is None:
        return quotes.load_ohlcv(instrument, request.interval, request.bars).frame
    if request.start is None or request.end is None:
        raise HTTPException(status_code=422, detail="自定义区间需要同时给出 start 与 end")
    return quotes.load_ohlcv_range(
        instrument, request.interval, request.start, request.end
    ).frame


def load_backtest_frame(
    instrument: Instrument, request: BacktestRequest
) -> DataFrame:
    """回测行情统一走 `.data/klines/{market}/` 缓存（与图表同一份数据）。

    `all_history=True` 时只读本地缓存里的全部连续已收盘 K 线，不触网；
    `start`/`end` 都给时按闭区间读取；否则取最近 `bars` 根（默认 5000）。
    """
    if request.all_history:
        if request.start is not None or request.end is not None:
            raise HTTPException(
                status_code=422, detail="all_history 不能与 start/end 同时给出"
            )
        frame = quotes.load_cached_ohlcv(instrument, request.interval)
        if frame.empty:
            raise CorpusNotFoundError(
                f"本地没有 {instrument.key} {request.interval} 的缓存行情，"
                "无法运行整个历史回测"
            )
        return frame
    if request.start is not None or request.end is not None:
        if request.start is None or request.end is None:
            raise HTTPException(status_code=422, detail="自定义区间需要同时给出 start 与 end")
        start = parse_day(request.start)
        end = parse_day(request.end)
        assert start is not None and end is not None
        return quotes.load_ohlcv_range(
            instrument,
            request.interval,
            int(start.timestamp()),
            int(end.timestamp()),
        ).frame
    return quotes.load_ohlcv(instrument, request.interval, request.bars).frame


_HTF_INTERVALS = {"1m": "5m", "5m": "15m", "15m": "1h", "1h": "4h"}

_HTF_MINUTES_TO_INTERVAL: dict[int, str] = {
    5: "5m",
    15: "15m",
    30: "30m",
    60: "1h",
    120: "2h",
    240: "4h",
    360: "6h",
    480: "8h",
    720: "12h",
    1440: "1d",
}


def resolve_htf_interval(execution: str, minutes: int) -> str:
    """把策略参数 `htf_minutes` 翻译成上位周期；0 表示自动。

    Raises
    ------
    HTTPException
        分钟数不在允许集合内，或上位周期不大于执行周期。
    """
    if minutes == 0:
        htf_interval = _HTF_INTERVALS.get(execution)
        if htf_interval is None:
            raise HTTPException(
                status_code=422,
                detail=f"{execution} 没有默认上位周期，请显式指定 htf_minutes",
            )
        return htf_interval

    htf_interval = _HTF_MINUTES_TO_INTERVAL.get(minutes)
    if htf_interval is None:
        allowed = "、".join(str(value) for value in sorted(_HTF_MINUTES_TO_INTERVAL))
        raise HTTPException(
            status_code=422,
            detail=f"htf_minutes 必须是 {allowed} 之一（0=自动），实际 {minutes}",
        )
    if interval_approx_seconds(htf_interval) <= interval_approx_seconds(execution):
        raise HTTPException(
            status_code=422,
            detail=f"上位周期 {htf_interval} 必须大于执行周期 {execution}",
        )
    return htf_interval


def load_htf_frame(
    instrument: Instrument,
    *,
    interval: str,
    params: Mapping[str, float],
    start: datetime | None,
    end: datetime | None,
    bars: int,
    strategy: Strategy,
    all_history: bool = False,
) -> DataFrame | None:
    """`requires_htf` 的策略需要上位周期；窗口按主周期根数折算。"""
    if not strategy.requires_htf:
        return None
    resolved = resolve_params(strategy, params)
    htf_interval = resolve_htf_interval(interval, int(resolved.get("htf_minutes", 0)))
    if all_history:
        frame = quotes.load_cached_ohlcv(instrument, htf_interval)
        if frame.empty:
            raise CorpusNotFoundError(
                f"本地没有 {instrument.key} {htf_interval} 的缓存行情，"
                "无法运行整个历史回测"
            )
        return frame
    if start is not None and end is not None:
        return quotes.load_ohlcv_range(
            instrument, htf_interval, int(start.timestamp()), int(end.timestamp())
        ).frame
    ratio = max(
        1,
        interval_approx_seconds(htf_interval) // interval_approx_seconds(interval),
    )
    limit = max(260, bars // ratio + 200)
    return quotes.load_ohlcv(instrument, htf_interval, limit).frame


def parse_day(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UTC)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"日期格式必须是 YYYY-MM-DD，实际 {value!r}"
        ) from exc
