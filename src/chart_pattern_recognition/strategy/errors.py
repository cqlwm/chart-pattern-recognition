"""L4.7 策略回测：异常词表。

叶子模块：只定义异常类型，不依赖项目内其他模块，方便 `service` 与 `app` 共用同一套错误。
"""

from __future__ import annotations


class StrategyError(Exception):
    """策略层错误的基类。"""


class UnknownStrategyError(StrategyError):
    """注册表里没有这个策略 id。"""


class InvalidParamsError(StrategyError, ValueError):
    """参数缺失、未知、非有限或越界。"""


class CorpusNotFoundError(StrategyError):
    """本地没有该 (symbol, interval) 的行情语料。"""


class HoldoutRejectedError(StrategyError):
    """holdout 未确认、已被消费或预算耗尽。"""
