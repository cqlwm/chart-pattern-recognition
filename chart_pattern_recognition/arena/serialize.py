"""领域对象 → JSON 兼容结构：工具结果与 HTTP 响应共用。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from enum import StrEnum
from typing import Any, cast

__all__ = ["jsonable"]


def jsonable(value: object) -> object:
    """递归转换 dataclass、枚举、Mapping 与序列为可 JSON 序列化的值。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, StrEnum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        record = cast(Any, value)
        return {
            field.name: jsonable(getattr(record, field.name))
            for field in fields(record)
        }
    if isinstance(value, Mapping):
        mapping = cast(Mapping[object, object], value)
        return {str(key): jsonable(item) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        items = cast(Sequence[object], value)
        return [jsonable(item) for item in items]
    return str(value)
