"""start.sh 参数矩阵：--runtime / --services 解析、dry-run 输出与 compose 服务名对齐。"""

from __future__ import annotations

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "start.sh"

ALL_SERVICES = (
    "chart-backend",
    "chart-frontend",
    "arena-frontend",
    "trader",
    "jobs",
    "scan",
)
ALL_CSV = ",".join(ALL_SERVICES)
ALL_SPACED = " ".join(ALL_SERVICES)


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


def test_default_runs_local_all_services() -> None:
    result = _run()
    assert result.returncode == 0, result.stderr
    assert f"runtime=local services={ALL_CSV}" in result.stdout
    assert f"local: {ALL_SPACED}" in result.stdout


def test_services_all_equals_default() -> None:
    explicit = _run("--services", "all")
    default = _run()
    assert explicit.returncode == 0, explicit.stderr
    assert explicit.stdout == default.stdout


def test_docker_default_runs_all_services_detached() -> None:
    result = _run("--runtime", "docker")
    assert result.returncode == 0, result.stderr
    assert f"runtime=docker services={ALL_CSV}" in result.stdout
    assert f"docker compose up -d --build {ALL_SPACED}" in result.stdout


def test_docker_never_uses_foreground_up() -> None:
    result = _run("--runtime", "docker")
    assert result.returncode == 0, result.stderr
    assert "docker compose up --build" not in result.stdout
    assert "docker compose up -d --build" in result.stdout


def test_services_subset_is_normalized_ordered_and_deduped() -> None:
    result = _run("--services", " scan , chart-backend,scan ")
    assert result.returncode == 0, result.stderr
    assert "services=chart-backend,scan" in result.stdout
    assert "local: chart-backend scan" in result.stdout


def test_single_service_subset_runs_alone() -> None:
    result = _run("--services", "trader")
    assert result.returncode == 0, result.stderr
    assert "services=trader" in result.stdout
    assert "local: trader" in result.stdout


def test_runtime_docker_subset_passes_services_to_compose() -> None:
    result = _run("--runtime", "docker", "--services", "chart-backend,scan")
    assert result.returncode == 0, result.stderr
    assert "runtime=docker services=chart-backend,scan" in result.stdout
    assert "docker compose up -d --build chart-backend scan" in result.stdout


def test_equals_form_supported() -> None:
    result = _run("--runtime=docker", "--services=jobs")
    assert result.returncode == 0, result.stderr
    assert "runtime=docker services=jobs" in result.stdout
    assert "docker compose up -d --build jobs" in result.stdout


def test_invalid_service_exits_two() -> None:
    result = _run("--services", "mobile")
    assert result.returncode == 2
    assert "未知服务: mobile" in result.stderr


def test_invalid_runtime_exits_two() -> None:
    result = _run("--runtime", "k8s")
    assert result.returncode == 2
    assert "无效 --runtime" in result.stderr


def test_empty_services_exits_two() -> None:
    for raw in ("", ",", " , "):
        result = _run("--services", raw)
        assert result.returncode == 2, f"{raw!r}: {result.stdout}"
        assert "无效 --services" in result.stderr


def test_missing_option_values_exit_two() -> None:
    for flag in ("--runtime", "--services"):
        result = subprocess.run(
            ["bash", str(SCRIPT), "--dry-run", flag],
            cwd=SCRIPT.parent,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        assert result.returncode == 2
        assert f"缺少 {flag}" in result.stderr


def test_legacy_flags_are_rejected() -> None:
    for flag in ("--docker", "--server", "--local", "--trader", "--no-scan", "--foreground"):
        result = _run(flag)
        assert result.returncode == 2, f"{flag}: {result.stdout}"
        assert "未知参数" in result.stderr, f"{flag}: {result.stderr}"
    for flag in ("--role", "--service"):
        result = _run(flag, "web")
        assert result.returncode == 2, f"{flag}: {result.stdout}"
        assert "未知参数" in result.stderr, f"{flag}: {result.stderr}"


def test_help_exits_zero() -> None:
    result = _run("--help", dry_run=False)
    assert result.returncode == 0
    assert "--runtime" in result.stdout
    assert "--services" in result.stdout


def test_compose_services_match_script_services() -> None:
    compose = (SCRIPT.parent / "docker-compose.yml").read_text(encoding="utf-8")
    for name in ALL_SERVICES:
        assert f"\n  {name}:\n" in compose, f"docker-compose.yml 缺少服务 {name}"
    assert "\n  api:\n" not in compose
    assert "\n  web:\n" not in compose
    assert "\n  web-arena:\n" not in compose
    assert "chart-backend:" in compose and "condition: service_healthy" in compose


def test_docker_assets_include_arena_frontend() -> None:
    root = SCRIPT.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "arena-web-build" in dockerfile
    assert "AS arena_web" in dockerfile
    assert "arena-frontend:" in compose
    assert "ARENA_FRONTEND_PORT" in compose
