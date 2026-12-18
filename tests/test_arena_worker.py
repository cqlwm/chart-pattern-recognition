"""AI Worker：LLM 工具循环、工具网关客户端与 scripted 演示策略。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import httpx
import pytest

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig
from chart_pattern_recognition.arena.errors import (
    ArenaConflict,
    ArenaValidationError,
)
from chart_pattern_recognition.arena.gateway import ArenaToolGateway
from chart_pattern_recognition.arena.llm import (
    TOOL_SPECS,
    ChatMessage,
    LLMError,
    LLMResponse,
    OpenAICompatibleClient,
    ToolCall,
    ToolSpec,
)
from chart_pattern_recognition.arena.models import MarketBar
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.arena.worker import (
    ArenaAgentWorker,
    HttpToolGatewayClient,
    LocalToolGateway,
    ScriptedTrader,
)

_T0 = 1_800_000_000


def _dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _float(value: object) -> float:
    assert isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value)


def _int(value: object) -> int:
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _snapshot(
    *,
    world_time: int = _T0,
    status: str = "trading",
    positions: list[object] | None = None,
    work: object | None = None,
    symbols: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "world_time": world_time,
        "tick_seconds": 60,
        "agent": {
            "id": "agent_01",
            "name": "量子追涨",
            "persona": "趋势猎手",
            "model": "Claude Opus 4",
            "status": status,
            "equity": 10_000.0,
            "balance": 10_000.0,
            "initial_balance": 10_000.0,
            "pnl": 0.0,
            "pnl_pct": 0.0,
            "rank": 1,
        },
        "positions": [] if positions is None else positions,
        "orders": [],
        "work": work,
        "symbols": [
            {"symbol": "BTCUSDT", "mark_price": 100.0},
            {"symbol": "ETHUSDT", "mark_price": 10.0},
        ]
        if symbols is None
        else symbols,
        "events": [],
        "snapshot_hash": "abc123",
    }


class FakeGateway:
    def __init__(self, snapshot: dict[str, object]) -> None:
        self.snapshot_data = snapshot
        self.calls: list[tuple[str, str, dict[str, object]]] = []
        self.responses: dict[str, dict[str, object]] = {}
        self.errors: dict[str, Exception] = {}

    def call(
        self,
        agent_id: str,
        name: str,
        arguments: Mapping[str, object],
    ) -> dict[str, object]:
        args = dict(arguments)
        self.calls.append((agent_id, name, args))
        if name in self.errors:
            raise self.errors[name]
        if name in self.responses:
            return dict(self.responses[name])
        if name == "get_snapshot":
            return dict(self.snapshot_data)
        return {"id": f"{name}_1", **args}


class FakeLLM:
    def __init__(self, responses: Sequence[LLMResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[list[ChatMessage], tuple[str, ...]]] = []

    def complete(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
    ) -> LLMResponse:
        self.calls.append((list(messages), tuple(tool.name for tool in tools)))
        if not self.responses:
            raise AssertionError("unexpected llm call")
        return self.responses.pop(0)


def test_worker_runs_tool_loop_and_records_decision() -> None:
    gateway = FakeGateway(_snapshot())
    gateway.responses["get_klines"] = {"symbol": "BTCUSDT", "bars": []}
    llm = FakeLLM(
        [
            LLMResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        "call_1",
                        "get_klines",
                        {"symbol": "BTCUSDT", "interval": "15m", "limit": 20},
                    ),
                ),
            ),
            LLMResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        "call_2",
                        "place_order",
                        {
                            "symbol": "BTCUSDT",
                            "side": "buy",
                            "order_type": "market",
                            "notional": 500.0,
                            "leverage": 2.0,
                            "stop_loss": 95.0,
                            "take_profit": 105.0,
                        },
                    ),
                    ToolCall(
                        "call_3",
                        "record_decision",
                        {
                            "action": "open_long",
                            "symbol": "BTCUSDT",
                            "summary": "突破",
                            "reason": "动量向上",
                        },
                    ),
                ),
            ),
            LLMResponse(content="已开仓", tool_calls=()),
        ]
    )
    worker = ArenaAgentWorker("agent_01", gateway, llm)

    result = worker.step()

    assert result is not None
    assert result.agent_id == "agent_01"
    assert result.world_time == _T0
    assert result.decision_recorded is True
    assert result.executed_tools == (
        "get_klines",
        "place_order",
        "record_decision",
    )
    assert result.content == "已开仓"
    names = [name for _, name, _ in gateway.calls]
    assert names == [
        "get_snapshot",
        "get_klines",
        "place_order",
        "record_decision",
    ]
    decision_args = gateway.calls[-1][2]
    tool_calls = _list(decision_args["tool_calls"])
    assert "get_klines" in tool_calls
    assert "place_order" in tool_calls
    assert len(llm.calls) == 3
    second_messages = llm.calls[1][0]
    assert any(
        message.role == "tool"
        and message.tool_call_id == "call_1"
        and "BTCUSDT" in message.content
        for message in second_messages
    )
    assert "get_snapshot" in llm.calls[0][1]


def test_worker_skips_same_world_time_and_advances() -> None:
    gateway = FakeGateway(_snapshot())
    llm = FakeLLM(
        [
            LLMResponse(content="no action", tool_calls=()),
            LLMResponse(content="still waiting", tool_calls=()),
        ]
    )
    worker = ArenaAgentWorker("agent_01", gateway, llm)

    first = worker.step()
    second = worker.step()

    assert first is not None
    assert first.decision_recorded is True
    assert second is None
    assert len(llm.calls) == 1
    record_calls = [
        args for _, name, args in gateway.calls if name == "record_decision"
    ]
    assert record_calls[0]["action"] == "no_trade"
    assert record_calls[0]["no_trade_reason"] == "模型未输出决策"

    gateway.snapshot_data = _snapshot(world_time=_T0 + 60)
    third = worker.step()
    assert third is not None
    assert third.world_time == _T0 + 60
    assert len(llm.calls) == 2


def test_worker_honors_cadence_ticks() -> None:
    gateway = FakeGateway(_snapshot(world_time=_T0 + 60))
    llm = FakeLLM(
        [
            LLMResponse(content="skip me", tool_calls=()),
            LLMResponse(content="run me", tool_calls=()),
        ]
    )
    worker = ArenaAgentWorker("agent_01", gateway, llm, cadence_ticks=2)

    skipped = worker.step()
    assert skipped is None
    assert llm.calls == []

    gateway.snapshot_data = _snapshot(world_time=_T0 + 120)
    ran = worker.step()
    assert ran is not None
    assert ran.world_time == _T0 + 120
    assert len(llm.calls) == 1


def test_worker_returns_tool_error_to_llm_and_continues() -> None:
    gateway = FakeGateway(_snapshot())
    gateway.errors["place_order"] = ArenaConflict("保证金不足")
    llm = FakeLLM(
        [
            LLMResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        "call_1",
                        "place_order",
                        {
                            "symbol": "BTCUSDT",
                            "side": "buy",
                            "order_type": "market",
                            "quantity": 1.0,
                        },
                    ),
                ),
            ),
            LLMResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        "call_2",
                        "record_decision",
                        {
                            "action": "no_trade",
                            "summary": "放弃下单",
                            "reason": "保证金不足",
                            "no_trade_reason": "保证金不足",
                        },
                    ),
                ),
            ),
            LLMResponse(content="结束", tool_calls=()),
        ]
    )
    worker = ArenaAgentWorker("agent_01", gateway, llm)

    result = worker.step()

    assert result is not None
    assert result.decision_recorded is True
    second_messages = llm.calls[1][0]
    tool_message = next(
        message for message in second_messages if message.role == "tool"
    )
    assert "保证金不足" in tool_message.content
    assert [name for _, name, _ in gateway.calls].count("record_decision") == 1


def test_worker_falls_back_to_no_trade_after_max_steps() -> None:
    gateway = FakeGateway(_snapshot())
    gateway.responses["get_klines"] = {"bars": []}
    responses = [
        LLMResponse(
            content="",
            tool_calls=(ToolCall("call_1", "get_klines", {"symbol": "BTCUSDT"}),),
        ),
        LLMResponse(
            content="",
            tool_calls=(ToolCall("call_2", "get_klines", {"symbol": "ETHUSDT"}),),
        ),
    ]
    llm = FakeLLM(responses)
    worker = ArenaAgentWorker("agent_01", gateway, llm, max_steps=2)

    result = worker.step()

    assert result is not None
    assert result.executed_tools == ("get_klines", "get_klines")
    assert result.decision_recorded is True
    decision_calls = [
        args for _, name, args in gateway.calls if name == "record_decision"
    ]
    assert len(decision_calls) == 1
    assert decision_calls[0]["action"] == "no_trade"
    assert len(llm.calls) == 2


def test_openai_compatible_client_sends_tools_and_parses_tool_calls() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_klines",
                                        "arguments": '{"symbol":"BTCUSDT"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OpenAICompatibleClient(
        model="test-model",
        base_url="https://example.test/v1",
        api_key="secret",
        http_client=http_client,
    )

    response = client.complete(
        [ChatMessage(role="user", content="你好")],
        TOOL_SPECS,
    )

    assert response.content == ""
    assert len(response.tool_calls) == 1
    call = response.tool_calls[0]
    assert call.id == "call_1"
    assert call.name == "get_klines"
    assert call.arguments == {"symbol": "BTCUSDT"}
    assert str(captured["url"]).endswith("/chat/completions")
    assert captured["auth"] == "Bearer secret"
    body = _dict(captured["body"])
    assert body["model"] == "test-model"
    assert _list(body["messages"])[0]["content"] == "你好"  # type: ignore[index]
    assert len(_list(body["tools"])) == len(TOOL_SPECS)


def test_openai_compatible_client_raises_llm_error_on_http_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(500, json={"error": "boom"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OpenAICompatibleClient(
        model="m",
        base_url="https://example.test/v1",
        api_key="k",
        http_client=http_client,
    )

    with pytest.raises(LLMError):
        client.complete([ChatMessage(role="user", content="hi")], TOOL_SPECS)


def test_local_tool_gateway_dispatches_and_validates(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = ArenaConfig(
        symbols=("BTCUSDT", "ETHUSDT"),
        history_bars=10,
    )
    history = {
        "BTCUSDT": (
            MarketBar(
                symbol="BTCUSDT",
                ts=_T0 - 60,
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                volume=1.0,
            ),
        ),
        "ETHUSDT": (
            MarketBar(
                symbol="ETHUSDT",
                ts=_T0 - 60,
                open=10.0,
                high=10.2,
                low=9.8,
                close=10.0,
                volume=1.0,
            ),
        ),
    }
    initialize_live(store, config, now=_T0, history=history)
    local = LocalToolGateway(ArenaToolGateway(store, config))

    snapshot = local.call("agent_01", "get_snapshot", {})
    assert snapshot["world_time"] == _T0
    order = local.call(
        "agent_01",
        "place_order",
        {
            "symbol": "BTCUSDT",
            "side": "buy",
            "order_type": "market",
            "quantity": 1.0,
            "leverage": 2.0,
        },
    )
    assert order["status"] == "open"
    decision = local.call(
        "agent_01",
        "record_decision",
        {
            "action": "no_trade",
            "summary": "观望",
            "reason": "无信号",
        },
    )
    assert decision["action"] == "no_trade"
    klines = local.call(
        "agent_01",
        "get_klines",
        {"symbol": "BTCUSDT", "interval": "1m", "limit": 5},
    )
    assert len(_list(klines["bars"])) == 1

    with pytest.raises(ArenaValidationError):
        local.call("agent_01", "unknown_tool", {})
    with pytest.raises(ArenaValidationError):
        local.call("agent_01", "place_order", {"symbol": "BTCUSDT"})
    store.close()


def test_scripted_trader_places_momentum_order() -> None:
    gateway = FakeGateway(_snapshot())
    bars = [
        {
            "time": _T0 - 60 * (20 - index),
            "open": 100.0 + index * 0.2,
            "high": 100.5 + index * 0.2,
            "low": 99.5 + index * 0.2,
            "close": 100.0 + index * 0.2,
            "volume": 1.0,
        }
        for index in range(20)
    ]
    gateway.responses["get_klines"] = {"symbol": "BTCUSDT", "bars": bars}
    trader = ScriptedTrader("agent_01", gateway)

    result = trader.step()

    assert result is not None
    assert result.decision_recorded is True
    names = [name for _, name, _ in gateway.calls]
    assert "place_order" in names
    assert "record_decision" in names
    order_args = next(
        args for _, name, args in gateway.calls if name == "place_order"
    )
    assert order_args["side"] == "buy"
    assert order_args["order_type"] == "market"
    assert _float(order_args["stop_loss"]) < 103.8
    assert _float(order_args["take_profit"]) > 103.8
    decision_args = next(
        args for _, name, args in gateway.calls if name == "record_decision"
    )
    assert decision_args["action"] == "open_long"


def test_scripted_trader_no_trade_on_flat_market() -> None:
    gateway = FakeGateway(_snapshot())
    bars = [
        {
            "time": _T0 - 60 * (20 - index),
            "open": 100.0,
            "high": 100.0,
            "low": 100.0,
            "close": 100.0,
            "volume": 1.0,
        }
        for index in range(20)
    ]
    gateway.responses["get_klines"] = {"symbol": "BTCUSDT", "bars": bars}
    trader = ScriptedTrader("agent_01", gateway)

    result = trader.step()

    assert result is not None
    assert not any(name == "place_order" for _, name, _ in gateway.calls)
    decision_args = next(
        args for _, name, args in gateway.calls if name == "record_decision"
    )
    assert decision_args["action"] == "no_trade"


def test_scripted_trader_bankrupt_starts_work() -> None:
    gateway = FakeGateway(_snapshot(status="bankrupt"))
    trader = ScriptedTrader("agent_01", gateway)

    result = trader.step()

    assert result is not None
    names = [name for _, name, _ in gateway.calls]
    assert "start_work" in names
    work_args = next(
        args for _, name, args in gateway.calls if name == "start_work"
    )
    assert work_args["job"] in ("brick", "delivery", "mining", "coding")
    assert _int(work_args["duration_seconds"]) >= 60
    assert "record_decision" in names


def test_http_tool_gateway_client_maps_requests_and_errors() -> None:
    requests: list[tuple[str, str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, str(request.url), request.content))
        if request.method == "GET" and "/tools/snapshot" in str(request.url):
            return httpx.Response(200, json={"world_time": _T0})
        if request.method == "POST" and str(request.url).endswith("/orders"):
            return httpx.Response(200, json={"id": "ord_1", "status": "open"})
        if request.method == "DELETE":
            return httpx.Response(409, json={"detail": "只能撤销未成交挂单"})
        return httpx.Response(404, json={"detail": "not found"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = HttpToolGatewayClient(
        api_base="http://example.test",
        client=http_client,
    )

    snapshot = client.call("agent_01", "get_snapshot", {})
    assert snapshot["world_time"] == _T0
    order = client.call(
        "agent_01",
        "place_order",
        {"symbol": "BTCUSDT", "side": "buy", "order_type": "market", "quantity": 1.0},
    )
    assert order["id"] == "ord_1"
    with pytest.raises(ArenaConflict):
        client.call("agent_01", "cancel_order", {"order_id": "ord_1"})
    with pytest.raises(ArenaValidationError):
        client.call("agent_01", "unknown_tool", {})

    methods = [(method, url) for method, url, _ in requests]
    assert any(
        method == "GET" and "/tools/snapshot" in url and "agent_id=agent_01" in url
        for method, url in methods
    )
    assert any(
        method == "POST" and url.endswith("/agents/agent_01/orders")
        for method, url in methods
    )
    assert any(
        method == "DELETE" and url.endswith("/orders/ord_1")
        for method, url in methods
    )
