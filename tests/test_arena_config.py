"""竞技场配置注册表：提供商/模型 CRUD、选手配置、引擎配置与 API。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig, config_to_dict
from chart_pattern_recognition.arena.config_service import (
    ConfigService,
    resolve_agent_llm,
)
from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.errors import (
    ArenaConflict,
    ArenaNotFound,
    ArenaValidationError,
)
from chart_pattern_recognition.arena.models import (
    AgentConfig,
    LLMModel,
    MarketBar,
    ProviderConfig,
)
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.server import arena as arena_api
from chart_pattern_recognition.server.app import app

_T0 = 1_800_000_000


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[ArenaStore]:
    opened = ArenaStore(tmp_path / "arena.db")
    try:
        yield opened
    finally:
        opened.close()


def _demo_store(store: ArenaStore) -> ArenaStore:
    store.replace_dataset(build_demo_dataset(_T0))
    return store


def test_store_seeds_default_registry_and_agent_configs(store: ArenaStore) -> None:
    _demo_store(store)

    providers = {provider.id: provider for provider in store.list_providers()}
    assert set(providers) == {"openai", "deepseek"}
    assert providers["openai"].api_key_env == "OPENAI_API_KEY"
    assert providers["openai"].base_url == "https://api.openai.com/v1"
    openai_models = store.list_models("openai")
    assert [model.id for model in openai_models] == [
        "gpt-4o-mini",
        "gpt-4o",
        "o3-mini",
    ]
    assert openai_models[0].model_name == "gpt-4o-mini"
    assert openai_models[0].display_name == "GPT-4o mini"

    configs = store.list_agent_configs()
    assert len(configs) == 10
    assert all(config.provider == "openai" for config in configs)
    assert all(config.model == "gpt-4o-mini" for config in configs)
    assert all(config.max_steps == 6 for config in configs)
    assert all(config.temperature is None for config in configs)


def test_store_repairs_legacy_invalid_agent_config(store: ArenaStore, tmp_path: Path) -> None:
    _demo_store(store)
    store.save_agent_config(
        AgentConfig(
            agent_id="agent_01",
            provider="openai",
            model="Claude Opus 4",
            system_prompt="保留提示词",
            enabled=True,
            cadence_ticks=3,
            temperature=None,
            max_steps=6,
        )
    )
    store.close()

    reopened = ArenaStore(tmp_path / "arena.db")
    try:
        repaired = reopened.get_agent_config("agent_01")
        assert repaired is not None
        assert repaired.provider == "openai"
        assert repaired.model == "gpt-4o-mini"
        assert repaired.system_prompt == "保留提示词"
        assert repaired.cadence_ticks == 3
    finally:
        reopened.close()


def test_store_provider_model_crud_and_settings_roundtrip(store: ArenaStore) -> None:
    provider = ProviderConfig(
        id="moonshot",
        name="Moonshot",
        base_url="https://api.moonshot.cn/v1",
        api_key_env="MOONSHOT_API_KEY",
        enabled=True,
        temperature=0.3,
        timeout_seconds=45.0,
        updated_at=_T0,
    )
    store.save_provider(provider)
    assert store.get_provider("moonshot") == provider

    model = LLMModel(
        provider_id="moonshot",
        id="kimi-k2",
        model_name="kimi-k2",
        display_name="Kimi K2",
        enabled=True,
        temperature=0.5,
        sort_order=2,
        updated_at=_T0,
    )
    store.save_model(model)
    assert store.get_model("moonshot", "kimi-k2") == model
    assert store.list_models("moonshot") == [model]
    assert store.get_model("openai", "kimi-k2") is None

    store.delete_provider("moonshot")
    assert store.get_provider("moonshot") is None
    assert store.list_models("moonshot") == []

    store.set_setting("demo", '{"ok": true}', _T0)
    assert store.get_setting("demo") == ('{"ok": true}', _T0)
    assert store.get_setting("missing") is None


def test_store_engine_config_roundtrip(store: ArenaStore) -> None:
    assert store.load_engine_config() is None
    config = ArenaConfig(
        symbols=("BTCUSDT", "ETHUSDT"),
        initial_balance=20_000.0,
        taker_fee=0.0004,
        maker_fee=0.0001,
        slippage=0.0003,
        max_leverage=3.0,
        maintenance_margin_rate=0.01,
        funding_interval_seconds=14_400,
        default_funding_rate=-0.0002,
        wage_per_hour=300.0,
        tick_seconds=60,
        history_bars=720,
        max_equity_points=1_000,
        min_work_seconds=120,
        max_work_seconds=43_200,
    )

    store.save_engine_config(config, updated_at=_T0)

    assert store.load_engine_config() == config
    entry = store.get_setting("engine")
    assert entry is not None
    assert entry[1] == _T0


def test_config_snapshot_exposes_providers_agents_and_engine(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(
        store,
        now_fn=lambda: _T0,
        env={"OPENAI_API_KEY": "secret"},
    )

    snapshot = service.snapshot()

    providers = {provider.id: provider for provider in snapshot.providers}
    assert providers["openai"].api_key_available is True
    assert providers["deepseek"].api_key_available is False
    assert [model.id for model in providers["openai"].models] == [
        "gpt-4o-mini",
        "gpt-4o",
        "o3-mini",
    ]
    assert len(snapshot.agents) == 10
    first = snapshot.agents[0]
    assert first.agent_id == "agent_01"
    assert first.name == "量子追涨"
    assert first.provider == "openai"
    assert first.model == "gpt-4o-mini"
    assert first.provider_name == "OpenAI"
    assert first.model_display_name == "GPT-4o mini"
    assert first.display_model == "Claude Opus 4"
    assert first.effective_temperature == pytest.approx(0.2)
    assert first.ready is True
    assert first.warnings == ()
    assert "量子追涨" in first.default_system_prompt
    assert snapshot.engine == ArenaConfig()
    assert snapshot.engine_defaults == ArenaConfig()
    assert snapshot.engine_updated_at is None
    assert snapshot.default_system_prompt


def test_provider_upsert_validation_and_delete_conflict(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(store, now_fn=lambda: _T0, env={})

    with pytest.raises(ArenaValidationError):
        service.upsert_provider(
            "Bad ID",
            name="Bad",
            base_url="https://example.test/v1",
            api_key_env="BAD_KEY",
            enabled=True,
            temperature=0.2,
            timeout_seconds=60.0,
        )
    with pytest.raises(ArenaValidationError):
        service.upsert_provider(
            "custom",
            name="Custom",
            base_url="ftp://example.test/v1",
            api_key_env="CUSTOM_KEY",
            enabled=True,
            temperature=0.2,
            timeout_seconds=60.0,
        )
    with pytest.raises(ArenaValidationError):
        service.upsert_provider(
            "custom",
            name="Custom",
            base_url="https://example.test/v1",
            api_key_env="bad-env",
            enabled=True,
            temperature=0.2,
            timeout_seconds=60.0,
        )
    with pytest.raises(ArenaValidationError):
        service.upsert_provider(
            "custom",
            name="Custom",
            base_url="https://example.test/v1",
            api_key_env="CUSTOM_KEY",
            enabled=True,
            temperature=3.0,
            timeout_seconds=60.0,
        )

    created = service.upsert_provider(
        "custom",
        name="Custom",
        base_url="https://example.test/v1/",
        api_key_env="CUSTOM_KEY",
        enabled=True,
        temperature=0.4,
        timeout_seconds=30.0,
    )
    assert created.base_url == "https://example.test/v1"
    assert created.updated_at == _T0
    assert created.models == ()

    updated = service.upsert_provider(
        "custom",
        name="Custom 2",
        base_url="https://example.test/v1",
        api_key_env="CUSTOM_KEY",
        enabled=False,
        temperature=0.1,
        timeout_seconds=45.0,
    )
    assert updated.name == "Custom 2"
    assert updated.enabled is False

    with pytest.raises(ArenaConflict):
        service.delete_provider("openai")
    with pytest.raises(ArenaNotFound):
        service.delete_provider("missing")
    service.delete_provider("custom")
    assert all(provider.id != "custom" for provider in service.snapshot().providers)


def test_model_upsert_delete_and_reference_conflict(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(store, now_fn=lambda: _T0, env={})

    with pytest.raises(ArenaNotFound):
        service.upsert_model(
            "missing",
            "m1",
            model_name="m1",
            display_name=None,
            enabled=True,
            temperature=None,
            sort_order=0,
        )
    with pytest.raises(ArenaValidationError):
        service.upsert_model(
            "deepseek",
            "Bad Model",
            model_name="m1",
            display_name=None,
            enabled=True,
            temperature=None,
            sort_order=0,
        )

    model = service.upsert_model(
        "deepseek",
        "deepseek-chat",
        model_name="deepseek-chat",
        display_name=None,
        enabled=True,
        temperature=0.6,
        sort_order=5,
    )
    assert model.display_name == "deepseek-chat"
    assert model.temperature == pytest.approx(0.6)
    assert model.updated_at == _T0

    service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-chat",
        system_prompt=None,
        enabled=True,
        cadence_ticks=1,
        max_steps=6,
        temperature=None,
    )
    with pytest.raises(ArenaConflict):
        service.delete_model("deepseek", "deepseek-chat")

    service.update_agent_config(
        "agent_01",
        provider="openai",
        model="gpt-4o-mini",
        system_prompt=None,
        enabled=True,
        cadence_ticks=1,
        max_steps=6,
        temperature=None,
    )
    service.delete_model("deepseek", "deepseek-chat")
    assert store.get_model("deepseek", "deepseek-chat") is None
    with pytest.raises(ArenaNotFound):
        service.delete_model("deepseek", "deepseek-chat")


def test_update_agent_config_validates_and_resolves_temperature(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(store, now_fn=lambda: _T0, env={})
    service.upsert_model(
        "deepseek",
        "deepseek-chat",
        model_name="deepseek-chat",
        display_name="DeepSeek Chat",
        enabled=True,
        temperature=0.7,
        sort_order=0,
    )

    view = service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-chat",
        system_prompt="  自定义提示词  ",
        enabled=True,
        cadence_ticks=2,
        max_steps=4,
        temperature=None,
    )
    assert view.provider == "deepseek"
    assert view.model == "deepseek-chat"
    assert view.model_display_name == "DeepSeek Chat"
    assert view.system_prompt == "自定义提示词"
    assert view.cadence_ticks == 2
    assert view.max_steps == 4
    assert view.effective_temperature == pytest.approx(0.7)
    assert view.ready is False
    assert any("DEEPSEEK_API_KEY" in warning for warning in view.warnings)
    agent = store.get_agent("agent_01")
    assert agent is not None
    assert agent.model == "DeepSeek Chat"

    override = service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-chat",
        system_prompt="   ",
        enabled=True,
        cadence_ticks=1,
        max_steps=6,
        temperature=0.1,
    )
    assert override.system_prompt is None
    assert override.effective_temperature == pytest.approx(0.1)

    store.save_model(
        LLMModel(
            provider_id="deepseek",
            id="deepseek-chat",
            model_name="deepseek-chat",
            display_name="DeepSeek Chat",
            enabled=True,
            temperature=None,
            sort_order=0,
            updated_at=_T0,
        )
    )
    fallback = service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-chat",
        system_prompt=None,
        enabled=True,
        cadence_ticks=1,
        max_steps=6,
        temperature=None,
    )
    assert fallback.effective_temperature == pytest.approx(0.2)

    disabled = service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-chat",
        system_prompt=None,
        enabled=False,
        cadence_ticks=1,
        max_steps=6,
        temperature=None,
    )
    assert disabled.ready is False
    assert "选手已停用" in disabled.warnings

    with pytest.raises(ArenaValidationError):
        service.update_agent_config(
            "agent_01",
            provider="openai",
            model="deepseek-chat",
            system_prompt=None,
            enabled=True,
            cadence_ticks=1,
            max_steps=6,
            temperature=None,
        )
    with pytest.raises(ArenaNotFound):
        service.update_agent_config(
            "missing",
            provider="openai",
            model="gpt-4o-mini",
            system_prompt=None,
            enabled=True,
            cadence_ticks=1,
            max_steps=6,
            temperature=None,
        )
    with pytest.raises(ArenaValidationError):
        service.update_agent_config(
            "agent_01",
            provider="openai",
            model="gpt-4o-mini",
            system_prompt=None,
            enabled=True,
            cadence_ticks=0,
            max_steps=6,
            temperature=None,
        )
    with pytest.raises(ArenaValidationError):
        service.update_agent_config(
            "agent_01",
            provider="openai",
            model="gpt-4o-mini",
            system_prompt=None,
            enabled=True,
            cadence_ticks=1,
            max_steps=0,
            temperature=None,
        )


def test_update_engine_config_persists_and_validates(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(store, now_fn=lambda: _T0, env={})
    payload = config_to_dict(ArenaConfig())
    payload.update(
        {
            "symbols": ["btcusdt", "ethusdt"],
            "initial_balance": 20_000.0,
            "taker_fee": 0.0004,
            "funding_interval_seconds": 14_400,
            "min_work_seconds": 120,
            "max_work_seconds": 43_200,
        }
    )

    updated = service.update_engine_config(payload)

    assert updated.symbols == ("BTCUSDT", "ETHUSDT")
    assert updated.initial_balance == pytest.approx(20_000.0)
    assert updated.funding_interval_seconds == 14_400
    snapshot = service.snapshot()
    assert snapshot.engine == updated
    assert snapshot.engine_updated_at == _T0
    assert store.load_engine_config() == updated

    bad_tick = dict(payload, tick_seconds=120)
    with pytest.raises(ArenaValidationError):
        service.update_engine_config(bad_tick)
    bad_symbol = dict(payload, symbols=["btc-usdt"])
    with pytest.raises(ArenaValidationError):
        service.update_engine_config(bad_symbol)
    empty_symbols = dict(payload, symbols=[])
    with pytest.raises(ArenaValidationError):
        service.update_engine_config(empty_symbols)
    negative_fee = dict(payload, taker_fee=-0.01)
    with pytest.raises(ArenaValidationError):
        service.update_engine_config(negative_fee)
    bad_work = dict(payload, min_work_seconds=100, max_work_seconds=50)
    with pytest.raises(ArenaValidationError):
        service.update_engine_config(bad_work)


def test_resolve_agent_llm_with_overrides(store: ArenaStore) -> None:
    _demo_store(store)
    service = ConfigService(store, now_fn=lambda: _T0, env={})
    service.upsert_model(
        "deepseek",
        "deepseek-reasoner",
        model_name="deepseek-reasoner",
        display_name="DeepSeek Reasoner",
        enabled=True,
        temperature=0.6,
        sort_order=0,
    )
    service.update_agent_config(
        "agent_01",
        provider="deepseek",
        model="deepseek-reasoner",
        system_prompt="自定义系统提示词",
        enabled=True,
        cadence_ticks=2,
        max_steps=4,
        temperature=None,
    )

    resolved = resolve_agent_llm(store, "agent_01")
    assert resolved.provider.id == "deepseek"
    assert resolved.provider.base_url == "https://api.deepseek.com/v1"
    assert resolved.provider.api_key_env == "DEEPSEEK_API_KEY"
    assert resolved.model.id == "deepseek-reasoner"
    assert resolved.model.model_name == "deepseek-reasoner"
    assert resolved.model_display_name == "DeepSeek Reasoner"
    assert resolved.system_prompt == "自定义系统提示词"
    assert resolved.temperature == pytest.approx(0.6)
    assert resolved.max_steps == 4
    assert resolved.cadence_ticks == 2
    assert resolved.enabled is True

    overridden = resolve_agent_llm(
        store,
        "agent_01",
        model_name_override="proxy-model",
        base_url_override="https://proxy.example/v1",
        api_key_env_override="PROXY_API_KEY",
        max_steps_override=9,
    )
    assert overridden.model.model_name == "proxy-model"
    assert overridden.provider.base_url == "https://proxy.example/v1"
    assert overridden.provider.api_key_env == "PROXY_API_KEY"
    assert overridden.max_steps == 9

    service.upsert_provider(
        "deepseek",
        name="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        api_key_env="DEEPSEEK_API_KEY",
        enabled=False,
        temperature=0.2,
        timeout_seconds=60.0,
    )
    with pytest.raises(ArenaConflict):
        resolve_agent_llm(store, "agent_01")

    with pytest.raises(ArenaNotFound):
        resolve_agent_llm(store, "missing")

    defaults = resolve_agent_llm(None, "agent_01")
    assert defaults.provider.id == "openai"
    assert defaults.model.id == "gpt-4o-mini"
    assert defaults.temperature == pytest.approx(0.2)
    assert defaults.max_steps == 6


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    arena_api.configure(db_path=tmp_path / "arena.db", now_fn=lambda: _T0)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        arena_api.reset()


def test_config_api_snapshot_and_mutations(client: TestClient) -> None:
    response = client.get("/api/arena/config")
    assert response.status_code == 200, response.text
    body = response.json()
    providers = {provider["id"]: provider for provider in body["providers"]}
    assert providers["openai"]["api_key_available"] is True
    assert providers["deepseek"]["api_key_available"] is False
    assert len(providers["openai"]["models"]) == 3
    assert len(body["agents"]) == 10
    assert body["agents"][0]["ready"] is True
    assert body["engine"]["tick_seconds"] == 60
    assert body["engine_defaults"] == body["engine"]
    assert body["engine_updated_at"] is None
    assert body["default_system_prompt"]

    created_provider = client.put(
        "/api/arena/config/providers/custom",
        json={
            "name": "Custom",
            "base_url": "https://example.test/v1",
            "api_key_env": "CUSTOM_API_KEY",
            "enabled": True,
            "temperature": 0.3,
            "timeout_seconds": 30.0,
        },
    )
    assert created_provider.status_code == 200, created_provider.text
    assert created_provider.json()["id"] == "custom"

    created_model = client.put(
        "/api/arena/config/providers/custom/models/custom-1",
        json={
            "model_name": "custom-model",
            "display_name": "Custom Model",
            "enabled": True,
            "temperature": 0.5,
            "sort_order": 1,
        },
    )
    assert created_model.status_code == 200, created_model.text
    assert created_model.json()["display_name"] == "Custom Model"

    assigned = client.put(
        "/api/arena/config/agents/agent_01",
        json={
            "provider": "custom",
            "model": "custom-1",
            "system_prompt": "只做多",
            "enabled": True,
            "cadence_ticks": 2,
            "max_steps": 4,
            "temperature": 0.1,
        },
    )
    assert assigned.status_code == 200, assigned.text
    agent_body = assigned.json()
    assert agent_body["provider"] == "custom"
    assert agent_body["display_model"] == "Custom Model"
    assert agent_body["effective_temperature"] == pytest.approx(0.1)
    assert agent_body["ready"] is False
    assert any("CUSTOM_API_KEY" in warning for warning in agent_body["warnings"])

    assert client.delete("/api/arena/config/providers/custom").status_code == 409
    assert (
        client.delete(
            "/api/arena/config/providers/custom/models/custom-1"
        ).status_code
        == 409
    )

    restored = client.put(
        "/api/arena/config/agents/agent_01",
        json={
            "provider": "openai",
            "model": "gpt-4o-mini",
            "system_prompt": None,
            "enabled": True,
            "cadence_ticks": 1,
            "max_steps": 6,
            "temperature": None,
        },
    )
    assert restored.status_code == 200, restored.text
    assert (
        client.delete(
            "/api/arena/config/providers/custom/models/custom-1"
        ).status_code
        == 200
    )
    assert client.delete("/api/arena/config/providers/custom").status_code == 200

    assert (
        client.put(
            "/api/arena/config/agents/missing",
            json={
                "provider": "openai",
                "model": "gpt-4o-mini",
                "enabled": True,
                "cadence_ticks": 1,
                "max_steps": 6,
            },
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/api/arena/config/providers/missing/models/m1",
            json={"model_name": "m1", "enabled": True, "sort_order": 0},
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/api/arena/config/providers/custom",
            json={
                "name": "Custom",
                "base_url": "https://example.test/v1",
                "api_key_env": "CUSTOM_API_KEY",
                "temperature": 5.0,
            },
        ).status_code
        == 422
    )


def test_config_api_engine_update_persists(client: TestClient) -> None:
    initial = client.get("/api/arena/config").json()
    payload = dict(initial["engine"])
    payload["symbols"] = ["BTCUSDT"]
    payload["initial_balance"] = 5_000.0
    updated = client.put("/api/arena/config/engine", json=payload)
    assert updated.status_code == 200, updated.text
    assert updated.json()["symbols"] == ["BTCUSDT"]

    config_body = client.get("/api/arena/config").json()
    assert config_body["engine"]["initial_balance"] == pytest.approx(5_000.0)
    assert config_body["engine_updated_at"] == _T0

    bad = dict(payload, tick_seconds=120)
    assert client.put("/api/arena/config/engine", json=bad).status_code == 422
    bad_symbol = dict(payload, symbols=["btc-usdt"])
    assert client.put("/api/arena/config/engine", json=bad_symbol).status_code == 422


def test_config_api_tool_gateway_reads_persisted_engine_config(tmp_path: Path) -> None:
    db_path = tmp_path / "live.db"
    config = ArenaConfig()
    marks = {
        "BTCUSDT": 94_000.0,
        "ETHUSDT": 3_200.0,
        "SOLUSDT": 210.0,
        "DOGEUSDT": 0.38,
        "BNBUSDT": 680.0,
    }
    history = {
        symbol: (
            MarketBar(
                symbol=symbol,
                ts=_T0 - 60,
                open=marks[symbol],
                high=marks[symbol] * 1.01,
                low=marks[symbol] * 0.99,
                close=marks[symbol],
                volume=1.0,
            ),
        )
        for symbol in config.symbols
    }
    store = ArenaStore(db_path)
    initialize_live(store, config, now=_T0, history=history)
    store.close()
    arena_api.configure(db_path=db_path, now_fn=lambda: _T0)
    try:
        with TestClient(app) as test_client:
            engine = config_to_dict(config)
            engine["symbols"] = ["BTCUSDT", "ETHUSDT"]
            engine["initial_balance"] = 12_345.0
            saved = test_client.put("/api/arena/config/engine", json=engine)
            assert saved.status_code == 200, saved.text

            snapshot = test_client.get(
                "/api/arena/tools/snapshot?agent_id=agent_01"
            )
            assert snapshot.status_code == 200, snapshot.text
            body = snapshot.json()
            assert [item["symbol"] for item in body["symbols"]] == [
                "BTCUSDT",
                "ETHUSDT",
            ]
            persisted = test_client.get("/api/arena/config").json()
            assert persisted["engine"]["initial_balance"] == pytest.approx(12_345.0)
    finally:
        arena_api.reset()
