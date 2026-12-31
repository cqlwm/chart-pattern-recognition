from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

import chart_pattern_recognition.server.app as api_module
from chart_pattern_recognition.core.instruments import Instrument
from chart_pattern_recognition.market import quotes
from chart_pattern_recognition.market.binance import BinanceError
from chart_pattern_recognition.server import research_api, windows
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    SignalFrame,
)
from chart_pattern_recognition.strategy.registry import get_strategy


def _frame() -> pd.DataFrame:
    index = np.arange(600, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 5),
        }
    )


@pytest.fixture()
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把行情层换成固定 600 根合成 K 线，避免测试触网。"""
    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        return _frame()

    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)
    monkeypatch.setattr(research_api, "LEDGER_PATH", tmp_path / "trials.jsonl")
    return tmp_path


def _post(payload: Mapping[str, object]) -> Response:
    body = {"market": "spot", **payload}
    return TestClient(api_module.app).post("/api/backtest", json=body)


def test_strategies_endpoint_lists_flip_strategy() -> None:
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = response.json()["strategies"]
    assert [row["id"] for row in rows] == [
        "alpha_breakout_flip",
        "alpha_accel_rebound",
        "alpha_breakout_no_overlap",
        "alpha_trend_pyramid",
        "alpha_fade_pyramid",
        "alpha_ema200_pyramid",
        "alpha_htf_pyramid",
        "alpha_segment_filter",
        "alpha_regime_fade",
        "alpha_fade_flip",
        "alpha_zigzag_fvg_pullback",
        "htf_pullback",
        "htf_pullback_v2",
        "htf_pullback_v3",
        "alpha_double_break",
        "alpha_double_break_v2",
        "alpha_double_break_v3",
        "alpha_double_break_v4",
        "alpha_double_break_v5",
        "alpha_double_break_v6",
        "alpha_double_break_fvg",
        "s1_trend_pullback",
        "s2_range_reversal",
        "s3_range_breakout",
        "h3_zone_entry",
        "smc1_liquidity_sweep",
        "smc2_order_block",
        "smc_structure_fvg",
        "trendline_break_keylevel",
        "breakout_trend_long",
        "symmetric_triangle_breakout",
        "daily_bias_trend_pullback",
        "daily_bias_countertrend_retest",
        "alpha_fvg_break",
        "alpha_flip_risk_sizing",
        "smc_zigzag_sweep_choch",
    ]
    assert [param["name"] for param in rows[0]["params"]] == [
        "atr_period",
        "atr_multiple",
        "invert",
    ]
    modes = {row["id"]: row["exit_mode"] for row in rows}
    assert modes["alpha_breakout_flip"] == "dynamic"
    assert modes["alpha_trend_pyramid"] == "static"
    assert modes["alpha_double_break_v5"] == "hybrid"


def test_no_overlap_strategy_is_listed_with_expected_params() -> None:
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = response.json()["strategies"]
    row = next(item for item in rows if item["id"] == "alpha_breakout_no_overlap")
    assert [param["name"] for param in row["params"]] == [
        "atr_period",
        "atr_multiple",
        "risk_reward",
        "require_no_overlap",
        "invert",
    ]


def test_htf_pullback_v3_is_listed_with_account_risk_param() -> None:
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["strategies"]}
    assert "htf_pullback_v3" in rows
    params = {param["name"]: param for param in rows["htf_pullback_v3"]["params"]}
    assert params["risk_pct"]["default"] == 1.0, "前端默认每笔风险 1%"
    assert params["risk_pct"]["min"] == 0.1
    assert params["risk_pct"]["max"] == 5.0


def test_htf_pullback_is_available_on_multiple_timeframes() -> None:
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["strategies"]}
    row = rows["htf_pullback"]
    assert {"1m", "5m", "15m", "1h"} <= set(row["intervals"]), (
        f"执行周期应覆盖 1m–1h，实际 {row['intervals']}"
    )
    params = {param["name"]: param for param in row["params"]}
    assert params["htf_minutes"]["default"] == 0, "0 表示自动选择上位周期"
    assert params["htf_minutes"]["max"] == 1440
    assert get_strategy("htf_pullback").requires_htf is True


def test_htf_pullback_backtest_loads_5m_with_matching_window(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_load(instrument: Instrument, interval: str, bars: int) -> object:
        captured["interval"] = interval
        captured["bars"] = bars
        return type("_Quote", (), {"frame": _frame()})()

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = _post(
        {"strategy_id": "htf_pullback", "symbol": "BTCUSDT", "interval": "1m"}
    )

    assert response.status_code == 200, response.text
    assert captured["interval"] == "5m", "1m 执行周期必须加载 5m 上位周期"
    assert captured["bars"] == 1200, "5000 根 1m 折算成 5m 后约 1000 根 + 200 根预热"


def test_htf_pullback_custom_htf_minutes_loads_requested_interval(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_load(instrument: Instrument, interval: str, bars: int) -> object:
        captured["interval"] = interval
        captured["bars"] = bars
        return type("_Quote", (), {"frame": _frame()})()

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = _post(
        {
            "strategy_id": "htf_pullback",
            "symbol": "BTCUSDT",
            "interval": "15m",
            "params": {"htf_minutes": 60},
        }
    )

    assert response.status_code == 200, response.text
    assert captured["interval"] == "1h", "自定义上位周期应覆盖默认映射"
    assert captured["bars"] == 1450, "5000 根 15m 折算成 1h 后约 1250 根 + 200 根预热"


def test_htf_pullback_auto_htf_for_15m_is_1h(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_load(instrument: Instrument, interval: str, bars: int) -> object:
        captured["interval"] = interval
        captured["bars"] = bars
        return type("_Quote", (), {"frame": _frame()})()

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = _post(
        {"strategy_id": "htf_pullback", "symbol": "BTCUSDT", "interval": "15m"}
    )

    assert response.status_code == 200, response.text
    assert captured["interval"] == "1h", "15m 的自动上位周期是 1h"
    assert captured["bars"] == 1450


def test_htf_pullback_rejects_htf_not_above_execution(
    corpus: Path,
) -> None:
    response = _post(
        {
            "strategy_id": "htf_pullback",
            "symbol": "BTCUSDT",
            "interval": "15m",
            "params": {"htf_minutes": 5},
        }
    )

    assert response.status_code == 422, response.text
    assert "大于" in response.json()["detail"]


def test_htf_rejects_month_execution_with_clear_validation(
    corpus: Path,
) -> None:
    """月线没有更粗的上位周期；必须返回 422 而不是固定秒数报错。"""
    response = _post(
        {
            "strategy_id": "htf_pullback",
            "symbol": "BTCUSDT",
            "interval": "1M",
            "params": {"htf_minutes": 240},
        }
    )

    assert response.status_code == 422, response.text
    assert "大于" in response.json()["detail"]


def test_htf_pullback_rejects_unsupported_htf_minutes(
    corpus: Path,
) -> None:
    response = _post(
        {
            "strategy_id": "htf_pullback",
            "symbol": "BTCUSDT",
            "interval": "15m",
            "params": {"htf_minutes": 7},
        }
    )

    assert response.status_code == 422, response.text
    assert "htf_minutes" in response.json()["detail"]


def test_alpha_trend_strategies_advertise_1m_and_1d() -> None:
    """前端按 intervals 白名单决定能否在 1m/1d 图上运行策略。"""
    response = TestClient(api_module.app).get("/api/strategies")

    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["strategies"]}
    for strategy_id in ("alpha_breakout_flip", "alpha_fade_flip"):
        intervals = set(rows[strategy_id]["intervals"])
        assert {"1m", "1d"} <= intervals, (
            f"{strategy_id} 应支持 1m 与 1d，实际 {sorted(intervals)}"
        )


def test_breakout_trend_long_backtest_is_wired(corpus: Path) -> None:
    response = _post(
        {"strategy_id": "breakout_trend_long", "symbol": "BTCUSDT", "interval": "1h"}
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["strategy_id"] == "breakout_trend_long"
    assert payload["interval"] == "1h"
    assert "n" in payload["metrics"]


def test_backtest_exposes_path_metrics_for_stop_based_strategy(corpus: Path) -> None:
    payload = _post(
        {"strategy_id": "breakout_trend_long", "symbol": "BTCUSDT", "interval": "1h"}
    ).json()

    metrics = payload["metrics"]
    assert metrics["n"] > 0
    assert metrics["n_path"] == metrics["n"], "该策略每笔都有结构止损"
    assert metrics["path_unit"] == "r"
    assert metrics["mean_mae"] is not None
    assert metrics["p90_mae"] is not None
    assert metrics["mean_mfe"] is not None
    assert metrics["median_capture"] is not None

    path_trades = [trade for trade in payload["trades"] if trade["mfe_r"] is not None]
    assert path_trades, "交易清单必须带出 R 口径路径字段"
    for trade in path_trades:
        assert trade["mae_r"] is not None
        assert trade["mfe_pct"] is not None
        assert trade["mae_pct"] is not None
        assert trade["bars_to_mfe"] is not None
        assert trade["bars_to_mae"] is not None
        assert trade["mfe_r"] >= trade["r_net"] - 1e-12, "MFE 不能低于最终 R"
        if trade["mfe_r"] > 0:
            assert trade["capture"] == pytest.approx(
                trade["r_net"] / trade["mfe_r"]
            )
            assert trade["giveback_r"] == pytest.approx(
                trade["mfe_r"] - trade["r_net"]
            )
        else:
            assert trade["capture"] is None


def test_backtest_without_stop_uses_percentage_path(corpus: Path) -> None:
    payload = _post(
        {"strategy_id": "alpha_breakout_flip", "symbol": "BTCUSDT", "interval": "5m"}
    ).json()

    metrics = payload["metrics"]
    assert metrics["n"] > 0
    assert metrics["n_path"] == metrics["n"], "没有止损也要统计全部成交的路径"
    assert metrics["path_unit"] == "pct", "无止损时退回入场价百分比"
    assert metrics["mean_mae"] is not None
    assert metrics["mean_mfe"] is not None
    assert metrics["median_capture"] is not None
    trade = payload["trades"][0]
    assert trade["mfe_r"] is None
    assert trade["mae_r"] is None
    assert trade["mfe_pct"] is not None, "无止损也必须有持仓百分比偏移"
    assert trade["mae_pct"] is not None
    assert trade["capture"] is None, "单笔 R 口径字段仍为空，百分比由路径页签计算"
    assert trade["giveback_r"] is None
    assert trade["bars_to_mfe"] is not None
    assert trade["path_shape"] in {
        "favorable_first",
        "adverse_first",
        "same_bar",
        "favorable_only",
        "adverse_only",
        "flat",
    }


def test_zero_cost_run_returns_price_gross_and_new_spec_hash(corpus: Path) -> None:
    """fee/slippage 归零后 net 就是价格毛收益，且成本属于 spec 身份。"""
    base = _post(
        {"strategy_id": "alpha_breakout_flip", "symbol": "BTCUSDT", "interval": "5m"}
    ).json()
    free = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "fee": 0.0,
            "slippage": 0.0,
        }
    ).json()

    n = base["metrics"]["n"]
    assert n > 0
    assert free["metrics"]["n"] == n, "成本不改变成交笔数"
    assert free["metrics"]["fee_cost"] == 0.0
    assert free["metrics"]["slippage_cost"] == 0.0
    round_trip = 2 * (0.0005 + 0.0002)
    assert base["metrics"]["total_net"] == pytest.approx(
        free["metrics"]["total_net"] - n * round_trip
    ), "默认成本应恰好是每笔 14bp"
    assert base["ledger"]["spec_hash"] != free["ledger"]["spec_hash"], (
        "自定义成本必须进入 spec hash，避免与默认成本结果混用台账"
    )


def test_fee_and_slippage_are_charged_per_side(corpus: Path) -> None:
    payload = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            "fee": 0.001,
            "slippage": 0.0003,
        }
    ).json()

    n = payload["metrics"]["n"]
    assert n > 0
    assert payload["metrics"]["fee_cost"] == pytest.approx(n * 2 * 0.001)
    assert payload["metrics"]["slippage_cost"] == pytest.approx(n * 2 * 0.0003)


@pytest.mark.parametrize("field", ["fee", "slippage"])
def test_negative_cost_is_rejected(field: str) -> None:
    response = _post(
        {
            "strategy_id": "alpha_breakout_flip",
            "symbol": "BTCUSDT",
            "interval": "5m",
            field: -0.001,
        }
    )

    assert response.status_code == 422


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


def test_trade_list_is_not_truncated_by_marker_window(corpus: Path) -> None:
    """marker 窗口只影响图表标注（前端按已加载 K 线筛），清单返回整段回测的成交。"""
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

    assert windowed["metrics"]["n"] == full["metrics"]["n"]
    assert len(windowed["trades"]) == len(full["trades"])
    assert windowed["trades_truncated"] is False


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


def test_market_data_failure_returns_502(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(instrument: Instrument, request: object) -> pd.DataFrame:
        raise BinanceError("行情源不可用")

    monkeypatch.setattr(windows, "load_backtest_frame", boom)
    response = _post({"strategy_id": "alpha_breakout_flip", "symbol": "SOLUSDT", "interval": "5m"})

    assert response.status_code == 502
    assert "行情源不可用" in response.json()["detail"]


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


class _OpenAtFrameEndStrategy:
    """测试替身：最后一根才开多，确保帧末一定存在未平仓持仓。"""

    id = "test_open_at_frame_end"
    name = "帧末未平仓测试策略"
    description = ""
    version = "0.0.1"
    family = "test"
    hypothesis_id = "test:test_open_at_frame_end"
    lifecycle = Lifecycle.ACTIVE
    intervals = ("5m",)
    params: tuple[ParamSpec, ...] = ()
    requires_htf = False
    exit_mode = ExitMode.STATIC

    def signals(
        self, frame: pd.DataFrame, params: Mapping[str, float], *, htf: pd.DataFrame | None = None
    ) -> SignalFrame:
        del params, htf
        n = len(frame)
        entry = np.zeros(n, dtype=np.bool_)
        entry[-1] = True
        empty = np.zeros(n, dtype=np.bool_)
        stop = np.full(n, np.nan, dtype=np.float64)
        stop[-1] = float(frame["close"].to_numpy(dtype=np.float64)[-1]) * 0.9
        return SignalFrame(
            entry_long=entry,
            entry_short=empty,
            exit_long=empty,
            exit_short=empty,
            barriers=Barriers(
                stop=stop,
                target=np.full(n, np.nan, dtype=np.float64),
                deadline=np.full(n, -1, dtype=np.int64),
            ),
            frame_end=FrameEnd.DROP,
        )


def test_backtest_response_exposes_frame_end_open_position(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strategy = _OpenAtFrameEndStrategy()
    frame = _frame()

    def fake_get_strategy(strategy_id: str) -> _OpenAtFrameEndStrategy:
        return strategy

    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        return frame

    monkeypatch.setattr(research_api, "get_strategy", fake_get_strategy)
    monkeypatch.setattr(
        "chart_pattern_recognition.strategy.service.get_strategy", fake_get_strategy
    )
    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)

    response = _post(
        {"strategy_id": strategy.id, "symbol": "BTCUSDT", "interval": "5m"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["trades"] == [], "DROP 策略的帧末持仓不计入已实现成交"
    assert len(payload["open_positions"]) == 1
    dto = payload["open_positions"][0]
    last_time = int(frame["time"].iloc[-1])
    assert (dto["entry_time"], dto["last_time"], dto["direction"]) == (
        last_time,
        last_time,
        1,
    )
    assert dto["entry"] == pytest.approx(float(frame["close"].iloc[-1]))
    assert dto["last"] == pytest.approx(float(frame["close"].iloc[-1]))
    assert dto["net"] == pytest.approx(-0.0014), "入场即帧末，只扣往返成本"
    assert dto["bars"] == 0
    assert dto["pnl_u"] == pytest.approx(-140.0), "固定名义 100000 × -0.14%"
    assert payload["pnl_breakdown"] == {
        "realized_pnl": pytest.approx(0.0),
        "unrealized_pnl": pytest.approx(-140.0),
        "total_pnl": pytest.approx(-140.0),
        "realized_count": 0,
        "open_count": 1,
    }


class _OpenAtFrameEndMarkOpenStrategy(_OpenAtFrameEndStrategy):
    """测试替身：帧末未平仓按最后收盘估值并标记为 exit_kind=open。"""

    id = "test_open_at_frame_end_mark_open"
    hypothesis_id = "test:test_open_at_frame_end_mark_open"

    def signals(
        self, frame: pd.DataFrame, params: Mapping[str, float], *, htf: pd.DataFrame | None = None
    ) -> SignalFrame:
        return replace(super().signals(frame, params, htf=htf), frame_end=FrameEnd.MARK_OPEN)


def test_backtest_pnl_breakdown_does_not_double_count_marked_open_position(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strategy = _OpenAtFrameEndMarkOpenStrategy()

    def fake_get_strategy(strategy_id: str) -> _OpenAtFrameEndMarkOpenStrategy:
        del strategy_id
        return strategy

    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        return _frame()

    monkeypatch.setattr(
        "chart_pattern_recognition.strategy.service.get_strategy", fake_get_strategy
    )
    monkeypatch.setattr(research_api, "get_strategy", fake_get_strategy)
    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)

    response = _post(
        {"strategy_id": strategy.id, "symbol": "BTCUSDT", "interval": "5m"}
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["trades"]) == 1
    trade = payload["trades"][0]
    assert trade["exit_kind"] == "open"
    assert trade["pnl_u"] == pytest.approx(-140.0)
    assert payload["metrics"]["n"] == 1
    assert payload["metrics"]["n_open"] == 1
    assert payload["open_positions"][0]["pnl_u"] == pytest.approx(-140.0)
    assert payload["pnl_breakdown"] == {
        "realized_pnl": pytest.approx(0.0),
        "unrealized_pnl": pytest.approx(-140.0),
        "total_pnl": pytest.approx(-140.0),
        "realized_count": 0,
        "open_count": 1,
    }
    assert payload["analytics"]["account"]["total_pnl"] == pytest.approx(-140.0), (
        "MARK_OPEN 的账户合计应与含浮动总损益一致"
    )
