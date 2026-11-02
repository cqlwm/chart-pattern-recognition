"""L4.7 策略回测层：策略注册表 + 统一撮合 + 统计/权益。"""

from __future__ import annotations

from .contracts import CostModel, ParamSpec, SignalFrame, Strategy, StrategyTrade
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

__all__ = [
    "BacktestQuery",
    "BacktestRun",
    "BacktestStats",
    "CorpusNotFoundError",
    "CostModel",
    "EquityPoint",
    "HoldoutRejectedError",
    "InvalidParamsError",
    "ParamSpec",
    "SignalFrame",
    "Strategy",
    "StrategyError",
    "StrategyTrade",
    "UnknownStrategyError",
    "equity_curve",
    "get_strategy",
    "list_strategies",
    "resolve_params",
    "run_backtest",
    "run_query",
    "summarize_trades",
]
