"""Binance 衍生品数据可用性探测：只读、可注入 HTTP 客户端、不触网测试。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from chart_pattern_recognition.pipelines.data_probe import (
    ProbeResult,
    ProbeSpec,
    default_specs,
    probe,
    render_markdown,
    run_probes,
)

_HANDLER = Callable[[httpx.Request], httpx.Response]


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _spec(
    *,
    name: str = "funding_rate",
    category: str = "funding",
    url: str = "https://example.test/fapi/v1/fundingRate",
    params: dict[str, str | int] | None = None,
    time_key: str | None = "fundingTime",
    list_key: str | None = None,
    columns: tuple[str, ...] | None = None,
    requires_auth: bool = False,
    requires_signature: bool = False,
    note: str = "全历史",
) -> ProbeSpec:
    return ProbeSpec(
        name=name,
        category=category,
        url=url,
        params=params if params is not None else {"symbol": "BTCUSDT", "limit": 3},
        time_key=time_key,
        list_key=list_key,
        columns=columns,
        requires_auth=requires_auth,
        requires_signature=requires_signature,
        note=note,
    )


# ---------------------------------------------------------------------------
# 正常路径与字段
# ---------------------------------------------------------------------------


def test_probe_records_status_fields_and_time_range() -> None:
    payload = [
        {"symbol": "BTCUSDT", "fundingTime": 1_700_000_000_000, "fundingRate": "0.0001"},
        {"symbol": "BTCUSDT", "fundingTime": 1_700_028_800_000, "fundingRate": "0.0002"},
    ]
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=payload)

    result = probe(_spec(), _client(handler))

    assert result.status == "ok"
    assert result.http_status == 200
    assert result.n_records == 2
    assert result.first_time == 1_700_000_000_000
    assert result.last_time == 1_700_028_800_000
    assert result.fields == ("fundingRate", "fundingTime", "symbol")
    assert result.error is None
    assert len(calls) == 1
    assert calls[0].url.path == "/fapi/v1/fundingRate"
    assert calls[0].url.params["symbol"] == "BTCUSDT"


def test_probe_supports_dict_payload_with_list_key() -> None:
    spec = _spec(list_key="data", time_key="timestamp")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"timestamp": 1_700_000_000_000, "sumOpenInterest": "1"}]})

    result = probe(spec, _client(handler))

    assert result.status == "ok"
    assert result.n_records == 1
    assert result.first_time == 1_700_000_000_000


def test_probe_array_rows_are_normalized_with_columns() -> None:
    spec = _spec(
        name="premium_index_klines",
        category="basis",
        url="https://example.test/fapi/v1/premiumIndexKlines",
        params={"symbol": "BTCUSDT", "interval": "1h", "limit": 2},
        time_key="open_time",
        columns=("open_time", "open", "close"),
    )
    payload = [
        [1_700_000_000_000, "0.001", "0.002"],
        [1_700_003_600_000, "0.002", "0.003"],
    ]

    result = probe(spec, _client(lambda request: httpx.Response(200, json=payload)))

    assert result.status == "ok"
    assert result.n_records == 2
    assert result.first_time == 1_700_000_000_000
    assert result.last_time == 1_700_003_600_000
    assert result.fields == ("open_time", "open", "close")


def test_probe_array_row_too_short_is_error() -> None:
    spec = _spec(
        time_key="open_time",
        columns=("open_time", "open", "close"),
    )

    result = probe(
        spec,
        _client(lambda request: httpx.Response(200, json=[[1_700_000_000_000, "0.001"]])),
    )

    assert result.status == "error"
    assert result.error is not None and "长度" in result.error


def test_probe_array_row_must_be_array() -> None:
    spec = _spec(
        time_key="open_time",
        columns=("open_time", "open", "close"),
    )

    result = probe(
        spec,
        _client(lambda request: httpx.Response(200, json=[{"open_time": 1}])),
    )

    assert result.status == "error"
    assert result.error is not None and "数组" in result.error


def test_probe_empty_payload_is_empty_status() -> None:
    result = probe(_spec(), _client(lambda request: httpx.Response(200, json=[])))

    assert result.status == "empty"
    assert result.n_records == 0
    assert result.first_time is None
    assert result.last_time is None


def test_probe_missing_time_key_leaves_range_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"symbol": "BTCUSDT", "value": "1"}])

    result = probe(_spec(), _client(handler))

    assert result.status == "ok"
    assert result.first_time is None
    assert result.last_time is None


# ---------------------------------------------------------------------------
# 鉴权与错误
# ---------------------------------------------------------------------------


def test_auth_required_without_key_does_not_send_request() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=[])

    result = probe(_spec(requires_auth=True), _client(handler))

    assert result.status == "auth_required"
    assert result.http_status is None
    assert result.error is not None and "API key" in result.error
    assert calls == [], "没有 key 时不应发请求"


def test_auth_endpoint_with_key_but_401_is_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"code": -2014, "msg": "Invalid API-key format."})

    result = probe(_spec(requires_auth=True), _client(handler), api_key="bad-key")

    assert result.status == "error"
    assert result.http_status == 401
    assert result.error is not None and "Invalid API-key" in result.error


def test_signed_endpoint_is_skipped_even_with_key() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=[])

    result = probe(
        _spec(requires_auth=True, requires_signature=True),
        _client(handler),
        api_key="some-key",
    )

    assert result.status == "auth_required"
    assert result.error is not None and "签名" in result.error
    assert calls == [], "未实现签名时不应发请求"


def test_signature_requires_auth_flag() -> None:
    with pytest.raises(ValueError, match="requires_signature"):
        _spec(requires_signature=True)


def test_http_error_captures_binance_code_and_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})

    result = probe(_spec(), _client(handler))

    assert result.status == "error"
    assert result.http_status == 400
    assert result.error is not None
    assert "-1121" in result.error and "Invalid symbol" in result.error


def test_invalid_json_is_error() -> None:
    result = probe(_spec(), _client(lambda request: httpx.Response(200, text="not json")))

    assert result.status == "error"
    assert result.error is not None and "JSON" in result.error


def test_non_list_payload_is_error() -> None:
    result = probe(_spec(), _client(lambda request: httpx.Response(200, json={"code": 0})))

    assert result.status == "error"
    assert result.error is not None and "数组" in result.error


def test_network_error_is_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    result = probe(_spec(), _client(handler))

    assert result.status == "error"
    assert result.http_status is None
    assert result.error is not None and "网络" in result.error


# ---------------------------------------------------------------------------
# 批量运行与输出
# ---------------------------------------------------------------------------


def test_run_probes_sleeps_between_requests() -> None:
    specs = (
        _spec(name="a"),
        _spec(name="b"),
        _spec(name="c"),
    )
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"fundingTime": 1}])

    results = run_probes(
        specs,
        _client(handler),
        delay_s=0.5,
        sleep=sleeps.append,
    )

    assert [item.name for item in results] == ["a", "b", "c"]
    assert sleeps == [0.5, 0.5], "只在请求之间 sleep，不在最后一次之后"


def test_markdown_contains_rows_and_known_limits() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"fundingTime": 1_700_000_000_000, "fundingRate": "0.0001"}],
        )

    result = probe(_spec(), _client(handler))
    markdown = render_markdown(
        (result,),
        symbol="BTCUSDT",
        generated_at=datetime(2026, 11, 17, 7, 0, tzinfo=UTC),
    )

    assert "BTCUSDT" in markdown
    assert "funding_rate" in markdown
    assert "ok" in markdown
    assert "2026-11-17" in markdown
    assert "仅最近 30 天" in markdown
    assert "48 小时" in markdown
    assert "!forceOrder@arr" in markdown


# ---------------------------------------------------------------------------
# 默认端点清单
# ---------------------------------------------------------------------------


def test_default_specs_cover_core_endpoints() -> None:
    names = {spec.name for spec in default_specs("BTCUSDT")}

    assert {
        "funding_rate",
        "open_interest_hist",
        "basis",
        "premium_index_klines",
        "global_long_short",
        "taker_buy_sell",
        "agg_trades",
        "force_orders",
    } <= names


def test_default_specs_include_premium_index_klines() -> None:
    specs = {spec.name: spec for spec in default_specs("BTCUSDT")}
    spec = specs["premium_index_klines"]

    assert spec.url.endswith("/fapi/v1/premiumIndexKlines")
    assert spec.time_key == "open_time"
    assert spec.columns is not None and len(spec.columns) == 12
    assert spec.columns[0] == "open_time"


def test_default_specs_mark_force_orders_as_auth() -> None:
    specs = {spec.name: spec for spec in default_specs("BTCUSDT")}

    assert specs["force_orders"].requires_auth is True
    assert specs["force_orders"].requires_signature is True
    assert specs["force_orders"].time_key == "time"
    assert specs["open_interest_hist"].time_key == "timestamp"
    assert specs["agg_trades"].time_key == "T"


def test_probe_result_is_frozen_value_object() -> None:
    result = ProbeResult(
        name="x",
        category="c",
        url="https://example.test",
        params={},
        status="ok",
        http_status=200,
        n_records=1,
        first_time=None,
        last_time=None,
        fields=("a",),
        error=None,
        elapsed_ms=1,
        note="",
    )

    with pytest.raises(AttributeError):
        result.status = "error"  # type: ignore[misc]
