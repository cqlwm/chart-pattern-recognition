"""趋势基线的入场顺序、屏障判定与对照口径测试。"""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.evaluation import trend_baseline as tb
from chart_pattern_recognition.evaluation.smc_ob_v2 import FundingSeries
from chart_pattern_recognition.evaluation.trend_baseline import (
    MAX_HOLD,
    STOP_ATR,
    TARGET_ATR,
    BaselineSpec,
    resolve_barriers,
    run_symbol,
)


def _patch_frame(monkeypatch: pytest.MonkeyPatch, frame: pd.DataFrame) -> None:
    def loader(symbol: str, interval: str) -> pd.DataFrame:
        return frame

    monkeypatch.setattr(tb, "_load_frame", loader)


def _funding() -> FundingSeries:
    return FundingSeries(
        symbol="TESTUSDT",
        times=np.asarray([], dtype=np.int64),
        rates=np.asarray([], dtype=np.float64),
    )


def _frame(rows: list[tuple[float, float, float, float]], start: int = 1_600_000_000) -> pd.DataFrame:
    times = [start + i * 3600 for i in range(len(rows))]
    return pd.DataFrame(
        {
            "time": times,
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
            "volume": [1.0] * len(rows),
        }
    )


def test_spec_defaults_are_frozen() -> None:
    spec = BaselineSpec()
    assert spec.stop_atr == STOP_ATR == 5.0
    assert spec.target_atr == TARGET_ATR == 50.0
    assert spec.max_hold == MAX_HOLD == 1_000


def test_stop_wins_when_same_bar_touches_both() -> None:
    high = np.asarray([10.0, 12.0], dtype=np.float64)
    low = np.asarray([9.5, 8.0], dtype=np.float64)
    # 空单：止损 11、目标 8.5，第二根同时触及 → 按止损
    kind, price, index = resolve_barriers(high, low, start=0, end=1, direction=-1, stop=11.0, target=8.5)
    assert kind == "stop"
    assert price == 11.0
    assert index == 1


def test_target_hit_before_stop() -> None:
    high = np.asarray([10.0, 10.5, 10.4], dtype=np.float64)
    low = np.asarray([9.5, 8.2, 7.0], dtype=np.float64)
    kind, price, index = resolve_barriers(high, low, start=0, end=2, direction=-1, stop=11.0, target=9.0)
    assert kind == "target"
    assert price == 9.0
    assert index == 1


def test_timeout_returns_last_close_midpoint() -> None:
    high = np.asarray([10.0, 10.2, 10.3], dtype=np.float64)
    low = np.asarray([9.0, 9.6, 9.7], dtype=np.float64)
    kind, price, index = resolve_barriers(high, low, start=0, end=2, direction=-1, stop=20.0, target=1.0)
    assert kind == "timeout"
    assert index == 2
    assert price == (9.7 + 10.3) / 2


def test_run_symbol_enters_long_above_ema(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(100.0 + i * 0.5, 100.4 + i * 0.5, 99.8 + i * 0.5, 100.2 + i * 0.5) for i in range(260)]
    frame = _frame(rows)
    _patch_frame(monkeypatch, frame)
    trades = run_symbol("TESTUSDT", "1h", mode="trend", funding=_funding())
    assert trades, "应产生至少一笔交易"
    assert trades[0].direction == 1, "收盘价在 EMA 上方应做多"


def test_run_symbol_entries_do_not_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(100.0 + i * 0.1, 101.0 + i * 0.1, 99.0 + i * 0.1, 100.0 + i * 0.1) for i in range(400)]
    frame = _frame(rows)
    _patch_frame(monkeypatch, frame)
    trades = run_symbol("TESTUSDT", "1h", mode="trend", funding=_funding())
    for previous, current in pairwise(trades):
        assert current.entry_index > previous.exit_index, "新仓必须在前一仓平掉之后才开"


def test_run_symbol_respects_max_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(100.0, 100.2, 99.8, 100.0)] * 1200
    frame = _frame(rows)
    _patch_frame(monkeypatch, frame)
    trades = run_symbol("TESTUSDT", "1h", mode="trend", funding=_funding(), spec=BaselineSpec(max_hold=100))
    assert trades
    assert all(t.bars <= 100 for t in trades), "持仓不得超过时间屏障"


def test_contrarian_flips_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(100.0 + i * 0.5, 100.4 + i * 0.5, 99.8 + i * 0.5, 100.2 + i * 0.5) for i in range(260)]
    frame = _frame(rows)
    _patch_frame(monkeypatch, frame)
    trend = run_symbol("TESTUSDT", "1h", mode="trend", funding=_funding())
    contra = run_symbol("TESTUSDT", "1h", mode="contrarian", funding=_funding())
    assert trend[0].direction == -contra[0].direction


def test_funding_is_charged_into_net_r(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(100.0 + i * 0.05, 100.05 + i * 0.05, 99.95 + i * 0.05, 100.02 + i * 0.05) for i in range(1200)]
    frame = _frame(rows)
    _patch_frame(monkeypatch, frame)
    base = run_symbol("TESTUSDT", "1h", mode="trend", funding=None)
    times = frame["time"].to_numpy(np.int64)
    funding = FundingSeries(
        symbol="TESTUSDT",
        times=(times[300:400] + 3600).astype(np.int64),
        rates=np.full(100, 0.001, dtype=np.float64),
    )
    charged = run_symbol("TESTUSDT", "1h", mode="trend", funding=funding, spec=BaselineSpec(max_hold=200))
    assert charged[0].direction == 1, "价格持续上升时应做多"
    assert any(t.funding_r > 0 for t in charged), "多头在正费率下应被扣资金费"
    assert base[0].net_r > charged[0].net_r, "扣资金费后净 R 必须更低"
