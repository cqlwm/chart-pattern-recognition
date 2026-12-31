"""AI Worker：LLM 工具循环、工具网关客户端与 scripted 演示策略。"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast
from urllib.parse import quote

import httpx

from .errors import (
    ArenaConflict,
    ArenaError,
    ArenaNotFound,
    ArenaValidationError,
)
from .gateway import ArenaToolGateway
from .llm import (
    TOOL_SPECS,
    ChatMessage,
    LLMClient,
)

__all__ = [
    "ArenaAgentWorker",
    "HttpToolGatewayClient",
    "LocalToolGateway",
    "ScriptedTrader",
    "ToolGateway",
    "WorkerResult",
    "build_system_prompt",
]

logger = logging.getLogger(__name__)

_SCRIPTED_JOBS: tuple[str, ...] = ("delivery", "brick", "mining", "coding")


class ToolGateway(Protocol):
    """Worker 只依赖这一条工具调用接缝；HTTP 与本地实现共用。"""

    def call(
        self,
        agent_id: str,
        name: str,
        arguments: Mapping[str, object],
    ) -> dict[str, object]: ...


@dataclass(frozen=True, slots=True)
class WorkerResult:
    """一次 Worker step 的结果。"""

    agent_id: str
    world_time: int
    executed_tools: tuple[str, ...]
    decision_recorded: bool
    content: str


def _require_str(arguments: Mapping[str, object], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ArenaValidationError(f"参数 {key} 必须是非空字符串")
    return value


def _optional_str(arguments: Mapping[str, object], key: str) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ArenaValidationError(f"参数 {key} 必须是字符串")
    return value


def _optional_float(arguments: Mapping[str, object], key: str) -> float | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ArenaValidationError(f"参数 {key} 必须是数字")
    return float(value)


def _float_or(
    arguments: Mapping[str, object], key: str, default: float
) -> float:
    value = _optional_float(arguments, key)
    return default if value is None else value


def _optional_int(arguments: Mapping[str, object], key: str) -> int | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArenaValidationError(f"参数 {key} 必须是整数")
    return value


def _int_or(
    arguments: Mapping[str, object], key: str, default: int
) -> int:
    value = _optional_int(arguments, key)
    return default if value is None else value


def _require_int(arguments: Mapping[str, object], key: str) -> int:
    value = _optional_int(arguments, key)
    if value is None:
        raise ArenaValidationError(f"缺少整数参数 {key}")
    return value


def _bool_or(
    arguments: Mapping[str, object], key: str, default: bool
) -> bool:
    value = arguments.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ArenaValidationError(f"参数 {key} 必须是布尔值")
    return value


def _str_list(arguments: Mapping[str, object], key: str) -> tuple[str, ...]:
    value = arguments.get(key)
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ArenaValidationError(f"参数 {key} 必须是字符串数组")
    items: list[str] = []
    for item in cast(Sequence[object], value):
        if not isinstance(item, str):
            raise ArenaValidationError(f"参数 {key} 必须是字符串数组")
        items.append(item)
    return tuple(items)


class LocalToolGateway:
    """把工具调用分发到进程内 `ArenaToolGateway`；用于测试与本地调试。"""

    def __init__(self, gateway: ArenaToolGateway) -> None:
        self._gateway = gateway

    def call(
        self,
        agent_id: str,
        name: str,
        arguments: Mapping[str, object],
    ) -> dict[str, object]:
        if name == "get_snapshot":
            return self._gateway.snapshot(agent_id)
        if name == "get_klines":
            return self._gateway.klines(
                _require_str(arguments, "symbol"),
                interval=_optional_str(arguments, "interval") or "1m",
                limit=_int_or(arguments, "limit", 120),
            )
        if name == "place_order":
            return self._gateway.place_order(
                agent_id,
                symbol=_require_str(arguments, "symbol"),
                side=_require_str(arguments, "side"),
                order_type=_optional_str(arguments, "order_type") or "market",
                quantity=_optional_float(arguments, "quantity"),
                notional=_optional_float(arguments, "notional"),
                price=_optional_float(arguments, "price"),
                leverage=_float_or(arguments, "leverage", 1.0),
                reduce_only=_bool_or(arguments, "reduce_only", False),
                stop_loss=_optional_float(arguments, "stop_loss"),
                take_profit=_optional_float(arguments, "take_profit"),
                reason=_optional_str(arguments, "reason") or "",
            )
        if name == "cancel_order":
            return self._gateway.cancel_order(
                agent_id, _require_str(arguments, "order_id")
            )
        if name == "close_position":
            return self._gateway.close_position(
                agent_id,
                symbol=_require_str(arguments, "symbol"),
                quantity=_optional_float(arguments, "quantity"),
                reason=_optional_str(arguments, "reason") or "manual",
            )
        if name == "record_decision":
            return self._gateway.record_decision(
                agent_id,
                action=_require_str(arguments, "action"),
                summary=_require_str(arguments, "summary"),
                reason=_require_str(arguments, "reason"),
                symbol=_optional_str(arguments, "symbol"),
                tool_calls=_str_list(arguments, "tool_calls"),
                no_trade_reason=_optional_str(arguments, "no_trade_reason"),
            )
        if name == "write_review":
            return self._gateway.write_review(
                agent_id,
                period=_require_str(arguments, "period"),
                title=_require_str(arguments, "title"),
                content=_require_str(arguments, "content"),
                tags=_str_list(arguments, "tags"),
            )
        if name == "start_work":
            return self._gateway.request_work(
                agent_id,
                job=_require_str(arguments, "job"),
                duration_seconds=_require_int(arguments, "duration_seconds"),
            )
        raise ArenaValidationError(f"未知工具：{name}")


class HttpToolGatewayClient:
    """通过 HTTP 调用竞技场工具端点；Worker 独立进程使用。"""

    def __init__(
        self,
        *,
        api_base: str = "http://127.0.0.1:8000",
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_base = api_base.rstrip("/")
        self._owns_client = client is None
        self._client = (
            client if client is not None else httpx.Client(timeout=timeout)
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def call(
        self,
        agent_id: str,
        name: str,
        arguments: Mapping[str, object],
    ) -> dict[str, object]:
        base = f"/api/arena/agents/{quote(agent_id, safe='')}"
        if name == "get_snapshot":
            return self._request(
                "GET", "/api/arena/tools/snapshot", params={"agent_id": agent_id}
            )
        if name == "get_klines":
            return self._request(
                "GET",
                "/api/arena/tools/klines",
                params={
                    "symbol": _require_str(arguments, "symbol"),
                    "interval": _optional_str(arguments, "interval") or "1m",
                    "limit": _int_or(arguments, "limit", 120),
                },
            )
        if name == "place_order":
            return self._request("POST", f"{base}/orders", body=dict(arguments))
        if name == "cancel_order":
            order_id = _require_str(arguments, "order_id")
            return self._request(
                "DELETE", f"{base}/orders/{quote(order_id, safe='')}"
            )
        if name == "close_position":
            return self._request("POST", f"{base}/close", body=dict(arguments))
        if name == "record_decision":
            return self._request(
                "POST", f"{base}/decisions", body=dict(arguments)
            )
        if name == "write_review":
            return self._request("POST", f"{base}/reviews", body=dict(arguments))
        if name == "start_work":
            return self._request("POST", f"{base}/work", body=dict(arguments))
        raise ArenaValidationError(f"未知工具：{name}")

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int | float] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        try:
            response = self._client.request(
                method,
                f"{self._api_base}{path}",
                params=params,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise ArenaError(f"无法连接竞技场 API：{exc}") from exc
        if response.status_code >= 400:
            message = _error_detail(response)
            if response.status_code == 404:
                raise ArenaNotFound(message)
            if response.status_code == 409:
                raise ArenaConflict(message)
            if response.status_code == 422:
                raise ArenaValidationError(message)
            raise ArenaError(message)
        try:
            payload: object = response.json()
        except ValueError as exc:
            raise ArenaError("竞技场 API 响应不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise ArenaError("竞技场 API 响应格式错误")
        return cast(dict[str, object], payload)


def _error_detail(response: httpx.Response) -> str:
    try:
        payload: object = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    if isinstance(payload, dict):
        detail = cast(dict[str, object], payload).get("detail")
        if isinstance(detail, str):
            return detail
    return f"HTTP {response.status_code}"


def build_system_prompt(
    agent_name: str = "",
    persona: str = "",
    custom: str | None = None,
) -> str:
    """默认交易规则提示词；自定义提示词直接覆盖。"""
    if custom is not None and custom.strip():
        return custom
    identity = f"「{agent_name}」（{persona}）" if agent_name else ""
    return (
        f"你是 AI 股神竞技场的参赛选手{identity}。\n"
        "规则：\n"
        "- 只使用工具返回的已收盘数据，禁止猜测未来价格。\n"
        "- 市场：Binance USDT-M 永续；每个 tick 为 1 分钟已收盘 K 线。\n"
        "- 市价单在下一 tick 开盘价加滑点成交；限价单逐 tick 撮合；"
        "手续费市价 0.05%、限价 0.02%。\n"
        "- 杠杆 1–5x；开仓必须同时设置 stop_loss 与 take_profit，控制单笔风险。\n"
        "- 打工中或破产状态不能下单；破产后可调用 start_work 选择职业和时长。\n"
        "- 每个 tick 必须调用 record_decision 记录最终决策（包括 no_trade 和理由）。\n"
        "- 可调用 get_klines 查看 1m/3m/5m/15m/30m/1h/2h/4h 走势，"
        "必要时写 write_review 复盘。\n"
        "- 用简洁中文说明理由，不要输出无关内容。"
    )


def _snapshot_world_time(snapshot: Mapping[str, object]) -> int:
    raw = snapshot.get("world_time")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ArenaError("快照缺少 world_time")
    return int(raw)


def _snapshot_tick_seconds(snapshot: Mapping[str, object]) -> int:
    raw = snapshot.get("tick_seconds")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return 60
    return int(raw)


def _cadence_allows(world_time: int, tick_seconds: int, cadence_ticks: int) -> bool:
    if cadence_ticks <= 1:
        return True
    return (world_time // tick_seconds) % cadence_ticks == 0


class ArenaAgentWorker:
    """LLM 工具循环 Worker：每个新 tick 运行一次，最多 `max_steps` 步。"""

    def __init__(
        self,
        agent_id: str,
        gateway: ToolGateway,
        llm: LLMClient,
        *,
        max_steps: int = 6,
        system_prompt: str | None = None,
        agent_name: str = "",
        persona: str = "",
        cadence_ticks: int = 1,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps 必须 >= 1")
        if cadence_ticks < 1:
            raise ValueError("cadence_ticks 必须 >= 1")
        self._agent_id = agent_id
        self._gateway = gateway
        self._llm = llm
        self._max_steps = max_steps
        self._cadence_ticks = cadence_ticks
        self._system_prompt = build_system_prompt(
            agent_name, persona, system_prompt
        )
        self._last_world_time: int | None = None

    def step(self, *, force: bool = False) -> WorkerResult | None:
        snapshot = self._gateway.call(self._agent_id, "get_snapshot", {})
        world_time = _snapshot_world_time(snapshot)
        if not force and not _cadence_allows(
            world_time, _snapshot_tick_seconds(snapshot), self._cadence_ticks
        ):
            return None
        if (
            not force
            and self._last_world_time is not None
            and world_time <= self._last_world_time
        ):
            return None
        messages: list[ChatMessage] = [
            ChatMessage(role="system", content=self._system_prompt),
            ChatMessage(
                role="user",
                content="当前竞技场快照（as-of）：\n"
                + json.dumps(snapshot, ensure_ascii=False, default=str),
            ),
        ]
        executed: list[str] = []
        decision_recorded = False
        final_content = ""
        for _ in range(self._max_steps):
            response = self._llm.complete(messages, TOOL_SPECS)
            if response.content:
                final_content = response.content
            messages.append(
                ChatMessage(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls,
                )
            )
            if not response.tool_calls:
                break
            for call in response.tool_calls:
                executed.append(call.name)
                arguments = dict(call.arguments)
                if (
                    call.name == "record_decision"
                    and "tool_calls" not in arguments
                ):
                    arguments["tool_calls"] = [
                        "get_snapshot",
                        *[
                            name
                            for name in executed
                            if name != "record_decision"
                        ],
                    ]
                try:
                    result = self._gateway.call(
                        self._agent_id, call.name, arguments
                    )
                    if call.name == "record_decision":
                        decision_recorded = True
                except Exception as exc:  # noqa: BLE001 - 工具错误回填给模型
                    result = {"error": str(exc)}
                messages.append(
                    ChatMessage(
                        role="tool",
                        content=json.dumps(
                            result, ensure_ascii=False, default=str
                        ),
                        tool_call_id=call.id,
                        name=call.name,
                    )
                )
        if not decision_recorded:
            fallback: dict[str, object] = {
                "action": "no_trade",
                "summary": "未产生交易动作",
                "reason": "模型未调用 record_decision，由 Worker 兜底记录",
                "no_trade_reason": "模型未输出决策",
                "tool_calls": [
                    "get_snapshot",
                    *[name for name in executed if name != "record_decision"],
                ],
            }
            try:
                self._gateway.call(
                    self._agent_id, "record_decision", fallback
                )
                decision_recorded = True
            except Exception:
                logger.exception("兜底 record_decision 失败")
        self._last_world_time = world_time
        return WorkerResult(
            agent_id=self._agent_id,
            world_time=world_time,
            executed_tools=tuple(executed),
            decision_recorded=decision_recorded,
            content=final_content,
        )

    def run_forever(self, poll_seconds: float = 2.0) -> None:
        logger.info("arena worker %s started", self._agent_id)
        try:
            while True:
                try:
                    result = self.step()
                    if result is not None:
                        logger.info(
                            "arena worker %s tick=%s tools=%s decision=%s",
                            result.agent_id,
                            result.world_time,
                            ",".join(result.executed_tools),
                            result.decision_recorded,
                        )
                except Exception:
                    logger.exception("arena worker %s 处理失败", self._agent_id)
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            logger.info("arena worker %s stopped", self._agent_id)


class ScriptedTrader:
    """无需 API Key 的确定性演示策略：15m 动量 + 固定止损止盈，破产自动打工。"""

    def __init__(
        self,
        agent_id: str,
        gateway: ToolGateway,
        *,
        cadence_ticks: int = 1,
    ) -> None:
        if cadence_ticks < 1:
            raise ValueError("cadence_ticks 必须 >= 1")
        self._agent_id = agent_id
        self._gateway = gateway
        self._cadence_ticks = cadence_ticks
        self._last_world_time: int | None = None

    def step(self, *, force: bool = False) -> WorkerResult | None:
        snapshot = self._gateway.call(self._agent_id, "get_snapshot", {})
        world_time = _snapshot_world_time(snapshot)
        if not force and not _cadence_allows(
            world_time, _snapshot_tick_seconds(snapshot), self._cadence_ticks
        ):
            return None
        if (
            not force
            and self._last_world_time is not None
            and world_time <= self._last_world_time
        ):
            return None
        executed = ["get_snapshot"]
        agent = snapshot.get("agent")
        status = ""
        if isinstance(agent, dict):
            raw_status = cast(dict[str, object], agent).get("status")
            status = raw_status if isinstance(raw_status, str) else ""
        if status == "working":
            self._record(
                executed,
                action="no_trade",
                summary="打工中",
                reason="打工期间暂停交易",
                no_trade_reason="打工中",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, "打工中")
        if status == "bankrupt":
            index = _agent_index(self._agent_id)
            job = _SCRIPTED_JOBS[index % len(_SCRIPTED_JOBS)]
            try:
                self._gateway.call(
                    self._agent_id,
                    "start_work",
                    {"job": job, "duration_seconds": 3_600},
                )
                executed.append("start_work")
                reason = f"权益归零，选择 {job} 打工 1 小时攒本金"
            except Exception as exc:  # noqa: BLE001
                reason = f"申请打工失败：{exc}"
            self._record(
                executed,
                action="no_trade",
                summary="破产打工",
                reason=reason,
                no_trade_reason="破产",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, reason)
        positions = snapshot.get("positions")
        if isinstance(positions, list) and len(cast(list[object], positions)) > 0:
            self._record(
                executed,
                action="hold",
                summary="继续持有",
                reason="持仓由止损止盈保护",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, "继续持有")
        index = _agent_index(self._agent_id)
        symbol = _pick_symbol(snapshot, index)
        if symbol is None:
            self._record(
                executed,
                action="no_trade",
                summary="无可用行情",
                reason="快照缺少标的行情",
                no_trade_reason="无行情",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, "无可用行情")
        try:
            klines = self._gateway.call(
                self._agent_id,
                "get_klines",
                {"symbol": symbol, "interval": "15m", "limit": 20},
            )
            executed.append("get_klines")
        except Exception as exc:  # noqa: BLE001
            self._record(
                executed,
                action="no_trade",
                summary="读取 K 线失败",
                reason=str(exc),
                no_trade_reason="行情读取失败",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, str(exc))
        closes = _bar_closes(klines)
        if len(closes) < 2 or closes[0] <= 0:
            self._record(
                executed,
                action="no_trade",
                summary="K 线不足",
                reason="可用 K 线不足 2 根",
                no_trade_reason="历史不足",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, "K 线不足")
        momentum = (closes[-1] - closes[0]) / closes[0]
        if abs(momentum) < 0.001:
            self._record(
                executed,
                action="no_trade",
                summary="观望",
                reason=f"15m 动量 {momentum * 100:+.2f}%，低于阈值",
                no_trade_reason="动量不足",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, "观望")
        direction = 1 if momentum > 0 else -1
        if index % 4 == 0:
            direction = -direction
        side = "buy" if direction > 0 else "sell"
        action = "open_long" if direction > 0 else "open_short"
        reference = closes[-1]
        if direction > 0:
            stop_loss = reference * 0.985
            take_profit = reference * 1.03
        else:
            stop_loss = reference * 1.015
            take_profit = reference * 0.97
        try:
            self._gateway.call(
                self._agent_id,
                "place_order",
                {
                    "symbol": symbol,
                    "side": side,
                    "order_type": "market",
                    "notional": 500.0,
                    "leverage": 2.0,
                    "stop_loss": stop_loss,
                    "take_profit": take_profit,
                    "reason": "scripted momentum",
                },
            )
            executed.append("place_order")
            reason = f"15m 动量 {momentum * 100:+.2f}%，顺势开仓并设置 1.5% 止损 / 3% 止盈"
        except Exception as exc:  # noqa: BLE001
            self._record(
                executed,
                action="no_trade",
                summary="下单失败",
                reason=str(exc),
                no_trade_reason="下单失败",
            )
            self._last_world_time = world_time
            return self._result(world_time, executed, str(exc))
        self._record(
            executed,
            action=action,
            symbol=symbol,
            summary=f"动量开仓 {symbol}",
            reason=reason,
        )
        self._last_world_time = world_time
        return self._result(world_time, executed, reason)

    def run_forever(self, poll_seconds: float = 2.0) -> None:
        logger.info("scripted trader %s started", self._agent_id)
        try:
            while True:
                try:
                    result = self.step()
                    if result is not None:
                        logger.info(
                            "scripted trader %s tick=%s tools=%s",
                            result.agent_id,
                            result.world_time,
                            ",".join(result.executed_tools),
                        )
                except Exception:
                    logger.exception("scripted trader %s 处理失败", self._agent_id)
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            logger.info("scripted trader %s stopped", self._agent_id)

    def _record(
        self,
        executed: list[str],
        *,
        action: str,
        summary: str,
        reason: str,
        symbol: str | None = None,
        no_trade_reason: str | None = None,
    ) -> None:
        arguments: dict[str, object] = {
            "action": action,
            "summary": summary,
            "reason": reason,
            "tool_calls": list(executed),
        }
        if symbol is not None:
            arguments["symbol"] = symbol
        if no_trade_reason is not None:
            arguments["no_trade_reason"] = no_trade_reason
        self._gateway.call(self._agent_id, "record_decision", arguments)
        executed.append("record_decision")

    def _result(
        self,
        world_time: int,
        executed: list[str],
        content: str,
    ) -> WorkerResult:
        return WorkerResult(
            agent_id=self._agent_id,
            world_time=world_time,
            executed_tools=tuple(executed),
            decision_recorded="record_decision" in executed,
            content=content,
        )


def _agent_index(agent_id: str) -> int:
    digits = "".join(char for char in agent_id if char.isdigit())
    return int(digits) if digits else 0


def _pick_symbol(snapshot: Mapping[str, object], index: int) -> str | None:
    symbols = snapshot.get("symbols")
    if not isinstance(symbols, list):
        return None
    valid: list[str] = []
    for item in cast(list[object], symbols):
        if not isinstance(item, dict):
            continue
        record = cast(dict[str, object], item)
        symbol = record.get("symbol")
        mark = record.get("mark_price")
        if (
            isinstance(symbol, str)
            and isinstance(mark, (int, float))
            and not isinstance(mark, bool)
            and mark > 0
        ):
            valid.append(symbol)
    if not valid:
        return None
    return valid[index % len(valid)]


def _bar_closes(klines: Mapping[str, object]) -> list[float]:
    bars = klines.get("bars")
    if not isinstance(bars, list):
        return []
    bar_list = cast(list[object], bars)
    closes: list[float] = []
    for item in bar_list:
        if not isinstance(item, dict):
            continue
        raw_close = cast(dict[str, object], item).get("close")
        if isinstance(raw_close, (int, float)) and not isinstance(raw_close, bool):
            closes.append(float(raw_close))
    return closes
