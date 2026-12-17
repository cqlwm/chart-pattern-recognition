"""L4.7 策略回测层：策略注册表 + 统一撮合 + 统计/权益。"""

from __future__ import annotations

from .contracts import (
    BacktestOutcome,
    Barriers,
    CostModel,
    ExitKind,
    ExitMode,
    FrameEnd,
    Lifecycle,
    OpenPosition,
    ParamSpec,
    PathShape,
    PathUnit,
    PositionPolicy,
    SignalFrame,
    Strategy,
    StrategyTrade,
    validate_exit_mode,
)
from .engine import run_backtest
from .errors import (
    CorpusNotFoundError,
    HoldoutRejectedError,
    InvalidParamsError,
    StrategyError,
    UnknownStrategyError,
)
from .registry import get_strategy, list_strategies, resolve_params
from .service import BacktestQuery, BacktestRun, run_query
from .stats import BacktestStats, EquityPoint, equity_curve, summarize_trades
from .status import DeskStatus, StrategyStatus, derive_status

__all__ = [
    "BacktestOutcome",
    "BacktestQuery",
    "BacktestRun",
    "BacktestStats",
    "Barriers",
    "CorpusNotFoundError",
    "CostModel",
    "DeskStatus",
    "EquityPoint",
    "ExitKind",
    "ExitMode",
    "FrameEnd",
    "HoldoutRejectedError",
    "InvalidParamsError",
    "Lifecycle",
    "OpenPosition",
    "ParamSpec",
    "PathShape",
    "PathUnit",
    "PositionPolicy",
    "SignalFrame",
    "Strategy",
    "StrategyError",
    "StrategyStatus",
    "StrategyTrade",
    "UnknownStrategyError",
    "derive_status",
    "equity_curve",
    "get_strategy",
    "list_strategies",
    "resolve_params",
    "run_backtest",
    "run_query",
    "summarize_trades",
    "validate_exit_mode",
]
