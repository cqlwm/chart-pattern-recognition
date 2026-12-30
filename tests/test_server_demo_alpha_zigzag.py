"""只读示例接口：把导出的 alpha_zigzag.json 映射为图表载荷。

导出文件由量化侧脚本产出，本接口只做字段改名与校验，不重新计算任何指标；
测试用最小临时 JSON，不触网、不依赖真实导出文件。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.server import demo_alpha_zigzag
from chart_pattern_recognition.server.app import app

_ENDPOINT = "/api/demo/alpha-zigzag"
_GENERATED_AT = 1_798_623_523
_FIRST_OPEN = 1_798_473_300
_STEP = 300


def _bar(index: int, base: float, alpha: float | None) -> dict[str, Any]:
    return {
        "index": index,
        "time": _FIRST_OPEN + index * _STEP,
        "time_utc": "2026-12-28T15:55:00+00:00",
        "open": base,
        "high": base + 1.5,
        "low": base - 1.5,
        "close": base + 0.5,
        "volume": 100.0 + index,
        "alpha_value": alpha,
        "trend": 0,
        "is_breakout": False,
        "atr": None if alpha is None else 3.0,
    }


def _export() -> dict[str, Any]:
    """三根 K 线、两个折点、一个双底；额外字段用于验证 csv 之外字段被忽略。"""
    return {
        "meta": {
            "schema_version": "1.0",
            "generated_at": _GENERATED_AT,
            "generated_at_utc": "2026-12-30T09:38:43+00:00",
            "pipeline": "loader -> zigzag -> atr -> patterns",
        },
        "symbol": "ETHUSDT",
        "market": "spot",
        "interval": "5m",
        "params": {
            "last_bars": 3,
            "alpha_atr_multiple": 1.0,
            "alpha_period": 8,
            "atr_period": 8,
            "settled_index": 2,
            "pattern_spec": {
                "min_leg_bars": 2,
                "min_leg_atr": 0.3,
                "max_span_bars": 300,
                "max_breakout_bars": 60,
                "min_score": 0.45,
            },
        },
        "data_source": {"kind": "cache", "kline_endpoint": "unused"},
        "range": {
            "start_time": _FIRST_OPEN,
            "start_time_utc": "2026-12-28T15:55:00+00:00",
            "end_time": _FIRST_OPEN + 2 * _STEP,
            "end_time_utc": "2026-12-28T16:05:00+00:00",
            "bars": 3,
            "span_hours": 0.16,
        },
        "latest": {"index": 2, "time": _FIRST_OPEN + 2 * _STEP, "close": 1534.5},
        "counts": {
            "bars": 3,
            "pivots": 2,
            "pivots_confirmed": 1,
            "patterns": 1,
            "patterns_confirmed": 1,
            "patterns_forming": 0,
        },
        "bars": [
            _bar(0, 1542.0, None),
            _bar(1, 1536.0, 1537.5),
            _bar(2, 1534.0, 1535.25),
        ],
        "pivots": [
            {
                "index": 0,
                "time": _FIRST_OPEN,
                "time_utc": "2026-12-28T15:55:00+00:00",
                "price": 1533.5,
                "kind": "low",
                "direction": "down",
                "confirmed": True,
                "confirm_index": 1,
                "confirm_time": _FIRST_OPEN + _STEP,
                "confirm_time_utc": "2026-12-28T16:00:00+00:00",
                "segment": None,
            },
            {
                "index": 2,
                "time": _FIRST_OPEN + 2 * _STEP,
                "time_utc": "2026-12-28T16:05:00+00:00",
                "price": 1544.0,
                "kind": "high",
                "direction": "up",
                "confirmed": False,
                "confirm_index": None,
                "confirm_time": None,
                "confirm_time_utc": None,
                "segment": None,
            },
        ],
        "patterns": [
            {
                "id": "double_bottom-0-2",
                "kind": "double_bottom",
                "name": "双底",
                "direction": "bullish",
                "status": "confirmed",
                "forming_reason": None,
                "score": 0.852,
                "start_index": 0,
                "end_index": 2,
                "start_time": _FIRST_OPEN,
                "end_time": _FIRST_OPEN + 2 * _STEP,
                "bars": 3,
                "confirmed_at_index": 2,
                "confirmed_at_time": _FIRST_OPEN + 2 * _STEP,
                "confirmed_at_time_utc": "2026-12-28T16:05:00+00:00",
                "points": [
                    {
                        "role": "first_trough",
                        "kind": "low",
                        "index": 0,
                        "time": _FIRST_OPEN,
                        "time_utc": "2026-12-28T15:55:00+00:00",
                        "price": 1533.5,
                    },
                    {
                        "role": "neckline",
                        "kind": "high",
                        "index": 1,
                        "time": _FIRST_OPEN + _STEP,
                        "time_utc": "2026-12-28T16:00:00+00:00",
                        "price": 1538.0,
                    },
                    {
                        "role": "second_trough",
                        "kind": "low",
                        "index": 2,
                        "time": _FIRST_OPEN + 2 * _STEP,
                        "time_utc": "2026-12-28T16:05:00+00:00",
                        "price": 1533.9,
                    },
                ],
                "lines": [
                    {
                        "role": "neckline",
                        "start_index": 0,
                        "start_time": _FIRST_OPEN,
                        "start_price": 1538.0,
                        "end_index": 2,
                        "end_time": _FIRST_OPEN + 2 * _STEP,
                        "end_price": 1538.0,
                    }
                ],
            }
        ],
    }


@pytest.fixture()
def export_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "alpha_zigzag.json"
    path.write_text(json.dumps(_export()), encoding="utf-8")
    monkeypatch.setenv(demo_alpha_zigzag.DEMO_PATH_ENV, str(path))
    return path


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_maps_export_to_chart_payload(client: TestClient, export_path: Path) -> None:
    response = client.get(_ENDPOINT)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["symbol"] == "ETHUSDT"
    assert body["market"] == "spot"
    assert body["interval"] == "5m"
    assert [bar["time"] for bar in body["bars"]] == [
        _FIRST_OPEN,
        _FIRST_OPEN + _STEP,
        _FIRST_OPEN + 2 * _STEP,
    ]
    assert body["bars"][1]["close"] == pytest.approx(1536.5)
    assert body["last_bar_time"] == _FIRST_OPEN + 2 * _STEP
    assert body["stale"] is False


def test_pivots_use_price_and_keep_confirmed(
    client: TestClient, export_path: Path
) -> None:
    pivots = client.get(_ENDPOINT).json()["pivots"]

    assert [pivot["value"] for pivot in pivots] == pytest.approx([1533.5, 1544.0])
    assert [pivot["kind"] for pivot in pivots] == ["low", "high"]
    assert [pivot["confirmed"] for pivot in pivots] == [True, False]
    assert all(pivot["label"] == "NA" for pivot in pivots)


def test_patterns_keep_points_and_guides(
    client: TestClient, export_path: Path
) -> None:
    pattern = client.get(_ENDPOINT).json()["patterns"][0]

    assert pattern["kind"] == "double_bottom"
    assert pattern["name"] == "双底"
    assert pattern["status"] == "confirmed"
    assert pattern["score"] == pytest.approx(0.852)
    assert pattern["confirmed_at_time"] == _FIRST_OPEN + 2 * _STEP
    assert [point["role"] for point in pattern["points"]] == [
        "first_trough",
        "neckline",
        "second_trough",
    ]
    assert [point["value"] for point in pattern["points"]] == pytest.approx(
        [1533.5, 1538.0, 1533.9]
    )
    assert pattern["lines"][0]["role"] == "neckline"
    assert pattern["lines"][0]["start_value"] == pytest.approx(1538.0)


def test_smc_is_empty_and_alpha_skips_warmup(
    client: TestClient, export_path: Path
) -> None:
    body = client.get(_ENDPOINT).json()

    assert body["smc"]["structure"] == []
    assert body["smc"]["liquidity"] == []
    assert body["smc"]["dealing_range"] is None
    assert body["smc"]["as_of_time"] == _FIRST_OPEN + 2 * _STEP
    assert body["trend_speed"] is None
    assert [point["value"] for point in body["alpha"]] == pytest.approx(
        [1537.5, 1535.25]
    )


def test_counts_and_params_are_passed_through(
    client: TestClient, export_path: Path
) -> None:
    body = client.get(_ENDPOINT).json()

    assert body["counts"]["pivots_confirmed"] == 1
    assert body["params"]["pattern_spec"]["min_score"] == pytest.approx(0.45)
    assert body["meta"]["schema_version"] == "1.0"
    assert body["meta"]["generated_at"] == _GENERATED_AT


def test_missing_file_returns_404(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.json"
    monkeypatch.setenv(demo_alpha_zigzag.DEMO_PATH_ENV, str(missing))

    response = client.get(_ENDPOINT)

    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert str(missing) in detail
    assert demo_alpha_zigzag.DEMO_PATH_ENV in detail


def test_malformed_json_returns_422(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(demo_alpha_zigzag.DEMO_PATH_ENV, str(path))

    response = client.get(_ENDPOINT)

    assert response.status_code == 422, response.text


def test_unknown_pattern_kind_returns_422(
    client: TestClient, export_path: Path
) -> None:
    payload = _export()
    payload["patterns"][0]["kind"] = "triple_top"
    export_path.write_text(json.dumps(payload), encoding="utf-8")

    response = client.get(_ENDPOINT)

    assert response.status_code == 422, response.text
