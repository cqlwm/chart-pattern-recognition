"""交易层异常：统一异常码 + 自定义异常，供 API 映射状态码。"""

from __future__ import annotations


class TradingError(Exception):
    """交易层异常基类。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TradingNotFound(TradingError):
    """账户、运行或持仓不存在。"""


class TradingConflict(TradingError):
    """状态冲突：重复运行、重复平仓、命令不可执行。"""


class TradingValidationError(TradingError):
    """输入校验失败：市场、周期、参数、金额等。"""


class OrderRejectedError(TradingError):
    """下单被拒：保证金不足、最小名义价值、数量取整为零等。"""
