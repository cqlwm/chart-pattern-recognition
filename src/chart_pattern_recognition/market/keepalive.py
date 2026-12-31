"""连接保活：活跃期内定期 ping 上游，避免 keep-alive 被服务端回收。

Binance 前置的 nginx 空闲约 5 秒即断开连接，而行情内存缓存的 TTL 是 10 秒；
不保活时几乎每次缓存过期都要重做 DNS + TCP + TLS。保活只覆盖"最近有请求"的窗口：
超过 `idle_timeout` 无请求就停止 ping，连接自然回收，下一次请求会重新登记。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable


class ConnectionKeepalive[K: Hashable]:
    """按 key 记录最近使用时间，活跃期内每个 `interval` 秒 ping 一次。

    `ping` 失败只吞掉异常：保活是尽力而为，不能影响业务请求。
    """

    def __init__(
        self,
        ping: Callable[[K], None],
        *,
        interval: float = 4.0,
        idle_timeout: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if interval <= 0:
            raise ValueError(f"interval 必须大于 0，实际 {interval}")
        if idle_timeout <= 0:
            raise ValueError(f"idle_timeout 必须大于 0，实际 {idle_timeout}")
        self._ping = ping
        self._interval = interval
        self._idle_timeout = idle_timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._last_used: dict[K, float] = {}
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def touch(self, key: K) -> None:
        """登记一次真实请求；保活线程未启动时也要记录，启动后立即生效。"""
        with self._lock:
            self._last_used[key] = self._clock()

    def tick(self) -> list[K]:
        """对活跃 key 各 ping 一次，并淘汰超过空闲窗口的 key。"""
        now = self._clock()
        with self._lock:
            self._last_used = {
                key: used
                for key, used in self._last_used.items()
                if now - used < self._idle_timeout
            }
            keys = list(self._last_used)

        for key in keys:
            self._ping_once(key)
        return keys

    def _ping_once(self, key: K) -> None:
        try:
            self._ping(key)
        except Exception:  # noqa: BLE001 - 保活是尽力而为，失败不得影响业务请求
            return

    def start(self) -> None:
        """启动后台线程；可重复调用。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            stop = threading.Event()
            thread = threading.Thread(
                target=self._run,
                args=(stop,),
                name="binance-keepalive",
                daemon=True,
            )
            self._stop = stop
            self._thread = thread
        thread.start()

    def stop(self) -> None:
        """停止后台线程并等待其退出（可重复调用）。"""
        with self._lock:
            stop, thread = self._stop, self._thread
            self._stop = None
            self._thread = None
        if stop is not None:
            stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _run(self, stop: threading.Event) -> None:
        while not stop.wait(self._interval):
            self.tick()
