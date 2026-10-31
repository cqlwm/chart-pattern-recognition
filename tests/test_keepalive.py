"""连接保活测试：活跃窗口内定期 ping、空闲超时后停止、失败不影响业务。"""

from __future__ import annotations

import threading

import pytest

from chart_pattern_recognition.server.keepalive import ConnectionKeepalive


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_tick_pings_active_keys() -> None:
    clock = _Clock()
    pings: list[str] = []
    keepalive: ConnectionKeepalive[str] = ConnectionKeepalive(
        pings.append, clock=clock, idle_timeout=300.0
    )

    keepalive.touch("spot")
    clock.now = 10.0
    keepalive.tick()

    assert pings == ["spot"]


def test_tick_skips_keys_idle_beyond_timeout() -> None:
    clock = _Clock()
    pings: list[str] = []
    keepalive: ConnectionKeepalive[str] = ConnectionKeepalive(
        pings.append, clock=clock, idle_timeout=300.0
    )

    keepalive.touch("spot")
    clock.now = 299.9
    assert keepalive.tick() == ["spot"]

    pings.clear()
    clock.now = 300.0
    assert keepalive.tick() == [], "超过空闲窗口后必须停止 ping"
    assert pings == []

    clock.now = 400.0
    assert keepalive.tick() == [], "已过期的 key 不应被重新激活"
    assert pings == []


def test_touch_reactivates_after_idle_expiry() -> None:
    clock = _Clock()
    pings: list[str] = []
    keepalive: ConnectionKeepalive[str] = ConnectionKeepalive(
        pings.append, clock=clock, idle_timeout=300.0
    )

    keepalive.touch("spot")
    clock.now = 400.0
    keepalive.tick()
    assert pings == []

    keepalive.touch("spot")
    keepalive.tick()
    assert pings == ["spot"]


def test_ping_failure_does_not_break_keepalive() -> None:
    clock = _Clock()

    def boom(_: str) -> None:
        raise RuntimeError("网络抖动")

    keepalive: ConnectionKeepalive[str] = ConnectionKeepalive(
        boom, clock=clock, idle_timeout=300.0
    )
    keepalive.touch("spot")

    assert keepalive.tick() == ["spot"], "保活失败必须吞掉异常，不能影响请求主流程"


def test_start_is_idempotent_and_stop_terminates() -> None:
    pings = threading.Event()
    keepalive: ConnectionKeepalive[str] = ConnectionKeepalive(
        lambda _: pings.set(), interval=0.01, idle_timeout=300.0
    )

    keepalive.start()
    keepalive.start()
    assert keepalive.is_running

    keepalive.touch("spot")
    assert pings.wait(timeout=2.0), "启动后应按间隔 ping 活跃 key"

    keepalive.stop()
    assert not keepalive.is_running


def test_rejects_non_positive_parameters() -> None:
    with pytest.raises(ValueError, match="interval"):
        ConnectionKeepalive[str](lambda _: None, interval=0.0)
    with pytest.raises(ValueError, match="idle_timeout"):
        ConnectionKeepalive[str](lambda _: None, idle_timeout=0.0)
