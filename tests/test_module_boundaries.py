"""模块边界约束：领域层不反向依赖 server，strategy 与 evaluation 不再循环依赖。"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "chart_pattern_recognition"


def _package_imports(package: str) -> Iterator[tuple[str, str]]:
    """遍历包内所有 Python 文件的内部 import 目标（相对导入解析为包路径）。"""
    root = _PACKAGE / package
    assert root.is_dir(), f"包不存在：{package}"
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(_PACKAGE)
        package_parts = list(relative.parts[:-1])
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    base = package_parts[
                        : len(package_parts) - (node.level - 1)
                    ]
                    if node.module:
                        targets = [
                            "chart_pattern_recognition."
                            + ".".join([*base, *node.module.split(".")])
                        ]
                    else:
                        targets = [
                            "chart_pattern_recognition."
                            + ".".join([*base, alias.name])
                            for alias in node.names
                        ]
                elif node.module:
                    targets = [node.module]
            for target in targets:
                if target == "chart_pattern_recognition" or target.startswith(
                    "chart_pattern_recognition."
                ):
                    rest = target.removeprefix("chart_pattern_recognition.")
                    yield relative.as_posix(), rest


def _assert_no_imports(
    package: str,
    forbidden: frozenset[str],
    *,
    reason: str,
) -> None:
    violations: list[str] = []
    for source, target in _package_imports(package):
        head = target.split(".")[0]
        if head in forbidden:
            violations.append(f"{source} -> {target}")
    assert not violations, f"{reason}：\n" + "\n".join(violations)


def test_market_package_is_lower_layer_only() -> None:
    assert (_PACKAGE / "market").is_dir(), "缺少 market 行情基础设施层"
    _assert_no_imports(
        "market",
        frozenset(
            {
                "server",
                "arena",
                "trading",
                "evaluation",
                "strategy",
                "research",
                "analysis",
            }
        ),
        reason="market 层只能依赖行情工具，不得依赖上层或 server",
    )


def test_domain_packages_do_not_import_server() -> None:
    domain_packages = (
        "arena",
        "trading",
        "evaluation",
        "research",
        "strategy",
        "analysis",
        "review",
        "replay",
        "derivatives",
        "social",
    )
    for package in domain_packages:
        _assert_no_imports(
            package,
            frozenset({"server"}),
            reason=f"{package} 不得反向依赖 server",
        )


def test_research_package_is_shared_lower_layer() -> None:
    assert (_PACKAGE / "research").is_dir(), "缺少 research 公共研究层"
    _assert_no_imports(
        "research",
        frozenset({"evaluation", "strategy", "server"}),
        reason="research 不得依赖 evaluation/strategy/server",
    )


def test_strategy_does_not_import_evaluation() -> None:
    _assert_no_imports(
        "strategy",
        frozenset({"evaluation"}),
        reason="strategy 不得反向依赖 evaluation（公共契约已下沉到 research）",
    )


def _subpackages() -> tuple[str, ...]:
    """包下的一级子包目录（排除 __pycache__）。"""
    return tuple(
        path.name
        for path in sorted(_PACKAGE.iterdir())
        if path.is_dir() and path.name != "__pycache__"
    )


def test_only_evaluation_may_import_evaluation() -> None:
    """除 evaluation 自身外，任何包都不得 import evaluation（产品域与研究脚本隔离）。"""
    packages = [name for name in _subpackages() if name != "evaluation"]
    for required in ("core", "pipelines", "research"):
        assert required in packages, f"缺少子包：{required}"
    violations = [
        f"{source} -> {target}"
        for package in packages
        for source, target in _package_imports(package)
        if target.split(".")[0] == "evaluation"
    ]
    assert not violations, "产品域不得依赖 evaluation：\n" + "\n".join(violations)


def test_core_package_depends_only_on_itself() -> None:
    """core 是底座：不得依赖任何业务域、管道、研究层或评估包。"""
    _assert_no_imports(
        "core",
        frozenset(
            {
                "analysis",
                "arena",
                "cli",
                "derivatives",
                "evaluation",
                "market",
                "pipelines",
                "replay",
                "research",
                "review",
                "server",
                "social",
                "strategy",
                "trading",
            }
        ),
        reason="core 底座只能依赖自身",
    )


def test_pipelines_does_not_import_upper_layers() -> None:
    """pipelines 数据管道不得依赖 server/strategy/cli/evaluation。"""
    _assert_no_imports(
        "pipelines",
        frozenset({"server", "strategy", "cli", "evaluation"}),
        reason="pipelines 不得依赖上层与评估包",
    )
