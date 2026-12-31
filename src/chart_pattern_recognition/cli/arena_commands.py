"""`cpr arena` 子命令：tick 引擎常驻进程与单个 AI Worker。"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

from ..arena.config import ArenaConfig
from ..arena.config_service import ResolvedLLM, resolve_agent_llm
from ..arena.errors import ArenaError
from ..arena.feed import BinanceTickFeed
from ..arena.llm import OpenAICompatibleClient
from ..arena.roster import identity_by_id
from ..arena.runner import ArenaRunner
from ..arena.store import ArenaStore
from ..arena.worker import (
    ArenaAgentWorker,
    HttpToolGatewayClient,
    ScriptedTrader,
)
from .commands import CommandContext
from .errors import CliError, ExitCode


def run_arena(args: Any, context: CommandContext) -> int:
    """启动 tick 引擎；`--once` 处理一轮，`--reset` 重建 live 赛季。"""
    db_path = Path(cast(Path, args.db))
    store = ArenaStore(db_path)
    config = store.load_engine_config() or ArenaConfig()
    clock = lambda: int(time.time())
    runner = ArenaRunner(
        store,
        BinanceTickFeed(clock=clock),
        config,
        clock=clock,
    )
    try:
        if bool(args.reset):
            runner.reset()
            if bool(args.once):
                _print_run(context, {"reset": True, "reports": []})
                return int(ExitCode.OK)
            print(
                f"cpr arena: live season reset (db={db_path})",
                file=sys.stderr,
            )
        if bool(args.once):
            reports = runner.run_once()
            _print_run(
                context,
                {"reset": False, "reports": [asdict(report) for report in reports]},
            )
            return int(ExitCode.OK)
        print(f"cpr arena: engine started (db={db_path})", file=sys.stderr)
        runner.run_forever(cast(float, args.poll))
    except KeyboardInterrupt:
        print("cpr arena: stopped", file=sys.stderr)
    except Exception as exc:
        raise CliError(f"arena run 失败：{exc}", ExitCode.DATA) from exc
    finally:
        store.close()
    return int(ExitCode.OK)


def run_arena_worker(args: Any, context: CommandContext) -> int:
    """启动单个 AI Worker；支持 OpenAI 兼容接口与 scripted 演示策略。"""
    agent_id = str(args.agent)
    api_base = (
        str(args.api_base)
        if args.api_base
        else os.environ.get("ARENA_API_BASE", "http://127.0.0.1:8000")
    )
    db_path = Path(cast(Path, args.db))
    store: ArenaStore | None = ArenaStore(db_path) if db_path.exists() else None
    provider = str(args.provider)
    gateway = HttpToolGatewayClient(api_base=api_base)
    llm_client: OpenAICompatibleClient | None = None
    try:
        resolved: ResolvedLLM | None = None
        if provider == "auto":
            try:
                resolved = _resolve_worker_llm(store, agent_id, args)
            except ArenaError as exc:
                print(
                    f"cpr arena worker: {agent_id} 配置不可用（{exc.message}），回退 scripted",
                    file=sys.stderr,
                )
                resolved = None
            provider = (
                "openai"
                if resolved is not None and _api_key(resolved)
                else "scripted"
            )
        elif provider == "openai":
            try:
                resolved = _resolve_worker_llm(store, agent_id, args)
            except ArenaError as exc:
                raise CliError(exc.message, ExitCode.USAGE) from exc
        worker: ArenaAgentWorker | ScriptedTrader
        provider_label = provider
        if provider == "scripted":
            worker = ScriptedTrader(
                agent_id,
                gateway,
                cadence_ticks=_agent_cadence(store, agent_id),
            )
        elif provider == "openai":
            if resolved is None:
                raise CliError("缺少 LLM 配置", ExitCode.USAGE)
            api_key = _api_key(resolved)
            if not api_key:
                raise CliError(
                    f"缺少 LLM API Key：请设置环境变量 {resolved.provider.api_key_env}",
                    ExitCode.USAGE,
                )
            llm_client = OpenAICompatibleClient(
                model=resolved.model.model_name,
                base_url=resolved.provider.base_url,
                api_key=api_key,
                timeout=resolved.provider.timeout_seconds,
                temperature=resolved.temperature,
            )
            name, persona = _agent_identity(agent_id)
            worker = ArenaAgentWorker(
                agent_id,
                gateway,
                llm_client,
                max_steps=resolved.max_steps,
                system_prompt=resolved.system_prompt,
                agent_name=name,
                persona=persona,
                cadence_ticks=resolved.cadence_ticks,
            )
            provider_label = f"{resolved.provider.id}/{resolved.model.model_name}"
        else:
            raise CliError(f"未知 provider：{provider}", ExitCode.USAGE)
        if bool(args.once):
            result = worker.step(force=True)
            if context.json:
                print(
                    json.dumps(
                        {
                            "command": "arena.worker",
                            "ok": True,
                            "data": None if result is None else asdict(result),
                        },
                        ensure_ascii=False,
                    )
                )
            elif result is None:
                print("arena worker: no action")
            else:
                print(
                    f"arena worker {result.agent_id} tick={result.world_time} "
                    f"tools={','.join(result.executed_tools)} "
                    f"decision={result.decision_recorded}"
                )
            return int(ExitCode.OK)
        print(
            f"cpr arena worker: {agent_id} provider={provider_label} api={api_base}",
            file=sys.stderr,
        )
        worker.run_forever(cast(float, args.poll))
    except KeyboardInterrupt:
        print("cpr arena worker: stopped", file=sys.stderr)
    except CliError:
        raise
    except Exception as exc:
        raise CliError(f"arena worker 失败：{exc}", ExitCode.DATA) from exc
    finally:
        gateway.close()
        if llm_client is not None:
            llm_client.close()
        if store is not None:
            store.close()
    return int(ExitCode.OK)


def _resolve_worker_llm(
    store: ArenaStore | None, agent_id: str, args: Any
) -> ResolvedLLM:
    return resolve_agent_llm(
        store,
        agent_id,
        model_name_override=(
            str(args.model) if getattr(args, "model", None) else None
        ),
        base_url_override=(
            str(args.base_url) if getattr(args, "base_url", None) else None
        ),
        api_key_env_override=(
            str(args.api_key_env)
            if getattr(args, "api_key_env", None)
            else None
        ),
        max_steps_override=(
            int(args.max_steps)
            if getattr(args, "max_steps", None) is not None
            else None
        ),
    )


def _api_key(resolved: ResolvedLLM) -> str:
    return os.environ.get(resolved.provider.api_key_env, "").strip()


def _agent_cadence(store: ArenaStore | None, agent_id: str) -> int:
    if store is None:
        return 1
    config = store.get_agent_config(agent_id)
    return config.cadence_ticks if config is not None else 1


def _agent_identity(agent_id: str) -> tuple[str, str]:
    try:
        identity = identity_by_id(agent_id)
    except KeyError:
        return "", ""
    return identity.name, identity.persona


def _print_run(context: CommandContext, data: dict[str, object]) -> None:
    if context.json:
        print(
            json.dumps(
                {"command": "arena.run", "ok": True, "data": data},
                ensure_ascii=False,
            )
        )
        return
    reports = data.get("reports")
    count = len(cast(list[object], reports)) if isinstance(reports, list) else 0
    if bool(data.get("reset")):
        print("arena run: live season reset")
    else:
        print(f"arena run: ticks={count}")
