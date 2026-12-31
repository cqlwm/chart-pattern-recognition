"""LLM 提供商/模型注册表与选手、引擎配置服务。

API Key 只从环境变量读取，不落库；配置只保存 `api_key_env` 名称。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from urllib.parse import urlparse

from .config import (
    API_KEY_ENV_PATTERN,
    DEFAULT_AGENT_MAX_STEPS,
    DEFAULT_AGENT_MODEL_ID,
    DEFAULT_AGENT_PROVIDER_ID,
    DEFAULT_MODELS,
    DEFAULT_PROVIDERS,
    MODEL_ID_PATTERN,
    PROVIDER_ID_PATTERN,
    ArenaConfig,
    config_from_dict,
)
from .errors import ArenaConflict, ArenaNotFound, ArenaValidationError
from .models import Agent, AgentConfig, LLMModel, ProviderConfig
from .store import ArenaStore
from .worker import build_system_prompt

__all__ = [
    "AgentConfigView",
    "ArenaConfigView",
    "ConfigService",
    "ModelView",
    "ProviderView",
    "ResolvedLLM",
    "resolve_agent_llm",
]

_FIXED_TICK_SECONDS = 60
_MIN_WORK_SECONDS = 60
_MAX_WORK_SECONDS = 86_400


@dataclass(frozen=True, slots=True)
class ModelView:
    provider_id: str
    id: str
    model_name: str
    display_name: str
    enabled: bool
    temperature: float | None
    sort_order: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class ProviderView:
    id: str
    name: str
    base_url: str
    api_key_env: str
    api_key_available: bool
    enabled: bool
    temperature: float
    timeout_seconds: float
    updated_at: int
    models: tuple[ModelView, ...]


@dataclass(frozen=True, slots=True)
class AgentConfigView:
    agent_id: str
    name: str
    initials: str
    color: str
    persona: str
    tagline: str
    display_model: str
    provider: str
    model: str
    provider_name: str
    model_display_name: str
    model_name: str
    system_prompt: str | None
    default_system_prompt: str
    enabled: bool
    cadence_ticks: int
    max_steps: int
    temperature: float | None
    effective_temperature: float
    provider_enabled: bool
    model_enabled: bool
    api_key_available: bool
    ready: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArenaConfigView:
    providers: tuple[ProviderView, ...]
    agents: tuple[AgentConfigView, ...]
    engine: ArenaConfig
    engine_defaults: ArenaConfig
    engine_updated_at: int | None
    default_system_prompt: str


@dataclass(frozen=True, slots=True)
class ResolvedLLM:
    provider: ProviderConfig
    model: LLMModel
    model_display_name: str
    system_prompt: str | None
    temperature: float
    max_steps: int
    cadence_ticks: int
    enabled: bool


class ConfigService:
    """配置读取与写入的唯一入口；供 API 与 CLI 共用。"""

    def __init__(
        self,
        store: ArenaStore,
        *,
        now_fn: Callable[[], int] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._store = store
        self._now_fn = now_fn if now_fn is not None else (lambda: 0)
        self._env = env

    def snapshot(self) -> ArenaConfigView:
        providers = self._store.list_providers()
        models_by_provider: dict[str, list[LLMModel]] = {}
        for model in self._store.list_models():
            models_by_provider.setdefault(model.provider_id, []).append(model)
        provider_views = tuple(
            self._provider_view(provider, models_by_provider.get(provider.id, []))
            for provider in providers
        )
        provider_map = {view.id: view for view in provider_views}
        agents = self._store.list_agents()
        agent_views = tuple(
            self._agent_view(
                agent,
                self._store.get_agent_config(agent.id),
                provider_map,
            )
            for agent in agents
        )
        engine_entry = self._store.get_setting("engine")
        engine = self._store.load_engine_config() or ArenaConfig()
        return ArenaConfigView(
            providers=provider_views,
            agents=agent_views,
            engine=engine,
            engine_defaults=ArenaConfig(),
            engine_updated_at=None if engine_entry is None else engine_entry[1],
            default_system_prompt=build_system_prompt(),
        )

    def upsert_provider(
        self,
        provider_id: str,
        *,
        name: str,
        base_url: str,
        api_key_env: str,
        enabled: bool,
        temperature: float,
        timeout_seconds: float,
    ) -> ProviderView:
        if not PROVIDER_ID_PATTERN.match(provider_id):
            raise ArenaValidationError(
                "提供商 ID 只能包含小写字母、数字、下划线和短横线，且以字母或数字开头（最长 32 字符）"
            )
        clean_name = name.strip()
        if not clean_name:
            raise ArenaValidationError("提供商名称不能为空")
        if len(clean_name) > 64:
            raise ArenaValidationError("提供商名称不能超过 64 字符")
        clean_base_url = base_url.strip().rstrip("/")
        parsed = urlparse(clean_base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or any(char.isspace() for char in clean_base_url)
        ):
            raise ArenaValidationError("base_url 必须是合法的 http(s) 地址")
        if len(clean_base_url) > 256:
            raise ArenaValidationError("base_url 不能超过 256 字符")
        clean_env = api_key_env.strip()
        if not API_KEY_ENV_PATTERN.match(clean_env):
            raise ArenaValidationError(
                "API Key 环境变量名只能包含大写字母、数字和下划线，且不能以数字开头"
            )
        _validate_optional_temperature(temperature, "提供商温度")
        if timeout_seconds < 1 or timeout_seconds > 600:
            raise ArenaValidationError("timeout_seconds 必须在 1 到 600 秒之间")
        provider = ProviderConfig(
            id=provider_id,
            name=clean_name,
            base_url=clean_base_url,
            api_key_env=clean_env,
            enabled=enabled,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            updated_at=self._now_fn(),
        )
        self._store.save_provider(provider)
        return self._provider_view(provider, self._store.list_models(provider_id))

    def delete_provider(self, provider_id: str) -> None:
        if self._store.get_provider(provider_id) is None:
            raise ArenaNotFound(f"提供商不存在：{provider_id}")
        used = [
            config.agent_id
            for config in self._store.list_agent_configs()
            if config.provider == provider_id
        ]
        if used:
            raise ArenaConflict(
                f"提供商仍被选手使用，无法删除：{', '.join(used)}"
            )
        self._store.delete_provider(provider_id)

    def upsert_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        model_name: str,
        display_name: str | None,
        enabled: bool,
        temperature: float | None,
        sort_order: int,
    ) -> ModelView:
        if self._store.get_provider(provider_id) is None:
            raise ArenaNotFound(f"提供商不存在：{provider_id}")
        if not MODEL_ID_PATTERN.match(model_id):
            raise ArenaValidationError(
                "模型 ID 只能包含小写字母、数字、点、下划线和短横线，且以字母或数字开头（最长 64 字符）"
            )
        clean_model_name = model_name.strip()
        if not clean_model_name:
            raise ArenaValidationError("模型调用名不能为空")
        if len(clean_model_name) > 128:
            raise ArenaValidationError("模型调用名不能超过 128 字符")
        clean_display = (
            display_name.strip() if display_name is not None else ""
        ) or clean_model_name
        if len(clean_display) > 128:
            raise ArenaValidationError("模型展示名不能超过 128 字符")
        if temperature is not None:
            _validate_optional_temperature(temperature, "模型温度")
        if sort_order < 0 or sort_order > 1000:
            raise ArenaValidationError("排序值必须在 0 到 1000 之间")
        model = LLMModel(
            provider_id=provider_id,
            id=model_id,
            model_name=clean_model_name,
            display_name=clean_display,
            enabled=enabled,
            temperature=temperature,
            sort_order=sort_order,
            updated_at=self._now_fn(),
        )
        self._store.save_model(model)
        return _model_view(model)

    def delete_model(self, provider_id: str, model_id: str) -> None:
        if self._store.get_provider(provider_id) is None:
            raise ArenaNotFound(f"提供商不存在：{provider_id}")
        if self._store.get_model(provider_id, model_id) is None:
            raise ArenaNotFound(f"模型不存在：{provider_id}/{model_id}")
        used = [
            config.agent_id
            for config in self._store.list_agent_configs()
            if config.provider == provider_id and config.model == model_id
        ]
        if used:
            raise ArenaConflict(
                f"模型仍被选手使用，无法删除：{', '.join(used)}"
            )
        self._store.delete_model(provider_id, model_id)

    def update_agent_config(
        self,
        agent_id: str,
        *,
        provider: str,
        model: str,
        system_prompt: str | None,
        enabled: bool,
        cadence_ticks: int,
        max_steps: int,
        temperature: float | None,
    ) -> AgentConfigView:
        agent = self._store.get_agent(agent_id)
        if agent is None:
            raise ArenaNotFound(f"选手不存在：{agent_id}")
        provider_config = self._store.get_provider(provider)
        if provider_config is None:
            raise ArenaValidationError(f"提供商不存在：{provider}")
        model_config = self._store.get_model(provider, model)
        if model_config is None:
            raise ArenaValidationError(f"模型不存在或不属于该提供商：{provider}/{model}")
        if cadence_ticks < 1 or cadence_ticks > 1440:
            raise ArenaValidationError("cadence_ticks 必须在 1 到 1440 之间")
        if max_steps < 1 or max_steps > 20:
            raise ArenaValidationError("max_steps 必须在 1 到 20 之间")
        if temperature is not None:
            _validate_optional_temperature(temperature, "选手温度")
        clean_prompt = system_prompt.strip() if system_prompt is not None else ""
        if len(clean_prompt) > 8000:
            raise ArenaValidationError("系统提示词不能超过 8000 字符")
        config = AgentConfig(
            agent_id=agent_id,
            provider=provider,
            model=model,
            system_prompt=clean_prompt or None,
            enabled=enabled,
            cadence_ticks=cadence_ticks,
            temperature=temperature,
            max_steps=max_steps,
        )
        self._store.save_agent_config(config)
        display_name = model_config.display_name or model_config.model_name
        if agent.model != display_name:
            self._store.update_agent(replace(agent, model=display_name))
        providers = {item.id: item for item in self._store.list_providers()}
        models_by_provider: dict[str, list[LLMModel]] = {}
        for item in self._store.list_models():
            models_by_provider.setdefault(item.provider_id, []).append(item)
        provider_views = {
            provider_id: self._provider_view(
                item, models_by_provider.get(provider_id, [])
            )
            for provider_id, item in providers.items()
        }
        updated_agent = self._store.get_agent(agent_id) or agent
        return self._agent_view(updated_agent, config, provider_views)

    def update_engine_config(self, data: Mapping[str, object]) -> ArenaConfig:
        try:
            config = config_from_dict(data)
        except (TypeError, ValueError) as exc:
            raise ArenaValidationError(str(exc)) from exc
        if config.tick_seconds != _FIXED_TICK_SECONDS:
            raise ArenaValidationError("tick_seconds 固定为 60 秒（1m K 线）")
        if config.min_work_seconds < _MIN_WORK_SECONDS:
            raise ArenaValidationError("min_work_seconds 不能小于 60 秒")
        if config.max_work_seconds > _MAX_WORK_SECONDS:
            raise ArenaValidationError("max_work_seconds 不能超过 86400 秒")
        self._store.save_engine_config(config, updated_at=self._now_fn())
        return config

    def _env_value(self, name: str) -> str:
        source: Mapping[str, str] = (
            self._env if self._env is not None else os.environ
        )
        return source.get(name, "")

    def _provider_view(
        self, provider: ProviderConfig, models: list[LLMModel]
    ) -> ProviderView:
        return ProviderView(
            id=provider.id,
            name=provider.name,
            base_url=provider.base_url,
            api_key_env=provider.api_key_env,
            api_key_available=bool(self._env_value(provider.api_key_env).strip()),
            enabled=provider.enabled,
            temperature=provider.temperature,
            timeout_seconds=provider.timeout_seconds,
            updated_at=provider.updated_at,
            models=tuple(_model_view(model) for model in models),
        )

    def _agent_view(
        self,
        agent: Agent,
        config: AgentConfig | None,
        provider_views: Mapping[str, ProviderView],
    ) -> AgentConfigView:
        resolved_config = config or _default_agent_config(agent.id)
        provider_view = provider_views.get(resolved_config.provider)
        model_view = (
            next(
                (
                    item
                    for item in provider_view.models
                    if item.id == resolved_config.model
                ),
                None,
            )
            if provider_view is not None
            else None
        )
        warnings: list[str] = []
        if provider_view is None:
            warnings.append(f"提供商不存在：{resolved_config.provider}")
        elif not provider_view.enabled:
            warnings.append("提供商已停用")
        if model_view is None:
            warnings.append(f"模型不存在：{resolved_config.model}")
        elif not model_view.enabled:
            warnings.append("模型已停用")
        if provider_view is not None and not provider_view.api_key_available:
            warnings.append(f"环境变量 {provider_view.api_key_env} 未设置")
        if not resolved_config.enabled:
            warnings.append("选手已停用")
        if resolved_config.temperature is not None:
            effective_temperature = resolved_config.temperature
        elif model_view is not None and model_view.temperature is not None:
            effective_temperature = model_view.temperature
        elif provider_view is not None:
            effective_temperature = provider_view.temperature
        else:
            effective_temperature = 0.2
        return AgentConfigView(
            agent_id=agent.id,
            name=agent.name,
            initials=agent.initials,
            color=agent.color,
            persona=agent.persona,
            tagline=agent.tagline,
            display_model=agent.model,
            provider=resolved_config.provider,
            model=resolved_config.model,
            provider_name=provider_view.name
            if provider_view is not None
            else resolved_config.provider,
            model_display_name=model_view.display_name
            if model_view is not None
            else resolved_config.model,
            model_name=model_view.model_name
            if model_view is not None
            else resolved_config.model,
            system_prompt=resolved_config.system_prompt,
            default_system_prompt=build_system_prompt(agent.name, agent.persona),
            enabled=resolved_config.enabled,
            cadence_ticks=resolved_config.cadence_ticks,
            max_steps=resolved_config.max_steps,
            temperature=resolved_config.temperature,
            effective_temperature=effective_temperature,
            provider_enabled=provider_view.enabled
            if provider_view is not None
            else False,
            model_enabled=model_view.enabled if model_view is not None else False,
            api_key_available=provider_view.api_key_available
            if provider_view is not None
            else False,
            ready=len(warnings) == 0,
            warnings=tuple(warnings),
        )


def resolve_agent_llm(
    store: ArenaStore | None,
    agent_id: str,
    *,
    model_name_override: str | None = None,
    base_url_override: str | None = None,
    api_key_env_override: str | None = None,
    max_steps_override: int | None = None,
) -> ResolvedLLM:
    """按选手配置解析提供商/模型/温度；CLI 参数可覆盖调用名、地址与密钥环境变量。"""
    if store is None:
        default_provider = DEFAULT_PROVIDERS[0]
        default_model = DEFAULT_MODELS[0]
        config = _default_agent_config(agent_id)
        provider = default_provider
        model = default_model
    else:
        agent = store.get_agent(agent_id)
        if agent is None:
            raise ArenaNotFound(f"选手不存在：{agent_id}")
        config = store.get_agent_config(agent_id) or _default_agent_config(agent_id)
        found_provider = store.get_provider(config.provider)
        if found_provider is None:
            raise ArenaNotFound(f"LLM 提供商不存在：{config.provider}")
        found_model = store.get_model(config.provider, config.model)
        if found_model is None:
            raise ArenaNotFound(f"模型不存在：{config.provider}/{config.model}")
        provider = found_provider
        model = found_model
    if not config.enabled:
        raise ArenaConflict(f"选手已停用：{agent_id}")
    if not provider.enabled:
        raise ArenaConflict(f"提供商已停用：{provider.id}")
    if not model.enabled:
        raise ArenaConflict(f"模型已停用：{provider.id}/{model.id}")
    if model_name_override is not None and model_name_override.strip():
        model = replace(model, model_name=model_name_override.strip())
    if base_url_override is not None and base_url_override.strip():
        provider = replace(provider, base_url=base_url_override.strip().rstrip("/"))
    if api_key_env_override is not None and api_key_env_override.strip():
        provider = replace(provider, api_key_env=api_key_env_override.strip())
    max_steps = (
        max_steps_override if max_steps_override is not None else config.max_steps
    )
    if max_steps < 1:
        raise ArenaValidationError("max_steps 必须 >= 1")
    if config.temperature is not None:
        temperature = config.temperature
    elif model.temperature is not None:
        temperature = model.temperature
    else:
        temperature = provider.temperature
    return ResolvedLLM(
        provider=provider,
        model=model,
        model_display_name=model.display_name,
        system_prompt=config.system_prompt,
        temperature=temperature,
        max_steps=max_steps,
        cadence_ticks=config.cadence_ticks,
        enabled=True,
    )


def _default_agent_config(agent_id: str) -> AgentConfig:
    return AgentConfig(
        agent_id=agent_id,
        provider=DEFAULT_AGENT_PROVIDER_ID,
        model=DEFAULT_AGENT_MODEL_ID,
        system_prompt=None,
        enabled=True,
        cadence_ticks=1,
        temperature=None,
        max_steps=DEFAULT_AGENT_MAX_STEPS,
    )


def _model_view(model: LLMModel) -> ModelView:
    return ModelView(
        provider_id=model.provider_id,
        id=model.id,
        model_name=model.model_name,
        display_name=model.display_name,
        enabled=model.enabled,
        temperature=model.temperature,
        sort_order=model.sort_order,
        updated_at=model.updated_at,
    )


def _validate_optional_temperature(value: float, label: str) -> None:
    if value < 0 or value > 2:
        raise ArenaValidationError(f"{label}必须在 0 到 2 之间")
