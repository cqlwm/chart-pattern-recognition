"""事件角色：本体与对照组。"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["EventRole"]


class EventRole(StrEnum):
    """事件角色。

    `PRIMARY` 是假设本身触发的样本，`CONTROL` 是去掉判别条件后的同几何样本。
    """

    PRIMARY = "primary"
    CONTROL = "control"
