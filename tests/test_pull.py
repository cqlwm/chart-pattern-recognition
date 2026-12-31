"""服务器 → 本地拉取：分页、合并、水位与错误边界。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import httpx
import pandas as pd
import pytest

from chart_pattern_recognition.derivatives.contracts import Metric
from chart_pattern_recognition.derivatives.store import DerivativeStore
from chart_pattern_recognition.evaluation.perp_bos_forward import (
    Record,
    load_ledger,
    write_ledger,
)
from chart_pattern_recognition.pipelines.pull import (
    PullError,
    Watermarks,
    pull_derivatives,
    pull_forward,
    resolve_server,
)

Handler = Callable[[httpx.Request], httpx.Response]
T0 = 1_760_000_000


def _client(handler: Handler) -> httpx.Client:
    return httpx.Client(
        base_url="http://server",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-token"},
    )


def _derivative_row(time: int, value: float) -> dict[str, object]:
    return {
        "time": time,
        "open_interest": value,
        "open_interest_value": value * 1_000.0,
    }


def _record(key: str, symbol: str, signal_time: int, *, status: str = "open") -> Record:
    return Record(
        key=key,
        symbol=symbol,
        signal_time=signal_time,
        direction=1,
        entry=100.0,
        atr=2.0,
        stop=98.0,
        target=104.0,
        status=status,
        exit_time=signal_time + 3600 if status != "open" else None,
        exit_price=104.0 if status != "open" else None,
        bars=1 if status != "open" else None,
        gross_r=2.0 if status != "open" else None,
        net_r=1.9 if status != "open" else None,
    )


def test_resolve_server_requires_url_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CPR_SERVER_URL", raising=False)
    monkeypatch.delenv("CPR_QUERY_TOKEN", raising=False)
    with pytest.raises(PullError, match="CPR_SERVER_URL"):
        resolve_server(server=None, token=None)
    with pytest.raises(PullError, match="CPR_QUERY_TOKEN"):
        resolve_server(server="http://server", token=None)


def test_resolve_server_strips_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CPR_SERVER_URL", raising=False)
    monkeypatch.delenv("CPR_QUERY_TOKEN", raising=False)
    base, token = resolve_server(server="http://server/", token="secret")
    assert base == "http://server"
    assert token == "secret"


def test_derivatives_follows_cursor_and_writes_watermark(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path / "derivatives")
    watermark_path = tmp_path / "watermarks.json"
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        cursor = request.url.params.get("cursor")
        if cursor is None:
            return httpx.Response(
                200,
                json={
                    "rows": [_derivative_row(T0, 100.0), _derivative_row(T0 + 3600, 101.0)],
                    "next_cursor": str(T0 + 3600),
                },
            )
        assert cursor == str(T0 + 3600)
        return httpx.Response(
            200,
            json={"rows": [_derivative_row(T0 + 7200, 102.0)], "next_cursor": None},
        )

    with _client(handler) as client:
        rows = pull_derivatives(
            client,
            store=store,
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
            watermarks=Watermarks.load(watermark_path),
        )

    assert rows == 3
    frame = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert frame["time"].tolist() == [T0, T0 + 3600, T0 + 7200]
    assert len(requests) == 2
    assert requests[0].url.params["symbol"] == "BTCUSDT"
    saved = Watermarks.load(watermark_path)
    assert saved.get("derivatives.open_interest.BTCUSDT.1h") == T0 + 7200


def test_derivatives_uses_watermark_as_default_start(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path / "derivatives")
    watermarks = Watermarks.load(tmp_path / "watermarks.json")
    watermarks.set("derivatives.open_interest.BTCUSDT.1h", T0 + 3600)
    starts: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        starts.append(request.url.params.get("start"))
        return httpx.Response(200, json={"rows": [], "next_cursor": None})

    with _client(handler) as client:
        rows = pull_derivatives(
            client,
            store=store,
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
            watermarks=watermarks,
        )

    assert rows == 0
    assert starts == [str(T0 + 3600)]


def test_derivatives_repeat_pull_is_idempotent(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path / "derivatives")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"rows": [_derivative_row(T0, 100.0)], "next_cursor": None},
        )

    with _client(handler) as client:
        pull_derivatives(
            client,
            store=store,
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
        )
        pull_derivatives(
            client,
            store=store,
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
        )

    frame = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert frame["time"].tolist() == [T0]


def test_partial_pull_keeps_local_history(tmp_path: Path) -> None:
    """水位续拉只返回最新几行时，不能把本地已有历史覆盖掉。"""
    store = DerivativeStore(tmp_path / "derivatives")
    store.write(
        Metric.OPEN_INTEREST,
        "BTCUSDT",
        "1h",
        pd.DataFrame(
            {
                "time": [T0, T0 + 3600, T0 + 7200],
                "open_interest": [100.0, 101.0, 102.0],
                "open_interest_value": [1e6, 1.01e6, 1.02e6],
            }
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"rows": [_derivative_row(T0 + 7200, 102.5)], "next_cursor": None},
        )

    with _client(handler) as client:
        pull_derivatives(
            client,
            store=store,
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
        )

    frame = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert frame["time"].tolist() == [T0, T0 + 3600, T0 + 7200]
    assert frame["open_interest"].tolist() == [100.0, 101.0, 102.5], "同 time 远端优先"


def test_forward_merges_remote_and_keeps_local_records(tmp_path: Path) -> None:
    ledger_path = tmp_path / "forward.jsonl"
    local_a = _record("BTCUSDT:1760000000:1", "BTCUSDT", T0)
    local_c = _record("SOLUSDT:1760007200:1", "SOLUSDT", T0 + 7200)
    write_ledger({local_a.key: local_a, local_c.key: local_c}, ledger_path)
    remote_a = _record("BTCUSDT:1760000000:1", "BTCUSDT", T0, status="target")
    remote_b = _record("ETHUSDT:1760003600:1", "ETHUSDT", T0 + 3600)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "rows": [asdict(remote_a), asdict(remote_b)],
                "next_cursor": None,
            },
        )

    with _client(handler) as client:
        rows = pull_forward(client, ledger_path=ledger_path)

    assert rows == 2
    merged = load_ledger(ledger_path)
    assert set(merged) == {local_a.key, local_c.key, remote_b.key}
    assert merged[local_a.key].status == "target", "远端更新应覆盖本地旧状态"
    assert merged[local_c.key].symbol == "SOLUSDT", "只在本地的记录不能丢"


def test_http_error_raises_pull_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="bad token")

    with _client(handler) as client, pytest.raises(PullError, match="401"):
        pull_forward(client, ledger_path=tmp_path / "forward.jsonl")


def test_invalid_rows_raise_pull_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"rows": "not-a-list", "next_cursor": None})

    with _client(handler) as client, pytest.raises(PullError, match="rows"):
        pull_forward(client, ledger_path=tmp_path / "forward.jsonl")


def test_page_limit_out_of_range_is_rejected(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("不应发起请求")

    with _client(handler) as client, pytest.raises(PullError, match="page_limit"):
        pull_derivatives(
            client,
            store=DerivativeStore(tmp_path / "derivatives"),
            symbols=["BTCUSDT"],
            metrics=[Metric.OPEN_INTEREST],
            page_limit=0,
        )
