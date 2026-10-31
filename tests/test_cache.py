"""进程内 TTL 缓存测试。

假时钟 + 线程同步原语，不触网；并发用例不依赖真实耗时排名。
"""

from __future__ import annotations

import threading

import pytest

from chart_pattern_recognition.server.cache import TtlCache


class _Clock:
    """可手动推进的单调时钟。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


# ---------------------------------------------------------------------------
# TtlCache
# ---------------------------------------------------------------------------


def test_get_or_create_returns_cached_value_within_ttl() -> None:
    clock = _Clock()
    cache: TtlCache[str, int] = TtlCache(ttl=10.0, clock=clock)
    calls: list[str] = []

    def factory() -> int:
        calls.append("hit")
        return 42

    assert cache.get_or_create("BTCUSDT", factory) == 42
    clock.now = 9.9
    assert cache.get_or_create("BTCUSDT", factory) == 42
    assert calls == ["hit"], "TTL 内必须复用缓存值"


def test_get_or_create_refetches_after_ttl() -> None:
    clock = _Clock()
    cache: TtlCache[str, int] = TtlCache(ttl=10.0, clock=clock)
    calls: list[str] = []

    def factory() -> int:
        calls.append("hit")
        return len(calls)

    assert cache.get_or_create("BTCUSDT", factory) == 1
    clock.now = 10.0
    assert cache.get_or_create("BTCUSDT", factory) == 2, "TTL 到期后必须重新拉取"
    assert calls == ["hit", "hit"]


def test_get_or_create_keeps_keys_isolated() -> None:
    cache: TtlCache[str, int] = TtlCache(ttl=10.0)

    assert cache.get_or_create("a", lambda: 1) == 1
    assert cache.get_or_create("b", lambda: 2) == 2
    assert len(cache) == 2


def test_failed_factory_is_not_cached() -> None:
    cache: TtlCache[str, int] = TtlCache(ttl=10.0)
    calls: list[str] = []

    def boom() -> int:
        calls.append("boom")
        raise RuntimeError("上游不可用")

    with pytest.raises(RuntimeError, match="上游不可用"):
        cache.get_or_create("BTCUSDT", boom)

    assert cache.get_or_create("BTCUSDT", lambda: 7) == 7, "失败结果不得写入缓存"
    assert len(calls) == 1
    assert len(cache) == 1


def test_oldest_entry_evicted_beyond_capacity() -> None:
    cache: TtlCache[str, int] = TtlCache(ttl=60.0, max_entries=2)

    for key in ("a", "b", "c"):
        cache.get_or_create(key, lambda: 0)

    assert len(cache) == 2, "容量上限必须生效"
    calls: list[str] = []

    def refetch_a() -> int:
        calls.append("a")
        return 9

    assert cache.get_or_create("a", refetch_a) == 9, "最早写入的条目应被淘汰"
    assert calls == ["a"]


def test_concurrent_calls_for_same_key_run_factory_once() -> None:
    cache: TtlCache[str, int] = TtlCache(ttl=60.0)
    barrier = threading.Barrier(8)
    calls: list[int] = []
    calls_lock = threading.Lock()

    def factory() -> int:
        with calls_lock:
            calls.append(1)
        return 42

    results: list[int] = []
    results_lock = threading.Lock()

    def worker() -> None:
        barrier.wait(timeout=5)
        value = cache.get_or_create("BTCUSDT", factory)
        with results_lock:
            results.append(value)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(calls) == 1, "并发同 key 只允许打一次上游"
    assert results == [42] * 8


def test_different_keys_do_not_block_each_other() -> None:
    cache: TtlCache[str, str] = TtlCache(ttl=60.0)
    slow_started = threading.Event()
    release_slow = threading.Event()

    def slow_factory() -> str:
        slow_started.set()
        release_slow.wait(timeout=5)
        return "slow"

    slow_thread = threading.Thread(
        target=lambda: cache.get_or_create("slow", slow_factory)
    )
    slow_thread.start()
    assert slow_started.wait(timeout=5), "慢请求应已进入 factory"

    assert cache.get_or_create("fast", lambda: "fast") == "fast", (
        "不同 key 不应被慢请求阻塞"
    )
    release_slow.set()
    slow_thread.join(timeout=5)
    assert not slow_thread.is_alive()


def test_rejects_non_positive_ttl_or_capacity() -> None:
    with pytest.raises(ValueError, match="ttl"):
        TtlCache[str, int](ttl=0.0)
    with pytest.raises(ValueError, match="max_entries"):
        TtlCache[str, int](ttl=1.0, max_entries=0)


