"""竞技场领域枚举：选手状态、打工、事件、决策与排行榜周期。

买卖方向、持仓方向与订单类型复用 `trading.enums`，不重复定义。
"""

from __future__ import annotations

from enum import StrEnum


class AgentStatus(StrEnum):
    """选手当前状态。"""

    TRADING = "trading"
    HOLDING = "holding"
    REVIEWING = "reviewing"
    WORKING = "working"
    BANKRUPT = "bankrupt"


class WorkJob(StrEnum):
    """破产后的打工职业。"""

    BRICK = "brick"
    DELIVERY = "delivery"
    MINING = "mining"
    CODING = "coding"


class EventKind(StrEnum):
    """实时战报事件类型。"""

    TRADE_OPEN = "trade_open"
    TRADE_CLOSE = "trade_close"
    LIQUIDATION = "liquidation"
    WORK_START = "work_start"
    WORK_END = "work_end"
    REVIEW = "review"
    RANK_CHANGE = "rank_change"
    MILESTONE = "milestone"


class LeaderboardPeriod(StrEnum):
    """排行榜统计周期。"""

    DAY = "day"
    WEEK = "week"
    SEASON = "season"


class DecisionAction(StrEnum):
    """AI 决策动作。"""

    OPEN_LONG = "open_long"
    OPEN_SHORT = "open_short"
    CLOSE = "close"
    HOLD = "hold"
    NO_TRADE = "no_trade"
    CANCEL = "cancel"
    REVIEW = "review"


class ArenaOrderStatus(StrEnum):
    """竞技场订单状态；与交易账本的立即成交状态机不同，支持挂单。"""

    OPEN = "open"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"


class ArenaExitReason(StrEnum):
    """竞技场平仓原因。"""

    TARGET = "target"
    STOP = "stop"
    SIGNAL = "signal"
    TIMEOUT = "timeout"
    LIQUIDATION = "liquidation"
    MANUAL = "manual"


class ReviewPeriod(StrEnum):
    """复盘周期。"""

    DAY = "day"
    WEEK = "week"


class ArenaDataMode(StrEnum):
    """游戏库数据模式：演示播种或实盘引擎。"""

    DEMO = "demo"
    LIVE = "live"


class WorkRequestStatus(StrEnum):
    """打工申请状态。"""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
