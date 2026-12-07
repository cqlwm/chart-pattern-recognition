"""L0.2 衍生品采集：端点规格、纯解析与分页；全部使用 MockTransport，不触网。"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pandas as pd
import pytest

from chart_pattern_recognition.derivatives.client import (
    DerivativeError,
    fetch_metric_page,
    fetch_metric_range,
    parse_metric_page,
)
from chart_pattern_recognition.derivatives.contracts import (
    METRIC_SPECS,
    Metric,
    MetricSpec,
)

_HANDLER = Callable[[httpx.Request], httpx.Response]
_T0_MS = 1_700_000_000_000
_HOUR_MS = 3_600_000


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _oi_payload(times: list[int], *, value: float = 100.5) -> list[dict[str, object]]:
    return [
        {
            "symbol": "BTCUSDT",
            "sumOpenInterest": str(value + index),
            "sumOpenInterestValue": str((value + index) * 10_000),
            "timestamp": time,
        }
        for index, time in enumerate(times)
    ]


def _oi_spec() -> MetricSpec:
    return METRIC_SPECS[Metric.OPEN_INTEREST]


def _paged_handler(
    times_ms: list[int], *, latest: bool, limit: int = 500
) -> tuple[_HANDLER, list[httpx.Request]]:
    """模拟 Binance 的两种分页方向：返回范围内最早或最近的 limit 条。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        start = int(request.url.params["startTime"])
        end = int(request.url.params["endTime"])
        in_range = [time for time in times_ms if start <= time <= end]
        selected = in_range[-limit:] if latest else in_range[:limit]
        payload = [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": str(index),
                "sumOpenInterestValue": "1",
                "timestamp": time,
            }
            for index, time in enumerate(selected)
        ]
        return httpx.Response(200, json=payload)

    return handler, calls


# ---------------------------------------------------------------------------
# 纯解析
# ---------------------------------------------------------------------------


def test_parse_open_interest_maps_fields_and_converts_time_to_seconds() -> None:
    payload = _oi_payload([_T0_MS, _T0_MS + _HOUR_MS])

    frame = parse_metric_page(_oi_spec(), payload)

    assert list(frame.columns) == ["time", "open_interest", "open_interest_value"]
    assert frame["time"].tolist() == [_T0_MS // 1000, (_T0_MS + _HOUR_MS) // 1000]
    assert frame["open_interest"].tolist() == [100.5, 101.5]
    assert frame["open_interest_value"].tolist() == [1_005_000.0, 1_015_000.0]


def test_parse_basis_maps_all_numeric_fields() -> None:
    payload = [
        {
            "pair": "BTCUSDT",
            "contractType": "PERPETUAL",
            "futuresPrice": "35000.1",
            "indexPrice": "34990.2",
            "basis": "9.9",
            "basisRate": "0.000283",
            "annualizedBasisRate": "",
            "timestamp": _T0_MS,
        }
    ]

    frame = parse_metric_page(METRIC_SPECS[Metric.BASIS], payload)

    assert list(frame.columns) == [
        "time",
        "futures_price",
        "index_price",
        "basis",
        "basis_rate",
    ]
    assert frame.iloc[0]["futures_price"] == 35000.1
    assert frame.iloc[0]["basis_rate"] == pytest.approx(0.000283)


def test_parse_treats_empty_numeric_as_missing() -> None:
    payload = [
        {
            "symbol": "BTCUSDT",
            "sumOpenInterest": "",
            "sumOpenInterestValue": "2",
            "timestamp": _T0_MS,
        }
    ]

    frame = parse_metric_page(_oi_spec(), payload)

    assert len(frame) == 1
    assert pd.isna(frame.iloc[0]["open_interest"])


def test_parse_empty_payload_returns_typed_empty_frame() -> None:
    frame = parse_metric_page(_oi_spec(), [])

    assert frame.empty
    assert list(frame.columns) == ["time", "open_interest", "open_interest_value"]
    assert frame["time"].dtype == "int64"
    assert frame["open_interest"].dtype == "float64"


def test_parse_rejects_payload_that_is_not_a_list() -> None:
    with pytest.raises(DerivativeError, match="数组"):
        parse_metric_page(_oi_spec(), {"symbol": "BTCUSDT"})


def test_parse_rejects_missing_time_field() -> None:
    payload = [{"symbol": "BTCUSDT", "sumOpenInterest": "1", "sumOpenInterestValue": "2"}]

    with pytest.raises(DerivativeError, match="timestamp"):
        parse_metric_page(_oi_spec(), payload)


def test_parse_rejects_non_numeric_value() -> None:
    payload = [
        {
            "symbol": "BTCUSDT",
            "sumOpenInterest": "not-a-number",
            "sumOpenInterestValue": "2",
            "timestamp": _T0_MS,
        }
    ]

    with pytest.raises(DerivativeError, match="sumOpenInterest"):
        parse_metric_page(_oi_spec(), payload)


def test_parse_deduplicates_same_timestamp_keeping_last() -> None:
    payload = _oi_payload([_T0_MS, _T0_MS], value=10.0)

    frame = parse_metric_page(_oi_spec(), payload)

    assert len(frame) == 1
    assert frame.iloc[0]["open_interest"] == 11.0


# ---------------------------------------------------------------------------
# 单页请求
# ---------------------------------------------------------------------------


def test_fetch_metric_page_sends_basis_params() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "pair": "BTCUSDT",
                    "contractType": "PERPETUAL",
                    "futuresPrice": "1",
                    "indexPrice": "1",
                    "basis": "0",
                    "basisRate": "0",
                    "annualizedBasisRate": "0",
                    "timestamp": _T0_MS,
                }
            ],
        )

    frame = fetch_metric_page(
        METRIC_SPECS[Metric.BASIS],
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + _HOUR_MS,
    )

    assert len(frame) == 1
    assert len(requests) == 1
    params = requests[0].url.params
    assert requests[0].url.path == "/futures/data/basis"
    assert params["pair"] == "BTCUSDT"
    assert params["contractType"] == "PERPETUAL"
    assert params["period"] == "1h"
    assert params["limit"] == "500"
    assert params["startTime"] == str(_T0_MS)
    assert params["endTime"] == str(_T0_MS + _HOUR_MS)


