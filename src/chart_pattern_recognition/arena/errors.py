"""竞技场领域异常。"""

from __future__ import annotations


class ArenaError(Exception):
    """竞技场异常基类。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ArenaNotFound(ArenaError):
    """选手或赛季数据不存在。"""


class ArenaValidationError(ArenaError):
    """参数非法（品种、数量、价格、杠杆、时长等）。"""


class ArenaConflict(ArenaError):
    """当前状态不允许该操作（打工中下单、重复撤单等）。"""


class ArenaEngineError(ArenaError):
    """引擎 tick 处理失败（重复 tick、行情不合法等）。"""
