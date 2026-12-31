"""AI Worker 的 LLM 接口：OpenAI 兼容 `/chat/completions` 与工具 schema。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast

import httpx

__all__ = [
    "TOOL_SPECS",
    "ChatMessage",
    "LLMClient",
    "LLMError",
    "LLMResponse",
    "OpenAICompatibleClient",
    "ToolCall",
    "ToolSpec",
]


class LLMError(RuntimeError):
    """LLM 请求或响应解析失败。"""


@dataclass(frozen=True, slots=True)
class ToolCall:
    """模型请求的一次工具调用。"""

    id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """OpenAI function calling 工具定义。"""

    name: str
    description: str
    parameters: dict[str, object]

    def to_openai(self) -> dict[str, object]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """对话消息；`tool` 消息携带 tool_call_id。"""

    role: str
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """一次模型响应：文本内容与可选工具调用。"""

    content: str
    tool_calls: tuple[ToolCall, ...] = ()


class LLMClient(Protocol):
    def complete(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
    ) -> LLMResponse: ...


class OpenAICompatibleClient:
    """OpenAI 兼容接口客户端；只依赖 httpx，可注入 MockTransport 测试。"""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
        temperature: float = 0.2,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError("model 不能为空")
        if not api_key.strip():
            raise ValueError("api_key 不能为空")
        self._model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._temperature = temperature
        self._owns_client = http_client is None
        self._client = (
            http_client
            if http_client is not None
            else httpx.Client(timeout=timeout)
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def complete(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
    ) -> LLMResponse:
        payload: dict[str, object] = {
            "model": self._model,
            "messages": [_message_to_openai(message) for message in messages],
            "tools": [tool.to_openai() for tool in tools],
            "tool_choice": "auto",
            "temperature": self._temperature,
        }
        try:
            response = self._client.post(
                f"{self._base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM 请求失败：{exc}") from exc
        if response.status_code >= 400:
            raise LLMError(
                f"LLM 返回 HTTP {response.status_code}: {response.text[:200]}"
            )
        try:
            body: object = response.json()
        except ValueError as exc:
            raise LLMError("LLM 响应不是合法 JSON") from exc
        return _parse_response(body)


def _message_to_openai(message: ChatMessage) -> dict[str, object]:
    if message.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id or "",
            "content": message.content,
        }
    if message.tool_calls:
        return {
            "role": message.role,
            "content": message.content,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(
                            call.arguments, ensure_ascii=False
                        ),
                    },
                }
                for call in message.tool_calls
            ],
        }
    return {"role": message.role, "content": message.content}


def _parse_response(body: object) -> LLMResponse:
    if not isinstance(body, dict):
        raise LLMError("LLM 响应格式错误")
    record = cast(dict[str, object], body)
    choices = record.get("choices")
    if not isinstance(choices, list):
        raise LLMError("LLM 响应缺少 choices")
    choice_list = cast(list[object], choices)
    if len(choice_list) == 0:
        raise LLMError("LLM 响应缺少 choices")
    first = choice_list[0]
    if not isinstance(first, dict):
        raise LLMError("LLM 响应 choice 格式错误")
    message = cast(dict[str, object], first).get("message")
    if not isinstance(message, dict):
        raise LLMError("LLM 响应缺少 message")
    message_record = cast(dict[str, object], message)
    raw_content = message_record.get("content")
    content = raw_content if isinstance(raw_content, str) else ""
    raw_calls = message_record.get("tool_calls")
    calls: list[ToolCall] = []
    if isinstance(raw_calls, list):
        for item in cast(list[object], raw_calls):
            if not isinstance(item, dict):
                continue
            call_record = cast(dict[str, object], item)
            call_id = call_record.get("id")
            function = call_record.get("function")
            if not isinstance(call_id, str) or not isinstance(function, dict):
                continue
            function_record = cast(dict[str, object], function)
            name = function_record.get("name")
            if not isinstance(name, str):
                continue
            raw_arguments = function_record.get("arguments")
            arguments: dict[str, object] = {}
            if isinstance(raw_arguments, str) and raw_arguments.strip():
                try:
                    parsed: object = json.loads(raw_arguments)
                except ValueError as exc:
                    raise LLMError(f"工具参数不是合法 JSON：{name}") from exc
                if isinstance(parsed, dict):
                    arguments = cast(dict[str, object], parsed)
                elif parsed is not None:
                    raise LLMError(f"工具参数必须是 JSON 对象：{name}")
            elif isinstance(raw_arguments, dict):
                arguments = cast(dict[str, object], raw_arguments)
            calls.append(
                ToolCall(id=call_id, name=name, arguments=arguments)
            )
    return LLMResponse(content=content, tool_calls=tuple(calls))


def _spec(
    name: str,
    description: str,
    properties: dict[str, object],
    required: list[str],
) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    )


_SYMBOL_PROPERTY: dict[str, object] = {
    "type": "string",
    "description": "Binance USDT-M 永续官方 symbol，如 BTCUSDT",
}
_NUMBER_PROPERTY: dict[str, object] = {"type": "number"}

TOOL_SPECS: tuple[ToolSpec, ...] = (
    _spec(
        "get_snapshot",
        "读取当前世界时间、账户、持仓、挂单、打工状态、各标的最新 1m bar 与快照哈希。",
        {},
        [],
    ),
    _spec(
        "get_klines",
        "读取截至当前世界时间的已收盘 K 线（由 1m 聚合）。",
        {
            "symbol": _SYMBOL_PROPERTY,
            "interval": {
                "type": "string",
                "enum": ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"],
                "description": "K 线周期，默认 1m",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 500,
                "description": "返回最近 N 根，默认 120",
            },
        },
        ["symbol"],
    ),
    _spec(
        "place_order",
        "提交市价或限价单；市价单在下一 tick 开盘成交，限价单逐 tick 撮合。开仓建议同时提供 stop_loss 与 take_profit。",
        {
            "symbol": _SYMBOL_PROPERTY,
            "side": {"type": "string", "enum": ["buy", "sell"]},
            "order_type": {
                "type": "string",
                "enum": ["market", "limit"],
            },
            "quantity": _NUMBER_PROPERTY,
            "notional": {
                "type": "number",
                "description": "名义 USDT；与 quantity 二选一",
            },
            "price": {
                "type": "number",
                "description": "限价单必填",
            },
            "leverage": {
                "type": "number",
                "minimum": 1,
                "maximum": 5,
                "description": "杠杆 1–5x，默认 1",
            },
            "reduce_only": {"type": "boolean"},
            "stop_loss": _NUMBER_PROPERTY,
            "take_profit": _NUMBER_PROPERTY,
            "reason": {"type": "string"},
        },
        ["symbol", "side", "order_type"],
    ),
    _spec(
        "cancel_order",
        "撤销一笔未成交挂单。",
        {"order_id": {"type": "string"}},
        ["order_id"],
    ),
    _spec(
        "close_position",
        "生成 reduce_only 市价平仓单；不传 quantity 表示全平。",
        {
            "symbol": _SYMBOL_PROPERTY,
            "quantity": _NUMBER_PROPERTY,
            "reason": {"type": "string"},
        },
        ["symbol"],
    ),
    _spec(
        "record_decision",
        "记录本次决策（包括 no_trade 观望）；每个 tick 至少调用一次。",
        {
            "action": {
                "type": "string",
                "enum": [
                    "open_long",
                    "open_short",
                    "close",
                    "hold",
                    "no_trade",
                    "cancel",
                    "review",
                ],
            },
            "summary": {"type": "string"},
            "reason": {"type": "string"},
            "symbol": _SYMBOL_PROPERTY,
            "no_trade_reason": {"type": "string"},
        },
        ["action", "summary", "reason"],
    ),
    _spec(
        "write_review",
        "写入一篇日度或周度复盘。",
        {
            "period": {"type": "string", "enum": ["day", "week"]},
            "title": {"type": "string"},
            "content": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        ["period", "title", "content"],
    ),
    _spec(
        "start_work",
        "破产后申请打工攒本金；打工时长由 AI 自己决定，期间不能交易。",
        {
            "job": {
                "type": "string",
                "enum": ["brick", "delivery", "mining", "coding"],
            },
            "duration_seconds": {
                "type": "integer",
                "minimum": 60,
                "maximum": 86_400,
            },
        },
        ["job", "duration_seconds"],
    ),
)
