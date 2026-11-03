"""L4.7 策略回测的契约：参数、信号、成交与成本。

策略是**向量化的**：`signals(frame, params)` 只返回四个布尔数组，不持有仓位、不做撮合。
持仓状态机只存在于 `engine.py` 一份实现，新增策略不需要复制交易逻辑。

口径见 `.memory/04-evaluation.md` 第二十七节。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

ParamKind = Literal["int", "float", "bool"]

_COLUMN_TIME = "time"
_COLUMN_CLOSE = "close"
_COLUMN_HIGH = "high"
_COLUMN_LOW = "low"


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """一个数值参数的定义；bool 用 0/1 表示，保证可写进台账。"""

    name: str
    label: str
    kind: ParamKind
    default: float
    min: float
    max: float
    step: float = 1.0

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("参数名不能为空")
        if self.min > self.max:
            raise ValueError(f"参数 {self.name} 的 min 不能大于 max")
        if not (self.min <= self.default <= self.max):
            raise ValueError(f"参数 {self.name} 的默认值不在 [{self.min}, {self.max}] 内")


@dataclass(frozen=True, slots=True)
class CostModel:
    """单边成本；往返 = 2 × (fee + slippage)。"""

    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("手续费与滑点不能为负")

    @property
    def round_trip(self) -> float:
        return 2.0 * (self.fee + self.slippage)


DEFAULT_COST = CostModel()


@dataclass(frozen=True, slots=True)
class SignalFrame:
    """四个等长布尔数组；在当根收盘即可知，不含未来信息。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    exit_long: NDArray[np.bool_]
    exit_short: NDArray[np.bool_]

    def __post_init__(self) -> None:
        lengths = {
            len(self.entry_long),
            len(self.entry_short),
            len(self.exit_long),
            len(self.exit_short),
        }
        if len(lengths) != 1:
            raise ValueError(f"四个信号数组必须等长，实际 {sorted(lengths)}")

    @property
    def length(self) -> int:
        return len(self.entry_long)

    @classmethod
    def empty(cls, length: int) -> SignalFrame:
        zeros = np.zeros(length, dtype=np.bool_)
        return cls(
            entry_long=zeros.copy(),
            entry_short=zeros.copy(),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
        )


@dataclass(frozen=True, slots=True)
class StrategyTrade:
    """一笔已平仓交易；收益是固定 1 单位名义的小数收益。"""

    symbol: str
    direction: int
    entry_index: int
    exit_index: int
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    bars: int
    gross: float
    net: float
    mfe: float
    mae: float

    @property
    def is_win(self) -> bool:
        return self.net > 0.0


class Strategy(Protocol):
    """策略协议：只产出信号，不做撮合。"""

    id: str
    name: str
    description: str
    version: str
    family: str
    intervals: tuple[str, ...]
    params: tuple[ParamSpec, ...]

    def signals(self, frame: DataFrame, params: Mapping[str, float]) -> SignalFrame:
        """给定行情与参数，返回当根可见的四个信号数组。"""
        ...


def frame_times(frame: DataFrame) -> NDArray[np.int64]:
    return frame[_COLUMN_TIME].to_numpy(dtype=np.int64)


def frame_close(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_CLOSE].to_numpy(dtype=np.float64)


def frame_high(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_HIGH].to_numpy(dtype=np.float64)


def frame_low(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_LOW].to_numpy(dtype=np.float64)
