"""声明式假设 spec：可序列化、可哈希、带参数校验。

spec 是生成器与证据层之间的唯一契约：生成器只产出 spec，证据层只消费 spec。
规则里不允许出现代码分支；任何新规则都要先在 `SPEC_PARAMS` 声明参数集合。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import cast

from ..research.evidence import spec_hash_of


class SpecRule(StrEnum):
    """当前支持的规则族。"""

    ZONE_ENTRY = "zone_entry"


SPEC_PARAMS: dict[SpecRule, frozenset[str]] = {
    SpecRule.ZONE_ENTRY: frozenset(
        {
            "depth_min",
            "depth_max",
            "leg_min_atr",
            "leg_max_atr",
            "swing_min_atr",
            "stop_atr",
            "target_leg_mult",
        }
    )
}


@dataclass(frozen=True, slots=True)
class HypothesisSpec:
    """一个可执行的假设规格。

    Attributes
    ----------
    rule : SpecRule
        规则族；决定参数集合与执行器。
    family : str
        统计族；台账的预算与 M 按族统计。
    version : str
        规格版本；参数变了就是新版本。
    params : Mapping[str, float]
        数值参数；键集合必须与规则声明完全一致。
    """

    rule: SpecRule
    family: str
    version: str
    params: Mapping[str, float]

    def __post_init__(self) -> None:
        expected = SPEC_PARAMS[self.rule]
        actual = set(self.params)
        if actual != set(expected):
            missing = sorted(expected - actual)
            extra = sorted(actual - expected)
            raise ValueError(
                f"{self.rule} 参数不匹配：缺少 {missing}，多出 {extra}"
            )
        if not self.family:
            raise ValueError("family 不能为空")

    def to_dict(self) -> dict[str, object]:
        """规范形式；字典序参数保证哈希稳定。"""
        return {
            "rule": self.rule.value,
            "family": self.family,
            "version": self.version,
            "params": {key: self.params[key] for key in sorted(self.params)},
        }

    @property
    def spec_hash(self) -> str:
        return spec_hash_of(self.to_dict())

    @property
    def hypothesis_id(self) -> str:
        """生成的假设 ID；同一 spec 稳定，参数变了就变。"""
        return f"{self.family}:{self.rule.value}:{self.spec_hash[:8]}"

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> HypothesisSpec:
        """读取 spec；坏字段直接报错。"""
        rule = SpecRule(_require_str(payload, "rule"))
        family = _require_str(payload, "family")
        version = _require_str(payload, "version")
        raw_params = payload["params"]
        if not isinstance(raw_params, dict):
            raise TypeError("params 必须是对象")
        raw = cast(dict[object, object], raw_params)
        params: dict[str, float] = {}
        for key, value in raw.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"params.{key} 必须是数字")
            params[str(key)] = float(value)
        return cls(rule=rule, family=family, version=version, params=params)


def _require_str(payload: Mapping[str, object], key: str) -> str:
    value = payload[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value