def test_fetch_metric_page_wraps_http_error_with_code_and_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})

    with pytest.raises(DerivativeError, match="-1121"):
        fetch_metric_page(
            _oi_spec(),
            "NOPEUSDT",
            "1h",
            client=_client(handler),
            start_ms=_T0_MS,
            end_ms=_T0_MS + _HOUR_MS,
        )


def test_fetch_metric_page_wraps_non_json_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>oops</html>")

    with pytest.raises(DerivativeError, match="JSON"):
        fetch_metric_page(
            _oi_spec(),
            "BTCUSDT",
            "1h",
            client=_client(handler),
            start_ms=_T0_MS,
            end_ms=_T0_MS + _HOUR_MS,
        )


def test_fetch_metric_page_wraps_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(DerivativeError, match="网络"):
        fetch_metric_page(
            _oi_spec(),
            "BTCUSDT",
            "1h",
            client=_client(handler),
            start_ms=_T0_MS,
            end_ms=_T0_MS + _HOUR_MS,
        )


# ---------------------------------------------------------------------------
# 区间分页
# ---------------------------------------------------------------------------


def test_fetch_metric_range_collects_all_rows_when_endpoint_returns_earliest() -> None:
    times = [_T0_MS + index * _HOUR_MS for index in range(4)]
    handler, calls = _paged_handler(times, latest=False)

    frame = fetch_metric_range(
        _oi_spec(),
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + 3 * _HOUR_MS,
        limit=2,
    )

    assert frame["time"].tolist() == [time // 1000 for time in times]
    assert len(calls) >= 2


def test_fetch_metric_range_collects_all_rows_when_endpoint_returns_latest() -> None:
    times = [_T0_MS + index * _HOUR_MS for index in range(4)]
    handler, calls = _paged_handler(times, latest=True)

    frame = fetch_metric_range(
        _oi_spec(),
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + 3 * _HOUR_MS,
        limit=2,
    )

    assert frame["time"].tolist() == [time // 1000 for time in times]
    assert len(calls) >= 2


def test_fetch_metric_range_stops_when_page_makes_no_progress() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(int(request.url.params["startTime"]))
        return httpx.Response(200, json=_oi_payload([_T0_MS]))

    frame = fetch_metric_range(
        _oi_spec(),
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + 10 * _HOUR_MS,
    )

    assert len(frame) == 1
    assert len(calls) <= 3


def test_fetch_metric_range_returns_empty_on_empty_first_page() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=[])

    frame = fetch_metric_range(
        _oi_spec(),
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + 10 * _HOUR_MS,
    )

    assert calls == [1, 1]
    assert frame.empty
    assert list(frame.columns) == ["time", "open_interest", "open_interest_value"]


def test_fetch_metric_range_merges_overlapping_pages() -> None:
    times = [_T0_MS + index * _HOUR_MS for index in range(3)]
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        offset = float(call_count * 10)
        payload = [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": str(offset + index),
                "sumOpenInterestValue": "1",
                "timestamp": time,
            }
            for index, time in enumerate(times)
        ]
        return httpx.Response(200, json=payload)

    frame = fetch_metric_range(
        _oi_spec(),
        "BTCUSDT",
        "1h",
        client=_client(handler),
        start_ms=_T0_MS,
        end_ms=_T0_MS + 2 * _HOUR_MS,
    )

    assert len(frame) == 3
    values = dict(zip(frame["time"].tolist(), frame["open_interest"].tolist(), strict=True))
    assert values[(_T0_MS + _HOUR_MS) // 1000] == 21.0


def test_metric_specs_cover_every_metric_once() -> None:
    assert set(METRIC_SPECS) == set(Metric)
    for metric, spec in METRIC_SPECS.items():
        assert spec.metric is metric
        assert spec.time_field == "timestamp"
        assert spec.fields


def test_parse_rejects_non_mapping_row() -> None:
    with pytest.raises(DerivativeError, match="对象"):
        parse_metric_page(_oi_spec(), [1, 2, 3])


def test_parse_frame_has_float_columns() -> None:
    frame = parse_metric_page(_oi_spec(), _oi_payload([_T0_MS]))

    assert frame["open_interest"].dtype == pd.api.types.pandas_dtype("float64")
