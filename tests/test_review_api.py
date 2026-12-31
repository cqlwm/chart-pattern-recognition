"""复盘 API 测试：依赖注入临时数据集与假行情，不触网。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chart_pattern_recognition.core.instruments import Instrument
from chart_pattern_recognition.market.binance import BinanceError
from chart_pattern_recognition.server import review as review_api
from chart_pattern_recognition.server.app import app
from chart_pattern_recognition.server.review import ReviewService

BarLoader = Callable[[Instrument, str, int, int], pd.DataFrame]

_START = 1_700_000_000
_START_MS = _START * 1000
_HOUR = 3_600


def _position(
    position_id: str,
    symbol: str,
    side: str,
    opened: int,
    closed: int,
    *,
    entry: float = 100.0,
    exit_price: float = 110.0,
    pnl: float = 100.0,
) -> dict[str, object]:
    return {
        "positionId": position_id,
        "symbol": symbol,
        "side": side,
        "opened": opened,
        "closed": closed,
        "avgCost": entry,
        "avgClosePrice": exit_price,
        "maxOpenInterest": 10.0,
        "closedVolume": 10.0,
        "closingPnl": pnl,
        "leverage": "2",
        "roi": "0.2",
        "status": "All Closed",
        "type": "UM",
        "isolated": "Cross",
    }


def _write_dataset(root: Path, positions: list[dict[str, object]]) -> None:
    raw = root / "aoying" / "raw"
    raw.mkdir(parents=True)
    (raw / "position_history.json").write_text(
        json.dumps(positions, ensure_ascii=False), "utf-8"
    )
    (raw / "order_history.json").write_text("[]", "utf-8")
    (raw / "detail.json").write_text(
        json.dumps({"nickname": "熬鹰资本", "badgeName": "LEGEND"}, ensure_ascii=False),
        "utf-8",
    )


def _bars() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [_START + index * _HOUR for index in range(7)],
            "open": [100.0, 108.0, 101.0, 97.0, 108.0, 109.0, 112.0],
            "high": [101.0, 110.0, 105.0, 96.0, 108.0, 109.0, 112.0],
            "low": [99.0, 102.0, 98.0, 95.0, 104.0, 106.0, 108.0],
            "close": [100.0, 108.0, 101.0, 97.0, 108.0, 109.0, 112.0],
            "volume": [1.0] * 7,
        }
    )


def _service(tmp_path: Path, loader: BarLoader | None = None) -> ReviewService:
    _write_dataset(
        tmp_path / "copy",
        [
            _position(
                "1",
                "BTCUSDT",
                "Long",
                _START_MS,
                _START_MS + 4 * _HOUR * 1000,
                entry=100.0,
                exit_price=108.0,
                pnl=100.0,
            ),
            _position(
                "2",
                "MISSINGUSDT",
                "Short",
                _START_MS,
                _START_MS + 4 * _HOUR * 1000,
                pnl=-40.0,
            ),
        ],
    )
    return ReviewService(
        tmp_path / "copy",
        tmp_path / "review",
        bar_loader=loader or (lambda _instrument, _interval, _start, _end: _bars()),
    )


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    service = _service(tmp_path)
    monkeypatch.setattr(review_api, "_SERVICE", service)
    return TestClient(app)


def test_datasets_returns_meta_and_reviewed_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    monkeypatch.setattr(review_api, "_SERVICE", service)
    client = TestClient(app)
    assert client.post(
        "/api/review/datasets/aoying/annotations",
        json={"trade_id": "1", "reviewed": True},
    ).status_code == 200

    payload = client.get("/api/review/datasets").json()

    assert len(payload["datasets"]) == 1
    dataset = payload["datasets"][0]
    assert dataset["id"] == "aoying"
    assert dataset["name"] == "熬鹰资本"
    assert dataset["total"] == 2
    assert dataset["reviewed"] == 1
    assert dataset["total_pnl"] == pytest.approx(60.0)
    assert dataset["win_rate"] == pytest.approx(0.5)


def test_trades_returns_annotation_and_derived_fields(client: TestClient) -> None:
    payload = client.get("/api/review/datasets/aoying/trades").json()

    assert payload["dataset"]["id"] == "aoying"
    assert len(payload["trades"]) == 2
    trade = payload["trades"][0]
    assert trade["id"] == "1"
    assert trade["index"] == 1
    assert trade["side"] == "LONG"
    assert trade["opened"] == _START
    assert trade["closed"] == _START + 4 * _HOUR
    assert trade["annotation"]["status"] == "PENDING"
    assert trade["annotation"]["reviewed"] is False
    assert trade["fill_coverage"] == "NONE"


def test_annotation_merges_patch_and_returns_status(client: TestClient) -> None:
    first = client.post(
        "/api/review/datasets/aoying/annotations",
        json={"trade_id": "1", "process": "GOOD", "note": "按计划执行"},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["process"] == "GOOD"
    assert body["note"] == "按计划执行"
    assert body["status"] == "PENDING", "只打过程判断不等于已复盘"

    second = client.post(
        "/api/review/datasets/aoying/annotations",
        json={"trade_id": "1", "reviewed": True, "note": "看完"},
    )
    assert second.status_code == 200
    assert second.json()["reviewed"] is True
    assert second.json()["process"] == "GOOD", "未提供的字段保持原值"
    assert second.json()["note"] == "看完"
    assert second.json()["status"] == "REVIEWED"


def test_annotation_rejects_reviewed_and_skipped_together(client: TestClient) -> None:
    response = client.post(
        "/api/review/datasets/aoying/annotations",
        json={"trade_id": "1", "reviewed": True, "skipped": True},
    )

    assert response.status_code == 422


def test_annotation_rejects_unknown_trade(client: TestClient) -> None:
    response = client.post(
        "/api/review/datasets/aoying/annotations",
        json={"trade_id": "missing", "reviewed": True},
    )

    assert response.status_code == 404


def test_metrics_computes_excursions(client: TestClient) -> None:
    response = client.get(
        "/api/review/datasets/aoying/trades/1/metrics?interval=1h"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["metrics_source"] == "COMPUTED"
    assert body["mae_pct"] == pytest.approx(-5.0)
    assert body["mfe_pct"] == pytest.approx(10.0)
    assert body["capture"] == pytest.approx(0.8)
    assert body["mae_multiple"] == pytest.approx(1.6)
    assert body["post_exit_drift_pct"] == pytest.approx((112.0 / 108.0 - 1.0) * 100.0)


def test_metrics_returns_missing_when_market_data_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def loader(
        instrument: Instrument, _interval: str, _start: int, _end: int
    ) -> pd.DataFrame:
        if instrument.symbol == "MISSINGUSDT":
            raise BinanceError("symbol not found")
        return _bars()

    service = _service(tmp_path, loader)
    monkeypatch.setattr(review_api, "_SERVICE", service)
    client = TestClient(app)

    response = client.get("/api/review/datasets/aoying/trades/2/metrics?interval=1h")

    assert response.status_code == 200
    body = response.json()
    assert body["metrics_source"] == "MISSING"
    assert body["mae_pct"] is None
    assert "symbol not found" in body["warning"]


def test_unknown_dataset_and_trade_return_404(client: TestClient) -> None:
    assert client.get("/api/review/datasets/missing/trades").status_code == 404
    assert (
        client.get("/api/review/datasets/aoying/trades/missing/metrics").status_code
        == 404
    )


def test_invalid_interval_returns_422(client: TestClient) -> None:
    response = client.get(
        "/api/review/datasets/aoying/trades/1/metrics?interval=3h"
    )

    assert response.status_code == 422
