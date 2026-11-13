"""K 线周期：唯一的周期清单与秒数映射。

`server/`、`cli/`、`strategy/` 共用；只依赖标准库，避免反向依赖与多处重复定义。
"""

from __future__ import annotations

SUPPORTED_INTERVALS: tuple[str, ...] = (
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
)
_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14_400,
    "6h": 21_600,
    "8h": 28_800,
    "12h": 43_200,
    "1d": 86_400,
    "3d": 259_200,
    "1w": 604_800,
}


def interval_seconds(interval: str) -> int:
    """周期对应的秒数。

    Raises
    ------
    ValueError
        未知周期。
    """
    try:
        return _INTERVAL_SECONDS[interval]
    except KeyError:
        raise ValueError(f"未知 interval: {interval}") from None
