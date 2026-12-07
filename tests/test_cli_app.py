from __future__ import annotations

import json
from pathlib import Path

import pytest

from chart_pattern_recognition.cli.app import build_parser, main
from chart_pattern_recognition.cli.errors import ExitCode


def test_parser_sets_handler_and_global_options_after_subcommand() -> None:
    args = build_parser().parse_args(
        ["analyze", "ETHUSDT", "5m", "--last", "10", "--json", "--offline"]
    )
    assert args.handler is not None
    assert args.json is True
    assert args.offline is True
    assert args.last == 10


def test_parser_trader_run() -> None:
    args = build_parser().parse_args(
        ["trader", "run", "--db", "trading.db", "--poll", "1.5"]
    )
    assert args.handler is not None
    assert args.db == Path("trading.db")
    assert args.poll == pytest.approx(1.5)


def test_parser_jobs_run_once() -> None:
    args = build_parser().parse_args(["jobs", "run", "--once"])
    assert args.handler is not None
    assert args.once is True
    assert args.jobs_command == "run"


def test_parser_pull_derivatives() -> None:
    args = build_parser().parse_args(
        [
            "pull",
            "derivatives",
            "--server",
            "http://server:8000",
            "--token",
            "secret",
            "--symbol",
            "BTCUSDT",
            "--metric",
            "open_interest",
            "--since",
            "2026-11-01",
        ]
    )
    assert args.handler is not None
    assert args.pull_command == "derivatives"
    assert args.symbol == ["BTCUSDT"]
    assert args.metric == ["open_interest"]


def test_parser_accepts_global_options_before_subcommand() -> None:
    args = build_parser().parse_args(["--json", "--offline", "data", "status"])
    assert args.json is True
    assert args.offline is True


def test_parser_engine_and_color_options() -> None:
    args = build_parser().parse_args(
        [
            "chart",
            "ETHUSDT",
            "5m",
            "--last",
            "10",
            "--engine",
            "plotext",
            "--color",
            "never",
        ]
    )
    assert args.engine == "plotext"
    assert args.color == "never"


def test_data_status_json_empty_cache(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        [
            "data",
            "status",
            "--cache-dir",
            str(tmp_path),
            "--json",
        ]
    )
    captured = capsys.readouterr()
    assert code == int(ExitCode.OK)
    payload = json.loads(captured.out)
    assert payload["command"] == "data.status"
    assert payload["ok"] is True
    assert payload["data"]["entries"] == []


def test_analyze_missing_cache_returns_data_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        [
            "analyze",
            "ETHUSDT",
            "5m",
            "--offline",
            "--cache-dir",
            str(tmp_path),
            "--last",
            "10",
        ]
    )
    captured = capsys.readouterr()
    assert code == int(ExitCode.DATA)
    assert "缓存中没有" in captured.err


def test_data_show_missing_cache_reports_data_error_not_crash(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`data show` 没有 --at 参数，不应因 _resolve_range 访问 args.at 而崩溃。"""
    code = main(
        [
            "data",
            "show",
            "ETHUSDT",
            "5m",
            "--offline",
            "--cache-dir",
            str(tmp_path),
            "--last",
            "10",
        ]
    )
    captured = capsys.readouterr()
    assert code == int(ExitCode.DATA)
    assert "缓存中没有" in captured.err
