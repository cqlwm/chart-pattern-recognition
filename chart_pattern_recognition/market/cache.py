"""进程内 TTL 缓存（线程安全，带单飞语义）。

行情是高频、短时效的读请求：同一 key 在 TTL 内只应打一次上游；
并发的同 key 请求等待首个请求完成后复用其结果，避免 `/api/chart` 与
`/api/analysis` 并行时重复拉取。模块只依赖标准库，时钟可注入，便于测试。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _Entry[V]:
    value: V
    expires_at: float


class TtlCache[K: Hashable, V]:
    """TTL 过期 + 容量上限的键值缓存。

    - 命中条件：写入后 `ttl` 秒内（`clock` 可注入，默认 `time.monotonic`）。
    - 同 key 并发：首个调用者执行 `factory`，其余调用者等待并复用结果；
      `factory` 抛异常时不写缓存，等待者随后重新竞争执行。
    - 容量：超过 `max_entries` 时按写入顺序淘汰最早条目。
    """

    def __init__(
        self,
        ttl: float,
        *,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl <= 0:
            raise ValueError("ttl 必须大于 0")
        if max_entries <= 0:
            raise ValueError("max_entries 必须大于 0")
        self._ttl = ttl
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[K, _Entry[V]] = {}
        self._inflight: dict[K, threading.Event] = {}

    def get_or_create(self, key: K, factory: Callable[[], V]) -> V:
        """返回 key 对应的缓存值；缺失或过期时由唯一一个调用者执行 factory。"""
        while True:
            entry = self._fresh_entry(key)
            if entry is not None:
                return entry.value

            with self._lock:
                pending = self._inflight.get(key)
                if pending is None:
                    event = threading.Event()
                    self._inflight[key] = event
                    leader = True
                else:
                    event = pending
                    leader = False

            if leader:
                return self._produce(key, event, factory)
            event.wait()

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _fresh_entry(self, key: K) -> _Entry[V] | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= self._clock():
                del self._entries[key]
                return None
            return entry

    def _produce(self, key: K, event: threading.Event, factory: Callable[[], V]) -> V:
        try:
            value = factory()
        except BaseException:
            self._finish(key, event)
            raise

        with self._lock:
            self._store(key, value)
        self._finish(key, event)
        return value

    def _finish(self, key: K, event: threading.Event) -> None:
        with self._lock:
            self._inflight.pop(key, None)
        event.set()

    def _store(self, key: K, value: V) -> None:
        self._entries.pop(key, None)
        self._entries[key] = _Entry(value, self._clock() + self._ttl)
        while len(self._entries) > self._max_entries:
            del self._entries[next(iter(self._entries))]
