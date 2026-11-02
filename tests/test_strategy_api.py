from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

import chart_pattern_recognition.server.app as api_module


@pytest.fixture()
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    directory = data_dir / "klines5m"
    directory.mkdir(parents=True)
    index = np.arange(600, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 5),
        }
    ).to_parquet(directory / "BTCUSDT_5m.parquet", index=False)

    monkeypatch.setattr(api_module, "_DATA_DIR", data_dir)
    monkeypatch.setattr(api_module, "_LEDGER_PATH", tmp_path / "trials.jsonl")
    return tmp_path


def _post(payload: Mapping[str, object]) -> Response:
    return TestClient(api_module.app).post("/api/backtest", json=payload)


def test_strategies_endpoint_lists_flip_strategy() -> None:
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = response.json()["strategies"]
    assert [row["id"] for row in rows] == ["alpha_breakout_flip"]
    assert [param["name"] for param in rows[0]["params"]] == [
        "atr_period",
        "atr_multiple",
        "invert",
    ]


def test_train_run_returns_metrics_without_touching_ledger(corpus: Path) -> None:
    response = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "segment": "train",
        }
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["metrics"]["n"] > 0
    assert payload["segment"] == "train"
    assert payload["ledger"]["recorded"] is False
    assert payload["ledger"]["holdout_consumed"] is False
    assert not (corpus / "trials.jsonl").exists()


def test_holdout_requires_acknowledgement(corpus: Path) -> None:
    response = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "segment": "holdout",
        }
    )

    assert response.status_code == 409
    assert "确认" in response.json()["detail"]


def test_holdout_records_exactly_one_trial_and_cannot_repeat(corpus: Path) -> None:
    body = {
        "strategy_id": "alpha_breakout_flip",
        "symbol": "BTCUSDT",
        "interval": "5m",
        "segment": "holdout",
        "acknowledge_holdout": True,
    }

    first = _post(body)
    assert first.status_code == 200
    assert first.json()["ledger"]["recorded"] is True
    assert first.json()["ledger"]["holdout_consumed"] is True
    lines = (corpus / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1

    second = _post(body)
    assert second.status_code == 409
    assert "已被消费" in second.json()["detail"]
    assert len((corpus / "trials.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_marker_window_filters_trades_but_keeps_full_stats(corpus: Path) -> None:
    full = _post(
        {"strategy_id": "alpha_breakout_flip", "symbol": "BTCUSDT", "interval": "5m"}
    ).json()
    first_time = 1_700_000_000 + 300 * 200
    windowed = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "marker_start": first_time,
            "marker_end": first_time + 300 * 100,
        }
    ).json()

    assert windowed["metrics"]["n"] == full["metrics"]["n"], "统计仍按全量计算"
    assert 0 < len(windowed["trades"]) < len(full["trades"])
    assert all(
        first_time <= trade["entry_time"] <= first_time + 300 * 100
        for trade in windowed["trades"]
    )


def test_changing_params_changes_spec_hash(corpus: Path) -> None:
    base = _post(
        {"strategy_id": "alpha_breakout_flip", "symbol": "BTCUSDT", "interval": "5m"}
    ).json()
    changed = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "params": {"atr_multiple": 2.0},
        }
    ).json()

    assert base["ledger"]["spec_hash"] != changed["ledger"]["spec_hash"]


def test_unknown_strategy_returns_404(corpus: Path) -> None:
    response = _post({"strategy_id": "nope", "symbol": "BTCUSDT", "interval": "5m"})

    assert response.status_code == 404
    assert "未知策略" in response.json()["detail"]


def test_missing_corpus_returns_404(corpus: Path) -> None:
    response = _post({"strategy_id": "alpha_breakout_flip", "symbol": "SOLUSDT", "interval": "5m"})

    assert response.status_code == 404
    assert "语料" in response.json()["detail"]


def test_invalid_param_returns_422(corpus: Path) -> None:
    response = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "params": {"atr_period": 999},
        }
    )

    assert response.status_code == 422


def test_invalid_symbol_returns_422(corpus: Path) -> None:
    response = _post({"strategy_id": "alpha_breakout_flip", "symbol": "??", "interval": "5m"})

    assert response.status_code == 422
