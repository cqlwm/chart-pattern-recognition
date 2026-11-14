"""数据集标识校验：只允许小写字母、数字、下划线与短横线，防止路径穿越。"""

from __future__ import annotations

import re

DATASET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def validate_dataset_id(dataset_id: str) -> str:
    """返回合法 id；非法时抛 ValueError。"""

    if DATASET_ID_PATTERN.fullmatch(dataset_id) is None:
        raise ValueError(f"非法数据集 id：{dataset_id}")
    return dataset_id
