"""竞技场引擎配置与默认 LLM 注册表：标的池、成本、保证金与工资口径。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from .models import LLMModel, ProviderConfig

__all__ = [
    "API_KEY_ENV_PATTERN",
    "DEFAULT_AGENT_MAX_STEPS",
    "DEFAULT_AGENT_MODEL_ID",
    "DEFAULT_AGENT_PROVIDER_ID",
    "DEFAULT_MODELS",
    "DEFAULT_PROVIDERS",
    "DEFAULT_SYMBOLS",
    "MODEL_ID_PATTERN",
    "PROVIDER_ID_PATTERN",
    "SYMBOL_PATTERN",
    "ArenaConfig",
    "config_from_dict",
    "config_to_dict",
]

DEFAULT_SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "DOGEUSDT",
    "BNBUSDT",
)

PROVIDER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MODEL_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
API_KEY_ENV_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{5,20}$")

DEFAULT_AGENT_PROVIDER_ID = "openai"
DEFAULT_AGENT_MODEL_ID = "gpt-4o-mini"
DEFAULT_AGENT_MAX_STEPS = 6

DEFAULT_PROVIDERS: tuple[ProviderConfig, ...] = (
    ProviderConfig(
        id="openai",
        name="OpenAI",
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        enabled=True,
        temperature=0.2,
        timeout_seconds=60.0,
    ),
    ProviderConfig(
        id="deepseek",
        name="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        api_key_env="DEEPSEEK_API_KEY",
        enabled=True,
        temperature=0.2,
        timeout_seconds=60.0,
    ),
)

DEFAULT_MODELS: tuple[LLMModel, ...] = (
    LLMModel(
        provider_id="openai",
        id="gpt-4o-mini",
        model_name="gpt-4o-mini",
        display_name="GPT-4o mini",
        enabled=True,
        temperature=None,
        sort_order=1,
    ),
    LLMModel(
        provider_id="openai",
        id="gpt-4o",
        model_name="gpt-4o",
        display_name="GPT-4o",
        enabled=True,
        temperature=None,
        sort_order=2,
    ),
    LLMModel(
        provider_id="openai",
        id="o3-mini",
        model_name="o3-mini",
        display_name="o3-mini",
        enabled=True,
        temperature=None,
        sort_order=3,
    ),
    LLMModel(
        provider_id="deepseek",
        id="deepseek-chat",
        model_name="deepseek-chat",
        display_name="DeepSeek Chat",
        enabled=True,
        temperature=None,
        sort_order=1,
    ),
    LLMModel(
        provider_id="deepseek",
        id="deepseek-reasoner",
        model_name="deepseek-reasoner",
        display_name="DeepSeek Reasoner",
        enabled=True,
        temperature=None,
        sort_order=2,
    ),
)


@dataclass(frozen=True, slots=True)
class ArenaConfig:
    """tick 引擎与工具网关共享配置。"""

    symbols: tuple[str, ...] = DEFAULT_SYMBOLS
    initial_balance: float = 10_000.0
    taker_fee: float = 0.0005
    maker_fee: float = 0.0002
    slippage: float = 0.0002
    max_leverage: float = 5.0
    maintenance_margin_rate: float = 0.005
    funding_interval_seconds: int = 28_800
    default_funding_rate: float = 0.0001
    wage_per_hour: float = 200.0
    tick_seconds: int = 60
    history_bars: int = 1_440
    max_equity_points: int = 2_880
    min_work_seconds: int = 60
    max_work_seconds: int = 86_400

    def __post_init__(self) -> None:
        if not self.symbols:
            raise ValueError("symbols 不能为空")
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols 不能重复")
        for symbol in self.symbols:
            if not SYMBOL_PATTERN.match(symbol):
                raise ValueError(f"symbols 格式非法：{symbol}")
        if self.initial_balance <= 0:
            raise ValueError("initial_balance 必须大于 0")
        if self.taker_fee < 0 or self.maker_fee < 0 or self.slippage < 0:
            raise ValueError("费率与滑点不能为负")
        if self.taker_fee >= 1 or self.maker_fee >= 1 or self.slippage >= 1:
            raise ValueError("费率与滑点必须小于 1")
        if self.max_leverage < 1:
            raise ValueError("max_leverage 必须 >= 1")
        if not 0 <= self.maintenance_margin_rate < 1:
            raise ValueError("maintenance_margin_rate 必须在 [0, 1) 内")
        if self.funding_interval_seconds <= 0 or self.tick_seconds <= 0:
            raise ValueError("周期秒数必须大于 0")
        if not -1 < self.default_funding_rate < 1:
            raise ValueError("default_funding_rate 必须在 (-1, 1) 内")
        if self.wage_per_hour < 0:
            raise ValueError("wage_per_hour 不能为负")
        if self.history_bars <= 0:
            raise ValueError("history_bars 必须大于 0")
        if self.max_equity_points <= 0:
            raise ValueError("max_equity_points 必须大于 0")
        if self.min_work_seconds <= 0 or self.max_work_seconds < self.min_work_seconds:
            raise ValueError("打工时长范围非法")

    def liquidation_price(self, entry_price: float, leverage: float, direction: int) -> float:
        """简化逐仓强平价；direction 为 +1（多）或 -1（空）。"""
        offset = (1.0 - self.maintenance_margin_rate) / leverage
        if direction > 0:
            return max(0.0, entry_price * (1.0 - offset))
        return entry_price * (1.0 + offset)


def config_to_dict(config: ArenaConfig) -> dict[str, object]:
    """引擎配置转 JSON 兼容字典；字段与 API DTO 保持一致。"""
    return {
        "symbols": list(config.symbols),
        "initial_balance": config.initial_balance,
        "taker_fee": config.taker_fee,
        "maker_fee": config.maker_fee,
        "slippage": config.slippage,
        "max_leverage": config.max_leverage,
        "maintenance_margin_rate": config.maintenance_margin_rate,
        "funding_interval_seconds": config.funding_interval_seconds,
        "default_funding_rate": config.default_funding_rate,
        "wage_per_hour": config.wage_per_hour,
        "tick_seconds": config.tick_seconds,
        "history_bars": config.history_bars,
        "max_equity_points": config.max_equity_points,
        "min_work_seconds": config.min_work_seconds,
        "max_work_seconds": config.max_work_seconds,
    }


def config_from_dict(data: Mapping[str, object]) -> ArenaConfig:
    """从字典还原并校验引擎配置；缺失字段回退默认值，非法值抛 ValueError。"""
    defaults = config_to_dict(ArenaConfig())
    merged: dict[str, object] = {
        key: data.get(key, value) for key, value in defaults.items()
    }
    symbols_raw = merged["symbols"]
    if not isinstance(symbols_raw, (list, tuple)):
        raise TypeError("symbols 必须是字符串数组")
    symbols: list[str] = []
    for item in cast(Sequence[object], symbols_raw):
        if not isinstance(item, str):
            raise TypeError("symbols 必须是字符串数组")
        normalized = item.strip().upper()
        if not SYMBOL_PATTERN.match(normalized):
            raise ValueError(f"symbols 格式非法：{item}")
        symbols.append(normalized)
    return ArenaConfig(
        symbols=tuple(symbols),
        initial_balance=_parse_float(merged, "initial_balance"),
        taker_fee=_parse_float(merged, "taker_fee"),
        maker_fee=_parse_float(merged, "maker_fee"),
        slippage=_parse_float(merged, "slippage"),
        max_leverage=_parse_float(merged, "max_leverage"),
        maintenance_margin_rate=_parse_float(merged, "maintenance_margin_rate"),
        funding_interval_seconds=_parse_int(merged, "funding_interval_seconds"),
        default_funding_rate=_parse_float(merged, "default_funding_rate"),
        wage_per_hour=_parse_float(merged, "wage_per_hour"),
        tick_seconds=_parse_int(merged, "tick_seconds"),
        history_bars=_parse_int(merged, "history_bars"),
        max_equity_points=_parse_int(merged, "max_equity_points"),
        min_work_seconds=_parse_int(merged, "min_work_seconds"),
        max_work_seconds=_parse_int(merged, "max_work_seconds"),
    )


def _parse_float(data: Mapping[str, object], key: str) -> float:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _parse_int(data: Mapping[str, object], key: str) -> int:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是整数")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{key} 必须是整数")
    return int(value)
