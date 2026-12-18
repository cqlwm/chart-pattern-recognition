"""`cpr arena` 子命令参数解析测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.cli.app import build_parser


def test_parser_arena_run() -> None:
    args = build_parser().parse_args(
        ["arena", "run", "--once", "--reset", "--db", "x.db", "--poll", "1.5"]
    )
    assert args.handler is not None
    assert args.arena_command == "run"
    assert args.db == Path("x.db")
    assert args.poll == pytest.approx(1.5)
    assert args.once is True
    assert args.reset is True


def test_parser_arena_worker() -> None:
    args = build_parser().parse_args(
        [
            "arena",
            "worker",
            "--agent",
            "agent_01",
            "--provider",
            "scripted",
            "--once",
            "--api-base",
            "http://127.0.0.1:8000",
            "--max-steps",
            "3",
        ]
    )
    assert args.handler is not None
    assert args.arena_command == "worker"
    assert args.agent == "agent_01"
    assert args.provider == "scripted"
    assert args.once is True
    assert args.api_base == "http://127.0.0.1:8000"
    assert args.max_steps == 3
    assert args.poll == pytest.approx(2.0)
