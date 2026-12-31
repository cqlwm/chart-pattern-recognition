"""竞技场 HTTP 接口包：导出 router 与测试注入入口。"""

from .router import configure, reset, router

__all__ = ["configure", "reset", "router"]
