"""资金费读取：归档拉取与本地缓存（FundingSeries / fetch_funding / load_funding）。

从 evaluation/smc_ob_v2.py 抽出的共享基建，供前向台账（research/perp_bos_forward.py）
与评估脚本共用。
"""

from __future__ import annotations

import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from numpy.typing import NDArray

_FUNDING_DIR = Path(".data") / "funding"
_VISION_URL = "https://data.binance.vision/data/futures/um/monthly/fundingRate"
_TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class FundingSeries:
    """一个交易对的资金费结算序列（秒级时间戳 + 每次费率）。

    时间戳与行情 ``time`` 列、``trigger_time`` 同单位（秒），避免调用方换算。
    """

    symbol: str
    times: NDArray[np.int64]
    rates: NDArray[np.float64]

    def cost(
        self,
        *,
        entry_time: int,
        exit_time: int,
        direction: int,
        notional: float,
    ) -> float:
        """持仓区间的资金费成本；正数表示支出。

        结算时点落在 ``(entry_time, exit_time]`` 才计入：入场之前的结算与你无关，
        出场当根不会持有到下一次结算。
        """
        if exit_time <= entry_time:
            return 0.0
        mask = (self.times > entry_time) & (self.times <= exit_time)
        return float(direction * self.rates[mask].sum() * notional)

    def coverage(self, start: int, end: int) -> float:
        """结算序列覆盖的时间占比，用于暴露数据缺口。"""
        if end <= start or self.times.size == 0:
            return 0.0
        first = int(self.times[0])
        last = int(self.times[-1])
        covered = max(0, min(last, end) - max(first, start))
        return covered / (end - start)


def _month_keys(start: int, end: int) -> list[str]:
    """[start, end] 覆盖的月份，格式 YYYY-MM。"""
    first = datetime.fromtimestamp(start, tz=UTC)
    last = datetime.fromtimestamp(end, tz=UTC)
    keys: list[str] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        keys.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return keys


def _vision_get(url: str) -> httpx.Response | None:
    """静态归档下载；404 表示当月未上市，网络抖动则退避重试。"""
    last: Exception | None = None
    for attempt in range(4):
        try:
            response = httpx.get(url, timeout=_TIMEOUT)
        except httpx.HTTPError as error:
            last = error
            time.sleep(0.6 * (attempt + 1))
            continue
        if response.status_code == 404:
            return None
        if response.status_code == 200:
            return response
        last = httpx.HTTPStatusError(
            f"HTTP {response.status_code}", request=response.request, response=response
        )
        time.sleep(0.6 * (attempt + 1))
    assert last is not None
    raise last


def _month_frame(symbol: str, month: str) -> pd.DataFrame | None:
    """下载一个月的资金费归档；未上市（404）返回 None。"""
    url = f"{_VISION_URL}/{symbol}/{symbol}-fundingRate-{month}.zip"
    response = _vision_get(url)
    if response is None:
        return None
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        name = archive.namelist()[0]
        raw = pd.read_csv(io.BytesIO(archive.read(name)))
    return pd.DataFrame(
        {
            "time": raw["calc_time"].to_numpy(dtype=np.int64) // 1000,
            "rate": raw["last_funding_rate"].to_numpy(dtype=np.float64),
        }
    )


def fetch_funding(symbol: str, *, start: int, end: int) -> FundingSeries:
    """按月归档拉取资金费率（data.binance.vision），失败直接抛错。

    归档里的 ``calc_time`` 是毫秒，落库统一换算成秒，与行情 ``time`` 对齐。
    用归档而不是 REST：REST 在连续分页时会触发 403，归档是静态 CDN，可复现。
    """
    months = _month_keys(start, end)
    frames: list[pd.DataFrame] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_month_frame, symbol, month) for month in months]
        for future in futures:
            frame = future.result()
            if frame is not None and not frame.empty:
                frames.append(frame)
    if not frames:
        return FundingSeries(
            symbol=symbol,
            times=np.asarray([], dtype=np.int64),
            rates=np.asarray([], dtype=np.float64),
        )
    merged = pd.concat(frames, ignore_index=True).drop_duplicates(subset="time")
    merged = merged[(merged["time"] >= start) & (merged["time"] <= end)]
    merged = merged.sort_values("time")
    return FundingSeries(
        symbol=symbol,
        times=merged["time"].to_numpy(dtype=np.int64),
        rates=merged["rate"].to_numpy(dtype=np.float64),
    )


def load_funding(symbol: str, *, start: int, end: int, refresh: bool = False) -> FundingSeries:
    """读缓存；缺缓存或要求刷新时走网络并落盘。"""
    path = _FUNDING_DIR / f"{symbol}.parquet"
    if path.exists() and not refresh:
        frame = pd.read_parquet(path)
        mask = (frame["time"] >= start) & (frame["time"] <= end)
        return FundingSeries(
            symbol=symbol,
            times=frame.loc[mask, "time"].to_numpy(dtype=np.int64),
            rates=frame.loc[mask, "rate"].to_numpy(dtype=np.float64),
        )
    series = fetch_funding(symbol, start=start, end=end)
    _FUNDING_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"time": series.times, "rate": series.rates}).to_parquet(path, index=False)
    return series
