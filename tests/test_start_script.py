"""start.sh 参数矩阵：service/role/trader 解析与 dry-run 输出。"""

from __future__ import annotations

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "start.sh"


def _run(*args: str, dry_run: bool = True) -> subprocess.CompletedProcess[str]:
    argv = ["bash", str(SCRIPT)]
    if dry_run:
        argv.append("--dry-run")
    argv.extend(args)
    return subprocess.run(
        argv,
        cwd=SCRIPT.parent,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def test_local_default_runs_api_and_web_only() -> None:
    result = _run()
    assert result.returncode == 0, result.stderr
    assert "mode=local service=both role=local" in result.stdout
    assert "api=yes web=yes arena-web=yes trader=no jobs=no" in result.stdout
    assert "local: uvicorn vite vite-arena" in result.stdout


def test_docker_default_starts_only_api() -> None:
    result = _run("--docker")
    assert result.returncode == 0, result.stderr
    assert "mode=docker service=backend role=local" in result.stdout
    assert "api=yes web=no arena-web=no trader=no jobs=no" in result.stdout
    assert "docker compose up -d --build api" in result.stdout


def test_docker_web_adds_frontend() -> None:
    result = _run("--docker", "--service", "web")
    assert result.returncode == 0, result.stderr
    assert "api=yes web=yes arena-web=yes" in result.stdout
    assert "docker compose up -d --build api web web-arena" in result.stdout


def test_docker_server_adds_trader_and_jobs() -> None:
    result = _run("--docker", "--server")
    assert result.returncode == 0, result.stderr
    assert "role=server" in result.stdout
    assert "trader=yes jobs=yes" in result.stdout
    assert "docker compose up -d --build api trader jobs" in result.stdout


def test_docker_server_both_starts_everything() -> None:
    result = _run("--docker", "--server", "--service", "both")
    assert result.returncode == 0, result.stderr
    assert "api=yes web=yes arena-web=yes trader=yes jobs=yes" in result.stdout
    assert "docker compose up -d --build api web web-arena trader jobs" in result.stdout


def test_local_trader_flag_overrides_local_role() -> None:
    result = _run("--trader")
    assert result.returncode == 0, result.stderr
    assert "role=local" in result.stdout
    assert "trader=yes jobs=no" in result.stdout
    assert "local: uvicorn vite vite-arena cpr-trader" in result.stdout


def test_docker_assets_include_arena_frontend() -> None:
    root = SCRIPT.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "arena-web-build" in dockerfile
    assert "AS arena_web" in dockerfile
    assert "web-arena:" in compose
    assert "ARENA_FRONTEND_PORT" in compose


def test_docker_foreground_drops_detach_flag() -> None:
    result = _run("--docker", "--foreground")
    assert result.returncode == 0, result.stderr
    assert "foreground=yes" in result.stdout
    assert "docker compose up --build api" in result.stdout


def test_invalid_service_exits_two() -> None:
    result = _run("--service", "mobile")
    assert result.returncode == 2
    assert "无效 --service" in result.stderr


def test_invalid_role_exits_two() -> None:
    result = _run("--role", "worker")
    assert result.returncode == 2
    assert "无效 --role" in result.stderr


def test_missing_service_value_exits_two() -> None:
    result = _run("--service")
    assert result.returncode == 2
    assert "缺少 --service" in result.stderr
