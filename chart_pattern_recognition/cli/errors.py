"""CLI 错误与退出码。

命令层只抛 `CliError`；`app.main` 统一捕获并写 stderr，避免在深层函数里打印。
"""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """进程退出码，与 `.memory/01-system-architecture.md` 的 CLI 约定一致。"""

    OK = 0
    ERROR = 1
    USAGE = 2
    DATA = 3
    WARMUP = 4


class CliError(Exception):
    """可预期的命令行错误：消息直接给用户，退出码按类别映射。"""

    def __init__(self, message: str, code: ExitCode = ExitCode.DATA) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
