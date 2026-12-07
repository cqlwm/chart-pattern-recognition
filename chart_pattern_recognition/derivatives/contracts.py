"""L0.2 衍生品采集规格：指标枚举、端点参数与列映射的唯一来源。

只描述"采什么、怎么解析成内部列"，不发请求、不读写磁盘。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pandas import DataFrame, Series

BASE_URL = "https://fapi.binance.com"
PAGE_LIMIT = 500
DEFAULT_PERIOD = "1h"
LOOKBACK_DAYS = 30

MAJOR_SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)


class Metric(StrEnum):
    """可前向采集的滚动窗口指标。"""

    OPEN_INTEREST = "open_interest"
    BASIS = "basis"
    LONG_SHORT_ACCOUNT = "long_short_account"
    TAKER_VOLUME = "taker_volume"


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """一个指标的 Binance 端点与内部列映射。"""

    metric: Metric
    path: str
    time_field: str
    fields: tuple[tuple[str, str], ...]
    symbol_param: str = "symbol"
    extra_params: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.path.startswith("/"):
            raise ValueError(f"MetricSpec.path 必须以 / 开头，实际 {self.path}")
        if not self.time_field:
            raise ValueError("MetricSpec.time_field 不能为空")
        if not self.fields:
            raise ValueError("MetricSpec.fields 不能为空")
        internal = [name for _, name in self.fields]
        if len(set(internal)) != len(internal):
            raise ValueError(f"MetricSpec.fields 内部列重复：{internal}")
        if "time" in internal:
            raise ValueError("MetricSpec.fields 不得占用 time 列")

    @property
    def columns(self) -> tuple[str, ...]:
        return ("time", *(internal for _, internal in self.fields))

    def params(
        self,
        symbol: str,
        period: str,
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
        limit: int = PAGE_LIMIT,
    ) -> dict[str, str | int]:
        """构造请求参数；basis 用 `pair`，其余用 `symbol`。"""
        params: dict[str, str | int] = {
            self.symbol_param: symbol,
            "period": period,
            "limit": limit,
        }
        params.update(dict(self.extra_params))
        if start_ms is not None:
            params["startTime"] = start_ms
        if end_ms is not None:
            params["endTime"] = end_ms
        return params


METRIC_SPECS: dict[Metric, MetricSpec] = {
    Metric.OPEN_INTEREST: MetricSpec(
        metric=Metric.OPEN_INTEREST,
        path="/futures/data/openInterestHist",
        time_field="timestamp",
        fields=(
            ("sumOpenInterest", "open_interest"),
            ("sumOpenInterestValue", "open_interest_value"),
        ),
    ),
    Metric.BASIS: MetricSpec(
        metric=Metric.BASIS,
        path="/futures/data/basis",
        time_field="timestamp",
        fields=(
            ("futuresPrice", "futures_price"),
            ("indexPrice", "index_price"),
            ("basis", "basis"),
            ("basisRate", "basis_rate"),
        ),
        symbol_param="pair",
        extra_params=(("contractType", "PERPETUAL"),),
    ),
    Metric.LONG_SHORT_ACCOUNT: MetricSpec(
        metric=Metric.LONG_SHORT_ACCOUNT,
        path="/futures/data/globalLongShortAccountRatio",
        time_field="timestamp",
        fields=(
            ("longShortRatio", "long_short_ratio"),
            ("longAccount", "long_account"),
            ("shortAccount", "short_account"),
        ),
    ),
    Metric.TAKER_VOLUME: MetricSpec(
        metric=Metric.TAKER_VOLUME,
        path="/futures/data/takerlongshortRatio",
        time_field="timestamp",
        fields=(
            ("buySellRatio", "buy_sell_ratio"),
            ("buyVol", "buy_vol"),
            ("sellVol", "sell_vol"),
        ),
    ),
}

DEFAULT_METRICS: tuple[Metric, ...] = tuple(METRIC_SPECS)


def empty_metric_frame(spec: MetricSpec) -> DataFrame:
    """带固定列与 dtype 的空指标表。"""
    data: dict[str, Series] = {"time": Series(dtype="int64")}
    for _, internal in spec.fields:
        data[internal] = Series(dtype="float64")
    return DataFrame(data)
